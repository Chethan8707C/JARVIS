"""System-wide Windows RegisterHotKey manager for J.A.R.V.I.S. (works in full-screen apps/games)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import threading
import time
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP_REBIND = 0x8001

DEFAULT_PTT_HOTKEY = "Ctrl+Alt+J"
DEFAULT_MUTE_HOTKEY = "Ctrl+Alt+M"
DEFAULT_HUD_HOTKEY = "Ctrl+Alt+H"

_MOD_ALIASES: dict[str, int] = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
    "meta": MOD_WIN,
}

_SPECIAL_VKS: dict[str, int] = {
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "backspace": 0x08,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "grave": 0xC0,
    "tilde": 0xC0,
    "`": 0xC0,
    "pause": 0x13,
    "capslock": 0x14,
}
for _fn in range(1, 25):
    _SPECIAL_VKS[f"f{_fn}"] = 0x6F + _fn


def normalize_hotkey_spec(spec: str) -> str:
    """Return canonical display string such as 'Ctrl+Alt+J' or '' if invalid."""
    parsed = parse_hotkey_spec(spec)
    if parsed is None:
        return ""
    mods, vk, key_label = parsed
    parts: list[str] = []
    if mods & MOD_CONTROL:
        parts.append("Ctrl")
    if mods & MOD_ALT:
        parts.append("Alt")
    if mods & MOD_SHIFT:
        parts.append("Shift")
    if mods & MOD_WIN:
        parts.append("Win")
    parts.append(key_label)
    return "+".join(parts)


def parse_hotkey_spec(spec: str) -> tuple[int, int, str] | None:
    """Parse 'Ctrl+Alt+J' into (win32_modifiers, virtual_key_code, canonical_key_label)."""
    raw = (spec or "").strip()
    if not raw:
        return None
    tokens = [t.strip() for t in raw.replace("-", "+").split("+") if t.strip()]
    if not tokens:
        return None

    mods = 0
    vk: int | None = None
    key_label = ""
    for tok in tokens:
        low = tok.lower()
        if low in _MOD_ALIASES:
            mods |= _MOD_ALIASES[low]
            continue
        if vk is not None:
            return None
        if len(low) == 1 and ("a" <= low <= "z" or "0" <= low <= "9"):
            vk = ord(low.upper())
            key_label = low.upper()
        elif low in _SPECIAL_VKS:
            vk = _SPECIAL_VKS[low]
            key_label = "`" if low in ("grave", "tilde", "`") else low.upper()
        else:
            return None

    if vk is None:
        return None
    # Require at least one modifier for a global OS hotkey (except F13-F24).
    if mods == 0 and not (0x7C <= vk <= 0x87):
        return None
    return mods, vk, key_label


class GlobalHotkeyManager:
    """Runs a dedicated Win32 message-loop thread hosting system-wide RegisterHotKey shortcuts."""

    def __init__(
        self,
        on_ptt: Callable[[], None] | None = None,
        on_mute: Callable[[], None] | None = None,
        on_toggle_hud: Callable[[], None] | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self._on_ptt = on_ptt
        self._on_mute = on_mute
        self._on_toggle_hud = on_toggle_hud
        self._on_status = on_status

        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._pending_rebind = False

        self._enabled = True
        self._bindings: dict[str, str] = {
            "ptt": DEFAULT_PTT_HOTKEY,
            "mute": DEFAULT_MUTE_HOTKEY,
            "hud": DEFAULT_HUD_HOTKEY,
        }
        self._active_status: dict[str, dict[str, str | bool]] = {}
        self._id_to_action: dict[int, str] = {}

    def configure(
        self,
        enabled: bool | None = None,
        ptt_hotkey: str | None = None,
        mute_hotkey: str | None = None,
        hud_hotkey: str | None = None,
    ) -> dict[str, object]:
        """Update enabled flag and shortcut bindings, re-registering live Win32 hotkeys cleanly."""
        with self._lock:
            if enabled is not None:
                self._enabled = bool(enabled)
            for slot, val in (("ptt", ptt_hotkey), ("mute", mute_hotkey), ("hud", hud_hotkey)):
                if val is not None:
                    norm = normalize_hotkey_spec(val)
                    if norm:
                        self._bindings[slot] = norm
            tid = self._thread_id
            running = self._thread is not None and self._thread.is_alive()

        if running and tid and sys.platform == "win32":
            self._pending_rebind = True
            try:
                ctypes.windll.user32.PostThreadMessageW(tid, WM_APP_REBIND, 0, 0)
            except Exception:  # noqa: BLE001
                pass
            time_deadline = 0.0
            while self._pending_rebind and time_deadline < 0.8:
                time.sleep(0.02)
                time_deadline += 0.02
        return self.get_info()

    def get_info(self) -> dict[str, object]:
        """Return current hotkey bindings and per-hotkey OS registration status."""
        with self._lock:
            return {
                "enabled": self._enabled,
                "supported": sys.platform == "win32",
                "ptt": self._bindings["ptt"],
                "mute": self._bindings["mute"],
                "hud": self._bindings["hud"],
                "status": dict(self._active_status),
            }

    def start(self) -> dict[str, object]:
        """Start the Win32 hotkey message thread and register configured shortcuts."""
        if sys.platform != "win32":
            with self._lock:
                self._active_status = {
                    k: {"hotkey": v, "registered": False, "error": "Windows only"}
                    for k, v in self._bindings.items()
                }
            return self.get_info()

        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self.get_info()
            self._stop_event.clear()
            self._ready_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="jarvis-hotkeys",
                daemon=True,
            )
            self._thread.start()

        self._ready_event.wait(timeout=2.0)
        return self.get_info()

    def stop(self) -> None:
        """Unregister all Win32 hotkeys and stop the background message thread cleanly."""
        self._stop_event.set()
        with self._lock:
            tid = self._thread_id
            thread = self._thread
        if sys.platform == "win32" and tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:  # noqa: BLE001
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        with self._lock:
            self._thread = None
            self._thread_id = 0

    def dispatch_action(self, action_name: str) -> None:
        """Invoke a registered action callback on a short non-blocking worker thread."""
        cb_map = {
            "ptt": self._on_ptt,
            "mute": self._on_mute,
            "hud": self._on_toggle_hud,
        }
        cb = cb_map.get(action_name)
        if cb is None:
            return
        threading.Thread(
            target=cb,
            name=f"jarvis-hk-{action_name}",
            daemon=True,
        ).start()

    def _register_all(self, user32: Any, k32: Any) -> None:
        self._unregister_all(user32)
        with self._lock:
            enabled = self._enabled
            bindings = dict(self._bindings)

        new_status: dict[str, dict[str, str | bool]] = {}
        new_id_map: dict[int, str] = {}
        slot_ids = {"ptt": 101, "mute": 102, "hud": 103}

        for slot in ("ptt", "mute", "hud"):
            spec = bindings.get(slot, "")
            if not enabled:
                new_status[slot] = {"hotkey": spec, "registered": False, "error": "Disabled"}
                continue
            parsed = parse_hotkey_spec(spec)
            if parsed is None:
                new_status[slot] = {"hotkey": spec, "registered": False, "error": "Invalid shortcut"}
                continue
            mods, vk, canonical = parsed
            hk_id = slot_ids[slot]
            k32.SetLastError(0)
            ok = bool(user32.RegisterHotKey(None, hk_id, mods | MOD_NOREPEAT, vk))
            if not ok:
                # Retry without MOD_NOREPEAT for older drivers/environments
                k32.SetLastError(0)
                ok = bool(user32.RegisterHotKey(None, hk_id, mods, vk))
            err_code = 0 if ok else int(k32.GetLastError())
            if ok:
                new_id_map[hk_id] = slot
                new_status[slot] = {"hotkey": normalize_hotkey_spec(spec), "registered": True, "error": ""}
            else:
                reason = "Already in use by another app" if err_code == 1409 else f"Win32 error {err_code}"
                new_status[slot] = {"hotkey": normalize_hotkey_spec(spec), "registered": False, "error": reason}
                if self._on_status is not None and slot in ("ptt", "mute"):
                    self._on_status(f"Global hotkey {canonical} ({slot}) unavailable: {reason}.")

        with self._lock:
            self._id_to_action = new_id_map
            self._active_status = new_status

    def _unregister_all(self, user32: Any) -> None:
        with self._lock:
            ids = list(self._id_to_action.keys())
            self._id_to_action.clear()
        for hk_id in ids:
            try:
                user32.UnregisterHotKey(None, hk_id)
            except Exception:  # noqa: BLE001
                pass

    def _run_loop(self) -> None:
        user32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        msg = wintypes.MSG()
        # Force creation of a Win32 message queue on this thread before marking ready.
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        with self._lock:
            self._thread_id = int(k32.GetCurrentThreadId())

        self._register_all(user32, k32)
        self._ready_event.set()

        try:
            while not self._stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_APP_REBIND:
                    self._register_all(user32, k32)
                    self._pending_rebind = False
                    continue
                if msg.message == WM_HOTKEY:
                    hk_id = int(msg.wParam)
                    with self._lock:
                        action = self._id_to_action.get(hk_id, "")
                    if action:
                        self.dispatch_action(action)
        finally:
            self._pending_rebind = False
            self._unregister_all(user32)
            with self._lock:
                self._thread_id = 0
