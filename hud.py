"""PyWebView desktop HUD window and Python-JS bridge for J.A.R.V.I.S."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
import webbrowser

import webview

from app_paths import resource_path
from history_store import (
    append_hud_message,
    clear_all_history,
    get_hud_history,
    search_hud_history,
    update_hud_message,
)
from tools import get_telemetry_snapshot

VALID_STATES = ("STANDBY", "LISTENING", "THINKING", "SPEAKING")
VALID_UI_THEMES = ("default", "jarvis", "ultron")


class _DWM_MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


class _WIN_ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint),
        ("AnimationId", ctypes.c_int),
    ]


class _WIN_COMPOSITION_ATTR_DATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.POINTER(_WIN_ACCENT_POLICY)),
        ("SizeOfData", ctypes.c_size_t),
    ]


def _apply_windows_glass(window_obj: Any) -> None:
    """Enable true per-pixel translucent DWM glass backdrop behind frameless WebView2."""
    if os.name != "nt" or window_obj is None:
        return
    form = getattr(window_obj, "native", None)
    if form is None:
        return
    try:
        import clr  # type: ignore[import-untyped]
        clr.AddReference("System.Drawing")
        clr.AddReference("System.Windows.Forms")
        from System.Drawing import Color  # type: ignore[import-not-found]
        from System.Windows.Forms import MethodInvoker  # type: ignore[import-not-found]

        def _apply() -> None:
            try:
                form.BackColor = Color.Black
                hwnd = int(form.Handle.ToInt64())
                if not hwnd:
                    return
                dwmapi = ctypes.windll.dwmapi
                margins = _DWM_MARGINS(-1, -1, -1, -1)
                dwmapi.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(margins))
                # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2 (Windows 11)
                corner = ctypes.c_int(2)
                dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(corner), 4)
                # ACCENT_ENABLE_ACRYLICBLURBEHIND = 4 with subtle dark tint (0x06160F0C)
                accent = _WIN_ACCENT_POLICY(4, 2, 0x06160F0C, 0)
                data = _WIN_COMPOSITION_ATTR_DATA(19, ctypes.pointer(accent), ctypes.sizeof(accent))
                ctypes.windll.user32.SetWindowCompositionAttribute(wintypes.HWND(hwnd), ctypes.byref(data))
            except Exception:  # noqa: BLE001
                pass

        if getattr(form, "InvokeRequired", False):
            form.Invoke(MethodInvoker(_apply))
        else:
            _apply()
    except Exception:  # noqa: BLE001
        pass


class HudBridgeApi:
    """Methods exposed to the frontend JavaScript context via window.pywebview.api."""

    def __init__(self, hud: "JarvisHUD") -> None:
        self._hud = hud

    def submit_command(self, text: str) -> dict[str, Any]:
        """Accept a typed command from the HUD input box."""
        cleaned = (text or "").strip()
        if not cleaned:
            return {"accepted": False}
        self._hud._handle_text_command(cleaned)
        return {"accepted": True}

    def trigger_listen(self) -> dict[str, Any]:
        """Trigger immediate push-to-talk capture when clicking the Arc Reactor."""
        return self._hud._handle_trigger_listen()

    def toggle_mic(self) -> dict[str, Any]:
        """Toggle passive wake-word microphone listening on/off."""
        return self._hud._handle_toggle_mic()

    def select_mic(self, device_index: int | None) -> dict[str, Any]:
        """Select the active microphone device from the HUD."""
        return self._hud._handle_select_mic(device_index)

    def select_output(self, device_name: str) -> dict[str, Any]:
        """Select the active audio output speaker/headphone device from the HUD."""
        return self._hud._handle_select_output(device_name)

    def select_voice(self, profile_id: str) -> dict[str, Any]:
        """Switch TTS voice profile from the HUD."""
        return self._hud._handle_select_voice(profile_id)

    def select_persona(self, persona_id: str) -> dict[str, Any]:
        """Switch conversational persona from the HUD."""
        return self._hud._handle_select_persona(persona_id)

    def select_ui_theme(self, theme_id: str) -> dict[str, Any]:
        """Switch visual HUD layout/theme ('default', 'jarvis', or 'ultron')."""
        return self._hud._handle_select_ui_theme(theme_id)

    def toggle_keep_awake(self) -> dict[str, Any]:
        """Toggle Stay-Awake mode from the HUD Settings drawer."""
        return self._hud._handle_toggle_keep_awake()

    def toggle_echo_guard(self) -> dict[str, Any]:
        """Toggle Speaker-Echo Suppression from the HUD Settings drawer."""
        return self._hud._handle_toggle_echo_guard()

    def set_wake_words(self, raw_words: str) -> dict[str, Any]:
        """Update custom wake keywords from the HUD Settings drawer."""
        return self._hud._handle_set_wake_words(raw_words)

    def train_wake_word(self, keyword: str = "") -> dict[str, Any]:
        """Start interactive 3-sample acoustic training for a custom wake word."""
        return self._hud._handle_train_wake_word(keyword)

    def clear_wake_training(self, keyword: str = "all") -> dict[str, Any]:
        """Clear locally trained acoustic wake templates."""
        return self._hud._handle_clear_wake_training(keyword)

    def save_memory_entry(self, kind: str, key: str, value: str = "") -> dict[str, Any]:
        """Save a remembered contact, shortcut, or fact from the HUD Settings drawer."""
        return self._hud._handle_save_memory(kind, key, value)

    def delete_memory_entry(self, entry_id: str) -> dict[str, Any]:
        """Delete a remembered contact, shortcut, or fact from the HUD Settings drawer."""
        return self._hud._handle_delete_memory(entry_id)

    def save_api_key(self, raw_key: str) -> dict[str, Any]:
        """Encrypt and save the Gemini API key with Windows DPAPI."""
        return self._hud._handle_save_api_key(raw_key)

    def configure_ollama(
        self,
        mode: str = "auto",
        url: str = "",
        model: str = "",
        think: bool | None = None,
    ) -> dict[str, Any]:
        """Configure local routing mode, endpoint URL, model, and thinking flag."""
        return self._hud._handle_configure_ollama(mode, url, model, think)

    def refresh_ollama(self) -> dict[str, Any]:
        """Probe local Ollama server and return refreshed model availability."""
        return self._hud._handle_refresh_ollama()

    def set_stt_mode(self, mode: str) -> dict[str, Any]:
        """Switch speech-to-text privacy mode ('auto', 'local', or 'cloud')."""
        return self._hud._handle_set_stt_mode(mode)

    def get_stt_status(self) -> dict[str, Any]:
        """Return active STT mode and faster-whisper offline readiness."""
        return self._hud._handle_get_stt_status()

    def set_routing_mode(self, mode: str) -> dict[str, Any]:
        """Switch adaptive complexity routing mode ('auto', 'speed', or 'quality')."""
        return self._hud._handle_set_routing_mode(mode)

    def get_ai_stats(self) -> dict[str, Any]:
        """Return live AI routing, latency, local offload, and cost-savings metrics."""
        return self._hud._handle_get_ai_stats()

    def submit_feedback(self, trace_id: str, rating: int) -> dict[str, Any]:
        """Submit thumbs up (+1) or thumbs down (-1) feedback for a response trace."""
        return self._hud._handle_submit_feedback(trace_id, rating)

    def toggle_auto_memory(self) -> dict[str, Any]:
        """Toggle passive automatic extraction of contacts, shortcuts, and facts."""
        return self._hud._handle_toggle_auto_memory()

    def cancel_timer(self, timer_id: str = "all") -> dict[str, Any]:
        """Cancel an active timer by id or 'all'."""
        return self._hud._handle_cancel_timer(timer_id)

    def save_notes(self, notes_text: str) -> dict[str, Any]:
        """Save edited notes cleanly to Documents/jarvis_notes.txt."""
        return self._hud._handle_save_notes(notes_text)

    def toggle_lan_sync(self) -> dict[str, Any]:
        """Toggle the optional local-Wi-Fi Laptop <-> Phone Sync server."""
        return self._hud._handle_toggle_lan_sync()

    def regenerate_sync_token(self) -> dict[str, Any]:
        """Generate a new DPAPI-protected LAN pairing code."""
        return self._hud._handle_regenerate_sync_token()

    def approve_pair_request(self, request_id: str) -> dict[str, Any]:
        """Approve a pending auto-discovered phone pairing request."""
        return self._hud._handle_approve_pair_request(request_id)

    def deny_pair_request(self, request_id: str) -> dict[str, Any]:
        """Deny a pending auto-discovered phone pairing request."""
        return self._hud._handle_deny_pair_request(request_id)

    def search_history(self, query: str = "") -> dict[str, Any]:
        """Search persisted chat transcript messages."""
        return self._hud._handle_search_history(query)

    def clear_history(self) -> dict[str, Any]:
        """Clear persisted chat transcript and short-term conversation history."""
        return self._hud._handle_clear_history()

    def update_hotkeys(
        self,
        enabled: bool,
        ptt: str,
        mute: str,
        hud_hk: str = "Ctrl+Alt+H",
    ) -> dict[str, Any]:
        """Update and re-register global OS keyboard shortcuts."""
        return self._hud._handle_update_hotkeys(enabled, ptt, mute, hud_hk)

    def save_alarm(
        self,
        time_str: str,
        label: str = "Alarm",
        repeat: str = "once",
    ) -> dict[str, Any]:
        """Add or update a wall-clock or recurring daily alarm."""
        return self._hud._handle_save_alarm(time_str, label, repeat)

    def save_routine(
        self,
        name: str,
        actions: str,
        triggers: str = "",
    ) -> dict[str, Any]:
        """Save a custom multi-step voice routine."""
        return self._hud._handle_save_routine(name, actions, triggers)

    def run_routine_now(self, routine_id_or_name: str) -> dict[str, Any]:
        """Execute a saved custom routine immediately from the HUD."""
        return self._hud._handle_run_routine(routine_id_or_name)

    def delete_routine_entry(self, routine_id_or_name: str) -> dict[str, Any]:
        """Delete a saved custom routine from the HUD."""
        return self._hud._handle_delete_routine(routine_id_or_name)

    def get_mic_level(self) -> dict[str, Any]:
        """Return live microphone pickup RMS & normalized level for Settings VU meter."""
        return self._hud._handle_get_mic_level()

    def run_macro(self, macro_id: str) -> dict[str, Any]:
        """Trigger a 1-click quick macro chip (e.g. gaming_mode, stay_awake_1h, mute_mic, read_clipboard)."""
        return self._hud._handle_run_macro(macro_id)

    def dismiss_health(self, alert_id: str = "") -> dict[str, Any]:
        """Dismiss an active health/update banner alert."""
        return self._hud._handle_dismiss_health(alert_id)

    def resolve_confirmation(self, request_id: str = "", approve: bool = True) -> dict[str, Any]:
        """Approve or cancel a pending Safe Guard action confirmation."""
        return self._hud._handle_resolve_confirmation(request_id, approve)

    def toggle_safe_guard(self) -> dict[str, Any]:
        """Toggle confirmation guard for high-impact actions."""
        return self._hud._handle_toggle_safe_guard()

    def push_clipboard_to_phone(self) -> dict[str, Any]:
        """Push current laptop clipboard text to the paired Android phone."""
        return self._hud._handle_push_clipboard_to_phone()

    def ring_phone_now(self) -> dict[str, Any]:
        """Ring the paired Android phone aloud to locate it."""
        return self._hud._handle_ring_phone_now()

    def toggle_mini_mode(self) -> dict[str, Any]:
        """Toggle compact floating always-on-top Mini Overlay window mode."""
        return self._hud.toggle_mini_mode()

    def open_external_url(self, url: str) -> dict[str, Any]:
        """Open a safe http(s) URL clicked inside the transcript in the user's browser."""
        cleaned = (url or "").strip()
        if not cleaned.lower().startswith(("http://", "https://")):
            return {"ok": False, "error": "Unsupported URL scheme"}
        try:
            webbrowser.open(cleaned)
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def get_initial_state(self) -> dict[str, Any]:
        """Provide initial assistant state, telemetry, mic list, and buffered messages."""
        return self._hud.get_snapshot()

    def get_telemetry(self) -> dict[str, Any]:
        """Return live CPU, RAM, and battery telemetry."""
        return get_telemetry_snapshot()

    def minimize_window(self) -> None:
        """Minimize the desktop HUD window to the taskbar."""
        self._hud.minimize()

    def hide_to_tray(self) -> None:
        """Hide the HUD window to the system tray while keeping J.A.R.V.I.S. active."""
        self._hud.hide()

    def close_window(self) -> None:
        """Quit J.A.R.V.I.S. completely."""
        self._hud.quit()


