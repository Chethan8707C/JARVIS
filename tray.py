"""System tray icon, Arc Reactor .ico generator, Windows shortcuts, and auto-start."""

from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any, Callable

from PIL import Image, ImageDraw
import pystray

from app_paths import IS_FROZEN, data_path, resource_path

APP_DIR = Path(__file__).resolve().parent
ASSETS_DIR = resource_path("assets")
ICON_PATH = ASSETS_DIR / "jarvis.ico"
AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "JARVIS_Assistant"

_STATE_COLORS: dict[str, tuple[int, int, int]] = {
    "STANDBY": (0, 240, 255),
    "LISTENING": (80, 255, 255),
    "THINKING": (255, 174, 0),
    "SPEAKING": (130, 250, 255),
}


def create_arc_reactor_image(size: int = 64, state: str = "STANDBY") -> Image.Image:
    """Render an anti-aliased Arc Reactor icon image for tray and Windows shortcuts."""
    scale = 4
    canvas_size = size * scale
    cx = cy = canvas_size / 2.0
    rgb = _STATE_COLORS.get(state.upper(), _STATE_COLORS["STANDBY"])
    r, g, b = rgb

    img = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark circular housing
    pad = int(2 * scale)
    draw.ellipse(
        (pad, pad, canvas_size - pad, canvas_size - pad),
        fill=(5, 10, 20, 255),
        outline=(r, g, b, 220),
        width=max(2, int(2.5 * scale)),
    )

    # Soft outer glow ring
    ring1_r = canvas_size * 0.37
    draw.ellipse(
        (cx - ring1_r, cy - ring1_r, cx + ring1_r, cy + ring1_r),
        outline=(r, g, b, 190),
        width=max(2, int(2.2 * scale)),
    )

    # Segmented turbine notches
    ring2_r = canvas_size * 0.28
    seg_w = max(2, int(3.0 * scale))
    for idx in range(8):
        start_deg = idx * 45 + 6
        end_deg = start_deg + 30
        draw.arc(
            (cx - ring2_r, cy - ring2_r, cx + ring2_r, cy + ring2_r),
            start=start_deg,
            end=end_deg,
            fill=(r, g, b, 240),
            width=seg_w,
        )

    # Inner glowing core
    core_r = canvas_size * 0.16
    draw.ellipse(
        (cx - core_r, cy - core_r, cx + core_r, cy + core_r),
        fill=(min(255, r + 90), min(255, g + 90), min(255, b + 90), 235),
        outline=(255, 255, 255, 230),
        width=max(1, int(1.2 * scale)),
    )

    # Subtle cardinal tick lines
    tick_inner = canvas_size * 0.39
    tick_outer = canvas_size * 0.45
    for deg in (0, 90, 180, 270):
        rad = math.radians(deg)
        x1 = cx + math.cos(rad) * tick_inner
        y1 = cy + math.sin(rad) * tick_inner
        x2 = cx + math.cos(rad) * tick_outer
        y2 = cy + math.sin(rad) * tick_outer
        draw.line((x1, y1, x2, y2), fill=(r, g, b, 230), width=max(1, int(1.5 * scale)))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def ensure_app_icon(icon_path: Path = ICON_PATH) -> Path:
    """Create multi-resolution jarvis.ico if missing and return its path."""
    if icon_path.is_file():
        return icon_path
    target = icon_path if not IS_FROZEN else data_path("jarvis.ico")
    if target.is_file():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    base_img = create_arc_reactor_image(size=256, state="STANDBY")
    base_img.save(
        target,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return target


def _resolve_pythonw_executable() -> Path:
    """Return frozen exe, .venv pythonw.exe, or current interpreter."""
    if IS_FROZEN:
        return Path(sys.executable)
    venv_pythonw = APP_DIR / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pythonw.is_file():
        return venv_pythonw
    current = Path(sys.executable)
    if current.name.lower() == "python.exe":
        sibling = current.with_name("pythonw.exe")
        if sibling.is_file():
            return sibling
    return current


def is_autostart_enabled() -> bool:
    """Return True if J.A.R.V.I.S. is registered in Windows CurrentVersion\\Run."""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return True
    except OSError:
        return False


def set_autostart_enabled(enabled: bool) -> tuple[bool, str]:
    """Enable or disable silent tray auto-start on Windows login."""
    if sys.platform != "win32":
        return False, "Auto-start is only supported on Windows."
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                target_exe = _resolve_pythonw_executable()
                if IS_FROZEN:
                    cmd = f'"{target_exe}" --tray'
                else:
                    main_script = APP_DIR / "main.py"
                    cmd = f'"{target_exe}" "{main_script}" --tray'
                winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, cmd)
                return True, "Enabled J.A.R.V.I.S. silent startup on Windows login."

            try:
                winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
            except FileNotFoundError:
                pass
            return True, "Disabled J.A.R.V.I.S. startup on Windows login."
    except OSError as exc:
        return False, f"Could not update Windows startup setting: {exc}"


