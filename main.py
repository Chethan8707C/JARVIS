"""Entry point launching J.A.R.V.I.S. HUD, system tray icon, and voice/AI threads."""

from __future__ import annotations

import argparse
from concurrent.futures import Future, ThreadPoolExecutor
import ctypes
import inspect
import os
from pathlib import Path
import queue
import re
import socket
import sys
import threading
import time

# Must be set before pygame is imported (prevents noisy banner and pythonw stdout errors).
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")


from app_paths import data_path


def _configure_windowless_streams() -> None:
    """Ensure sys.stdout / sys.stderr are writable even under pythonw.exe."""
    log_path = data_path("jarvis.log")
    if sys.stdout is None:
        sys.stdout = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115


_configure_windowless_streams()

from brain import PERSONA_PROFILES, JarvisBrain, list_personas
from browser_cdp import shutdown_all_cdp_browsers
from history_store import clear_all_history
from hotkeys import (
    DEFAULT_HUD_HOTKEY,
    DEFAULT_MUTE_HOTKEY,
    DEFAULT_PTT_HOTKEY,
    GlobalHotkeyManager,
)
from hud import JarvisHUD
from lan_sync import LanSyncServer
from mcp_bridge import get_mcp_status_snapshot
from memory_store import (
    forget_item,
    is_auto_memory_enabled,
    list_memory_entries,
    merge_memory_entries,
    remember_item,
    set_auto_memory_enabled,
    set_memory_change_listener,
)
from routines_store import (
    add_or_update_alarm,
    delete_routine_entry,
    find_routine,
    list_routine_entries,
    match_routine_trigger,
    save_routine_entry,
    set_routine_change_listener,
)
from secrets_vault import get_gemini_api_key, mask_secret, regenerate_sync_token
from tools import (
    _read_windows_clipboard,
    _write_windows_clipboard,
    cancel_active_timer,
    cleanup_keep_awake,
    control_keep_awake,
    disable_process_power_throttling,
    execute_routine_steps,
    get_daily_briefing,
    get_notes_text,
    get_pending_confirmation_summary,
    get_telemetry_snapshot,
    is_keep_awake_active,
    is_safe_guard_enabled,
    list_active_timers,
    resolve_pending_confirmation,
    resolve_sharable_file,
    restore_stale_sleep_timeouts,
    ring_my_phone,
    save_dropped_file_to_downloads,
    save_notes_text,
    set_confirmation_listener,
    set_keep_awake_listener,
    set_lan_sync_bridge,
    set_notes_change_listener,
    set_safe_guard_enabled,
    set_timer_alert_listener,
    set_timer_list_listener,
    set_timer_or_reminder,
    sync_phone_clipboard,
)
from trace_store import set_trace_feedback
from tray import (
    JarvisTray,
    create_windows_shortcuts,
    ensure_app_icon,
    is_autostart_enabled,
    set_autostart_enabled,
)
from voice import (
    VOICE_PROFILES,
    VoiceEngine,
    extract_emotion_and_sanitize,
    extract_emotion_for_display,
    extract_wake_command,
    get_wake_keywords,
    load_jarvis_pref,
    parse_wake_keywords,
    save_jarvis_pref,
    set_wake_keywords,
)

IPC_HOST = "127.0.0.1"
IPC_PORT = 49271
APP_USER_MODEL_ID = "StarkIndustries.JARVIS.Assistant"


def _set_windows_app_id() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:  # noqa: BLE001
            pass