class JarvisHUD:
    """Manages the PyWebView window and thread-safe state updates to the sci-fi HUD."""

    def __init__(
        self,
        on_text_command: Callable[[str], None],
        on_trigger_listen: Callable[[], bool],
        on_toggle_mic: Callable[[], tuple[bool, bool]],
        on_select_mic: Callable[[int | None], tuple[bool, str]] | None = None,
        on_select_output: Callable[[str], tuple[bool, str]] | None = None,
        on_select_voice: Callable[[str], tuple[bool, str]] | None = None,
        on_select_persona: Callable[[str], tuple[bool, str]] | None = None,
        on_toggle_keep_awake: Callable[[], bool] | None = None,
        on_hide_to_tray: Callable[[], None] | None = None,
        mic_available: bool = True,
        mic_enabled: bool = True,
        mic_devices: list[dict[str, Any]] | None = None,
        active_mic_index: int | None = None,
        output_devices: list[dict[str, str]] | None = None,
        active_output_device: str = "",
        voice_profiles: list[dict[str, str]] | None = None,
        active_voice_profile: str = "teen_girl",
        personas: list[dict[str, str]] | None = None,
        active_persona: str = "desi_friend",
        wake_words: list[str] | None = None,
        on_update_wake_words: Callable[[str], tuple[bool, list[str], str]] | None = None,
        trained_wake_words: dict[str, int] | None = None,
        on_train_wake_word: Callable[[str], tuple[bool, str]] | None = None,
        on_clear_wake_training: Callable[[str], dict[str, int]] | None = None,
        memory_entries: list[dict[str, str]] | None = None,
        on_save_memory: Callable[[str, str, str], tuple[bool, list[dict[str, str]], str]] | None = None,
        on_delete_memory: Callable[[str], tuple[bool, list[dict[str, str]], str]] | None = None,
        keep_awake: bool = False,
        echo_guard: bool = True,
        on_toggle_echo_guard: Callable[[], bool] | None = None,
        api_configured: bool = True,
        api_key_masked: str = "",
        on_save_api_key: Callable[[str], tuple[bool, str, str]] | None = None,
        timers: list[dict[str, Any]] | None = None,
        on_cancel_timer: Callable[[str], tuple[list[dict[str, Any]], str]] | None = None,
        notes_text: str = "",
        on_save_notes: Callable[[str], str] | None = None,
        lan_sync: dict[str, Any] | None = None,
        on_toggle_lan_sync: Callable[[], tuple[dict[str, Any], str]] | None = None,
        on_regen_sync_token: Callable[[], dict[str, Any]] | None = None,
        on_approve_pair: Callable[[str], tuple[bool, dict[str, Any], str]] | None = None,
        on_deny_pair: Callable[[str], tuple[bool, dict[str, Any], str]] | None = None,
        persist_history: bool = True,
        on_clear_history: Callable[[], str] | None = None,
        hotkeys: dict[str, Any] | None = None,
        on_update_hotkeys: Callable[[bool, str, str, str], tuple[dict[str, Any], str]] | None = None,
        on_save_alarm: Callable[[str, str, str], tuple[bool, list[dict[str, Any]], str]] | None = None,
        routines: list[dict[str, Any]] | None = None,
        on_save_routine: Callable[[str, str, str], tuple[bool, list[dict[str, Any]], str]] | None = None,
        on_run_routine: Callable[[str], tuple[bool, str]] | None = None,
        on_delete_routine: Callable[[str], tuple[bool, list[dict[str, Any]], str]] | None = None,
        get_mic_level: Callable[[], dict[str, Any]] | None = None,
        on_run_macro: Callable[[str], dict[str, Any]] | None = None,
        gaming_mode: bool = False,
        health_alerts: dict[str, dict[str, Any]] | None = None,
        safe_guard: bool = True,
        on_toggle_safe_guard: Callable[[], bool] | None = None,
        pending_confirmation: dict[str, Any] | None = None,
        on_resolve_confirmation: Callable[[str, bool], tuple[bool, str]] | None = None,
        on_push_clip_phone: Callable[[], tuple[bool, str]] | None = None,
        on_ring_phone: Callable[[], tuple[bool, str]] | None = None,
        ollama_status: dict[str, Any] | None = None,
        on_configure_ollama: Callable[[str | None, str | None, str | None, bool | None], tuple[dict[str, Any], str]] | None = None,
        on_refresh_ollama: Callable[[], dict[str, Any]] | None = None,
        stt_status: dict[str, Any] | None = None,
        on_set_stt_mode: Callable[[str], tuple[dict[str, Any], str]] | None = None,
        auto_memory: bool = True,
        on_toggle_auto_memory: Callable[[], bool] | None = None,
        on_toggle_mini_mode: Callable[[bool], None] | None = None,
        ai_stats: dict[str, Any] | None = None,
        on_set_routing_mode: Callable[[str], dict[str, Any]] | None = None,
        on_get_ai_stats: Callable[[], dict[str, Any]] | None = None,
        on_submit_feedback: Callable[[str, int], bool] | None = None,
        ui_theme: str = "default",
        on_select_ui_theme: Callable[[str], str] | None = None,
        icon_path: str | Path | None = None,
        start_hidden: bool = False,
    ) -> None:
        self._on_text_command = on_text_command
        self._on_trigger_listen = on_trigger_listen
        self._on_toggle_mic = on_toggle_mic
        self._on_select_mic = on_select_mic
        self._on_select_output = on_select_output
        self._on_select_voice = on_select_voice
        self._on_select_persona = on_select_persona
        self._on_toggle_keep_awake = on_toggle_keep_awake
        self._on_toggle_echo_guard = on_toggle_echo_guard
        self._on_update_wake_words = on_update_wake_words
        self._on_train_wake_word = on_train_wake_word
        self._on_clear_wake_training = on_clear_wake_training
        self._on_save_memory = on_save_memory
        self._on_delete_memory = on_delete_memory
        self._on_save_api_key = on_save_api_key
        self._on_cancel_timer = on_cancel_timer
        self._on_save_notes = on_save_notes
        self._on_toggle_lan_sync = on_toggle_lan_sync
        self._on_regen_sync_token = on_regen_sync_token
        self._on_approve_pair = on_approve_pair
        self._on_deny_pair = on_deny_pair
        self._on_clear_history = on_clear_history
        self._on_update_hotkeys = on_update_hotkeys
        self._on_save_alarm = on_save_alarm
        self._on_save_routine = on_save_routine
        self._on_run_routine = on_run_routine
        self._on_delete_routine = on_delete_routine
        self._get_mic_level = get_mic_level
        self._on_run_macro = on_run_macro
        self._on_toggle_safe_guard = on_toggle_safe_guard
        self._on_resolve_confirmation = on_resolve_confirmation
        self._on_push_clip_phone = on_push_clip_phone
        self._on_ring_phone = on_ring_phone
        self._on_configure_ollama = on_configure_ollama
        self._on_refresh_ollama = on_refresh_ollama
        self._on_set_stt_mode = on_set_stt_mode
        self._on_toggle_auto_memory = on_toggle_auto_memory
        self._on_toggle_mini_mode = on_toggle_mini_mode
        self._on_set_routing_mode = on_set_routing_mode
        self._on_get_ai_stats = on_get_ai_stats
        self._on_submit_feedback = on_submit_feedback
        self._on_select_ui_theme = on_select_ui_theme
        self._on_hide_to_tray = on_hide_to_tray

        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._window: webview.Window | None = None
        self._icon_path = str(icon_path) if icon_path else None
        self._start_hidden = start_hidden
        self._visible = not start_hidden
        self._allow_quit = False
        self._persist_history = bool(persist_history)
        self._mini_mode = False
        self._normal_size: tuple[int, int] = (1160, 710)
        self._mini_size: tuple[int, int] = (420, 640)

        self._state = "STANDBY"
        self._mic_available = mic_available
        self._mic_enabled = mic_enabled and mic_available
        self._mic_devices = mic_devices or []
        self._active_mic_index = active_mic_index
        self._output_devices = output_devices or []
        self._active_output_device = active_output_device
        self._voice_profiles = voice_profiles or []
        self._active_voice_profile = active_voice_profile
        self._personas = personas or []
        self._active_persona = active_persona
        self._wake_words = list(wake_words) if wake_words else ["jarvis"]
        self._trained_wake_words: dict[str, int] = dict(trained_wake_words) if trained_wake_words else {}
        self._memory_entries: list[dict[str, str]] = list(memory_entries) if memory_entries else []
        self._keep_awake = keep_awake
        self._echo_guard = bool(echo_guard)
        self._api_configured = api_configured
        self._api_key_masked = api_key_masked
        self._timers: list[dict[str, Any]] = list(timers) if timers else []
        self._notes_text = notes_text
        self._lan_sync: dict[str, Any] = dict(lan_sync) if lan_sync else {"enabled": False, "ip": "", "port": 49272, "token": ""}
        self._hotkeys: dict[str, Any] = dict(hotkeys) if hotkeys else {
            "enabled": True,
            "supported": True,
            "ptt": "Ctrl+Alt+J",
            "mute": "Ctrl+Alt+M",
            "hud": "Ctrl+Alt+H",
            "status": {},
        }
        self._routines: list[dict[str, Any]] = list(routines) if routines else []
        self._gaming_mode = bool(gaming_mode)
        self._safe_guard = bool(safe_guard)
        self._pending_confirmation: dict[str, Any] | None = (
            dict(pending_confirmation) if pending_confirmation else None
        )
        self._ollama_status: dict[str, Any] = dict(ollama_status) if ollama_status else {
            "available": False,
            "mode": "auto",
            "url": "http://127.0.0.1:11434",
            "models": [],
            "selected_model": "llama3.2",
            "think": False,
        }
        self._stt_status: dict[str, Any] = dict(stt_status) if stt_status else {
            "mode": "auto",
            "faster_whisper_installed": False,
            "model_size": "base.en",
            "device": "cpu",
        }
        norm_theme = str(ui_theme or "default").strip().lower()
        self._ui_theme: str = norm_theme if norm_theme in VALID_UI_THEMES else "default"
        self._auto_memory = bool(auto_memory)
        self._ai_stats: dict[str, Any] = dict(ai_stats) if ai_stats else {
            "routing_mode": "auto",
            "total_turns": 0,
            "local_offload_pct": 0.0,
            "avg_latency_ms": 0.0,
            "estimated_savings_usd": 0.0,
        }
        self._health_alerts: dict[str, dict[str, Any]] = (
            {str(k): dict(v) for k, v in health_alerts.items() if isinstance(v, dict)}
            if health_alerts
            else {}
        )
        self._audio_level = 0.0
        self._messages: list[dict[str, Any]] = (
            get_hud_history(limit=250) if self._persist_history else []
        )
        max_id = max((int(m.get("id", 0)) for m in self._messages), default=0)
        self._next_msg_id = max_id + 1

    @property
    def is_visible(self) -> bool:
        with self._lock:
            return self._visible

    def get_snapshot(self) -> dict[str, Any]:
        """Return current HUD state for initial hydration on page load."""
        with self._lock:
            return {
                "state": self._state,
                "mic_available": self._mic_available,
                "mic_enabled": self._mic_enabled,
                "mic_devices": list(self._mic_devices),
                "active_mic_index": self._active_mic_index,
                "output_devices": list(self._output_devices),
                "active_output_device": self._active_output_device,
                "voice_profiles": list(self._voice_profiles),
                "active_voice_profile": self._active_voice_profile,
                "personas": list(self._personas),
                "active_persona": self._active_persona,
                "wake_words": list(self._wake_words),
                "trained_wake_words": dict(self._trained_wake_words),
                "memory_entries": list(self._memory_entries),
                "keep_awake": self._keep_awake,
                "echo_guard": self._echo_guard,
                "api_configured": self._api_configured,
                "api_key_masked": self._api_key_masked,
                "timers": list(self._timers),
                "notes_text": self._notes_text,
                "lan_sync": dict(self._lan_sync),
                "hotkeys": dict(self._hotkeys),
                "routines": list(self._routines),
                "gaming_mode": self._gaming_mode,
                "safe_guard": self._safe_guard,
                "pending_confirmation": dict(self._pending_confirmation) if self._pending_confirmation else None,
                "ollama_status": dict(self._ollama_status),
                "stt_status": dict(self._stt_status),
                "auto_memory": self._auto_memory,
                "ai_stats": dict(self._ai_stats),
                "ui_theme": self._ui_theme,
                "mini_mode": self._mini_mode,
                "health_alerts": self._ordered_health_alerts_locked(),
                "telemetry": get_telemetry_snapshot(),
                "messages": list(self._messages),
            }

    def _ordered_health_alerts_locked(self) -> list[dict[str, Any]]:
        active = [dict(a) for a in self._health_alerts.values() if a.get("active", True)]
        prio = {"error": 0, "warn": 1, "info": 2}
        active.sort(key=lambda a: prio.get(str(a.get("level", "warn")).lower(), 3))
        return active

    def has_messages(self) -> bool:
        """Return True if transcript already contains restored or live entries."""
        with self._lock:
            return len(self._messages) > 0

    def _handle_text_command(self, text: str) -> None:
        self._on_text_command(text)

    def _handle_trigger_listen(self) -> dict[str, Any]:
        triggered = self._on_trigger_listen()
        return {"triggered": triggered, "mic_available": self._mic_available}

    def _handle_toggle_mic(self) -> dict[str, Any]:
        enabled, available = self._on_toggle_mic()
        with self._lock:
            self._mic_enabled = enabled
            self._mic_available = available
        return {"mic_enabled": enabled, "mic_available": available}

    def _handle_select_mic(self, device_index: int | None) -> dict[str, Any]:
        if self._on_select_mic is None:
            return {"ok": False, "active_mic_index": self._active_mic_index}
        ok, active_name = self._on_select_mic(device_index)
        if ok:
            with self._lock:
                self._active_mic_index = device_index
        return {
            "ok": ok,
            "active_mic_index": self._active_mic_index,
            "active_mic_name": active_name,
        }

    def _handle_select_output(self, device_name: str) -> dict[str, Any]:
        if self._on_select_output is None:
            return {"ok": False, "active_output_device": self._active_output_device}
        ok, msg = self._on_select_output(device_name)
        if ok:
            with self._lock:
                self._active_output_device = device_name or ""
        return {
            "ok": ok,
            "active_output_device": self._active_output_device,
            "message": msg,
        }

    def _handle_toggle_keep_awake(self) -> dict[str, Any]:
        if self._on_toggle_keep_awake is not None:
            active = self._on_toggle_keep_awake()
            with self._lock:
                self._keep_awake = active
        return {"keep_awake": self._keep_awake}

    def _handle_toggle_echo_guard(self) -> dict[str, Any]:
        if self._on_toggle_echo_guard is not None:
            active = self._on_toggle_echo_guard()
            with self._lock:
                self._echo_guard = bool(active)
        return {"echo_guard": self._echo_guard}

    def _handle_set_wake_words(self, raw_words: str) -> dict[str, Any]:
        if self._on_update_wake_words is None:
            return {"ok": False, "wake_words": list(self._wake_words)}
        ok, words, msg = self._on_update_wake_words(raw_words)
        if ok:
            with self._lock:
                self._wake_words = list(words)
        return {
            "ok": ok,
            "wake_words": list(self._wake_words),
            "message": msg,
        }

    def _handle_train_wake_word(self, keyword: str = "") -> dict[str, Any]:
        if self._on_train_wake_word is None:
            return {"ok": False, "message": "Unavailable"}
        ok, msg = self._on_train_wake_word(keyword)
        return {"ok": ok, "message": msg}

    def _handle_clear_wake_training(self, keyword: str = "all") -> dict[str, Any]:
        if self._on_clear_wake_training is None:
            return {"trained_wake_words": dict(self._trained_wake_words)}
        summary = self._on_clear_wake_training(keyword)
        with self._lock:
            self._trained_wake_words = dict(summary)
        return {"trained_wake_words": dict(self._trained_wake_words)}

    def set_echo_guard(self, active: bool) -> None:
        """Sync Speaker-Echo Suppression state to the HUD settings drawer."""
        with self._lock:
            self._echo_guard = bool(active)
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setEchoGuard({json.dumps(bool(active))});"
        )

    def set_trained_wake_words(self, summary: dict[str, int]) -> None:
        """Sync trained acoustic sample counts to the HUD settings drawer."""
        with self._lock:
            self._trained_wake_words = dict(summary or {})
            payload = dict(self._trained_wake_words)
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setTrainedWakeWords({json.dumps(payload)});"
        )

    def set_wake_train_status(self, message: str) -> None:
        """Push live training progress status text to the HUD settings drawer."""
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setWakeTrainStatus({json.dumps(message)});"
        )

    def _handle_save_memory(self, kind: str, key: str, value: str = "") -> dict[str, Any]:
        if self._on_save_memory is None:
            return {"ok": False, "entries": list(self._memory_entries), "message": "Unavailable"}
        ok, entries, msg = self._on_save_memory(kind, key, value)
        with self._lock:
            self._memory_entries = list(entries)
        return {"ok": ok, "entries": list(self._memory_entries), "message": msg}

    def _handle_delete_memory(self, entry_id: str) -> dict[str, Any]:
        if self._on_delete_memory is None:
            return {"ok": False, "entries": list(self._memory_entries), "message": "Unavailable"}
        ok, entries, msg = self._on_delete_memory(entry_id)
        with self._lock:
            self._memory_entries = list(entries)
        return {"ok": ok, "entries": list(self._memory_entries), "message": msg}

    def set_memory_entries(self, entries: list[dict[str, str]]) -> None:
        """Sync saved contacts, shortcuts, and facts to the HUD settings drawer."""
        with self._lock:
            self._memory_entries = list(entries) if entries else []
            payload = list(self._memory_entries)
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setMemoryEntries({json.dumps(payload)});"
        )

    def _handle_save_api_key(self, raw_key: str) -> dict[str, Any]:
        if self._on_save_api_key is None:
            return {"ok": False, "api_configured": self._api_configured, "masked": self._api_key_masked, "message": "Unavailable"}
        ok, masked, msg = self._on_save_api_key(raw_key)
        with self._lock:
            self._api_configured = bool(masked) and ok
            self._api_key_masked = masked
        return {
            "ok": ok,
            "api_configured": self._api_configured,
            "api_key_masked": self._api_key_masked,
            "message": msg,
        }

    def _handle_configure_ollama(
        self,
        mode: str | None = None,
        url: str | None = None,
        model: str | None = None,
        think: bool | None = None,
    ) -> dict[str, Any]:
        if self._on_configure_ollama is None:
            return {"ok": False, "ollama_status": dict(self._ollama_status), "message": "Unavailable"}
        try:
            info, msg = self._on_configure_ollama(mode, url, model, think)
        except TypeError:
            info, msg = self._on_configure_ollama(mode, url, model)  # type: ignore[call-arg]
        with self._lock:
            self._ollama_status = dict(info)
        return {"ok": True, "ollama_status": dict(self._ollama_status), "message": msg}

    def _handle_refresh_ollama(self) -> dict[str, Any]:
        if self._on_refresh_ollama is None:
            return {"ollama_status": dict(self._ollama_status)}
        info = self._on_refresh_ollama()
        with self._lock:
            self._ollama_status = dict(info)
        return {"ollama_status": dict(self._ollama_status)}

    def _handle_set_stt_mode(self, mode: str) -> dict[str, Any]:
        if self._on_set_stt_mode is None:
            return {"ok": False, "stt_status": dict(self._stt_status)}
        info, msg = self._on_set_stt_mode(mode)
        with self._lock:
            self._stt_status = dict(info)
        return {"ok": True, "stt_status": dict(self._stt_status), "message": msg}

    def _handle_get_stt_status(self) -> dict[str, Any]:
        with self._lock:
            return {"stt_status": dict(self._stt_status)}

    def set_stt_status(self, info: dict[str, Any]) -> None:
        """Push refreshed STT privacy & faster-whisper status to the HUD drawer."""
        with self._lock:
            self._stt_status = dict(info or {})
            payload = dict(self._stt_status)
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setSttStatus({json.dumps(payload)});"
        )

    def _handle_toggle_auto_memory(self) -> dict[str, Any]:
        if self._on_toggle_auto_memory is not None:
            enabled = self._on_toggle_auto_memory()
            with self._lock:
                self._auto_memory = bool(enabled)
        return {"auto_memory": self._auto_memory}

    def set_ollama_status(self, info: dict[str, Any]) -> None:
        """Push refreshed Ollama connection/model state to the HUD Settings drawer."""
        with self._lock:
            self._ollama_status = dict(info or {})
            payload = dict(self._ollama_status)
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setOllamaStatus({json.dumps(payload)});"
        )

    def set_auto_memory(self, active: bool) -> None:
        """Sync auto-extract memory toggle state to the HUD Settings drawer."""
        with self._lock:
            self._auto_memory = bool(active)
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setAutoMemory({json.dumps(bool(active))});"
        )

    def _handle_set_routing_mode(self, mode: str) -> dict[str, Any]:
        if self._on_set_routing_mode is None:
            return {"ok": False, "ai_stats": dict(self._ai_stats)}
        stats = dict(self._on_set_routing_mode(mode) or {})
        with self._lock:
            self._ai_stats = stats
        return {"ok": True, "ai_stats": dict(self._ai_stats)}

    def _handle_get_ai_stats(self) -> dict[str, Any]:
        if self._on_get_ai_stats is not None:
            stats = dict(self._on_get_ai_stats() or {})
            with self._lock:
                self._ai_stats = stats
        with self._lock:
            return {"ai_stats": dict(self._ai_stats)}

    def _handle_submit_feedback(self, trace_id: str, rating: int) -> dict[str, Any]:
        ok = False
        if self._on_submit_feedback is not None:
            ok = bool(self._on_submit_feedback(trace_id, int(rating)))
        if ok and self._on_get_ai_stats is not None:
            stats = dict(self._on_get_ai_stats() or {})
            with self._lock:
                self._ai_stats = stats
            self.set_ai_stats(stats)
        return {"ok": ok}

    def set_ai_stats(self, stats: dict[str, Any]) -> None:
        """Push refreshed AI routing/latency/savings metrics to the HUD Settings drawer."""
        with self._lock:
            self._ai_stats = dict(stats or {})
            payload = dict(self._ai_stats)
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setAiStats({json.dumps(payload)});"
        )

    def _handle_cancel_timer(self, timer_id: str) -> dict[str, Any]:
        if self._on_cancel_timer is None:
            return {"timers": list(self._timers), "message": "Unavailable"}
        timers, msg = self._on_cancel_timer(timer_id)
        with self._lock:
            self._timers = list(timers)
        return {"timers": list(self._timers), "message": msg}

    def _handle_save_notes(self, text: str) -> dict[str, Any]:
        if self._on_save_notes is None:
            return {"ok": False, "notes_text": self._notes_text}
        saved = self._on_save_notes(text)
        with self._lock:
            self._notes_text = saved
        return {"ok": True, "notes_text": self._notes_text}

    def _handle_toggle_lan_sync(self) -> dict[str, Any]:
        if self._on_toggle_lan_sync is None:
            return {"lan_sync": dict(self._lan_sync), "message": "Unavailable"}
        info, msg = self._on_toggle_lan_sync()
        with self._lock:
            self._lan_sync = dict(info)
        return {"lan_sync": dict(self._lan_sync), "message": msg}

    def _handle_regenerate_sync_token(self) -> dict[str, Any]:
        if self._on_regen_sync_token is None:
            return {"lan_sync": dict(self._lan_sync)}
        info = self._on_regen_sync_token()
        with self._lock:
            self._lan_sync = dict(info)
        return {"lan_sync": dict(self._lan_sync)}

    def _handle_approve_pair_request(self, request_id: str) -> dict[str, Any]:
        if self._on_approve_pair is None:
            return {"ok": False, "lan_sync": dict(self._lan_sync), "message": "Unavailable"}
        ok, info, msg = self._on_approve_pair(request_id)
        with self._lock:
            self._lan_sync = dict(info)
        return {"ok": ok, "lan_sync": dict(self._lan_sync), "message": msg}

    def _handle_deny_pair_request(self, request_id: str) -> dict[str, Any]:
        if self._on_deny_pair is None:
            return {"ok": False, "lan_sync": dict(self._lan_sync), "message": "Unavailable"}
        ok, info, msg = self._on_deny_pair(request_id)
        with self._lock:
            self._lan_sync = dict(info)
        return {"ok": ok, "lan_sync": dict(self._lan_sync), "message": msg}

    def _handle_search_history(self, query: str = "") -> dict[str, Any]:
        if self._persist_history:
            matches = search_hud_history(query=query, limit=120)
        else:
            q = (query or "").strip().lower()
            with self._lock:
                msgs = list(self._messages)
            matches = [
                m for m in msgs
                if not q or q in str(m.get("text", "")).lower() or q in str(m.get("sender", "")).lower()
            ]
        return {"ok": True, "query": query, "messages": matches}

    def _handle_clear_history(self) -> dict[str, Any]:
        with self._lock:
            self._messages = []
            self._next_msg_id = 1
        if self._on_clear_history is not None:
            msg = self._on_clear_history()
        else:
            if self._persist_history:
                clear_all_history()
            msg = "Cleared chat history."
        self._eval_js("window.jarvisHUD && window.jarvisHUD.clearMessages();")
        return {"ok": True, "message": msg}

    def _handle_update_hotkeys(
        self,
        enabled: bool,
        ptt: str,
        mute: str,
        hud_hk: str = "Ctrl+Alt+H",
    ) -> dict[str, Any]:
        if self._on_update_hotkeys is None:
            return {"ok": False, "hotkeys": dict(self._hotkeys), "message": "Unavailable"}
        info, msg = self._on_update_hotkeys(enabled, ptt, mute, hud_hk)
        with self._lock:
            self._hotkeys = dict(info)
        return {"ok": True, "hotkeys": dict(self._hotkeys), "message": msg}

    def _handle_save_alarm(
        self,
        time_str: str,
        label: str = "Alarm",
        repeat: str = "once",
    ) -> dict[str, Any]:
        if self._on_save_alarm is None:
            return {"ok": False, "timers": list(self._timers), "message": "Unavailable"}
        ok, timers, msg = self._on_save_alarm(time_str, label, repeat)
        with self._lock:
            self._timers = list(timers)
        return {"ok": ok, "timers": list(self._timers), "message": msg}

    def _handle_save_routine(
        self,
        name: str,
        actions: str,
        triggers: str = "",
    ) -> dict[str, Any]:
        if self._on_save_routine is None:
            return {"ok": False, "routines": list(self._routines), "message": "Unavailable"}
        ok, routines, msg = self._on_save_routine(name, actions, triggers)
        with self._lock:
            self._routines = list(routines)
        return {"ok": ok, "routines": list(self._routines), "message": msg}

    def _handle_run_routine(self, routine_id_or_name: str) -> dict[str, Any]:
        if self._on_run_routine is None:
            return {"ok": False, "message": "Unavailable"}
        ok, msg = self._on_run_routine(routine_id_or_name)
        return {"ok": ok, "message": msg}

    def _handle_delete_routine(self, routine_id_or_name: str) -> dict[str, Any]:
        if self._on_delete_routine is None:
            return {"ok": False, "routines": list(self._routines), "message": "Unavailable"}
        ok, routines, msg = self._on_delete_routine(routine_id_or_name)
        with self._lock:
            self._routines = list(routines)
        return {"ok": ok, "routines": list(self._routines), "message": msg}

    def set_hotkeys_info(self, info: dict[str, Any]) -> None:
        """Push global OS hotkey state to the HUD Settings drawer."""
        with self._lock:
            self._hotkeys = dict(info)
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setHotkeysInfo({json.dumps(self._hotkeys)});")

    def set_routines(self, routines: list[dict[str, Any]]) -> None:
        """Push saved custom routines list to the HUD Settings drawer."""
        with self._lock:
            self._routines = list(routines or [])
            payload = list(self._routines)
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setRoutines({json.dumps(payload)});")

    def _handle_get_mic_level(self) -> dict[str, Any]:
        if self._get_mic_level is not None:
            return self._get_mic_level()
        return {
            "has_mic": self._mic_available,
            "muted": not self._mic_enabled,
            "level": 0.0,
            "rms": 0.0,
            "threshold_norm": 0.15,
        }

    def _handle_run_macro(self, macro_id: str) -> dict[str, Any]:
        if self._on_run_macro is None:
            return {"ok": False, "gaming_mode": self._gaming_mode, "message": "Unavailable"}
        res = dict(self._on_run_macro(macro_id) or {})
        if "gaming_mode" in res:
            with self._lock:
                self._gaming_mode = bool(res["gaming_mode"])
        return res

    def _handle_dismiss_health(self, alert_id: str = "") -> dict[str, Any]:
        with self._lock:
            if alert_id:
                self._health_alerts.pop(alert_id, None)
            else:
                self._health_alerts.clear()
            alerts = self._ordered_health_alerts_locked()
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setHealthAlerts({json.dumps(alerts)});")
        return {"ok": True, "health_alerts": alerts}

    def set_health_alert(self, alert: dict[str, Any]) -> None:
        """Set or clear a health/warning banner alert in the HUD."""
        aid = str(alert.get("id") or "").strip()
        if not aid:
            return
        with self._lock:
            if alert.get("active", True):
                self._health_alerts[aid] = dict(alert)
            else:
                self._health_alerts.pop(aid, None)
            alerts = self._ordered_health_alerts_locked()
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setHealthAlerts({json.dumps(alerts)});")

    def set_gaming_mode(self, active: bool) -> None:
        """Sync Gaming Mode quick macro state to the HUD."""
        with self._lock:
            self._gaming_mode = bool(active)
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setGamingMode({json.dumps(bool(active))});")

    def _handle_toggle_safe_guard(self) -> dict[str, Any]:
        if self._on_toggle_safe_guard is not None:
            active = self._on_toggle_safe_guard()
            with self._lock:
                self._safe_guard = bool(active)
                if not self._safe_guard:
                    self._pending_confirmation = None
        return {"safe_guard": self._safe_guard}

    def set_safe_guard(self, active: bool) -> None:
        """Sync Safe Guard toggle state to the HUD Settings drawer."""
        with self._lock:
            self._safe_guard = bool(active)
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setSafeGuard({json.dumps(bool(active))});")

    def set_pending_confirmation(self, req: dict[str, Any] | None) -> None:
        """Show or hide the interactive Safe Guard action confirmation bar in the HUD."""
        with self._lock:
            self._pending_confirmation = dict(req) if req else None
            payload = dict(req) if req else None
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setPendingConfirmation({json.dumps(payload)});"
        )

    def _handle_resolve_confirmation(self, request_id: str = "", approve: bool = True) -> dict[str, Any]:
        if self._on_resolve_confirmation is None:
            with self._lock:
                self._pending_confirmation = None
            return {"ok": False, "message": "Unavailable", "pending_confirmation": None}
        ok, msg = self._on_resolve_confirmation(request_id, bool(approve))
        with self._lock:
            self._pending_confirmation = None
        return {"ok": ok, "message": msg, "pending_confirmation": None}

    def _handle_push_clipboard_to_phone(self) -> dict[str, Any]:
        if self._on_push_clip_phone is None:
            return {"ok": False, "message": "Unavailable"}
        ok, msg = self._on_push_clip_phone()
        return {"ok": ok, "message": msg}

    def _handle_ring_phone_now(self) -> dict[str, Any]:
        if self._on_ring_phone is None:
            return {"ok": False, "message": "Unavailable"}
        ok, msg = self._on_ring_phone()
        return {"ok": ok, "message": msg}

    def set_timers(self, timers: list[dict[str, Any]]) -> None:
        """Push active timers list to the HUD."""
        with self._lock:
            self._timers = list(timers)
            payload = list(self._timers)
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setTimers({json.dumps(payload)});")

    def set_notes_text(self, text: str) -> None:
        """Push updated notes file contents to the HUD Notes & Timers panel."""
        with self._lock:
            self._notes_text = text or ""
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setNotesText({json.dumps(self._notes_text)});")

    def set_lan_sync_info(self, info: dict[str, Any]) -> None:
        """Push LAN sync connection state/token to the HUD Settings drawer."""
        with self._lock:
            self._lan_sync = dict(info)
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setLanSyncInfo({json.dumps(self._lan_sync)});")

    def set_wake_words(self, words: list[str]) -> None:
        """Sync active wake keywords to the HUD settings drawer."""
        with self._lock:
            self._wake_words = list(words) if words else ["jarvis"]
            payload = list(self._wake_words)
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setWakeWords({json.dumps(payload)});"
        )

    def set_keep_awake(self, active: bool) -> None:
        """Sync Stay-Awake state to the HUD settings drawer."""
        with self._lock:
            self._keep_awake = bool(active)
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setKeepAwake({json.dumps(bool(active))});"
        )

    def _handle_select_voice(self, profile_id: str) -> dict[str, Any]:
        if self._on_select_voice is None:
            return {"ok": False, "active_voice_profile": self._active_voice_profile}
        ok, label = self._on_select_voice(profile_id)
        if ok:
            with self._lock:
                self._active_voice_profile = profile_id
        return {
            "ok": ok,
            "active_voice_profile": self._active_voice_profile,
            "label": label,
        }

    def set_voice_profile(self, profile_id: str) -> None:
        """Sync selected voice profile id to the HUD selector."""
        with self._lock:
            self._active_voice_profile = profile_id
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setVoiceProfile({json.dumps(profile_id)});"
        )

    def _handle_select_persona(self, persona_id: str) -> dict[str, Any]:
        if self._on_select_persona is None:
            return {"ok": False, "active_persona": self._active_persona}
        ok, label = self._on_select_persona(persona_id)
        if ok:
            with self._lock:
                self._active_persona = persona_id
        return {
            "ok": ok,
            "active_persona": self._active_persona,
            "label": label,
        }

    def set_persona(self, persona_id: str) -> None:
        """Sync active persona id to the HUD selector."""
        with self._lock:
            self._active_persona = persona_id
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setPersona({json.dumps(persona_id)});"
        )

    def _handle_select_ui_theme(self, theme_id: str) -> dict[str, Any]:
        norm = str(theme_id or "default").strip().lower()
        if norm not in VALID_UI_THEMES:
            norm = "default"
        if self._on_select_ui_theme is not None:
            try:
                norm = str(self._on_select_ui_theme(norm) or norm).strip().lower()
                if norm not in VALID_UI_THEMES:
                    norm = "default"
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            self._ui_theme = norm
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setUiTheme({json.dumps(norm)});"
        )
        return {"ok": True, "ui_theme": norm}

    def set_ui_theme(self, theme_id: str) -> None:
        """Sync active HUD visual theme ('default', 'jarvis', or 'ultron')."""
        norm = str(theme_id or "default").strip().lower()
        if norm not in VALID_UI_THEMES:
            norm = "default"
        with self._lock:
            self._ui_theme = norm
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setUiTheme({json.dumps(norm)});"
        )

    def _eval_js(self, script: str) -> None:
        """Evaluate JavaScript safely on the active PyWebView window."""
        if not self._ready.is_set() or self._window is None:
            return
        try:
            self._window.evaluate_js(script)
        except Exception:  # noqa: BLE001
            pass

    def set_state(self, state: str) -> None:
        """Update assistant state (STANDBY, LISTENING, THINKING, SPEAKING)."""
        normalized = state.upper()
        if normalized not in VALID_STATES:
            return
        with self._lock:
            self._state = normalized
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setState({json.dumps(normalized)});")

    def add_message(self, sender: str, text: str, emotion: str = "", trace_id: str = "") -> int:
        """Append a message to the scrolling transcript log and return its id."""
        now = datetime.now()
        timestamp = now.strftime("%H:%M:%S")
        date_str = now.strftime("%Y-%m-%d")
        with self._lock:
            msg_id = self._next_msg_id
            self._next_msg_id += 1
            entry = {
                "id": msg_id,
                "sender": sender.upper(),
                "text": text,
                "emotion": emotion.lower().strip(),
                "timestamp": timestamp,
                "date": date_str,
                "trace_id": str(trace_id or ""),
            }
            self._messages.append(entry)
            if len(self._messages) > 250:
                self._messages = self._messages[-250:]
        if self._persist_history:
            try:
                append_hud_message(
                    msg_id=entry["id"],
                    sender=entry["sender"],
                    text=entry["text"],
                    emotion=entry["emotion"],
                    timestamp=entry["timestamp"],
                    date_str=entry["date"],
                )
            except Exception:  # noqa: BLE001
                pass
        self._eval_js(
            "window.jarvisHUD && window.jarvisHUD.addMessage("
            f"{json.dumps(entry['sender'])}, "
            f"{json.dumps(entry['text'])}, "
            f"{json.dumps(entry['timestamp'])}, "
            f"{json.dumps(entry['id'])}, "
            f"{json.dumps(entry['emotion'])}, "
            f"{json.dumps(entry['date'])}, "
            f"{json.dumps(entry['trace_id'])}"
            ");"
        )
        return msg_id

    def update_message(self, msg_id: int, text: str, trace_id: str = "") -> None:
        """Update an existing transcript message's body text and optional trace ID."""
        with self._lock:
            for item in self._messages:
                if item.get("id") == msg_id:
                    item["text"] = text
                    if trace_id:
                        item["trace_id"] = str(trace_id)
                    break
        if self._persist_history:
            try:
                update_hud_message(msg_id, text)
            except Exception:  # noqa: BLE001
                pass
        self._eval_js(
            "window.jarvisHUD && window.jarvisHUD.updateMessage("
            f"{json.dumps(msg_id)}, {json.dumps(text)}, {json.dumps(str(trace_id or ''))}"
            ");"
        )

    def update_telemetry(self, telemetry: dict[str, Any]) -> None:
        """Push live CPU, RAM, and battery metrics to the HUD."""
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.updateTelemetry({json.dumps(telemetry)});"
        )

    def set_audio_level(self, level: float) -> None:
        """Push current speech/mic amplitude (0.0 - 1.0) to drive the HUD waveform."""
        clamped = max(0.0, min(1.0, float(level)))
        with self._lock:
            self._audio_level = clamped
        self._eval_js(f"window.jarvisHUD && window.jarvisHUD.setAudioLevel({clamped:.3f});")

    def set_mic_state(self, mic_enabled: bool, mic_available: bool) -> None:
        """Sync microphone toggle state to the HUD button."""
        with self._lock:
            self._mic_enabled = mic_enabled
            self._mic_available = mic_available
        self._eval_js(
            "window.jarvisHUD && window.jarvisHUD.setMicState("
            f"{json.dumps(mic_enabled)}, {json.dumps(mic_available)}"
            ");"
        )

    def minimize(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def hide(self) -> None:
        """Hide the HUD window into the system tray without terminating the assistant."""
        with self._lock:
            self._visible = False
        if self._window is not None:
            try:
                self._window.hide()
            except Exception:  # noqa: BLE001
                pass
        if self._on_hide_to_tray is not None:
            self._on_hide_to_tray()

    def show(self) -> None:
        """Show and restore the HUD window from the system tray."""
        with self._lock:
            self._visible = True
        if self._window is not None:
            try:
                self._window.show()
                self._window.restore()
                _apply_windows_glass(self._window)
            except Exception:  # noqa: BLE001
                pass

    def toggle_visibility(self) -> None:
        if self.is_visible:
            self.hide()
        else:
            self.show()

    def quit(self) -> None:
        """Destroy the HUD window and allow application shutdown."""
        self._allow_quit = True
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        """Alias for quit()."""
        self.quit()

    @property
    def is_mini_mode(self) -> bool:
        with self._lock:
            return self._mini_mode

    def set_mini_mode(self, enabled: bool) -> dict[str, Any]:
        """Switch HUD between full Home interface (1160x710) and Compact overlay (420x640)."""
        target = bool(enabled)
        win = self._window
        with self._lock:
            prev = self._mini_mode
            if target and not prev and win is not None:
                try:
                    w = int(getattr(win, "width", 1160) or 1160)
                    h = int(getattr(win, "height", 710) or 710)
                    if w >= 600 and h >= 400:
                        self._normal_size = (w, h)
                except Exception:  # noqa: BLE001
                    pass
            self._mini_mode = target
            norm_w, norm_h = self._normal_size
            mini_w, mini_h = self._mini_size

        if win is not None:
            try:
                if target:
                    if hasattr(win, "show"):
                        win.show()
                    win.resize(mini_w, mini_h)
                    win.on_top = True
                else:
                    win.on_top = False
                    win.resize(norm_w, norm_h)
                _apply_windows_glass(win)
            except Exception:  # noqa: BLE001
                pass

        with self._lock:
            self._visible = True if target else self._visible
        self._eval_js(
            f"window.jarvisHUD && window.jarvisHUD.setMiniMode({json.dumps(target)});"
        )
        if self._on_toggle_mini_mode is not None:
            try:
                self._on_toggle_mini_mode(target)
            except Exception:  # noqa: BLE001
                pass
        return {"mini_mode": target}

    def toggle_mini_mode(self) -> dict[str, Any]:
        """Toggle between normal HUD and compact floating Mini Overlay."""
        return self.set_mini_mode(not self.is_mini_mode)

    def _on_window_closing(self) -> bool | None:
        """Hide to tray on window close unless quit() was explicitly requested."""
        if self._allow_quit:
            return True
        self.hide()
        return False

    def run(self, on_started: Callable[[], None] | None = None) -> None:
        """Create and launch the PyWebView HUD window (blocks on main thread)."""
        ui_index = resource_path("ui", "index.html")
        if not ui_index.is_file():
            raise FileNotFoundError(f"HUD entry file not found: {ui_index}")

        bridge = HudBridgeApi(self)
        self._window = webview.create_window(
            title="J.A.R.V.I.S. // Tactical AI Interface",
            url=ui_index.as_uri(),
            js_api=bridge,
            width=1160,
            height=710,
            min_size=(360, 110),
            resizable=True,
            frameless=True,
            easy_drag=False,
            transparent=True,
            hidden=self._start_hidden,
            background_color="#000000",
        )
        self._window.events.closing += self._on_window_closing

        def _on_loaded() -> None:
            _apply_windows_glass(self._window)
            self._ready.set()
            if on_started is not None:
                on_started()

        webview.start(_on_loaded, debug=False, icon=self._icon_path)