def _create_windows_shortcut(
    shortcut_path: Path,
    target_exe: Path,
    arguments: str,
    working_dir: Path,
    icon_file: Path,
    description: str,
) -> None:
    """Create a Windows .lnk shortcut cleanly via WScript.Shell COM."""
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    ps_escape = lambda value: str(value).replace("'", "''")
    script = (
        "$WshShell = New-Object -ComObject WScript.Shell; "
        f"$Shortcut = $WshShell.CreateShortcut('{ps_escape(shortcut_path)}'); "
        f"$Shortcut.TargetPath = '{ps_escape(target_exe)}'; "
        f"$Shortcut.Arguments = '{ps_escape(arguments)}'; "
        f"$Shortcut.WorkingDirectory = '{ps_escape(working_dir)}'; "
        f"$Shortcut.IconLocation = '{ps_escape(icon_file)},0'; "
        f"$Shortcut.Description = '{ps_escape(description)}'; "
        "$Shortcut.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )


def _get_windows_shell_folder(folder_name: str, fallback: str) -> Path:
    """Resolve redirected Windows shell folders (e.g. OneDrive\\Desktop) from registry."""
    if sys.platform == "win32":
        import winreg

        reg_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
                val, _ = winreg.QueryValueEx(key, folder_name)
                resolved = Path(os.path.expandvars(str(val)))
                if resolved.is_dir():
                    return resolved
        except OSError:
            pass
    return Path(os.path.expandvars(fallback))


def create_windows_shortcuts() -> dict[str, str]:
    """Create Start Menu and Desktop shortcuts with the Arc Reactor icon."""
    if sys.platform != "win32":
        return {}

    icon_file = ensure_app_icon()
    target_exe = _resolve_pythonw_executable()
    work_dir = target_exe.parent if IS_FROZEN else APP_DIR
    args = "" if IS_FROZEN else f'"{APP_DIR / "main.py"}"'
    desc = "J.A.R.V.I.S. AI Voice Assistant"

    programs_dir = _get_windows_shell_folder(
        "Programs", r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"
    )
    desktop_dir = _get_windows_shell_folder("Desktop", r"%USERPROFILE%\Desktop")

    # Clean up earlier double-dot shortcut names if present.
    for old_dir in (programs_dir, desktop_dir, Path(os.path.expandvars(r"%USERPROFILE%\Desktop"))):
        old_lnk = old_dir / "J.A.R.V.I.S..lnk"
        if old_lnk.is_file():
            try:
                old_lnk.unlink()
            except OSError:
                pass

    created: dict[str, str] = {}
    targets = {
        "start_menu": programs_dir / "JARVIS.lnk",
        "desktop": desktop_dir / "JARVIS.lnk",
    }
    for name, lnk_path in targets.items():
        if lnk_path.parent.is_dir():
            _create_windows_shortcut(
                shortcut_path=lnk_path,
                target_exe=target_exe,
                arguments=args,
                working_dir=work_dir,
                icon_file=icon_file,
                description=desc,
            )
            created[name] = str(lnk_path)
    return created


class JarvisTray:
    """Manages the persistent Windows taskbar system-tray icon and menu."""

    def __init__(
        self,
        on_toggle_hud: Callable[[], None],
        on_listen_now: Callable[[], None],
        on_toggle_mic: Callable[[], None],
        is_mic_enabled: Callable[[], bool],
        on_toggle_auto_show: Callable[[], None],
        is_auto_show_enabled: Callable[[], bool],
        on_toggle_autostart: Callable[[], None],
        on_quit: Callable[[], None],
        on_select_voice: Callable[[str], None] | None = None,
        get_voice_profile: Callable[[], str] | None = None,
        voice_profiles: list[dict[str, str]] | None = None,
        on_select_persona: Callable[[str], None] | None = None,
        get_persona: Callable[[], str] | None = None,
        personas: list[dict[str, str]] | None = None,
        on_toggle_keep_awake: Callable[[], None] | None = None,
        is_keep_awake: Callable[[], bool] | None = None,
        get_hotkeys_info: Callable[[], dict[str, Any]] | None = None,
        on_toggle_mini_mode: Callable[[], None] | None = None,
        is_mini_mode: Callable[[], bool] | None = None,
    ) -> None:
        self._on_toggle_hud = on_toggle_hud
        self._on_listen_now = on_listen_now
        self._on_toggle_mic = on_toggle_mic
        self._is_mic_enabled = is_mic_enabled
        self._on_toggle_auto_show = on_toggle_auto_show
        self._is_auto_show_enabled = is_auto_show_enabled
        self._on_toggle_autostart = on_toggle_autostart
        self._on_quit = on_quit
        self._on_select_voice = on_select_voice
        self._get_voice_profile = get_voice_profile
        self._voice_profiles = voice_profiles or []
        self._on_select_persona = on_select_persona
        self._get_persona = get_persona
        self._personas = personas or []
        self._on_toggle_keep_awake = on_toggle_keep_awake
        self._is_keep_awake = is_keep_awake
        self._get_hotkeys_info = get_hotkeys_info
        self._on_toggle_mini_mode = on_toggle_mini_mode
        self._is_mini_mode = is_mini_mode
        self._last_state = "STANDBY"

        self._images = {
            state: create_arc_reactor_image(size=64, state=state) for state in _STATE_COLORS
        }
        self._icon: pystray.Icon | None = None
        self._thread: threading.Thread | None = None
        self._stopped = threading.Event()

    def _build_menu(self) -> pystray.Menu:
        hk = self._get_hotkeys_info() if self._get_hotkeys_info else {}
        hk_on = bool(hk.get("enabled", True))
        ptt_hk = str(hk.get("ptt", "Ctrl+Alt+J")) if hk_on else ""
        mute_hk = str(hk.get("mute", "Ctrl+Alt+M")) if hk_on else ""
        hud_hk = str(hk.get("hud", "Ctrl+Alt+H")) if hk_on else ""
        show_lbl = f"Show / Hide J.A.R.V.I.S. HUD ({hud_hk})" if hud_hk else "Show / Hide J.A.R.V.I.S. HUD"
        listen_lbl = f"Listen Now ({ptt_hk})" if ptt_hk else "Listen Now (Voice Command)"
        mute_lbl = f"Passive Wake Word / Mic ({mute_hk})" if mute_hk else "Passive Wake Word ('Jarvis')"
        return pystray.Menu(
            pystray.MenuItem(
                show_lbl,
                lambda _icon, _item: self._on_toggle_hud(),
                default=True,
            ),
            pystray.MenuItem(
                "Compact Mini Overlay",
                lambda _icon, _item: self._on_toggle_mini_mode and self._on_toggle_mini_mode(),
                checked=lambda _item: bool(self._is_mini_mode and self._is_mini_mode()),
            ),
            pystray.MenuItem(
                listen_lbl,
                lambda _icon, _item: self._on_listen_now(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                mute_lbl,
                lambda _icon, _item: self._on_toggle_mic(),
                checked=lambda _item: self._is_mic_enabled(),
            ),
            pystray.MenuItem(
                "Auto-Show HUD on Wake",
                lambda _icon, _item: self._on_toggle_auto_show(),
                checked=lambda _item: self._is_auto_show_enabled(),
            ),
            pystray.MenuItem(
                "Keep Laptop Awake (No Sleep)",
                lambda _icon, _item: self._on_toggle_keep_awake and self._on_toggle_keep_awake(),
                checked=lambda _item: bool(self._is_keep_awake and self._is_keep_awake()),
            ),
            pystray.MenuItem(
                "Voice Style",
                pystray.Menu(
                    *[
                        pystray.MenuItem(
                            spec["label"],
                            (lambda pid: lambda _icon, _item: self._on_select_voice and self._on_select_voice(pid))(spec["id"]),
                            checked=(lambda pid: lambda _item: (self._get_voice_profile() if self._get_voice_profile else "teen_girl") == pid)(spec["id"]),
                        )
                        for spec in self._voice_profiles
                    ]
                ),
            ),
            pystray.MenuItem(
                "Persona",
                pystray.Menu(
                    *[
                        pystray.MenuItem(
                            spec["label"],
                            (lambda pid: lambda _icon, _item: self._on_select_persona and self._on_select_persona(pid))(spec["id"]),
                            checked=(lambda pid: lambda _item: (self._get_persona() if self._get_persona else "desi_friend") == pid)(spec["id"]),
                        )
                        for spec in self._personas
                    ]
                ),
            ),
            pystray.MenuItem(
                "Start on Windows Login",
                lambda _icon, _item: self._on_toggle_autostart(),
                checked=lambda _item: is_autostart_enabled(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Quit J.A.R.V.I.S.",
                lambda _icon, _item: self._on_quit(),
            ),
        )

    def start(self) -> None:
        """Start the system tray icon loop on a background daemon thread."""
        if self._icon is not None:
            return
        self._stopped.clear()
        self._icon = pystray.Icon(
            name="JARVIS_HUD",
            icon=self._images["STANDBY"],
            title="J.A.R.V.I.S. [STANDBY] — Say 'Jarvis'",
            menu=self._build_menu(),
        )
        self._thread = threading.Thread(target=self._icon.run, name="jarvis-tray", daemon=True)
        self._thread.start()

    def set_state(self, state: str) -> None:
        """Update tray icon color and tooltip to reflect assistant state."""
        normalized = state.upper()
        self._last_state = normalized
        if self._icon is None or self._stopped.is_set():
            return
        img = self._images.get(normalized, self._images["STANDBY"])
        awake_tag = " [STAY AWAKE]" if (self._is_keep_awake and self._is_keep_awake()) else ""
        try:
            self._icon.icon = img
            self._icon.title = f"J.A.R.V.I.S. [{normalized}]{awake_tag}"
        except Exception:  # noqa: BLE001
            pass

    def refresh_menu(self) -> None:
        """Refresh checkmarks and tooltip on the tray context menu."""
        if self._icon is None or self._stopped.is_set():
            return
        awake_tag = " [STAY AWAKE]" if (self._is_keep_awake and self._is_keep_awake()) else ""
        try:
            self._icon.title = f"J.A.R.V.I.S. [{self._last_state}]{awake_tag}"
            self._icon.update_menu()
        except Exception:  # noqa: BLE001
            pass

    def notify(self, message: str, title: str = "J.A.R.V.I.S.") -> None:
        """Show a non-intrusive Windows tray notification."""
        if self._icon is None or self._stopped.is_set():
            return
        try:
            self._icon.notify(message, title)
        except Exception:  # noqa: BLE001
            pass

    def stop(self) -> None:
        """Remove tray icon cleanly on shutdown."""
        self._stopped.set()
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._icon = None
