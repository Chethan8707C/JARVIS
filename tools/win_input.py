"""Low-level Win32 input, window discovery, process inspection, and CLR UIA/COM bootstrapping."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil

# Windows virtual key codes for media & volume control.
_VK_VOLUME_MUTE = 0xAD

_VK_VOLUME_DOWN = 0xAE

_VK_VOLUME_UP = 0xAF

_VK_MEDIA_NEXT_TRACK = 0xB0

_VK_MEDIA_PREV_TRACK = 0xB1

_VK_MEDIA_STOP = 0xB2

_VK_MEDIA_PLAY_PAUSE = 0xB3

_KEYEVENTF_KEYUP = 0x0002

_INPUT_MOUSE = 0

_INPUT_KEYBOARD = 1

_MOUSEEVENTF_LEFTDOWN = 0x0002

_MOUSEEVENTF_LEFTUP = 0x0004

_MOUSEEVENTF_RIGHTDOWN = 0x0008

_MOUSEEVENTF_RIGHTUP = 0x0010

_MOUSEEVENTF_WHEEL = 0x0800

_KEYEVENTF_UNICODE = 0x0004


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("union", _INPUT_UNION),
    ]


def _press_virtual_key(vk_code: int, repeats: int = 1) -> None:
    """Send a hardware-like virtual key press/release on Windows via SendInput."""
    user32 = ctypes.windll.user32
    extra = ctypes.c_ulong(0)
    for _ in range(repeats):
        down = _INPUT(
            type=_INPUT_KEYBOARD,
            union=_INPUT_UNION(
                ki=_KEYBDINPUT(
                    wVk=vk_code,
                    wScan=0,
                    dwFlags=0,
                    time=0,
                    dwExtraInfo=ctypes.pointer(extra),
                )
            ),
        )
        up = _INPUT(
            type=_INPUT_KEYBOARD,
            union=_INPUT_UNION(
                ki=_KEYBDINPUT(
                    wVk=vk_code,
                    wScan=0,
                    dwFlags=_KEYEVENTF_KEYUP,
                    time=0,
                    dwExtraInfo=ctypes.pointer(extra),
                )
            ),
        )
        inputs = (_INPUT * 2)(down, up)
        user32.SendInput(2, inputs, ctypes.sizeof(_INPUT))
        if repeats > 1:
            time.sleep(0.03)


def _click_screen_point(
    x: int,
    y: int,
    button: str = "left",
    double_click: bool = False,
) -> None:
    """Move cursor to physical screen coordinates (x, y) and perform a mouse click."""
    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        try:
            user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass

    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    is_right = (button or "left").strip().lower() == "right"
    down_flag = _MOUSEEVENTF_RIGHTDOWN if is_right else _MOUSEEVENTF_LEFTDOWN
    up_flag = _MOUSEEVENTF_RIGHTUP if is_right else _MOUSEEVENTF_LEFTUP

    extra = ctypes.c_ulong(0)
    down = _INPUT(
        type=_INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=_MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=0,
                dwFlags=down_flag,
                time=0,
                dwExtraInfo=ctypes.pointer(extra),
            )
        ),
    )
    up = _INPUT(
        type=_INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=_MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=0,
                dwFlags=up_flag,
                time=0,
                dwExtraInfo=ctypes.pointer(extra),
            )
        ),
    )
    clicks = 2 if (double_click and not is_right) else 1
    for idx in range(clicks):
        user32.SendInput(2, (_INPUT * 2)(down, up), ctypes.sizeof(_INPUT))
        if idx == 0 and clicks > 1:
            time.sleep(0.06)


_VK_NAME_MAP: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "windows": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
}
for _fn_idx in range(1, 13):
    _VK_NAME_MAP[f"f{_fn_idx}"] = 0x6F + _fn_idx
for _ch_ord in range(ord("a"), ord("z") + 1):
    _VK_NAME_MAP[chr(_ch_ord)] = ord(chr(_ch_ord).upper())
for _dig_ord in range(ord("0"), ord("9") + 1):
    _VK_NAME_MAP[chr(_dig_ord)] = _dig_ord


def _send_vk_event(vk_code: int, key_up: bool = False) -> None:
    extra = ctypes.c_ulong(0)
    inp = _INPUT(
        type=_INPUT_KEYBOARD,
        union=_INPUT_UNION(
            ki=_KEYBDINPUT(
                wVk=int(vk_code),
                wScan=0,
                dwFlags=_KEYEVENTF_KEYUP if key_up else 0,
                time=0,
                dwExtraInfo=ctypes.pointer(extra),
            )
        ),
    )
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _send_key_combo(keys: list[str]) -> tuple[bool, str]:
    """Press and release a key combination such as ['ctrl', 'l'] or ['enter']."""
    codes: list[int] = []
    for raw in keys:
        tok = (raw or "").strip().lower()
        if not tok:
            continue
        code = _VK_NAME_MAP.get(tok)
        if code is None:
            return False, f"Unsupported key '{raw}'."
        codes.append(code)
    if not codes:
        return False, "No valid keys were provided."

    pressed: list[int] = []
    try:
        for code in codes:
            _send_vk_event(code, key_up=False)
            pressed.append(code)
            time.sleep(0.015)
        time.sleep(0.03)
    finally:
        for code in reversed(pressed):
            _send_vk_event(code, key_up=True)
            time.sleep(0.01)
    return True, "+".join(keys)


def _send_unicode_text(text: str) -> None:
    """Type arbitrary Unicode text into the focused window via Win32 SendInput."""
    user32 = ctypes.windll.user32
    extra = ctypes.c_ulong(0)
    for ch in text:
        if ch == "\n":
            _press_virtual_key(0x0D)
            time.sleep(0.015)
            continue
        if ch == "\t":
            _press_virtual_key(0x09)
            time.sleep(0.015)
            continue
        utf16 = ch.encode("utf-16-le")
        for offset in range(0, len(utf16), 2):
            unit = int.from_bytes(utf16[offset : offset + 2], "little")
            down = _INPUT(
                type=_INPUT_KEYBOARD,
                union=_INPUT_UNION(
                    ki=_KEYBDINPUT(
                        wVk=0,
                        wScan=unit,
                        dwFlags=_KEYEVENTF_UNICODE,
                        time=0,
                        dwExtraInfo=ctypes.pointer(extra),
                    )
                ),
            )
            up = _INPUT(
                type=_INPUT_KEYBOARD,
                union=_INPUT_UNION(
                    ki=_KEYBDINPUT(
                        wVk=0,
                        wScan=unit,
                        dwFlags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP,
                        time=0,
                        dwExtraInfo=ctypes.pointer(extra),
                    )
                ),
            )
            user32.SendInput(2, (_INPUT * 2)(down, up), ctypes.sizeof(_INPUT))
        time.sleep(0.008)


def _mouse_scroll(delta_notches: int, x: int | None = None, y: int | None = None) -> None:
    """Scroll the mouse wheel vertically (+up, -down) at (x, y) or cursor position."""
    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        pass
    if x is not None and y is not None:
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.04)
    wheel_data = ctypes.c_uint32(int(delta_notches) * 120).value
    extra = ctypes.c_ulong(0)
    inp = _INPUT(
        type=_INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=_MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=wheel_data,
                dwFlags=_MOUSEEVENTF_WHEEL,
                time=0,
                dwExtraInfo=ctypes.pointer(extra),
            )
        ),
    )
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _is_process_running(exe_names: tuple[str, ...]) -> bool:
    """Return True if any process matching exe_names (case-insensitive) is running."""
    targets = {name.lower() for name in exe_names}
    for proc in psutil.process_iter(["name"]):
        try:
            pname = (proc.info.get("name") or "").lower()
            if pname in targets:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def _find_window_by_process_or_title(
    process_names: tuple[str, ...],
    title_substr: str = "",
) -> tuple[int, tuple[int, int, int, int]] | None:
    """Return (hwnd, (left, top, right, bottom)) for first visible large window."""
    if sys.platform != "win32":
        return None

    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        pass

    matching_pids: set[int] = set()
    targets = {n.lower() for n in process_names}
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if (proc.info.get("name") or "").lower() in targets:
                matching_pids.add(int(proc.info["pid"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    found: list[tuple[int, tuple[int, int, int, int]]] = []
    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    needle = title_substr.lower().strip()

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

        title_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        title = title_buf.value.lower()

        if pid.value not in matching_pids and (not needle or needle not in title):
            return True

        rect = _RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            width = rect.right - rect.left
            height = rect.bottom - rect.top
            if width >= 400 and height >= 300:
                found.append((int(hwnd), (rect.left, rect.top, rect.right, rect.bottom)))
                return False
        return True

    user32.EnumWindows(enum_proc_type(_callback), 0)
    return found[0] if found else None


def _focus_window(hwnd: int) -> None:
    """Restore and bring a Win32 window to the foreground reliably even across background lock."""
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    if int(user32.GetForegroundWindow() or 0) == int(hwnd):
        return
    try:
        # Windows blocks SetForegroundWindow from background threads unless Alt was tapped or threads attach.
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        kernel32 = ctypes.windll.kernel32
        cur_tid = int(kernel32.GetCurrentThreadId())
        fg_tid = int(user32.GetWindowThreadProcessId(fg_hwnd, None)) if fg_hwnd else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
    except Exception:  # noqa: BLE001
        user32.SetForegroundWindow(hwnd)


def _snapshot_visible_hwnds() -> set[int]:
    """Collect HWNDs of all currently visible non-tiny windows."""
    if sys.platform != "win32":
        return set()
    user32 = ctypes.windll.user32
    hwnds: set[int] = set()
    enum_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    class _RectSnap(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]

    def _cb(hwnd: int, _lp: int) -> bool:
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            rr = _RectSnap()
            if user32.GetWindowRect(hwnd, ctypes.byref(rr)) and (rr.r - rr.l) >= 180 and (rr.b - rr.t) >= 120:
                hwnds.add(int(hwnd))
        return True

    user32.EnumWindows(enum_type(_cb), 0)
    return hwnds


def _snapshot_running_pids() -> set[int]:
    pids: set[int] = set()
    for p in psutil.process_iter(["pid"]):
        try:
            pids.add(int(p.info["pid"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return pids


_DOTNET_LOCK = threading.Lock()

_DOTNET_UIA_STATE: dict[str, Any] = {"checked": False, "ready": False}

_DOTNET_ACT_STATE: dict[str, Any] = {"checked": False, "type": None}


def _ensure_inproc_uia() -> bool:
    """Lazy-load .NET UIAutomationClient via pythonnet once to avoid PowerShell cold starts."""
    if _DOTNET_UIA_STATE["checked"]:
        return bool(_DOTNET_UIA_STATE["ready"])
    with _DOTNET_LOCK:
        if _DOTNET_UIA_STATE["checked"]:
            return bool(_DOTNET_UIA_STATE["ready"])
        _DOTNET_UIA_STATE["checked"] = True
        try:
            import clr  # type: ignore[import-untyped]

            wpf_dir = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\WPF")
            uia_c = wpf_dir / "UIAutomationClient.dll"
            uia_t = wpf_dir / "UIAutomationTypes.dll"
            if uia_c.is_file() and uia_t.is_file():
                clr.AddReference(str(uia_c))
                clr.AddReference(str(uia_t))
            else:
                clr.AddReference("UIAutomationClient")
                clr.AddReference("UIAutomationTypes")
            import System  # noqa: F401
            from System.Windows.Automation import (  # type: ignore[import-untyped]
                AndCondition,
                AutomationElement,
                CacheRequest,
                Condition,
                PropertyCondition,
                TreeScope,
                ValuePattern,
            )

            _DOTNET_UIA_STATE["AutomationElement"] = AutomationElement
            _DOTNET_UIA_STATE["CacheRequest"] = CacheRequest
            _DOTNET_UIA_STATE["PropertyCondition"] = PropertyCondition
            _DOTNET_UIA_STATE["AndCondition"] = AndCondition
            _DOTNET_UIA_STATE["TreeScope"] = TreeScope
            _DOTNET_UIA_STATE["Condition"] = Condition
            _DOTNET_UIA_STATE["ValuePattern"] = ValuePattern
            _DOTNET_UIA_STATE["IntPtr"] = System.IntPtr
            _DOTNET_UIA_STATE["ready"] = True
        except Exception:  # noqa: BLE001
            _DOTNET_UIA_STATE["ready"] = False
        return bool(_DOTNET_UIA_STATE["ready"])


def _ensure_inproc_activator() -> Any:
    """Compile minimal in-memory C# COM ApplicationActivationManager helper once."""
    if _DOTNET_ACT_STATE["checked"]:
        return _DOTNET_ACT_STATE["type"]
    with _DOTNET_LOCK:
        if _DOTNET_ACT_STATE["checked"]:
            return _DOTNET_ACT_STATE["type"]
        _DOTNET_ACT_STATE["checked"] = True
        try:
            import clr  # type: ignore[import-untyped]

            clr.AddReference("Microsoft.CSharp")
            from Microsoft.CSharp import CSharpCodeProvider  # type: ignore[import-untyped]
            from System.CodeDom.Compiler import CompilerParameters  # type: ignore[import-untyped]

            cs_source = """
using System;
using System.Runtime.InteropServices;

public static class JarvisComActivator {
    public enum ActivateOptions { None = 0 }

    [ComImport, Guid("2E941141-7F97-4756-BA1D-9DECDE894A3D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IApplicationActivationManager {
        int ActivateApplication(
            [MarshalAs(UnmanagedType.LPWStr)] string appUserModelId,
            [MarshalAs(UnmanagedType.LPWStr)] string arguments,
            ActivateOptions options,
            out uint processId);
    }

    [ComImport, Guid("45BA127D-10A8-46EA-8AB7-56EA9078943C")]
    public class ApplicationActivationManager {}

    public static int Activate(string aumid) {
        var mgr = (IApplicationActivationManager)(new ApplicationActivationManager());
        uint pid = 0;
        int hr = mgr.ActivateApplication(aumid, null, ActivateOptions.None, out pid);
        if (hr < 0) Marshal.ThrowExceptionForHR(hr);
        return unchecked((int)pid);
    }
}
"""
            cp = CompilerParameters()
            cp.GenerateInMemory = True
            result = CSharpCodeProvider().CompileAssemblyFromSource(cp, cs_source)
            if not result.Errors.HasErrors:
                _DOTNET_ACT_STATE["type"] = result.CompiledAssembly.GetType("JarvisComActivator")
        except Exception:  # noqa: BLE001
            _DOTNET_ACT_STATE["type"] = None
        return _DOTNET_ACT_STATE["type"]


