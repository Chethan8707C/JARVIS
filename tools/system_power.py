"""Windows power throttling, Stay-Awake manager, system controls, telemetry, timers, and notes."""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import psutil

psutil.cpu_percent(interval=None)

from app_paths import data_path
from routines_store import (
    list_scheduled_alarms,
    remove_or_cancel_alarm,
    set_alarm_callbacks,
    start_alarm_scheduler,
    stop_alarm_scheduler,
)

from . import win_input as _win
from . import safety_vision as _safety

_ES_SYSTEM_REQUIRED = 0x00000001

_ES_DISPLAY_REQUIRED = 0x00000002

_ES_AWAYMODE_REQUIRED = 0x00000040

_ES_CONTINUOUS = 0x80000000

_POWER_REQUEST_DISPLAY_REQUIRED = 0

_POWER_REQUEST_SYSTEM_REQUIRED = 1

_POWER_REQUEST_EXECUTION_REQUIRED = 3


class _REASON_CONTEXT(ctypes.Structure):
    _fields_ = [
        ("Version", ctypes.c_ulong),
        ("Flags", ctypes.c_ulong),
        ("SimpleReasonString", wintypes.LPWSTR),
    ]


class _PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
    _fields_ = [
        ("Version", ctypes.c_ulong),
        ("ControlMask", ctypes.c_ulong),
        ("StateMask", ctypes.c_ulong),
    ]


_KEEP_AWAKE_PREFS_PATH = data_path("jarvis_prefs.json")


def disable_process_power_throttling() -> None:
    """Prevent Windows 11 EcoQoS from throttling Jarvis when the HUD is hidden in the tray."""
    if sys.platform != "win32":
        return
    try:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        proc_handle = k32.GetCurrentProcess()
        k32.SetPriorityClass(proc_handle, 0x00000020)  # NORMAL_PRIORITY_CLASS
        k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        k32.SetProcessInformation.restype = wintypes.BOOL
        state = _PROCESS_POWER_THROTTLING_STATE(1, 0x1, 0x0)  # Version=1, Control=ExecutionSpeed, State=Off
        k32.SetProcessInformation(proc_handle, 4, ctypes.byref(state), ctypes.sizeof(state))
    except Exception:  # noqa: BLE001
        pass