def _try_acquire_single_instance(command_on_existing: str = "SHOW") -> socket.socket | None:
    """Bind local IPC socket or signal an already-running J.A.R.V.I.S. instance."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind((IPC_HOST, IPC_PORT))
        srv.listen(4)
        srv.settimeout(0.5)
        return srv
    except OSError:
        srv.close()
        try:
            with socket.create_connection((IPC_HOST, IPC_PORT), timeout=1.5) as client:
                client.sendall(command_on_existing.encode("utf-8"))
        except OSError:
            pass
        return None


class JarvisApplication:
    """Coordinates HUD, system tray, persistent voice listening, AI brain, and telemetry."""

    def __init__(
        self,
        start_hidden: bool = False,
        enable_tray: bool = True,
        ipc_socket: socket.socket | None = None,
    ) -> None:
        self._stop_event = threading.Event()
        self._ptt_event = threading.Event()
        self._listen_interrupt_event = threading.Event()
        self._promote_active_event = threading.Event()
        self._command_queue: queue.Queue[tuple[Any, ...]] = queue.Queue()

        self._state_lock = threading.Lock()
        self._wake_lock = threading.Lock()
        self._pending_wake_seq: int = -1
        self._pending_wake_until: float = 0.0
        self._current_state = "STANDBY"
        self._mic_enabled = True
        self._auto_show_on_wake = True
        self._training_active = False
        self._gaming_mode = False
        self._pre_game_mic = True
        self._pre_game_autoshow = True
        self._health_alerts: dict[str, dict[str, object]] = {}
        self._notified_tray_hide = False
        self._ipc_socket = ipc_socket

        disable_process_power_throttling()
        restore_stale_sleep_timeouts()

        self._icon_path = ensure_app_icon()
        self.hud: JarvisHUD | None = None
        self.tray: JarvisTray | None = None
        self.voice = VoiceEngine(
            status_callback=self._log_system,
            on_health_event=self._on_health_event,
        )
        initial_wake_words = get_wake_keywords()
        self.brain = JarvisBrain(
            on_tool_event=self._log_system,
            voice_profile=self.voice.voice_profile,
            on_persona_change=self._on_ai_persona_changed,
            on_voice_change=self._on_ai_voice_changed,
            wake_aliases=initial_wake_words,
            on_health_event=self._on_health_event,
            on_auto_memory=self._on_auto_memories_saved,
            on_ollama_status=self._on_ollama_status_changed,
            on_trace_recorded=self._on_brain_trace_recorded,
        )

        self._mic_enabled = self.voice.has_microphone
        self.hotkeys = GlobalHotkeyManager(
            on_ptt=self._hotkey_listen_now,
            on_mute=self._hotkey_panic_mute,
            on_toggle_hud=self._hotkey_toggle_hud,
            on_status=self._log_system,
        )
        self.hotkeys.configure(
            enabled=load_jarvis_pref("hotkeys_enabled", "1") != "0",
            ptt_hotkey=load_jarvis_pref("hotkey_ptt", DEFAULT_PTT_HOTKEY),
            mute_hotkey=load_jarvis_pref("hotkey_mute", DEFAULT_MUTE_HOTKEY),
            hud_hotkey=load_jarvis_pref("hotkey_hud", DEFAULT_HUD_HOTKEY),
        )
        self.lan_sync = LanSyncServer(
            on_command=self._on_remote_sync_command,
            on_keep_awake=self._on_remote_keep_awake,
            get_keep_awake=is_keep_awake_active,
            get_notes=get_notes_text,
            set_notes=save_notes_text,
            get_wake_words=get_wake_keywords,
            set_wake_words=lambda raw: self._update_wake_words(raw)[1],
            get_memory=list_memory_entries,
            merge_memory=merge_memory_entries,
            get_timers=list_active_timers,
            set_timer=set_timer_or_reminder,
            cancel_timer=cancel_active_timer,
            synthesize_tts_mp3=self.voice.synthesize_mp3_bytes,
            get_clipboard=lambda: _read_windows_clipboard()[1],
            set_clipboard=self._on_phone_clipboard_received,
            save_dropped_file=save_dropped_file_to_downloads,
            resolve_shared_file=resolve_sharable_file,
            on_phone_state=self._on_phone_state_updated,
            on_pair_request=self._on_pair_request_received,
            on_event=self._log_system,
        )
        set_lan_sync_bridge(self.lan_sync)
        self._last_phone_badge_key: tuple[str, int, bool] | None = None
        if load_jarvis_pref("lan_sync_enabled", "") == "1":
            self.lan_sync.start()

        masked_key = mask_secret(get_gemini_api_key(data_path(".env")))
        self.hud = JarvisHUD(
            on_text_command=self._enqueue_text_command,
            on_trigger_listen=self._trigger_push_to_talk,
            on_toggle_mic=self._toggle_microphone,
            on_select_mic=self._select_microphone,
            on_select_output=self._select_output_device,
            on_select_voice=self._select_voice_profile,
            on_select_persona=self._select_persona_profile,
            on_toggle_keep_awake=self._toggle_keep_awake_from_hud,
            on_toggle_echo_guard=self._toggle_echo_guard_from_hud,
            on_update_wake_words=self._update_wake_words,
            on_train_wake_word=self._start_train_wake_word_from_hud,
            on_clear_wake_training=self._clear_wake_training_from_hud,
            on_save_memory=self._save_memory_from_hud,
            on_delete_memory=self._delete_memory_from_hud,
            on_save_api_key=self._save_api_key_from_hud,
            on_cancel_timer=self._cancel_timer_from_hud,
            on_save_notes=self._save_notes_from_hud,
            on_toggle_lan_sync=self._toggle_lan_sync_from_hud,
            on_regen_sync_token=self._regen_sync_token_from_hud,
            on_approve_pair=self._approve_pair_from_hud,
            on_deny_pair=self._deny_pair_from_hud,
            hotkeys=self.hotkeys.get_info(),
            on_update_hotkeys=self._update_hotkeys_from_hud,
            on_save_alarm=self._save_alarm_from_hud,
            routines=list_routine_entries(),
            on_save_routine=self._save_routine_from_hud,
            on_run_routine=self._run_routine_from_hud,
            on_delete_routine=self._delete_routine_from_hud,
            on_clear_history=self._clear_history_from_hud,
            get_mic_level=self._get_mic_meter_from_hud,
            on_run_macro=self._run_macro_from_hud,
            gaming_mode=self._gaming_mode,
            health_alerts=dict(self._health_alerts),
            safe_guard=(load_jarvis_pref("safe_guard_enabled", "1") != "0"),
            on_toggle_safe_guard=self._toggle_safe_guard_from_hud,
            pending_confirmation=get_pending_confirmation_summary(),
            on_resolve_confirmation=self._resolve_confirmation_from_hud,
            on_push_clip_phone=self._push_clip_to_phone_from_hud,
            on_ring_phone=self._ring_phone_from_hud,
            ollama_status=self.brain.get_ollama_status(),
            on_configure_ollama=self._configure_ollama_from_hud,
            on_refresh_ollama=self._refresh_ollama_from_hud,
            stt_status=self.voice.get_stt_status(),
            on_set_stt_mode=self._set_stt_mode_from_hud,
            auto_memory=is_auto_memory_enabled(),
            on_toggle_auto_memory=self._toggle_auto_memory_from_hud,
            ai_stats=self._build_ai_stats_for_hud(),
            on_set_routing_mode=self._set_routing_mode_from_hud,
            on_get_ai_stats=self._build_ai_stats_for_hud,
            on_submit_feedback=self._submit_feedback_from_hud,
            ui_theme=load_jarvis_pref("ui_theme", "default"),
            on_select_ui_theme=self._select_ui_theme_from_hud,
            on_toggle_mini_mode=self._on_mini_mode_changed,
            on_hide_to_tray=self._on_hud_hidden_to_tray,
            mic_available=self.voice.has_microphone,
            mic_enabled=self._mic_enabled,
            mic_devices=self.voice.list_input_devices(),
            active_mic_index=self.voice.active_device_index,
            output_devices=self.voice.list_output_devices(),
            active_output_device=self.voice.active_output_device,
            voice_profiles=self.voice.list_voice_profiles(),
            active_voice_profile=self.voice.voice_profile,
            personas=list_personas(),
            active_persona=self.brain.persona_id,
            wake_words=initial_wake_words,
            trained_wake_words=self.voice.get_trained_wake_words(),
            memory_entries=list_memory_entries(),
            keep_awake=is_keep_awake_active(),
            echo_guard=self.voice.echo_guard_enabled,
            api_configured=self.brain.is_configured,
            api_key_masked=masked_key,
            timers=list_active_timers(),
            notes_text=get_notes_text(),
            lan_sync=self.lan_sync.get_info(),
            icon_path=self._icon_path,
            start_hidden=start_hidden,
        )

        if enable_tray:
            self.tray = JarvisTray(
                on_toggle_hud=self.hud.toggle_visibility,
                on_listen_now=self._tray_listen_now,
                on_toggle_mic=self._tray_toggle_mic,
                is_mic_enabled=lambda: self._mic_enabled,
                on_toggle_auto_show=self._toggle_auto_show_on_wake,
                is_auto_show_enabled=lambda: self._auto_show_on_wake,
                on_toggle_autostart=self._tray_toggle_autostart,
                on_quit=self.quit,
                on_select_voice=self._tray_select_voice,
                get_voice_profile=lambda: self.voice.voice_profile,
                voice_profiles=self.voice.list_voice_profiles(),
                on_select_persona=self._tray_select_persona,
                get_persona=lambda: self.brain.persona_id,
                personas=list_personas(),
                on_toggle_keep_awake=self._tray_toggle_keep_awake,
                is_keep_awake=is_keep_awake_active,
                get_hotkeys_info=self.hotkeys.get_info,
                on_toggle_mini_mode=self.hud.toggle_mini_mode,
                is_mini_mode=lambda: bool(self.hud and self.hud.is_mini_mode),
            )

        set_keep_awake_listener(self._on_keep_awake_changed)
        set_timer_alert_listener(self._on_timer_alert)
        set_timer_list_listener(self._on_timer_list_changed)
        set_notes_change_listener(self._on_notes_changed)
        set_memory_change_listener(self._on_memory_changed)
        set_routine_change_listener(self._on_routines_changed)
        set_safe_guard_enabled(load_jarvis_pref("safe_guard_enabled", "1") != "0")
        set_confirmation_listener(self._on_confirmation_changed)

    def _log_system(self, message: str) -> None:
        if self.hud is not None:
            self.hud.add_message("SYSTEM", message)

    def _set_state(self, state: str) -> None:
        with self._state_lock:
            self._current_state = state
        if self.hud is not None:
            self.hud.set_state(state)
        if self.tray is not None:
            self.tray.set_state(state)

    def _get_state(self) -> str:
        with self._state_lock:
            return self._current_state

    def _on_mini_mode_changed(self, _active: bool) -> None:
        if self.tray is not None:
            self.tray.refresh_menu()

    def _on_hud_hidden_to_tray(self) -> None:
        if self.tray is not None and not self._notified_tray_hide:
            self._notified_tray_hide = True
            self.tray.notify(
                "Still listening in the system tray. Say 'Jarvis' or click the tray icon anytime.",
                "J.A.R.V.I.S. Running in Background",
            )

    def _wake_hud_if_enabled(self) -> None:
        if self._auto_show_on_wake and self.hud is not None and not self.hud.is_visible:
            self.hud.show()

    def _clear_wake_followup(self) -> None:
        with self._wake_lock:
            self._pending_wake_seq = -1
            self._pending_wake_until = 0.0
        self._promote_active_event.clear()

    def _arm_wake_followup(self, seq: int, window_seconds: float = 6.0) -> None:
        with self._wake_lock:
            self._pending_wake_seq = seq
            self._pending_wake_until = time.monotonic() + window_seconds
        self._promote_active_event.set()

    def _consume_wake_followup(self, seq: int | None = None) -> bool:
        now = time.monotonic()
        with self._wake_lock:
            if self._pending_wake_seq < 0:
                return False
            matches_seq = seq is not None and seq == self._pending_wake_seq + 1
            within_time = now <= self._pending_wake_until
            if not (matches_seq or within_time):
                return False
            self._pending_wake_seq = -1
            self._pending_wake_until = 0.0
        self._promote_active_event.clear()
        return True

    def _enqueue_text_command(self, text: str) -> None:
        """Accept a command typed into the HUD input box or CLI fallback."""
        self.voice.stop_speaking()
        self._ptt_event.clear()
        self._clear_wake_followup()
        self._listen_interrupt_event.set()
        self._command_queue.put(("USER", text, [], None))

    def _trigger_push_to_talk(self) -> bool:
        """Handle click on the Arc Reactor core to toggle immediate listening."""
        if not self.voice.has_microphone:
            self._log_system(
                "No microphone detected. Use the command input bar below to message J.A.R.V.I.S."
            )
            return False

        self._clear_wake_followup()
        with self._state_lock:
            if self._current_state == "LISTENING":
                self._current_state = "STANDBY"
                self._ptt_event.clear()
                self._listen_interrupt_event.set()
                new_state = "STANDBY"
            else:
                self.voice.stop_speaking()
                self._current_state = "LISTENING"
                self._ptt_event.set()
                self._listen_interrupt_event.set()
                new_state = "LISTENING"

        if self.hud is not None:
            self.hud.set_state(new_state)
        if self.tray is not None:
            self.tray.set_state(new_state)
        return new_state == "LISTENING"

    def _tray_listen_now(self) -> None:
        if self._auto_show_on_wake and self.hud is not None:
            self.hud.show()
        if self._get_state() != "LISTENING":
            self._trigger_push_to_talk()

    def _toggle_microphone(self) -> tuple[bool, bool]:
        """Toggle passive wake-word listening on or off."""
        if not self.voice.has_microphone:
            self._mic_enabled = False
            self._log_system("No microphone device detected; text-command mode remains active.")
            return False, False

        self._mic_enabled = not self._mic_enabled
        if not self._mic_enabled:
            self._listen_interrupt_event.set()
        else:
            self._listen_interrupt_event.clear()
        state_label = "enabled" if self._mic_enabled else "muted"
        self._log_system(f"Passive wake-word microphone {state_label}.")
        if self.tray is not None:
            self.tray.refresh_menu()
        return self._mic_enabled, True

    def _tray_toggle_mic(self) -> None:
        enabled, available = self._toggle_microphone()
        if self.hud is not None:
            self.hud.set_mic_state(enabled, available)

    def _hotkey_listen_now(self) -> None:
        """System-wide Push-to-Talk hotkey handler (shows HUD and enters LISTENING)."""
        if self.hud is not None:
            self.hud.show()
        if self._get_state() != "LISTENING":
            self._trigger_push_to_talk()

    def _hotkey_panic_mute(self) -> None:
        """System-wide panic mute/unmute hotkey handler that also interrupts active TTS."""
        if not self.voice.has_microphone:
            self.voice.stop_speaking()
            if self._get_state() == "SPEAKING":
                self._set_state("STANDBY")
            return

        enabled, available = self._toggle_microphone()
        if not enabled:
            self.voice.stop_speaking()
            self._ptt_event.clear()
            self._clear_wake_followup()
            self._listen_interrupt_event.set()
            if self._get_state() in ("LISTENING", "SPEAKING"):
                self._set_state("STANDBY")
        if self.hud is not None:
            self.hud.set_mic_state(enabled, available)
        if self.tray is not None:
            self.tray.notify(
                "Microphone & speech muted." if not enabled else "Microphone listening resumed.",
                "J.A.R.V.I.S. Hotkey",
            )

    def _hotkey_toggle_hud(self) -> None:
        if self.hud is not None:
            self.hud.toggle_visibility()

    def _toggle_auto_show_on_wake(self) -> None:
        self._auto_show_on_wake = not self._auto_show_on_wake
        state_label = "enabled" if self._auto_show_on_wake else "disabled"
        self._log_system(f"Auto-show HUD on wake word {state_label}.")
        if self.tray is not None:
            self.tray.refresh_menu()

    def _tray_toggle_autostart(self) -> None:
        target = not is_autostart_enabled()
        _ok, msg = set_autostart_enabled(target)
        self._log_system(msg)
        if self.tray is not None:
            self.tray.refresh_menu()
            self.tray.notify(msg)

    def _select_microphone(self, device_index: int | None) -> tuple[bool, str]:
        """Switch active audio input device from the HUD selector."""
        self._listen_interrupt_event.set()
        ok, msg = self.voice.set_input_device(device_index)
        self._listen_interrupt_event.clear()
        self._log_system(msg)
        return ok, self.voice.active_mic_name

    def _select_output_device(self, device_name: str) -> tuple[bool, str]:
        """Switch active audio output speaker/headphone from HUD settings."""
        ok, msg = self.voice.set_output_device(device_name)
        self._log_system(msg)
        return ok, msg

    def _toggle_keep_awake_from_hud(self) -> bool:
        msg = control_keep_awake("toggle")
        self._log_system(msg)
        return is_keep_awake_active()

    def _toggle_echo_guard_from_hud(self) -> bool:
        active = self.voice.set_echo_guard(not self.voice.echo_guard_enabled)
        self._log_system(f"Speaker-Echo Suppression {'enabled' if active else 'disabled'}.")
        return active

    def _clear_wake_training_from_hud(self, keyword: str = "all") -> dict[str, int]:
        summary = self.voice.clear_trained_wake_word(keyword)
        self._log_system("Cleared trained acoustic wake-word templates.")
        return summary

    def _start_train_wake_word_from_hud(self, keyword: str = "") -> tuple[bool, str]:
        if not self.voice.has_microphone:
            msg = "No microphone detected for wake-word training."
            self._log_system(msg)
            return False, msg
        if self._training_active:
            return False, "Wake-word training is already in progress."
        words = parse_wake_keywords(keyword or get_wake_keywords())
        target = words[0]
        existing = get_wake_keywords()
        if target not in existing:
            self._update_wake_words(", ".join(existing + [target]))
        self._training_active = True
        threading.Thread(
            target=self._run_wake_training,
            args=(target,),
            name="jarvis-wake-trainer",
            daemon=True,
        ).start()
        return True, f"Started 3-sample training for '{target}'."

    def _run_wake_training(self, target_keyword: str) -> None:
        recorded = 0
        try:
            self.voice.stop_speaking()
            self._clear_wake_followup()
            self._ptt_event.clear()
            self._listen_interrupt_event.set()
            self._log_system(
                f"Wake trainer started for '{target_keyword}'. Please say '{target_keyword}' clearly 3 times."
            )
            attempts = 0
            while recorded < 3 and attempts < 5 and not self._stop_event.is_set():
                attempts += 1
                prompt_msg = f"Say '{target_keyword}' clearly (Sample {recorded + 1} of 3)..."
                if self.hud is not None:
                    self.hud.set_wake_train_status(prompt_msg)
                self._log_system(prompt_msg)
                self._set_state("LISTENING")
                ok, _cnt, status_msg = self.voice.capture_training_sample(
                    target_keyword,
                    self._stop_event,
                    on_audio_level=self.hud.set_audio_level if self.hud else None,
                    wait_timeout=6.0,
                )
                if self.hud is not None:
                    self.hud.set_audio_level(0.0)
                if ok:
                    recorded += 1
                    summary = self.voice.get_trained_wake_words()
                    if self.hud is not None:
                        self.hud.set_trained_wake_words(summary)
                else:
                    self._log_system(status_msg)
                time.sleep(0.25)

            summary = self.voice.get_trained_wake_words()
            if self.hud is not None:
                self.hud.set_trained_wake_words(summary)
            if recorded >= 3:
                self._log_system(
                    f"Trained '{target_keyword}' ({recorded}/3 samples)! It will now trigger offline reliably."
                )
            else:
                self._log_system(
                    f"Recorded {recorded}/3 samples for '{target_keyword}'. You can tap TRAIN 3x again anytime."
                )
        finally:
            self._training_active = False
            self._listen_interrupt_event.clear()
            if not self._stop_event.is_set():
                self._set_state("STANDBY")

    def _update_wake_words(self, raw_words: str) -> tuple[bool, list[str], str]:
        """Update and persist custom voice wake keywords from HUD settings."""
        words = set_wake_keywords(raw_words)
        self.brain.set_wake_aliases(words)
        if self.hud is not None:
            self.hud.set_wake_words(words)
        msg = f"Wake keywords updated: {', '.join(words)}"
        self._log_system(msg)
        return True, words, msg

    def _on_memory_changed(self, entries: list[dict[str, str]]) -> None:
        if self.hud is not None:
            self.hud.set_memory_entries(entries)

    def _save_memory_from_hud(
        self, kind: str, key: str, value: str = ""
    ) -> tuple[bool, list[dict[str, str]], str]:
        msg = remember_item(kind=kind, key=key, value=value)
        entries = list_memory_entries()
        self._log_system(msg)
        ok = not msg.startswith(("Tell me", "To save"))
        return ok, entries, msg

    def _delete_memory_from_hud(
        self, entry_id: str
    ) -> tuple[bool, list[dict[str, str]], str]:
        msg = forget_item(entry_id)
        entries = list_memory_entries()
        self._log_system(msg)
        ok = msg.startswith("Forgot ")
        return ok, entries, msg

    def _save_api_key_from_hud(self, raw_key: str) -> tuple[bool, str, str]:
        ok, msg = self.brain.set_api_key(raw_key)
        masked = mask_secret(get_gemini_api_key(data_path(".env")))
        self._log_system(msg)
        return ok, masked, msg

    def _on_ollama_status_changed(self, info: dict[str, object]) -> None:
        if self.hud is not None:
            self.hud.set_ollama_status(info)

    def _configure_ollama_from_hud(
        self,
        mode: str | None = None,
        url: str | None = None,
        model: str | None = None,
        think: bool | None = None,
    ) -> tuple[dict[str, object], str]:
        info, msg = self.brain.configure_ollama(mode=mode, url=url, model=model, think=think)
        self._log_system(msg)
        return info, msg

    def _set_stt_mode_from_hud(self, mode: str) -> tuple[dict[str, object], str]:
        info, msg = self.voice.set_stt_mode(mode)
        self._log_system(msg)
        return info, msg

    def _refresh_ollama_from_hud(self) -> dict[str, object]:
        return self.brain.refresh_ollama_status(timeout=2.0)

    def _toggle_auto_memory_from_hud(self) -> bool:
        next_val = not is_auto_memory_enabled()
        set_auto_memory_enabled(next_val)
        self._log_system(
            f"Auto-extract long-term memory {'enabled' if next_val else 'disabled'}."
        )
        return is_auto_memory_enabled()

    def _on_auto_memories_saved(self, items: list[dict[str, str]]) -> None:
        if not items:
            return
        labels = [
            f"{it.get('label', '')}" + (f" ({it.get('value')})" if it.get("value") else "")
            for it in items[:3]
        ]
        self._log_system("Auto-remembered: " + ", ".join(labels))

    def _cancel_timer_from_hud(self, timer_id: str) -> tuple[list[dict[str, object]], str]:
        msg = cancel_active_timer(timer_id)
        timers = list_active_timers()
        self._log_system(msg)
        return timers, msg

    def _save_notes_from_hud(self, text: str) -> str:
        saved = save_notes_text(text, mode="replace")
        self._log_system("Updated saved notes.")
        return saved

    def _toggle_lan_sync_from_hud(self) -> tuple[dict[str, object], str]:
        if self.lan_sync.is_running():
            msg = self.lan_sync.stop()
            save_jarvis_pref("lan_sync_enabled", "0")
        else:
            ok, msg = self.lan_sync.start()
            save_jarvis_pref("lan_sync_enabled", "1" if ok else "0")
        self._log_system(msg)
        return self.lan_sync.get_info(), msg

    def _regen_sync_token_from_hud(self) -> dict[str, object]:
        regenerate_sync_token()
        info = self.lan_sync.get_info()
        self._log_system("Generated a new encrypted phone-sync pairing code.")
        return info

    def _on_pair_request_received(self, _req: dict[str, object]) -> None:
        if self.hud is not None:
            self.hud.set_lan_sync_info(self.lan_sync.get_info())

    def _approve_pair_from_hud(self, request_id: str) -> tuple[bool, dict[str, object], str]:
        ok, msg = self.lan_sync.approve_pair_request(request_id)
        info = self.lan_sync.get_info()
        return ok, info, msg

    def _deny_pair_from_hud(self, request_id: str) -> tuple[bool, dict[str, object], str]:
        ok, msg = self.lan_sync.deny_pair_request(request_id)
        info = self.lan_sync.get_info()
        return ok, info, msg

    def _clear_history_from_hud(self) -> str:
        msg = self.brain.reset_memory()
        clear_all_history()
        return msg

    def _update_hotkeys_from_hud(
        self,
        enabled: bool,
        ptt_hotkey: str,
        mute_hotkey: str,
        hud_hotkey: str = DEFAULT_HUD_HOTKEY,
    ) -> tuple[dict[str, object], str]:
        info = self.hotkeys.configure(
            enabled=enabled,
            ptt_hotkey=ptt_hotkey,
            mute_hotkey=mute_hotkey,
            hud_hotkey=hud_hotkey,
        )
        save_jarvis_pref("hotkeys_enabled", "1" if info.get("enabled") else "0")
        save_jarvis_pref("hotkey_ptt", str(info.get("ptt", DEFAULT_PTT_HOTKEY)))
        save_jarvis_pref("hotkey_mute", str(info.get("mute", DEFAULT_MUTE_HOTKEY)))
        save_jarvis_pref("hotkey_hud", str(info.get("hud", DEFAULT_HUD_HOTKEY)))
        if self.tray is not None:
            self.tray.refresh_menu()
        if info.get("enabled"):
            msg = f"Global hotkeys updated: Listen ({info['ptt']}), Mute ({info['mute']})."
        else:
            msg = "Global hotkeys disabled."
        self._log_system(msg)
        return info, msg

    def _save_alarm_from_hud(
        self, time_str: str, label: str = "Alarm", repeat: str = "once"
    ) -> tuple[bool, list[dict[str, object]], str]:
        ok, _item, msg = add_or_update_alarm(time_str=time_str, label=label, repeat=repeat)
        timers = list_active_timers()
        self._log_system(msg)
        return ok, timers, msg

    def _on_routines_changed(self, routines: list[dict[str, object]]) -> None:
        if self.hud is not None:
            self.hud.set_routines(routines)

    def _save_routine_from_hud(
        self, name: str, actions: str, triggers: str = ""
    ) -> tuple[bool, list[dict[str, object]], str]:
        ok, _item, msg = save_routine_entry(name=name, actions=actions, trigger_phrases=triggers)
        routines = list_routine_entries()
        self._log_system(msg)
        return ok, routines, msg

    def _run_routine_from_hud(self, routine_id_or_name: str) -> tuple[bool, str]:
        routine = find_routine(routine_id_or_name)
        if routine is None:
            return False, f"Routine '{routine_id_or_name}' not found."

        def _worker() -> None:
            summary = execute_routine_steps(routine, on_command_step=self.brain.think)
            if self.hud is not None:
                self.hud.add_message("JARVIS", summary, emotion="excited")
            self._speak_voice_preview(f"[excited] {summary}")

        threading.Thread(target=_worker, name="jarvis-routine-run", daemon=True).start()
        return True, f"Running routine '{routine.get('name', routine_id_or_name)}'..."

    def _delete_routine_from_hud(self, routine_id_or_name: str) -> tuple[bool, list[dict[str, object]], str]:
        ok, msg = delete_routine_entry(routine_id_or_name)
        routines = list_routine_entries()
        self._log_system(msg)
        return ok, routines, msg

    def _on_health_event(self, alert: dict[str, object]) -> None:
        aid = str(alert.get("id") or "").strip()
        if not aid:
            return
        if alert.get("active", True):
            self._health_alerts[aid] = dict(alert)
        else:
            self._health_alerts.pop(aid, None)
        if self.hud is not None:
            self.hud.set_health_alert(alert)

    def _get_mic_meter_from_hud(self) -> dict[str, object]:
        snap = self.voice.get_mic_meter_snapshot()
        snap["muted"] = not self._mic_enabled
        if not self._mic_enabled:
            snap["level"] = 0.0
            snap["rms"] = 0.0
        return snap

    def _run_macro_from_hud(self, macro_id: str) -> dict[str, object]:
        norm = (macro_id or "").strip().lower()
        if norm == "gaming_mode":
            if not self._gaming_mode:
                self._pre_game_mic = self._mic_enabled
                self._pre_game_autoshow = self._auto_show_on_wake
                self._gaming_mode = True
                if self._mic_enabled:
                    self._hotkey_panic_mute()
                self._auto_show_on_wake = False
                control_keep_awake("on", duration_minutes=180, keep_screen_on=False)
                custom_game = find_routine("gaming mode")
                if custom_game is not None:
                    threading.Thread(
                        target=lambda: execute_routine_steps(custom_game, on_command_step=self.brain.think),
                        name="jarvis-macro-gaming",
                        daemon=True,
                    ).start()
                self._log_system(
                    f"Gaming Mode ON: Stay-Awake enabled, passive wake muted (use {self.hotkeys.get_info().get('ptt', DEFAULT_PTT_HOTKEY)} to talk anytime)."
                )
            else:
                self._gaming_mode = False
                self._auto_show_on_wake = self._pre_game_autoshow
                if self._pre_game_mic and not self._mic_enabled and self.voice.has_microphone:
                    self._mic_enabled = True
                    self._listen_interrupt_event.clear()
                control_keep_awake("off")
                self._log_system("Gaming Mode OFF: restored normal wake & power settings.")
            if self.hud is not None:
                self.hud.set_mic_state(self._mic_enabled, self.voice.has_microphone)
                self.hud.set_keep_awake(is_keep_awake_active())
                self.hud.set_gaming_mode(self._gaming_mode)
            if self.tray is not None:
                self.tray.refresh_menu()
            return {
                "ok": True,
                "gaming_mode": self._gaming_mode,
                "mic_enabled": self._mic_enabled,
                "mic_available": self.voice.has_microphone,
                "keep_awake": is_keep_awake_active(),
            }

        if norm == "stay_awake_1h":
            if is_keep_awake_active():
                msg = control_keep_awake("off")
            else:
                msg = control_keep_awake("on", duration_minutes=60)
            self._log_system(msg)
            return {"ok": True, "keep_awake": is_keep_awake_active(), "message": msg}

        if norm == "mute_mic":
            self._hotkey_panic_mute()
            return {
                "ok": True,
                "mic_enabled": self._mic_enabled,
                "mic_available": self.voice.has_microphone,
            }

        if norm == "read_clipboard":
            self._enqueue_text_command("Read and summarize what I just copied on my clipboard.")
            return {"ok": True, "queued": True}

        if norm == "daily_briefing":
            def _brief_worker() -> None:
                t0 = time.time()
                summary = get_daily_briefing()
                lat_ms = max(1.0, (time.time() - t0) * 1000.0)
                tid = (
                    self.brain.record_fast_routine_trace("Daily Briefing", summary, latency_ms=lat_ms)
                    if hasattr(self.brain, "record_fast_routine_trace")
                    else ""
                )
                self._hud_add_jarvis_message(summary, emotion="happy", trace_id=tid)
                if self.voice.has_audio_output:
                    self._set_state("SPEAKING")
                    self.voice.speak(
                        "[happy] Here is your daily briefing! " + summary.replace("\n", ". "),
                        on_audio_level=self.hud.set_audio_level if self.hud else None,
                    )
                    if not self._stop_event.is_set() and self._get_state() == "SPEAKING":
                        self._set_state("STANDBY")

            threading.Thread(
                target=_brief_worker,
                name="jarvis-macro-briefing",
                daemon=True,
            ).start()
            return {"ok": True, "queued": True}

        return {"ok": False, "message": f"Unknown macro '{macro_id}'"}

    def _hud_add_jarvis_message(
        self,
        text: str,
        *,
        emotion: str = "",
        trace_id: str = "",
    ) -> int | None:
        if self.hud is None:
            return None
        kwargs: dict[str, object] = {"emotion": emotion}
        if trace_id:
            try:
                params = inspect.signature(self.hud.add_message).parameters
                if "trace_id" in params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                ):
                    kwargs["trace_id"] = trace_id
            except Exception:  # noqa: BLE001
                pass
        return self.hud.add_message("JARVIS", text, **kwargs)

    def _hud_update_jarvis_message(
        self,
        msg_id: int,
        text: str,
        *,
        trace_id: str = "",
    ) -> None:
        if self.hud is None:
            return
        kwargs: dict[str, object] = {}
        if trace_id:
            try:
                params = inspect.signature(self.hud.update_message).parameters
                if "trace_id" in params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                ):
                    kwargs["trace_id"] = trace_id
            except Exception:  # noqa: BLE001
                pass
        self.hud.update_message(msg_id, text, **kwargs)

    def _build_ai_stats_for_hud(self) -> dict[str, object]:
        stats = dict(self.brain.get_ai_stats_snapshot(24))
        try:
            mcp_snap = get_mcp_status_snapshot()
            stats["mcp_servers"] = int(mcp_snap.get("configured_count", 0))
        except Exception:  # noqa: BLE001
            stats["mcp_servers"] = 0
        return stats

    def _on_brain_trace_recorded(self, _event: dict[str, object]) -> None:
        if self.hud is not None:
            self.hud.set_ai_stats(self._build_ai_stats_for_hud())

    def _set_routing_mode_from_hud(self, mode: str) -> dict[str, object]:
        norm = self.brain.set_routing_mode(mode)
        self._log_system(f"Smart AI complexity routing set to: {norm}.")
        return self._build_ai_stats_for_hud()

    def _submit_feedback_from_hud(self, trace_id: str, rating: int) -> bool:
        return set_trace_feedback(trace_id, rating)

    def _on_confirmation_changed(self, req: dict[str, object] | None) -> None:
        if self.hud is not None:
            self.hud.set_pending_confirmation(req)

    def _toggle_safe_guard_from_hud(self) -> bool:
        next_val = not is_safe_guard_enabled()
        set_safe_guard_enabled(next_val)
        save_jarvis_pref("safe_guard_enabled", "1" if next_val else "0")
        self._log_system(f"Safe Action Confirmation Guard {'enabled' if next_val else 'disabled'}.")
        return is_safe_guard_enabled()

    def _resolve_confirmation_from_hud(self, request_id: str, approve: bool) -> tuple[bool, str]:
        def _worker() -> None:
            ok, msg = resolve_pending_confirmation(approve=approve, request_id=request_id)
            emotion = "happy" if (ok and approve) else "neutral"
            if self.hud is not None:
                self.hud.add_message("JARVIS", msg, emotion=emotion)
            self._speak_voice_preview(f"[{emotion}] {msg}")

        threading.Thread(target=_worker, name="jarvis-confirm-exec", daemon=True).start()
        return True, "Confirmed." if approve else "Cancelled."

    def _try_fast_confirm_decision(self, user_text: str) -> tuple[bool, str] | None:
        if get_pending_confirmation_summary() is None:
            return None
        cleaned = re.sub(r"[^a-z\s']", "", (user_text or "").lower()).strip()
        if not cleaned:
            return None
        words = cleaned.split()
        # Allow stripped wake prefix like 'jarvis yes please' or 'hey nope cancel'
        if len(words) > 1 and words[0] in ("jarvis", "hey", "ok", "okay"):
            tail_words = words[1:]
        else:
            tail_words = words
        cleaned_tail = " ".join(tail_words)
        yes_phrases = {
            "yes", "yeah", "yep", "yup", "confirm", "approved", "approve",
            "go ahead", "do it", "proceed", "sure", "haan", "ha", "sari", "ok", "okay",
        }
        no_phrases = {
            "no", "nope", "cancel", "abort", "stop", "deny", "dont", "don't",
            "cancel it", "stop it", "nahi", "illa",
        }
        if cleaned_tail in yes_phrases or cleaned in yes_phrases:
            return resolve_pending_confirmation(approve=True)
        if cleaned_tail in no_phrases or cleaned in no_phrases:
            return resolve_pending_confirmation(approve=False)

        if 1 <= len(tail_words) <= 4 and not any(
            q in tail_words for q in ("what", "why", "how", "when", "which")
        ):
            yes_tokens = {"yes", "yeah", "yep", "yup", "confirm", "approve", "approved", "go", "ahead", "do", "it", "proceed", "sure", "please", "now", "haan", "ha", "sari"}
            no_tokens = {"no", "nope", "cancel", "abort", "stop", "deny", "dont", "don't", "it", "that", "please", "nahi", "illa"}
            has_yes = any(w in ("yes", "yeah", "yep", "yup", "confirm", "approve", "approved", "proceed", "haan", "ha", "sari") for w in tail_words)
            has_no = any(w in ("no", "nope", "cancel", "abort", "stop", "deny", "dont", "don't", "nahi", "illa") for w in tail_words)
            if has_no and not has_yes and all(w in no_tokens for w in tail_words):
                return resolve_pending_confirmation(approve=False)
            if has_yes and not has_no and all(w in yes_tokens for w in tail_words):
                return resolve_pending_confirmation(approve=True)
        return None

    def _on_remote_sync_command(self, cmd: str) -> str:
        self._enqueue_text_command(cmd)
        return f"Queued command on laptop: {cmd}"

    def _on_remote_keep_awake(self, action: str, duration: int, screen: bool) -> tuple[bool, str]:
        msg = control_keep_awake(action=action, duration_minutes=duration, keep_screen_on=screen)
        return is_keep_awake_active(), msg

    def _on_phone_clipboard_received(self, text: str, paste_now: bool = False) -> str:
        ok = _write_windows_clipboard(text)
        if ok and paste_now:
            from tools import paste_into_active_window

            return paste_into_active_window(text, paste_now=True)
        return "Copied to Windows clipboard." if ok else "Failed to set Windows clipboard."

    def _on_phone_state_updated(self, snap: dict[str, object]) -> None:
        key = (
            str(snap.get("device_name", "")),
            int(snap.get("battery_percent", -1) or -1),
            bool(snap.get("online", False)),
        )
        if key != self._last_phone_badge_key:
            self._last_phone_badge_key = key
            if self.hud is not None:
                self.hud.set_lan_sync_info(self.lan_sync.get_info(include_qr=True))

    def _push_clip_to_phone_from_hud(self) -> tuple[bool, str]:
        def _worker() -> None:
            res = sync_phone_clipboard("push")
            self._log_system(res)

        threading.Thread(target=_worker, name="jarvis-clip-push", daemon=True).start()
        return True, "Sending laptop clipboard to paired phone..."

    def _ring_phone_from_hud(self) -> tuple[bool, str]:
        def _worker() -> None:
            res = ring_my_phone("ring", duration_seconds=10)
            self._log_system(res)

        threading.Thread(target=_worker, name="jarvis-phone-ring", daemon=True).start()
        return True, "Ringing paired phone..."

    def _on_timer_list_changed(self, timers: list[dict[str, object]]) -> None:
        if self.hud is not None:
            self.hud.set_timers(timers)

    def _on_notes_changed(self, text: str) -> None:
        if self.hud is not None:
            self.hud.set_notes_text(text)

    def _select_voice_profile(self, profile_id: str) -> tuple[bool, str]:
        """Switch J.A.R.V.I.S. speaking voice profile."""
        ok, label = self.voice.set_voice_profile(profile_id)
        if not ok:
            return False, label
        self.brain.set_voice_profile(profile_id)
        if self.hud is not None:
            self.hud.set_voice_profile(profile_id)
        if self.tray is not None:
            self.tray.refresh_menu()
        self._log_system(f"Switched voice to: {label}")
        sample = f"[happy] Hey, switched to the {label} voice, how does this sound?"
        threading.Thread(target=self._speak_voice_preview, args=(sample,), daemon=True).start()
        return True, label

    def _tray_select_voice(self, profile_id: str) -> None:
        self._select_voice_profile(profile_id)

    def _select_persona_profile(self, persona_id: str) -> tuple[bool, str]:
        """Switch J.A.R.V.I.S. personality persona."""
        ok, label = self.brain.set_persona(persona_id)
        if not ok:
            return False, label
        if self.hud is not None:
            self.hud.set_persona(persona_id)
        if self.tray is not None:
            self.tray.refresh_menu()
        self._log_system(f"Switched persona to: {label}")
        sample = f"[happy] Switched persona to {label}, ready whenever you are!"
        threading.Thread(target=self._speak_voice_preview, args=(sample,), daemon=True).start()
        return True, label

    def _select_ui_theme_from_hud(self, theme_id: str) -> str:
        norm = str(theme_id or "default").strip().lower()
        if norm not in ("default", "jarvis", "ultron"):
            norm = "default"
        save_jarvis_pref("ui_theme", norm)
        label_map = {"default": "Default Glass", "jarvis": "Jarvis (Blue HUD)", "ultron": "Ultron (Ember HUD)"}
        self._log_system(f"HUD UI theme switched to {label_map.get(norm, norm)}.")
        return norm

    def _tray_select_persona(self, persona_id: str) -> None:
        self._select_persona_profile(persona_id)

    def _on_ai_persona_changed(self, persona_id: str) -> None:
        if self.hud is not None:
            self.hud.set_persona(persona_id)
        if self.tray is not None:
            self.tray.refresh_menu()
        label = PERSONA_PROFILES.get(persona_id, {}).get("label", persona_id)
        self._log_system(f"Persona changed to: {label}")

    def _on_ai_voice_changed(self, voice_id: str) -> None:
        ok, label = self.voice.set_voice_profile(voice_id)
        if ok:
            if self.hud is not None:
                self.hud.set_voice_profile(voice_id)
            if self.tray is not None:
                self.tray.refresh_menu()
            self._log_system(f"Voice changed to: {label}")

    def _tray_toggle_keep_awake(self) -> None:
        msg = control_keep_awake("toggle")
        self._log_system(msg)
        if self.tray is not None:
            self.tray.refresh_menu()
            self.tray.notify(msg)

    def _on_keep_awake_changed(self, active: bool) -> None:
        if self.hud is not None:
            self.hud.set_keep_awake(active)
        if self.tray is not None:
            self.tray.refresh_menu()

    def _on_timer_alert(self, label: str) -> None:
        alert_text = f"Hey, your timer is up: {label}"
        if self.hud is not None:
            self.hud.add_message("JARVIS", alert_text, emotion="happy")
        if self.tray is not None:
            self.tray.notify(alert_text, "J.A.R.V.I.S. Reminder")
        threading.Thread(target=self._speak_voice_preview, args=(f"[happy] {alert_text}",), daemon=True).start()

    def _speak_voice_preview(self, line: str) -> None:
        if not self.voice.has_audio_output or self._get_state() != "STANDBY":
            return
        self.voice.stop_speaking()
        self._listen_interrupt_event.set()
        self._set_state("SPEAKING")
        self.voice.speak(
            line,
            on_audio_level=self.hud.set_audio_level if self.hud else None,
        )
        if not self._stop_event.is_set() and not self._ptt_event.is_set():
            self._set_state("STANDBY")
            self._listen_interrupt_event.clear()

    def _ipc_loop(self) -> None:
        """Listen for activation commands from secondary shortcut/taskbar launches."""
        if self._ipc_socket is None:
            return
        while not self._stop_event.is_set():
            try:
                conn, _addr = self._ipc_socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    cmd = conn.recv(64).decode("utf-8", errors="ignore").strip().upper()
                except OSError:
                    cmd = "SHOW"
                if self.hud is not None:
                    if cmd == "TOGGLE":
                        self.hud.toggle_visibility()
                    else:
                        self.hud.show()
                    if cmd == "LISTEN" and self._get_state() != "LISTENING":
                        self._trigger_push_to_talk()

    def _telemetry_loop(self) -> None:
        """Push CPU, RAM, and battery telemetry to the HUD every 2 seconds."""
        while not self._stop_event.wait(2.0):
            if self.hud is not None:
                self.hud.update_telemetry(get_telemetry_snapshot())

    def _coordinator_loop(self) -> None:
        """Process queued user directives through Gemini and speak replies."""
        while not self._stop_event.is_set():
            try:
                item = self._command_queue.get(timeout=0.15)
            except queue.Empty:
                continue

            if self._stop_event.is_set():
                break

            self._listen_interrupt_event.set()
            self._set_state("THINKING")

            stt_holder: list[Future | None] = [None]
            if item[0] == "USER_ASYNC":
                _kind, _msg_id, stt_future, audio_wav = item
                stt_holder[0] = stt_future
                text = "(Voice command)"
                alternatives: list[str] = []
                # Give Google STT a brief 50ms check in case it already resolved;
                # if routing offline to Ollama directly, wait briefly for STT text first.
                stt_timeout = (
                    1.8
                    if hasattr(self.brain, "prefers_ollama_first") and self.brain.prefers_ollama_first()
                    else 0.05
                )
                try:
                    cands, _err = stt_future.result(timeout=stt_timeout)
                    if cands:
                        text = cands[0]
                        alternatives = cands[1:]
                except Exception:  # noqa: BLE001
                    pass
            else:
                source, text, alternatives, audio_wav = item
                if self.hud is not None:
                    self.hud.add_message(source, text)

            confirm_hit = self._try_fast_confirm_decision(text)
            if confirm_hit is not None:
                _ok_c, confirm_msg = confirm_hit
                if self._stop_event.is_set():
                    break
                if self.hud is not None:
                    self.hud.add_message("JARVIS", confirm_msg, emotion="neutral")
                if self.voice.has_audio_output:
                    self._set_state("SPEAKING")
                    self.voice.speak(
                        f"[neutral] {confirm_msg}",
                        on_audio_level=self.hud.set_audio_level if self.hud else None,
                    )
                if not self._stop_event.is_set() and not self._ptt_event.is_set() and not self._promote_active_event.is_set():
                    if self._get_state() in ("THINKING", "SPEAKING"):
                        self._set_state("STANDBY")
                        self._listen_interrupt_event.clear()
                continue

            matched_routine = (
                match_routine_trigger(text)
                if text
                and text
                not in (
                    "(Voice command)",
                    "(Voice message)",
                    "(Voice note)",
                    "(Voice command — offline STT)",
                )
                else None
            )
            if matched_routine is not None:
                t_r = time.time()
                routine_summary = execute_routine_steps(
                    matched_routine, on_command_step=self.brain.think
                )
                r_tid = (
                    self.brain.record_fast_routine_trace(
                        text, routine_summary, latency_ms=(time.time() - t_r) * 1000.0
                    )
                    if hasattr(self.brain, "record_fast_routine_trace")
                    else ""
                )
                if self._stop_event.is_set():
                    break
                self._hud_add_jarvis_message(routine_summary, emotion="excited", trace_id=r_tid)
                if self.voice.has_audio_output:
                    self._set_state("SPEAKING")
                    self.voice.speak(
                        f"[excited] {routine_summary}",
                        on_audio_level=self.hud.set_audio_level if self.hud else None,
                    )
                if not self._stop_event.is_set() and not self._ptt_event.is_set() and not self._promote_active_event.is_set():
                    if self._get_state() in ("THINKING", "SPEAKING"):
                        self._set_state("STANDBY")
                        self._listen_interrupt_event.clear()
                continue

            if self.voice.has_audio_output and hasattr(self.brain, "think_stream") and hasattr(self.voice, "speak_stream"):
                stream_msg_id: list[int | None] = [None]

                def _on_text_update(em: str, clean_so_far: str) -> None:
                    if self.hud is None or not clean_so_far:
                        return
                    if stream_msg_id[0] is None:
                        stream_msg_id[0] = self.hud.add_message("JARVIS", clean_so_far, emotion=em)
                    else:
                        self.hud.update_message(stream_msg_id[0], clean_so_far)

                def _on_speaking_start() -> None:
                    if not self._stop_event.is_set():
                        self._set_state("SPEAKING")

                stream_kwargs: dict[str, object] = {
                    "on_text_update": _on_text_update,
                    "on_speaking_start": _on_speaking_start,
                    "on_audio_level": self.hud.set_audio_level if self.hud else None,
                }
                try:
                    if "on_display_update" in inspect.signature(self.voice.speak_stream).parameters:
                        stream_kwargs["on_display_update"] = _on_text_update
                        stream_kwargs["on_text_update"] = None
                except Exception:  # noqa: BLE001
                    pass

                emotion, clean_reply = self.voice.speak_stream(
                    self.brain.think_stream(text, voice_alternatives=alternatives, audio_wav=audio_wav),
                    **stream_kwargs,
                )
                if self._stop_event.is_set():
                    break
                last_tid = self.brain.get_last_trace_id() if hasattr(self.brain, "get_last_trace_id") else ""
                if last_tid and text == "(Voice command)" and stt_holder[0] is not None:
                    def _patch_trace_q(fut: Future, _tid: str = last_tid) -> None:
                        try:
                            cands, _e = fut.result()
                            if cands:
                                from trace_store import update_trace_query
                                update_trace_query(_tid, cands[0])
                        except Exception:  # noqa: BLE001
                            pass
                    stt_holder[0].add_done_callback(_patch_trace_q)
                if stream_msg_id[0] is None and clean_reply and self.hud is not None:
                    self._hud_add_jarvis_message(clean_reply, emotion=emotion, trace_id=last_tid)
                elif stream_msg_id[0] is not None and last_tid and clean_reply and self.hud is not None:
                    self._hud_update_jarvis_message(stream_msg_id[0], clean_reply, trace_id=last_tid)
            else:
                reply = self.brain.think(text, voice_alternatives=alternatives, audio_wav=audio_wav)
                if self._stop_event.is_set():
                    break

                emotion, display_reply = extract_emotion_for_display(reply)
                last_tid = self.brain.get_last_trace_id() if hasattr(self.brain, "get_last_trace_id") else ""
                if last_tid and text == "(Voice command)" and stt_holder[0] is not None:
                    def _patch_trace_q2(fut: Future, _tid: str = last_tid) -> None:
                        try:
                            cands, _e = fut.result()
                            if cands:
                                from trace_store import update_trace_query
                                update_trace_query(_tid, cands[0])
                        except Exception:  # noqa: BLE001
                            pass
                    stt_holder[0].add_done_callback(_patch_trace_q2)
                self._hud_add_jarvis_message(display_reply, emotion=emotion, trace_id=last_tid)

                if self.voice.has_audio_output:
                    self._set_state("SPEAKING")
                    self.voice.speak(
                        reply,
                        on_audio_level=self.hud.set_audio_level if self.hud else None,
                    )

            if not self._stop_event.is_set() and not self._ptt_event.is_set() and not self._promote_active_event.is_set():
                if self._get_state() in ("THINKING", "SPEAKING"):
                    self._set_state("STANDBY")
                    self._listen_interrupt_event.clear()

    def _submit_active_audio(self, audio, stt_pool: ThreadPoolExecutor) -> None:
        """Switch HUD to COMPUTING immediately and run STT + Gemini audio in parallel (or local-only STT)."""
        self._ptt_event.clear()
        self._clear_wake_followup()
        self._set_state("THINKING")

        if getattr(self.voice, "stt_mode", "auto") == "local":
            candidates, stt_err = self.voice.transcribe_candidates(audio)
            if candidates:
                self._command_queue.put(("USER", candidates[0], candidates[1:], None))
            else:
                if stt_err == "offline_stt_unavailable":
                    self._log_system(
                        "Local-only STT mode is active, but faster-whisper could not transcribe — audio stayed offline."
                    )
                else:
                    self._log_system("Didn't catch anything clear locally — want to try once more?")
                if self._get_state() == "THINKING":
                    self._set_state("STANDBY")
            return

        try:
            wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
        except Exception:  # noqa: BLE001
            wav_bytes = None

        if wav_bytes:
            msg_id = (
                self.hud.add_message("USER", "(Voice command — transcribing...)")
                if self.hud is not None
                else None
            )
            stt_future = stt_pool.submit(self.voice.transcribe_candidates, audio)

            def _update_user_card(fut: Future) -> None:
                if msg_id is None or self.hud is None:
                    return
                try:
                    cands, stt_err = fut.result()
                except Exception:  # noqa: BLE001
                    return
                if cands:
                    self.hud.update_message(msg_id, cands[0])
                elif stt_err != "service_error":
                    self.hud.update_message(msg_id, "(Voice note)")
                else:
                    self.hud.update_message(msg_id, "(Voice command — offline STT)")

            stt_future.add_done_callback(_update_user_card)
            self._command_queue.put(("USER_ASYNC", msg_id, stt_future, wav_bytes))
            return

        candidates, stt_err = self.voice.transcribe_candidates(audio)
        if candidates:
            self._command_queue.put(("USER", candidates[0], candidates[1:], None))
        else:
            if stt_err == "service_error":
                self._log_system("Can't reach the internet right now — check your Wi-Fi?")
            else:
                self._log_system("Didn't catch anything clear there — want to try once more?")
            if self._get_state() == "THINKING":
                self._set_state("STANDBY")

    def _process_passive_utterance(
        self,
        audio,
        seq: int = 0,
        prev_done_event: threading.Event | None = None,
        own_done_event: threading.Event | None = None,
        stt_pool: ThreadPoolExecutor | None = None,
    ) -> None:
        """Detect wake words via ultra-fast offline recognizer first, then Google N-best STT."""
        try:
            verify_fn = getattr(self.voice, "verify_speech", None)
            if callable(verify_fn):
                ok_speech, _vprob, _vreason = verify_fn(audio)
                if not ok_speech:
                    return

            # Fast offline wake/command check via Neural VAD + OpenWakeWord + Custom Acoustic DTW + SAPI.
            offline_hit = (
                self.voice.offline_detect_wake(audio)
                if hasattr(self.voice, "offline_detect_wake")
                else None
            )
            if offline_hit in ("exact", "with_command") and not self._stop_event.is_set() and self._mic_enabled:
                if prev_done_event is not None:
                    prev_done_event.wait(timeout=1.5)
                if self._stop_event.is_set() or not self._mic_enabled:
                    return
                if self._get_state() in ("STANDBY", "LISTENING"):
                    self._wake_hud_if_enabled()
                    if offline_hit == "with_command":
                        self._clear_wake_followup()
                        self._ptt_event.clear()
                        self._listen_interrupt_event.set()
                        self._set_state("THINKING")
                        # Confirm command text via Google EN-IN STT first so apps (e.g. 'Valorant' vs 'uTorrent')
                        # never mis-fire from raw audio alone and ambient false triggers drop back to STANDBY.
                        cands, stt_err = self.voice.transcribe_candidates(audio)
                        if self._stop_event.is_set() or not self._mic_enabled:
                            return
                        cmd_text = ""
                        cmd_alts: list[str] = []
                        for cand in cands:
                            ok_w, rem_w = extract_wake_command(cand)
                            if ok_w and rem_w:
                                if not cmd_text:
                                    cmd_text = rem_w
                                elif rem_w not in cmd_alts and rem_w != cmd_text:
                                    cmd_alts.append(rem_w)
                        if not cmd_text and cands:
                            cmd_text = cands[0]
                            cmd_alts = cands[1:]

                        if not cmd_text and stt_err != "service_error":
                            # Ambient noise fooled offline grammar and Google STT heard no speech -> abort cleanly.
                            self._set_state("STANDBY")
                            self._listen_interrupt_event.clear()
                            return

                        echo_check = getattr(self.voice, "is_tts_self_echo", None)
                        if cmd_text and callable(echo_check) and echo_check(cmd_text):
                            self._set_state("STANDBY")
                            self._listen_interrupt_event.clear()
                            return

                        try:
                            wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
                        except Exception:  # noqa: BLE001
                            wav_bytes = None
                        self._command_queue.put(("USER", cmd_text or "(Voice command)", cmd_alts, wav_bytes))
                        return
                    if offline_hit == "exact":
                        self._log_system("Wake word detected. Listening for directive...")
                        transitioned = False
                        with self._state_lock:
                            if self._current_state == "STANDBY":
                                self._current_state = "LISTENING"
                                transitioned = True
                        if transitioned:
                            self._arm_wake_followup(seq)
                            if self.hud is not None:
                                self.hud.set_state("LISTENING")
                            if self.tray is not None:
                                self.tray.set_state("LISTENING")
                        return

            candidates, _err = self.voice.transcribe_candidates(audio)
            if prev_done_event is not None:
                prev_done_event.wait(timeout=2.0)

            if self._stop_event.is_set() or not self._mic_enabled:
                return

            echo_check = getattr(self.voice, "is_tts_self_echo", None)
            if candidates and callable(echo_check) and echo_check(candidates[0]):
                return

            triggered = False
            trailing_command = ""
            trailing_alts: list[str] = []
            for cand in candidates:
                ok, rem = extract_wake_command(cand)
                if ok:
                    triggered = True
                    if rem:
                        if not trailing_command:
                            trailing_command = rem
                        elif rem not in trailing_alts and rem != trailing_command:
                            trailing_alts.append(rem)

            # Check if the immediately preceding utterance was standalone 'Jarvis'.
            is_followup = False
            if not triggered:
                state_now = self._get_state()
                if state_now in ("STANDBY", "LISTENING") and self._consume_wake_followup(seq):
                    is_followup = True
                    if candidates:
                        trailing_command = candidates[0]
                        trailing_alts = candidates[1:]
                elif state_now != "STANDBY":
                    return
            elif self._get_state() not in ("STANDBY", "LISTENING"):
                return

            if not triggered and not is_followup:
                return

            self._wake_hud_if_enabled()

            if trailing_command or is_followup:
                self._clear_wake_followup()
                self._ptt_event.clear()
                self._listen_interrupt_event.set()
                self._set_state("THINKING")
                try:
                    wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
                except Exception:  # noqa: BLE001
                    wav_bytes = None
                cmd_text = trailing_command or "(Voice note)"
                if trailing_command or wav_bytes:
                    self._command_queue.put(("USER", cmd_text, trailing_alts, wav_bytes))
                elif self._get_state() == "THINKING":
                    self._set_state("STANDBY")
                return

            self._log_system("Wake word detected. Listening for directive...")
            transitioned = False
            with self._state_lock:
                if self._current_state == "STANDBY":
                    self._current_state = "LISTENING"
                    transitioned = True
            if transitioned:
                # Promote live passive capture in-place instead of dropping mid-sentence words.
                self._arm_wake_followup(seq)
                if self.hud is not None:
                    self.hud.set_state("LISTENING")
                if self.tray is not None:
                    self.tray.set_state("LISTENING")
        finally:
            if own_done_event is not None:
                own_done_event.set()

    def _voice_loop(self) -> None:
        """Background loop maintaining persistent mic capture for wake-word & push-to-talk."""
        if not self.voice.has_microphone:
            return

        self.voice.calibrate_ambient_noise(duration=0.45)
        pending_futures: list[Future] = []
        passive_seq = 0
        prev_passive_done: threading.Event | None = None

        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="jarvis-stt") as stt_pool:
            while not self._stop_event.is_set():
                pending_futures = [f for f in pending_futures if not f.done()]

                if getattr(self, "_training_active", False):
                    time.sleep(0.05)
                    continue

                if self._ptt_event.is_set() or (
                    self._promote_active_event.is_set() and self._get_state() == "LISTENING"
                ):
                    self._ptt_event.clear()
                    self._clear_wake_followup()
                    self._listen_interrupt_event.clear()
                    if self._get_state() != "LISTENING":
                        continue

                    audio, err = self.voice.capture_utterance(
                        mode="active",
                        stop_event=self._stop_event,
                        interrupt_event=self._listen_interrupt_event,
                        on_audio_level=self.hud.set_audio_level if self.hud else None,
                        wait_timeout=7.0,
                        max_duration=30.0,
                    )
                    if self.hud is not None:
                        self.hud.set_audio_level(0.0)

                    if self._stop_event.is_set():
                        break

                    if audio is None:
                        if err == "timeout_flat":
                            self._log_system(
                                f"No audio signal detected on '{self.voice.active_mic_name}'. "
                                "Check mic mute or switch microphone input in the HUD."
                            )
                        elif err == "timeout":
                            self._log_system("Listening timed out without speech input.")
                        if self._get_state() == "LISTENING":
                            self._set_state("STANDBY")
                        continue

                    self._submit_active_audio(audio, stt_pool)
                    continue

                if self._mic_enabled and self._get_state() == "SPEAKING":
                    barge_audio = self.voice.capture_barge_in_burst(
                        self._stop_event,
                        lambda: self._get_state() == "SPEAKING",
                    )
                    if barge_audio is not None and not self._stop_event.is_set():
                        barge_kind = self.voice.offline_detect_barge_in(barge_audio)
                        if barge_kind == "stop":
                            self.voice.stop_speaking()
                            self._log_system("Stopped speaking.")
                        elif barge_kind == "exact":
                            self.voice.stop_speaking()
                            with self._state_lock:
                                self._current_state = "LISTENING"
                                self._ptt_event.set()
                            if self.hud is not None:
                                self.hud.set_state("LISTENING")
                            if self.tray is not None:
                                self.tray.set_state("LISTENING")
                        elif barge_kind == "with_command":
                            self.voice.stop_speaking()
                            self._submit_active_audio(barge_audio, stt_pool)
                        else:
                            # Quick online fallback when loud user speech interrupted playback.
                            cands, _berr = self.voice.transcribe_candidates(barge_audio)
                            echo_check = getattr(self.voice, "is_tts_self_echo", None)
                            if cands and callable(echo_check) and echo_check(cands[0]):
                                continue
                            stop_words = ("stop", "cancel", "quiet", "shut up", "wait", "pause")
                            hit_stop = any(
                                any(re.search(rf"\b{re.escape(sw)}\b", c.lower()) for sw in stop_words)
                                for c in cands
                            )
                            wake_cmd = ""
                            wake_hit = False
                            for c in cands:
                                ok, rem = extract_wake_command(c)
                                if ok:
                                    wake_hit = True
                                    if rem and not wake_cmd:
                                        wake_cmd = rem
                            if wake_cmd:
                                self.voice.stop_speaking()
                                self._submit_active_audio(barge_audio, stt_pool)
                            elif wake_hit:
                                self.voice.stop_speaking()
                                with self._state_lock:
                                    self._current_state = "LISTENING"
                                    self._ptt_event.set()
                                if self.hud is not None:
                                    self.hud.set_state("LISTENING")
                            elif hit_stop:
                                self.voice.stop_speaking()
                                self._log_system("Stopped speaking.")
                    continue

                if not self._mic_enabled or self._get_state() != "STANDBY":
                    time.sleep(0.03)
                    continue

                self._listen_interrupt_event.clear()
                audio, err = self.voice.capture_utterance(
                    mode="passive",
                    stop_event=self._stop_event,
                    interrupt_event=self._listen_interrupt_event,
                    on_audio_level=self.hud.set_audio_level if self.hud else None,
                    wait_timeout=7.0,
                    max_duration=30.0,
                    promote_event=self._promote_active_event,
                )
                if self.hud is not None:
                    self.hud.set_audio_level(0.0)
                if self._stop_event.is_set():
                    break

                if err == "promoted":
                    self._clear_wake_followup()
                    if audio is not None:
                        self._submit_active_audio(audio, stt_pool)
                    elif self._get_state() == "LISTENING":
                        self._set_state("STANDBY")
                    continue

                if err == "timeout_promoted":
                    self._clear_wake_followup()
                    self._log_system("Listening timed out without speech input.")
                    if self._get_state() == "LISTENING":
                        self._set_state("STANDBY")
                    continue

                if audio is not None and self._consume_wake_followup():
                    self._submit_active_audio(audio, stt_pool)
                    continue

                if audio is not None and len(pending_futures) < 3:
                    passive_seq += 1
                    own_done = threading.Event()
                    pending_futures.append(
                        stt_pool.submit(
                            self._process_passive_utterance,
                            audio,
                            passive_seq,
                            prev_passive_done,
                            own_done,
                            stt_pool,
                        )
                    )
                    prev_passive_done = own_done
                elif err == "hardware_error":
                    time.sleep(0.3)

    def _console_fallback_loop(self) -> None:
        """Allow optional CLI text commands when no microphone is connected in a TTY."""
        try:
            has_tty = bool(sys.stdin and sys.stdin.isatty())
        except Exception:  # noqa: BLE001
            has_tty = False
        if self.voice.has_microphone or not has_tty:
            return

        while not self._stop_event.is_set():
            try:
                line = sys.stdin.readline()
            except Exception:  # noqa: BLE001
                break
            if not line:
                break
            cleaned = line.strip()
            if cleaned:
                self._enqueue_text_command(cleaned)

    def _start_background_threads(self) -> None:
        """Launch tray icon, IPC listener, telemetry, AI coordinator, and voice threads."""
        if self.tray is not None:
            self.tray.start()

        if not self.brain.is_configured:
            self._log_system(
                "GEMINI_API_KEY not found. Copy .env.example to .env and add your key."
            )

        if self.voice.has_microphone:
            hk = self.hotkeys.start()
            if self.hud is not None:
                self.hud.set_hotkeys_info(hk)
            hk_note = (
                f" Hotkeys: {hk.get('ptt', DEFAULT_PTT_HOTKEY)} (Listen), {hk.get('mute', DEFAULT_MUTE_HOTKEY)} (Mute)."
                if hk.get("enabled")
                else ""
            )
            self._log_system(
                f"Audio input active: '{self.voice.active_mic_name}' ({self.voice.mic_backend}). "
                "Say 'Jarvis' anytime — even when hidden in the taskbar tray."
                + hk_note
            )
        else:
            hk = self.hotkeys.start()
            if self.hud is not None:
                self.hud.set_hotkeys_info(hk)
            self._log_system(
                "No microphone detected — text-input fallback mode active via the HUD command bar."
            )

        if self.hud is not None and not self.hud.has_messages():
            self.hud.add_message(
                "JARVIS",
                "Hey! All set and ready here — just call me Jarvis or type whenever you need me!",
            )

        workers = [
            threading.Thread(target=self._ipc_loop, name="jarvis-ipc", daemon=True),
            threading.Thread(target=self._telemetry_loop, name="jarvis-telemetry", daemon=True),
            threading.Thread(target=self._coordinator_loop, name="jarvis-coordinator", daemon=True),
            threading.Thread(target=self._voice_loop, name="jarvis-voice", daemon=True),
            threading.Thread(target=self._console_fallback_loop, name="jarvis-cli", daemon=True),
        ]
        for worker in workers:
            worker.start()

    def quit(self) -> None:
        """Shut down J.A.R.V.I.S. completely."""
        self._stop_event.set()
        self._listen_interrupt_event.set()
        self.hotkeys.stop()
        if self.tray is not None:
            self.tray.stop()
        if self.hud is not None:
            self.hud.quit()

    def run(self) -> None:
        """Start the desktop HUD on the main thread and clean up on exit."""
        assert self.hud is not None
        try:
            self.hud.run(on_started=self._start_background_threads)
        finally:
            self._stop_event.set()
            self._listen_interrupt_event.set()
            self.hotkeys.stop()
            if self.tray is not None:
                self.tray.stop()
            if self._ipc_socket is not None:
                try:
                    self._ipc_socket.close()
                except OSError:
                    pass
            cleanup_keep_awake()
            self.lan_sync.stop()
            shutdown_all_cdp_browsers()
            self.voice.cleanup()


def run_self_test() -> int:
    """Headless packaged & dev smoke test safe to run alongside a live tray daemon."""
    import tempfile
    from app_paths import resource_path
    import history_store as _hist
    import mcp_bridge as _mcp
    import memory_store as _mem
    import ollama_bridge as _oll
    import query_router as _qrouter
    import routines_store as _rout
    import security_guard as _sguard
    import tools as _tools
    import trace_store as _traces

    orig_mem = _mem.get_memory_path()
    orig_alarms = _rout.get_alarms_path()
    orig_routines = _rout.get_routines_path()
    orig_hist = _hist.get_history_path()
    orig_traces = _traces.get_traces_path()
    orig_mcp = _mcp.get_mcp_config_path()

    try:
        required_assets = (
            ("ui", "index.html"),
            ("ui", "app.js"),
            ("ui", "style.css"),
            ("assets", "jarvis.ico"),
        )
        for parts in required_assets:
            p = resource_path(*parts)
            if not p.is_file():
                raise RuntimeError(f"Missing required bundled asset: {p}")

        if len(_tools.ALL_TOOLS) != 62 or not all(callable(t) for t in _tools.ALL_TOOLS):
            raise RuntimeError(f"Unexpected ALL_TOOLS inventory: {len(_tools.ALL_TOOLS)}")

        for sub_name in (
            "win_input",
            "safety_vision",
            "system_power",
            "apps",
            "media",
            "ui_automation",
            "productivity",
            "research",
        ):
            if not hasattr(_tools, sub_name):
                raise RuntimeError(f"Missing tools submodule: tools.{sub_name}")

        snap = _tools.get_telemetry_snapshot()
        for key in ("cpu_percent", "ram_percent", "battery_percent"):
            if key not in snap:
                raise RuntimeError(f"Telemetry missing key: {key}")

        if _oll.normalize_offline_mode("fallback") != "auto":
            raise RuntimeError("Ollama offline mode normalization mismatch")
        if _oll.normalize_offline_mode("local_first") != "local_first":
            raise RuntimeError("Ollama local_first mode normalization mismatch")
        import voice as _voice_mod

        if _voice_mod.normalize_stt_mode("local") != "local":
            raise RuntimeError("Voice strict local STT normalization mismatch")
        try:
            import faster_whisper as _fw  # noqa: F401
        except ImportError as exc:
            raise RuntimeError(f"faster-whisper package missing: {exc}") from exc

        cpx = _qrouter.analyze_query_complexity("Explain Python asyncio tradeoffs and write code")
        if cpx.tier not in ("moderate", "complex", "very_complex"):
            raise RuntimeError(f"Unexpected complexity tier: {cpx}")
        if "[REDACTED:api_key]" not in _sguard.redact_credentials("key=sk-1234567890abcdef123456"):
            raise RuntimeError("Credential redaction check failed")

        personas = list_personas()
        if len(personas) < 16:
            raise RuntimeError(f"Expected >= 16 personas, got {len(personas)}")

        wake_kws = parse_wake_keywords("jarvis, rimaru")
        wake_hit = extract_wake_command("rimaru check phone", wake_kws)
        if wake_hit is None or "check phone" not in wake_hit[1].lower():
            raise RuntimeError(f"Wake parser check failed: {wake_hit}")

        with tempfile.TemporaryDirectory(prefix="jarvis_selftest_") as tmp_dir:
            tmp = Path(tmp_dir)
            _mem.set_memory_path(tmp / "mem.json")
            _rout.set_alarms_path(tmp / "alarms.json")
            _rout.set_routines_path(tmp / "routines.json")
            _hist.set_history_path(tmp / "history.json")
            _traces.set_traces_path(tmp / "traces.db")
            _mcp.set_mcp_config_path(tmp / "mcp_servers.json")

            _mem.remember_item(kind="fact", key="selftest_drink", value="Filter Coffee")
            recalled = _mem.recall_items("selftest_drink")
            if "Filter Coffee" not in recalled:
                raise RuntimeError(f"Isolated memory recall failed: {recalled}")
            _mem.forget_item("selftest_drink")

            ok_r, _entry, msg_r = _rout.save_routine_entry("Self Test Mode", "wait 1")
            if not ok_r or _rout.find_routine("Self Test Mode") is None:
                raise RuntimeError(f"Isolated routine test failed: {msg_r}")
            _rout.delete_routine_entry("Self Test Mode")

            ok_a, _item, msg_a = _rout.add_or_update_alarm("07:15 AM", label="Self Test", repeat="daily")
            if not ok_a:
                raise RuntimeError(f"Isolated alarm test failed: {msg_a}")
            _rout.remove_or_cancel_alarm("Self Test")

            _hist.append_hud_message(1, "YOU", "Self test encrypted transcript entry")
            if not _hist.search_hud_history("encrypted transcript"):
                raise RuntimeError("Isolated encrypted history search failed")

            tid = _traces.record_trace(query="self test", result="ok", backend="ollama", model="llama3.2", estimated_savings_usd=0.001)
            if not tid or not _traces.search_traces("self test"):
                raise RuntimeError("Isolated SQLite FTS5 trace check failed")

        print(
            f"[SELF-TEST PASS] JARVIS headless self-test OK "
            f"(tools={len(_tools.ALL_TOOLS)}, personas={len(personas)}, assets=4/4)."
        )
        return 0
    finally:
        _mem.set_memory_path(orig_mem)
        _rout.set_alarms_path(orig_alarms)
        _rout.set_routines_path(orig_routines)
        _hist.set_history_path(orig_hist)
        _traces.set_traces_path(orig_traces)
        _mcp.set_mcp_config_path(orig_mcp)


def main() -> None:
    parser = argparse.ArgumentParser(description="J.A.R.V.I.S. Desktop AI Voice Assistant")
    parser.add_argument(
        "--tray",
        action="store_true",
        help="Start silently in the Windows system tray without showing the HUD window.",
    )
    parser.add_argument(
        "--listen",
        action="store_true",
        help="Bring up J.A.R.V.I.S. and immediately enter active listening mode.",
    )
    parser.add_argument(
        "--install-shortcuts",
        action="store_true",
        help="Create Desktop and Start Menu shortcuts with the J.A.R.V.I.S. icon and exit.",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run a fast non-destructive headless self-test and exit cleanly.",
    )
    args = parser.parse_args()

    if args.self_test:
        raise SystemExit(run_self_test())

    if args.install_shortcuts:
        created = create_windows_shortcuts()
        print("Created shortcuts:", created)
        return

    _set_windows_app_id()
    ipc_sock = _try_acquire_single_instance("LISTEN" if args.listen else "SHOW")
    if ipc_sock is None:
        return

    app = JarvisApplication(
        start_hidden=args.tray,
        enable_tray=True,
        ipc_socket=ipc_sock,
    )
    if args.listen:
        threading.Timer(0.9, app._tray_listen_now).start()
    app.run()


if __name__ == "__main__":
    main()