_APP_PROCESS_ALIASES: dict[str, tuple[str, ...]] = {
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "msedge": ("msedge.exe",),
    "brave": ("brave.exe",),
    "firefox": ("firefox.exe",),
    "youtube": ("msedge.exe", "chrome.exe", "brave.exe", "firefox.exe"),
    "whatsapp": ("WhatsApp.exe", "WhatsApp.Root.exe"),
    "spotify": ("Spotify.exe",),
    "vscode": ("Code.exe",),
    "vs code": ("Code.exe",),
    "code": ("Code.exe",),
    "notepad": ("Notepad.exe", "notepad.exe"),
    "calculator": ("CalculatorApp.exe", "calc.exe"),
    "explorer": ("explorer.exe",),
    "file explorer": ("explorer.exe",),
    "settings": ("SystemSettings.exe", "ApplicationFrameHost.exe"),
    "discord": ("Discord.exe",),
    "telegram": ("Telegram.exe",),
    "vlc": ("vlc.exe",),
    "terminal": ("WindowsTerminal.exe",),
    "cmd": ("cmd.exe",),
    "powershell": ("powershell.exe", "pwsh.exe"),
    "riot": ("RiotClientUx.exe", "Riot Client.exe", "RiotClientServices.exe"),
    "riot client": ("RiotClientUx.exe", "Riot Client.exe", "RiotClientServices.exe"),
    "valorant": ("VALORANT-Win64-Shipping.exe", "VALORANT.exe", "RiotClientUx.exe", "Riot Client.exe"),
}