def _read_sleep_prefs() -> dict[str, Any]:
    try:
        if _KEEP_AWAKE_PREFS_PATH.is_file():
            loaded = json.loads(_KEEP_AWAKE_PREFS_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
    except Exception:  # noqa: BLE001
        pass
    return {}


def _write_sleep_prefs(data: dict[str, Any]) -> None:
    try:
        _KEEP_AWAKE_PREFS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _get_current_standby_minutes() -> tuple[int, int] | None:
    if sys.platform != "win32":
        return None
    try:
        res = subprocess.run(
            ["powercfg", "/q", "SCHEME_CURRENT", "SUB_SLEEP", "STANDBYIDLE"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if res.returncode != 0:
            return None
        ac_m = re.search(r"Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)", res.stdout)
        dc_m = re.search(r"Current DC Power Setting Index:\s*0x([0-9a-fA-F]+)", res.stdout)
        ac_sec = int(ac_m.group(1), 16) if ac_m else 300
        dc_sec = int(dc_m.group(1), 16) if dc_m else 180
        ac_min = 0 if ac_sec == 0 else max(1, round(ac_sec / 60))
        dc_min = 0 if dc_sec == 0 else max(1, round(dc_sec / 60))
        return ac_min, dc_min
    except Exception:  # noqa: BLE001
        return None


def _set_standby_minutes(ac_min: int, dc_min: int) -> None:
    if sys.platform != "win32":
        return
    try:
        subprocess.run(
            ["powercfg", "/x", "standby-timeout-ac", str(max(0, int(ac_min)))],
            capture_output=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        subprocess.run(
            ["powercfg", "/x", "standby-timeout-dc", str(max(0, int(dc_min)))],
            capture_output=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception:  # noqa: BLE001
        pass


def restore_stale_sleep_timeouts() -> None:
    """Restore saved AC/DC standby timeouts if an earlier Stay-Awake session exited uncleanly."""
    if sys.platform != "win32" or _KEEP_AWAKE.is_active:
        return
    prefs = _read_sleep_prefs()
    if "sleep_restore_ac" in prefs or "sleep_restore_dc" in prefs:
        ac = int(prefs.pop("sleep_restore_ac", 5))
        dc = int(prefs.pop("sleep_restore_dc", 3))
        _set_standby_minutes(ac, dc)
        _write_sleep_prefs(prefs)


def get_telemetry_snapshot() -> dict[str, Any]:
    """Return a non-blocking snapshot of CPU, RAM, and battery metrics for the HUD."""
    cpu_pct = round(psutil.cpu_percent(interval=None), 1)
    mem = psutil.virtual_memory()
    used_gb = round(mem.used / (1024 ** 3), 2)
    total_gb = round(mem.total / (1024 ** 3), 2)
    ram_pct = round(mem.percent, 1)

    battery = psutil.sensors_battery()
    if battery is not None:
        battery_pct: float | None = round(battery.percent, 1)
        battery_plugged: bool | None = bool(battery.power_plugged)
    else:
        battery_pct = None
        battery_plugged = None

    return {
        "cpu_percent": cpu_pct,
        "ram_percent": ram_pct,
        "ram_used_gb": used_gb,
        "ram_total_gb": total_gb,
        "battery_percent": battery_pct,
        "battery_plugged": battery_plugged,
    }


def get_system_diagnostics() -> str:
    """Return current Windows CPU usage, RAM consumption, and battery status."""
    cpu_pct = psutil.cpu_percent(interval=0.35)
    mem = psutil.virtual_memory()
    used_gb = mem.used / (1024 ** 3)
    total_gb = mem.total / (1024 ** 3)

    battery = psutil.sensors_battery()
    if battery is None:
        battery_info = "AC power (no battery detected)"
    else:
        plug_state = "charging / plugged in" if battery.power_plugged else "discharging on battery"
        battery_info = f"{battery.percent:.0f}% ({plug_state})"

    return (
        f"CPU load: {cpu_pct:.1f}%. "
        f"Memory usage: {used_gb:.2f} GB of {total_gb:.2f} GB ({mem.percent:.1f}%). "
        f"Power status: {battery_info}."
    )


def get_current_datetime() -> str:
    """Return the current formatted date, day of the week, and local time."""
    now = datetime.now()
    return now.strftime("%A, %B %d, %Y at %I:%M:%S %p")


def control_volume(action: str) -> str:
    """Adjust or mute Windows system master volume.

    Valid actions: 'up', 'down', or 'mute'.
    """
    if sys.platform != "win32":
        return "System volume control is only supported on Windows."

    normalized = action.strip().lower()
    action_map = {
        "up": ("up", _win._VK_VOLUME_UP, 5),
        "increase": ("up", _win._VK_VOLUME_UP, 5),
        "raise": ("up", _win._VK_VOLUME_UP, 5),
        "louder": ("up", _win._VK_VOLUME_UP, 5),
        "down": ("down", _win._VK_VOLUME_DOWN, 5),
        "decrease": ("down", _win._VK_VOLUME_DOWN, 5),
        "lower": ("down", _win._VK_VOLUME_DOWN, 5),
        "quieter": ("down", _win._VK_VOLUME_DOWN, 5),
        "mute": ("mute", _win._VK_VOLUME_MUTE, 1),
        "unmute": ("mute", _win._VK_VOLUME_MUTE, 1),
        "toggle mute": ("mute", _win._VK_VOLUME_MUTE, 1),
    }

    mapped = action_map.get(normalized)
    if mapped is None:
        return (
            f"Unknown volume action '{action}'. "
            "Supported actions are 'up', 'down', and 'mute'."
        )

    canonical, vk_code, taps = mapped
    try:
        _win._press_virtual_key(vk_code, repeats=taps)
        if canonical == "mute":
            return "Toggled system audio mute."
        return f"Adjusted system volume {canonical}."
    except OSError as exc:
        return f"Could not adjust system volume: {exc}"


def control_power(action: str = "shutdown", delay_seconds: int = 5) -> str:
    """Control Windows laptop power state.

    Valid actions: 'shutdown', 'restart', 'sleep', 'lock', or 'cancel' (aborts a
    pending shutdown/restart).
    """
    if sys.platform != "win32":
        return "System power control is only supported on Windows."

    norm = action.strip().lower()
    delay = max(1, min(60, int(delay_seconds)))

    if norm in ("shutdown", "shut down", "power off", "turn off", "poweroff", "turnoff"):
        guarded = _safety._maybe_defer_sensitive_action(
            "power_shutdown",
            "Shut down this laptop?",
            lambda: control_power(action=norm, delay_seconds=delay),
        )
        if guarded is not None:
            return guarded
        res = subprocess.run(
            ["shutdown", "/s", "/t", str(delay)],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            return f"Shutting down the laptop in {delay} seconds."
        err = (res.stderr or res.stdout or "").strip()
        if "1190" in err or "already" in err.lower():
            return "A system shutdown is already scheduled."
        return f"Failed to schedule shutdown: {err or res.returncode}"

    if norm in ("restart", "reboot"):
        guarded = _safety._maybe_defer_sensitive_action(
            "power_restart",
            "Restart this laptop?",
            lambda: control_power(action=norm, delay_seconds=delay),
        )
        if guarded is not None:
            return guarded
        res = subprocess.run(
            ["shutdown", "/r", "/t", str(delay)],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            return f"Restarting the laptop in {delay} seconds."
        err = (res.stderr or res.stdout or "").strip()
        return f"Failed to schedule restart: {err or res.returncode}"

    if norm in ("cancel", "abort", "stop shutdown"):
        res = subprocess.run(
            ["shutdown", "/a"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            return "Cancelled the scheduled shutdown."
        return "No active shutdown was scheduled to cancel."

    if norm in ("sleep", "suspend", "hibernate"):
        guarded = _safety._maybe_defer_sensitive_action(
            "power_sleep",
            f"Put this laptop to {norm} now?",
            lambda: control_power(action=norm, delay_seconds=delay),
        )
        if guarded is not None:
            return guarded

        def _do_sleep() -> None:
            subprocess.Popen(
                ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
                creationflags=subprocess.CREATE_NO_WINDOW,
            )

        threading.Timer(min(delay, 3), _do_sleep).start()
        return "Putting the laptop to sleep now."

    if norm in ("lock", "lock screen"):
        try:
            ctypes.windll.user32.LockWorkStation()
            return "Locked the workstation."
        except OSError as exc:
            return f"Could not lock workstation: {exc}"

    return (
        f"Unknown power action '{action}'. "
        "Supported actions are 'shutdown', 'restart', 'sleep', 'lock', and 'cancel'."
    )


class _KeepAwakeManager:
    """Persistent thread holding Windows kernel power requests & Modern Standby locks so tasks never sleep or auto-shutdown."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._keep_screen_on = False
        self._expires_at: float | None = None
        self._stop_event = threading.Event()
        self._wakeup_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._on_change: Callable[[bool], None] | None = None
        self._power_handle: Any = None
        self._saved_ac_min: int | None = None
        self._saved_dc_min: int | None = None

    def set_listener(self, callback: Callable[[bool], None] | None) -> None:
        self._on_change = callback

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._active

    def _notify(self, state: bool) -> None:
        if self._on_change is not None:
            try:
                self._on_change(state)
            except Exception:  # noqa: BLE001
                pass

    def _ensure_thread_locked(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._worker_loop,
                name="jarvis-keep-awake",
                daemon=True,
            )
            self._thread.start()

    def _backup_and_disable_idle_sleep(self) -> None:
        if sys.platform != "win32":
            return
        if self._saved_ac_min is None:
            current = _get_current_standby_minutes()
            if current is not None:
                self._saved_ac_min, self._saved_dc_min = current
                prefs = _read_sleep_prefs()
                if "sleep_restore_ac" not in prefs:
                    prefs["sleep_restore_ac"] = self._saved_ac_min
                    prefs["sleep_restore_dc"] = self._saved_dc_min
                    _write_sleep_prefs(prefs)
        _set_standby_minutes(0, 0)

    def _restore_idle_sleep(self) -> None:
        if sys.platform != "win32":
            return
        prefs = _read_sleep_prefs()
        ac = self._saved_ac_min
        dc = self._saved_dc_min
        if ac is None and "sleep_restore_ac" in prefs:
            ac = int(prefs["sleep_restore_ac"])
        if dc is None and "sleep_restore_dc" in prefs:
            dc = int(prefs["sleep_restore_dc"])
        self._saved_ac_min = None
        self._saved_dc_min = None
        if ac is not None or dc is not None:
            _set_standby_minutes(ac if ac is not None else 5, dc if dc is not None else 3)
        if "sleep_restore_ac" in prefs or "sleep_restore_dc" in prefs:
            prefs.pop("sleep_restore_ac", None)
            prefs.pop("sleep_restore_dc", None)
            _write_sleep_prefs(prefs)

    def _apply_power_state(self, active: bool, keep_screen_on: bool) -> None:
        if sys.platform != "win32":
            return
        disable_process_power_throttling()
        k32 = ctypes.windll.kernel32
        if active:
            flags = _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED | _ES_AWAYMODE_REQUIRED
            if keep_screen_on:
                flags |= _ES_DISPLAY_REQUIRED
            k32.SetThreadExecutionState(flags)

            try:
                if self._power_handle is None:
                    k32.PowerCreateRequest.argtypes = [ctypes.POINTER(_REASON_CONTEXT)]
                    k32.PowerCreateRequest.restype = wintypes.HANDLE
                    k32.PowerSetRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
                    k32.PowerSetRequest.restype = wintypes.BOOL
                    k32.PowerClearRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
                    k32.PowerClearRequest.restype = wintypes.BOOL
                    ctx = _REASON_CONTEXT(
                        0,
                        1,
                        "J.A.R.V.I.S. keeping laptop awake for running tasks",
                    )
                    handle = k32.PowerCreateRequest(ctypes.byref(ctx))
                    if handle and handle != wintypes.HANDLE(-1).value:
                        self._power_handle = handle
                if self._power_handle is not None:
                    k32.PowerSetRequest(self._power_handle, _POWER_REQUEST_SYSTEM_REQUIRED)
                    k32.PowerSetRequest(self._power_handle, _POWER_REQUEST_EXECUTION_REQUIRED)
                    if keep_screen_on:
                        k32.PowerSetRequest(self._power_handle, _POWER_REQUEST_DISPLAY_REQUIRED)
                    else:
                        k32.PowerClearRequest(self._power_handle, _POWER_REQUEST_DISPLAY_REQUIRED)
            except Exception:  # noqa: BLE001
                pass
        else:
            k32.SetThreadExecutionState(_ES_CONTINUOUS)
            if self._power_handle is not None:
                try:
                    for req_type in (
                        _POWER_REQUEST_DISPLAY_REQUIRED,
                        _POWER_REQUEST_EXECUTION_REQUIRED,
                        _POWER_REQUEST_SYSTEM_REQUIRED,
                    ):
                        k32.PowerClearRequest(self._power_handle, req_type)
                    k32.CloseHandle(self._power_handle)
                except Exception:  # noqa: BLE001
                    pass
                self._power_handle = None

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            expired = False
            with self._lock:
                active = self._active
                keep_screen = self._keep_screen_on
                expires_at = self._expires_at
                if active and expires_at is not None and time.monotonic() >= expires_at:
                    self._active = False
                    self._expires_at = None
                    active = False
                    expired = True

            self._apply_power_state(active, keep_screen)
            if expired:
                self._restore_idle_sleep()
                self._notify(False)

            wait_sec = 25.0 if active else 3600.0
            self._wakeup_event.wait(timeout=wait_sec)
            self._wakeup_event.clear()

        self._apply_power_state(False, False)
        self._restore_idle_sleep()

    def enable(self, duration_minutes: int = 0, keep_screen_on: bool = False) -> str:
        # Cancel any pending scheduled Windows shutdown cleanly first.
        if sys.platform == "win32":
            try:
                subprocess.run(
                    ["shutdown", "/a"],
                    capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except Exception:  # noqa: BLE001
                pass
            disable_process_power_throttling()

        with self._lock:
            self._active = True
            self._keep_screen_on = bool(keep_screen_on)
            self._expires_at = (
                time.monotonic() + max(1, int(duration_minutes)) * 60
                if duration_minutes and int(duration_minutes) > 0
                else None
            )
            self._backup_and_disable_idle_sleep()
            self._ensure_thread_locked()
            self._wakeup_event.set()
        self._notify(True)

        if duration_minutes and int(duration_minutes) > 0:
            return (
                f"Stay-Awake mode is ON for {int(duration_minutes)} minutes. "
                "Your laptop will not sleep or shut down while your tasks run."
            )
        return "Stay-Awake mode is ON. Your laptop will stay awake and keep running tasks even when hidden in the tray."

    def disable(self) -> str:
        with self._lock:
            was_active = self._active
            self._active = False
            self._expires_at = None
            self._restore_idle_sleep()
            self._wakeup_event.set()
        self._notify(False)
        if was_active:
            return "Stay-Awake mode is OFF. Normal laptop sleep and power rules are restored."
        return "Stay-Awake mode was already off."

    def status(self) -> str:
        with self._lock:
            if not self._active:
                return "Stay-Awake mode is currently OFF."
            if self._expires_at is None:
                return "Stay-Awake mode is ON indefinitely so your tasks will not be interrupted."
            rem_mins = max(1, int((self._expires_at - time.monotonic()) / 60.0 + 0.5))
            return f"Stay-Awake mode is ON with about {rem_mins} minutes remaining."

    def shutdown(self) -> None:
        with self._lock:
            self._active = False
            self._expires_at = None
            self._stop_event.set()
            self._wakeup_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)


_KEEP_AWAKE = _KeepAwakeManager()
atexit.register(_KEEP_AWAKE.shutdown)

_TIMER_LOCK = threading.Lock()

_ACTIVE_TIMERS: list[dict[str, Any]] = []

_TIMER_SEQ = 0

_TIMER_ALERT_CALLBACK: Callable[[str], None] | None = None

_TIMER_LIST_CALLBACK: Callable[[list[dict[str, Any]]], None] | None = None

_NOTES_CHANGE_CALLBACK: Callable[[str], None] | None = None


def set_keep_awake_listener(callback: Callable[[bool], None] | None) -> None:
    """Register callback notified whenever Stay-Awake state changes."""
    _KEEP_AWAKE.set_listener(callback)


def is_keep_awake_active() -> bool:
    """Return True while laptop Stay-Awake lock is enabled."""
    return _KEEP_AWAKE.is_active


def _notify_timers_changed() -> None:
    cb = _TIMER_LIST_CALLBACK
    if cb is not None:
        try:
            cb(list_active_timers())
        except Exception:  # noqa: BLE001
            pass


def _notify_notes_changed() -> None:
    cb = _NOTES_CHANGE_CALLBACK
    if cb is not None:
        try:
            cb(get_notes_text())
        except Exception:  # noqa: BLE001
            pass


def set_timer_list_listener(callback: Callable[[list[dict[str, Any]]], None] | None) -> None:
    """Register callback notified whenever active timers change."""
    global _TIMER_LIST_CALLBACK
    _TIMER_LIST_CALLBACK = callback


def set_notes_change_listener(callback: Callable[[str], None] | None) -> None:
    """Register callback notified whenever notes change."""
    global _NOTES_CHANGE_CALLBACK
    _NOTES_CHANGE_CALLBACK = callback


def list_active_timers() -> list[dict[str, Any]]:
    """Return active countdown timers and scheduled wall-clock alarms sorted by remaining time."""
    now = time.monotonic()
    with _TIMER_LOCK:
        active: list[dict[str, Any]] = [
            {
                "id": item["id"],
                "label": item["label"],
                "remaining_seconds": max(0, int(round(item["fire_at"] - now))),
                "kind": "timer",
            }
            for item in _ACTIVE_TIMERS
            if item["fire_at"] > now - 0.5
        ]
    active.extend(list_scheduled_alarms())
    active.sort(key=lambda t: t["remaining_seconds"])
    return active


def cancel_active_timer(timer_id: str = "all") -> str:
    """Cancel one active countdown timer or alarm by id, or 'all'."""
    target = (timer_id or "all").strip()
    cancelled = 0
    with _TIMER_LOCK:
        kept: list[dict[str, Any]] = []
        for item in _ACTIVE_TIMERS:
            if target.lower() in ("all", "*") or item["id"] == target:
                try:
                    item["timer"].cancel()
                except Exception:  # noqa: BLE001
                    pass
                cancelled += 1
            else:
                kept.append(item)
        _ACTIVE_TIMERS[:] = kept

    if target.lower() in ("all", "*") or target.lower().startswith("al_"):
        alarm_count, _ = remove_or_cancel_alarm(target)
        cancelled += alarm_count

    _notify_timers_changed()
    if cancelled <= 0:
        return "No matching active timers or alarms found."
    return f"Cancelled {cancelled} timer/alarm(s)."


def cleanup_keep_awake() -> None:
    """Release Windows Stay-Awake locks, timers, and alarm scheduler cleanly on exit."""
    _KEEP_AWAKE.shutdown()
    stop_alarm_scheduler()
    with _TIMER_LOCK:
        for item in _ACTIVE_TIMERS:
            try:
                item["timer"].cancel()
            except Exception:  # noqa: BLE001
                pass
        _ACTIVE_TIMERS.clear()


def _on_wall_clock_alarm_fire(alarm: dict[str, Any]) -> None:
    _notify_timers_changed()
    if _TIMER_ALERT_CALLBACK is not None:
        disp = str(alarm.get("time_display") or alarm.get("time_24h") or "")
        lbl = str(alarm.get("label") or "Alarm")
        _TIMER_ALERT_CALLBACK(f"Alarm ({disp}): {lbl}")


def set_timer_alert_listener(callback: Callable[[str], None] | None) -> None:
    """Register callback invoked when a countdown reminder or clock alarm completes."""
    global _TIMER_ALERT_CALLBACK
    _TIMER_ALERT_CALLBACK = callback
    if callback is not None:
        start_alarm_scheduler(
            on_fire=_on_wall_clock_alarm_fire,
            on_changed=_notify_timers_changed,
        )
    else:
        set_alarm_callbacks(on_fire=None, on_changed=_notify_timers_changed)


def control_keep_awake(
    action: str = "on",
    duration_minutes: int = 0,
    keep_screen_on: bool = False,
) -> str:
    """Prevent Windows from sleeping, hibernating, or shutting down while background tasks run.

    Args:
        action: 'on' (enable stay awake), 'off' (restore normal sleep), 'status', or 'toggle'.
        duration_minutes: Optional auto-off duration in minutes (0 means stay awake until turned off).
        keep_screen_on: Also keep display lit when True (default False lets screen dim while tasks keep running).
    """
    norm = (action or "on").strip().lower()
    if norm in ("on", "enable", "start", "awake", "keep_awake"):
        return _KEEP_AWAKE.enable(duration_minutes=duration_minutes, keep_screen_on=keep_screen_on)
    if norm in ("off", "disable", "stop", "normal"):
        return _KEEP_AWAKE.disable()
    if norm == "toggle":
        if _KEEP_AWAKE.is_active:
            return _KEEP_AWAKE.disable()
        return _KEEP_AWAKE.enable(duration_minutes=duration_minutes, keep_screen_on=keep_screen_on)
    if norm == "status":
        return _KEEP_AWAKE.status()
    return "Use action 'on', 'off', 'toggle', or 'status' for Stay-Awake mode."


def control_media(action: str) -> str:
    """Control active music or video playback: 'play', 'pause', 'resume', 'next', 'previous', or 'stop'."""
    if sys.platform != "win32":
        return "Media controls are only supported on Windows."
    norm = (action or "").strip().lower()
    vk_map = {
        "play": _win._VK_MEDIA_PLAY_PAUSE,
        "pause": _win._VK_MEDIA_PLAY_PAUSE,
        "resume": _win._VK_MEDIA_PLAY_PAUSE,
        "play_pause": _win._VK_MEDIA_PLAY_PAUSE,
        "toggle": _win._VK_MEDIA_PLAY_PAUSE,
        "next": _win._VK_MEDIA_NEXT_TRACK,
        "skip": _win._VK_MEDIA_NEXT_TRACK,
        "previous": _win._VK_MEDIA_PREV_TRACK,
        "prev": _win._VK_MEDIA_PREV_TRACK,
        "back": _win._VK_MEDIA_PREV_TRACK,
        "stop": _win._VK_MEDIA_STOP,
    }
    vk = vk_map.get(norm)
    if vk is None:
        return "Supported media actions are play, pause, next, previous, and stop."
    try:
        _win._press_virtual_key(vk, repeats=1)
        return f"Done, triggered media {norm}."
    except OSError as exc:
        return f"Couldn't control media playback: {exc}"


def control_brightness(action: str = "up", level: int = -1) -> str:
    """Adjust laptop screen brightness ('up', 'down', or 'set' with 0-100 level)."""
    if sys.platform != "win32":
        return "Screen brightness control is only supported on Windows."
    norm = (action or "set").strip().lower()
    if level >= 0 and norm in ("set", "to", ""):
        target_expr = str(max(10, min(100, int(level))))
    elif norm in ("up", "increase", "brighter", "higher"):
        target_expr = "[Math]::Min(100, $cur + 20)"
    elif norm in ("down", "decrease", "dim", "lower"):
        target_expr = "[Math]::Max(10, $cur - 20)"
    elif norm in ("max", "full"):
        target_expr = "100"
    elif norm in ("min", "low"):
        target_expr = "15"
    else:
        target_expr = str(max(10, min(100, int(level)))) if level >= 0 else "$cur"

    ps = (
        "$cur = (Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness | Select-Object -First 1 -ExpandProperty CurrentBrightness); "
        f"$next = {target_expr}; "
        "(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1).WmiSetBrightness(1, $next); "
        "Write-Output $next"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        timeout=6,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if res.returncode == 0 and res.stdout.strip():
        return f"Screen brightness set to {res.stdout.strip()}%."
    return "Couldn't change screen brightness on this display."


def set_timer_or_reminder(minutes: float, message: str = "Time's up!") -> str:
    """Set a quick countdown timer or reminder for a given number of minutes."""
    global _TIMER_SEQ
    mins = max(0.05, min(720.0, float(minutes)))
    seconds = mins * 60.0
    label = (message or "Time's up!").strip()

    with _TIMER_LOCK:
        _TIMER_SEQ += 1
        tid = f"tm_{int(time.time() * 1000)}_{_TIMER_SEQ}"

        def _fire() -> None:
            with _TIMER_LOCK:
                _ACTIVE_TIMERS[:] = [item for item in _ACTIVE_TIMERS if item["id"] != tid]
            _notify_timers_changed()
            if _TIMER_ALERT_CALLBACK is not None:
                _TIMER_ALERT_CALLBACK(label)

        timer = threading.Timer(seconds, _fire)
        timer.daemon = True
        _ACTIVE_TIMERS.append(
            {
                "id": tid,
                "label": label,
                "fire_at": time.monotonic() + seconds,
                "timer": timer,
            }
        )
        timer.start()

    _notify_timers_changed()
    if mins < 1.0:
        return f"Got it, set a {int(round(seconds))}-second timer for: {label}"
    if float(int(mins)) == mins:
        return f"Got it, set a {int(mins)}-minute reminder for: {label}"
    return f"Got it, set a {mins:.1f}-minute reminder for: {label}"


def take_screenshot() -> str:
    """Take a screenshot of the laptop screen and save it to Pictures/Screenshots."""
    try:
        from PIL import ImageGrab

        out_dir = Path.home() / "Pictures" / "Screenshots"
        out_dir.mkdir(parents=True, exist_ok=True)
        fname = f"jarvis_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        out_path = out_dir / fname
        try:
            img = ImageGrab.grab(all_screens=True)
        except OSError:
            img = ImageGrab.grab()
        img.save(out_path)
        return f"Saved screenshot as {fname} in your Screenshots folder."
    except Exception as exc:  # noqa: BLE001
        return f"Couldn't save a screenshot right now: {exc}"


def _notes_file_path() -> Path:
    return Path.home() / "Documents" / "jarvis_notes.txt"


def get_notes_text() -> str:
    """Return full contents of Documents/jarvis_notes.txt cleanly."""
    path = _notes_file_path()
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def save_notes_text(content: str, mode: str = "replace") -> str:
    """Save or merge notes in Documents/jarvis_notes.txt cleanly (used by HUD editor & LAN sync)."""
    path = _notes_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    incoming_lines = [ln.strip() for ln in (content or "").splitlines() if ln.strip()]
    if (mode or "replace").strip().lower() == "merge":
        existing_lines = [ln.strip() for ln in get_notes_text().splitlines() if ln.strip()]
        seen = {ln.lower() for ln in existing_lines}
        for ln in incoming_lines:
            if ln.lower() not in seen:
                seen.add(ln.lower())
                existing_lines.append(ln)
        final_text = "\n".join(existing_lines) + ("\n" if existing_lines else "")
    else:
        final_text = (content or "").rstrip() + ("\n" if (content or "").strip() else "")

    if not final_text.strip():
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass
        _notify_notes_changed()
        return ""

    path.write_text(final_text, encoding="utf-8")
    _notify_notes_changed()
    return final_text


def manage_notes(action: str = "add", note: str = "") -> str:
    """Save, read, or clear quick personal notes stored in Documents/jarvis_notes.txt.

    Valid actions: 'add', 'read' (or 'list'), 'clear'.
    """
    notes_path = _notes_file_path()
    norm = (action or "add").strip().lower()
    if norm in ("add", "save", "write"):
        cleaned = (note or "").strip()
        if not cleaned:
            return "What would you like me to note down?"
        notes_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%d %b %I:%M %p")
        with notes_path.open("a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {cleaned}\n")
        _notify_notes_changed()
        return f"Noted that down: {cleaned}"
    if norm in ("read", "list", "show", "get"):
        if not notes_path.is_file():
            return "You don't have any saved notes yet."
        lines = [ln.strip() for ln in notes_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not lines:
            return "Your notes list is empty."
        recent = lines[-8:]
        return "Here are your recent notes: " + "; ".join(recent)
    if norm in ("clear", "delete", "empty"):
        if notes_path.is_file():
            notes_path.unlink()
        _notify_notes_changed()
        return "Cleared all your saved notes."
    return "Use 'add', 'read', or 'clear' for notes."


def get_running_tasks() -> str:
    """Summarize active user apps and busiest running tasks on the laptop cleanly."""
    totals: dict[str, float] = {}
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            name = str(proc.info.get("name") or "")
            if not name:
                continue
            low = name.lower()
            if low in ("system idle process", "system", "registry", "memory compression", "svchost.exe"):
                continue
            mem_mb = float(proc.info["memory_info"].rss) / (1024 * 1024)
            totals[name] = totals.get(name, 0.0) + mem_mb
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    top = sorted(totals.items(), key=lambda item: item[1], reverse=True)[:7]
    if not top:
        return "Nothing heavy appears to be running right now."
    summary = ", ".join(f"{name.removesuffix('.exe')} ({int(mb)} MB)" for name, mb in top)
    awake_note = " Stay-Awake lock is ON." if _KEEP_AWAKE.is_active else ""
    return f"Top running tasks right now: {summary}.{awake_note}"