def _get_window_title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetWindowTextW(int(hwnd), buf, 256)
    return buf.value.strip()


def _resolve_target_window(
    app_or_title: str = "",
    wait_up_to: float = 1.5,
) -> tuple[int, str, tuple[int, int, int, int]] | None:
    """Find and focus a non-Jarvis application window matching app_or_title or foreground."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        pass

    query = (app_or_title or "").strip()
    if query:
        key = query.lower()
        procs = _APP_PROCESS_ALIASES.get(key, (f"{key}.exe",))
        deadline = time.monotonic() + max(0.2, wait_up_to)
        while time.monotonic() <= deadline:
            hit = _find_window_by_process_or_title(procs, title_substr=key)
            if hit is not None:
                hwnd, rect = hit
                title = _get_window_title(hwnd)
                if "j.a.r.v.i.s." not in title.lower():
                    _focus_window(hwnd)
                    time.sleep(0.12)
                    return hwnd, (title or query), rect
            time.sleep(0.2)

    fg = int(user32.GetForegroundWindow() or 0)
    if fg:
        fg_title = _get_window_title(fg)
        if "j.a.r.v.i.s." not in fg_title.lower():
            class _R(ctypes.Structure):
                _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]

            r = _R()
            if user32.GetWindowRect(fg, ctypes.byref(r)) and (r.r - r.l) >= 200 and (r.b - r.t) >= 150:
                return fg, fg_title, (r.l, r.t, r.r, r.b)

    # Enumerate top-level visible non-Jarvis windows in Z-order as fallback.
    fallback: list[tuple[int, str, tuple[int, int, int, int]]] = []
    enum_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    class _RectFallback(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]

    def _cb(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        t = _get_window_title(hwnd)
        if not t or "j.a.r.v.i.s." in t.lower() or t.lower() in ("program manager", "windows input experience"):
            return True
        rr = _RectFallback()
        if user32.GetWindowRect(hwnd, ctypes.byref(rr)) and (rr.r - rr.l) >= 300 and (rr.b - rr.t) >= 220:
            fallback.append((int(hwnd), t, (rr.l, rr.t, rr.r, rr.b)))
            return False
        return True

    user32.EnumWindows(enum_type(_cb), 0)
    if fallback:
        hwnd, title, rect = fallback[0]
        _focus_window(hwnd)
        time.sleep(0.1)
        return hwnd, title, rect
    return None
