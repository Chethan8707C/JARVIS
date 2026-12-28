"""Application discovery, Start Menu / Registry / Valorant launcher, website launcher, and web search."""

from __future__ import annotations

import base64
import ctypes
import difflib
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import psutil

from app_paths import data_path
from memory_store import resolve_shortcut_target

from . import win_input as _win
from . import safety_vision as _safety

_START_APPS_LOCK = threading.Lock()
_START_APPS_CACHE: list[dict[str, str]] | None = None
_START_APPS_REFRESHING = False
_START_APPS_DISK_TTL_SEC = 86400.0
_START_APPS_CACHE_PATH = data_path("start_apps_cache.json")


def _auto_click_riot_play_worker() -> None:
    """Wait for Riot Client window and click the Play button until VALORANT starts."""
    from . import ui_automation as _ui
    deadline = time.monotonic() + 35.0
    clicked_play_attempts = 0
    clicked_valorant_tab = False
    uia_misses = 0

    while time.monotonic() < deadline:
        if _win._is_process_running(("VALORANT-Win64-Shipping.exe", "VALORANT.exe")):
            return

        win = _win._find_window_by_process_or_title(
            ("Riot Client.exe", "RiotClientUx.exe"),
            title_substr="Riot Client",
        )
        if win is not None:
            hwnd, rect = win
            _win._focus_window(hwnd)
            time.sleep(0.45)

            names = ("play",) if clicked_valorant_tab else ("play", "valorant")
            matched = _ui._find_and_click_via_uia(hwnd, names)
            if matched == "play":
                clicked_play_attempts += 1
                time.sleep(3.5)
                if _win._is_process_running(("VALORANT-Win64-Shipping.exe", "VALORANT.exe")):
                    return
                if clicked_play_attempts >= 2:
                    return
                continue
            if matched == "valorant":
                clicked_valorant_tab = True
                time.sleep(1.2)
                continue

            uia_misses += 1
            if uia_misses >= 2:
                if _ui._find_and_click_via_ocr(rect, target_word="play"):
                    clicked_play_attempts += 1
                    time.sleep(3.5)
                    if _win._is_process_running(("VALORANT-Win64-Shipping.exe", "VALORANT.exe")):
                        return
                    if clicked_play_attempts >= 2:
                        return
                    continue

        time.sleep(1.0)


def _launch_valorant() -> str:
    """Launch VALORANT through Riot Client and automatically click Play if needed."""
    if sys.platform != "win32":
        return "VALORANT is only supported on Windows."

    if _win._is_process_running(("VALORANT-Win64-Shipping.exe", "VALORANT.exe")):
        win = _win._find_window_by_process_or_title(
            ("VALORANT-Win64-Shipping.exe", "VALORANT.exe"),
            title_substr="VALORANT",
        )
        if win is not None:
            _win._focus_window(win[0])
        return "VALORANT is already running."

    riot_services = Path(r"C:\Riot Games\Riot Client\RiotClientServices.exe")
    launched = False
    if riot_services.is_file():
        try:
            subprocess.Popen(
                [str(riot_services), "--launch-product=valorant", "--launch-patchline=live"],
                cwd=str(riot_services.parent),
            )
            launched = True
        except OSError:
            pass

    if not launched:
        start_match = _find_start_app("valorant")
        if start_match is not None:
            _name, app_id = start_match
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
            launched = True

    if not launched:
        return "I could not locate VALORANT or Riot Client on this system."

    threading.Thread(
        target=_auto_click_riot_play_worker,
        name="jarvis-valorant-play",
        daemon=True,
    ).start()
    return "Launching VALORANT via Riot Client and clicking Play automatically."


def _lookup_app_path_registry(exe_name: str) -> str | None:
    """Look up an executable path in Windows Registry App Paths."""
    if sys.platform != "win32":
        return None
    import winreg

    target = exe_name if exe_name.lower().endswith(".exe") else f"{exe_name}.exe"
    subkeys = [
        rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{target}",
        rf"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\{target}",
    ]
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for subkey in subkeys:
            try:
                with winreg.OpenKey(root, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "")
                    cleaned = str(val).strip().strip('"')
                    if cleaned and Path(os.path.expandvars(cleaned)).is_file():
                        return os.path.expandvars(cleaned)
            except OSError:
                continue
    return None


def _find_start_menu_shortcut(app_name: str) -> str | None:
    """Search Windows Start Menu .lnk shortcuts matching app_name."""
    if sys.platform != "win32":
        return None

    roots = [
        Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs")),
        Path(os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs")),
    ]
    needle = app_name.strip().lower()
    if not needle:
        return None

    partial_matches: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for lnk in root.rglob("*.lnk"):
            stem = lnk.stem.lower()
            if "uninstall" in stem:
                continue
            if stem == needle:
                return str(lnk)
            if needle in stem:
                partial_matches.append(lnk)

    if partial_matches:
        partial_matches.sort(key=lambda p: len(p.stem))
        return str(partial_matches[0])
    return None


def _find_first_existing(candidates: list[str]) -> str | None:
    """Return the first command found via file path, PATH, or Registry App Paths."""
    for candidate in candidates:
        if not candidate:
            continue
        expanded = os.path.expandvars(os.path.expanduser(candidate))
        if "*" in expanded or "?" in expanded:
            matches = sorted(glob.glob(expanded), reverse=True)
            for m in matches:
                if Path(m).is_file() and "\\microsoft\\windowsapps\\" not in m.lower():
                    return m
        if Path(expanded).is_file():
            # Skip zero-ACL Microsoft Store AppExecutionAlias stubs when possible so ActivateApplication launches them reliably.
            if "\\microsoft\\windowsapps\\" not in expanded.lower():
                return expanded
        which_path = shutil.which(expanded)
        if which_path and "\\microsoft\\windowsapps\\" not in which_path.lower():
            return which_path
        if "\\" not in expanded and "/" not in expanded:
            reg_path = _lookup_app_path_registry(expanded)
            if reg_path and "\\microsoft\\windowsapps\\" not in reg_path.lower():
                return reg_path
    return None


def _resolve_known_folder_app_id(app_id: str) -> str | None:
    """Resolve StartApps '{KnownFolderGUID}\\subpath.exe' IDs via SHGetKnownFolderPath."""
    if sys.platform != "win32" or not app_id.startswith("{") or "}" not in app_id:
        return None
    guid_str, rest = app_id.split("}", 1)
    guid_str = guid_str.lstrip("{")
    rel_path = rest.lstrip("\\/")
    if not guid_str or not rel_path:
        return None
    try:
        import uuid

        u = uuid.UUID(guid_str)

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        g = _GUID()
        g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
        tail = u.bytes[8:]
        for i in range(8):
            g.Data4[i] = tail[i]

        p_path = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p_path))
        if hr == 0 and p_path.value:
            base = Path(p_path.value)
            ctypes.windll.ole32.CoTaskMemFree(p_path)
            full = base / rel_path
            if full.is_file():
                return str(full)
    except Exception:  # noqa: BLE001
        pass
    return None


def _activate_start_app(app_id: str) -> tuple[bool, int, str]:
    """Launch a StartApps AUMID using in-process COM first, falling back cleanly to PowerShell."""
    activator_type = _win._ensure_inproc_activator()
    if activator_type is not None:
        try:
            pid_val = int(activator_type.GetMethod("Activate").Invoke(None, [app_id]) or 0)
            return True, pid_val, ""
        except Exception as exc:  # noqa: BLE001
            return False, 0, str(exc)[:160]

    escaped = app_id.replace("'", "''")
    ps_script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public enum JarvisActivateOptions {{ None = 0 }}
[ComImport, Guid("2E941141-7F97-4756-BA1D-9DECDE894A3D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IJarvisAppActivationManager {{
    IntPtr ActivateApplication([MarshalAs(UnmanagedType.LPWStr)] string appUserModelId, [MarshalAs(UnmanagedType.LPWStr)] string arguments, JarvisActivateOptions options, out uint processId);
}}
[ComImport, Guid("45BA127D-10A8-46EA-8AB7-56EA9078943C")]
public class JarvisAppActivationManager {{}}
'@
$mgr = [IJarvisAppActivationManager](New-Object JarvisAppActivationManager)
[uint32]$pidOut = 0
$hr = $mgr.ActivateApplication('{escaped}', $null, [JarvisActivateOptions]::None, [ref]$pidOut)
Write-Output ("OK|" + $pidOut)
"""
    enc = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-EncodedCommand", enc],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        out = (res.stdout or "").strip()
        if res.returncode == 0 and out.startswith("OK|"):
            pid_val = int(out.split("|", 1)[1].strip() or "0")
            return True, pid_val, ""
        err = (res.stderr or out or f"exit={res.returncode}").strip()
        return False, 0, err[:160]
    except Exception as exc:  # noqa: BLE001
        return False, 0, str(exc)


def _verify_app_launch(
    before_hwnds: set[int],
    before_pids: set[int],
    label: str,
    process_hints: tuple[str, ...] = (),
    direct_proc: subprocess.Popen | None = None,
    activated_pid: int = 0,
    timeout_seconds: float = 2.4,
) -> tuple[bool, str]:
    """Wait briefly to confirm an app window or process actually opened after launching."""
    if sys.platform != "win32":
        return True, f"Launched {label}."

    hint_stems = {Path(h).stem.lower() for h in process_hints if h}
    label_words = [w for w in re.findall(r"[a-z0-9]+", label.lower()) if len(w) >= 3]
    for w in label_words:
        hint_stems.add(w)

    deadline = time.monotonic() + timeout_seconds
    poll_idx = 0
    while time.monotonic() <= deadline:
        # 1. Check if a brand new visible non-Jarvis window opened.
        now_hwnds = _win._snapshot_visible_hwnds()
        new_hwnds = [h for h in (now_hwnds - before_hwnds) if "j.a.r.v.i.s." not in _win._get_window_title(h).lower()]
        if new_hwnds:
            _win._focus_window(new_hwnds[0])
            return True, f"Opened {label}."

        # 2. Check if matching process window exists and can focus now (match process names only, never browser tabs).
        if hint_stems:
            hit = _win._find_window_by_process_or_title(
                tuple(f"{s}.exe" for s in hint_stems),
                title_substr="",
            )
            if hit is not None and "j.a.r.v.i.s." not in _win._get_window_title(hit[0]).lower():
                _win._focus_window(hit[0])
                return True, f"Opened {label}."

        # 3. Check if UWP activation returned a living PID.
        if activated_pid > 0 and psutil.pid_exists(activated_pid):
            return True, f"Opened {label}."

        # 4. Check if new matching process started cleanly (throttle full process scan to reduce CPU churn).
        if poll_idx % 3 == 0:
            for proc in psutil.process_iter(["pid", "name"]):
                try:
                    pid = int(proc.info["pid"])
                    if pid in before_pids:
                        continue
                    pname = str(proc.info.get("name") or "").lower().removesuffix(".exe")
                    if pname and any(st in pname or (len(pname) >= 4 and pname in st) for st in hint_stems):
                        return True, f"Opened {label}."
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue

        # 5. If direct subprocess exited with a failure code immediately and nothing else spawned, fail fast.
        if direct_proc is not None:
            rc = direct_proc.poll()
            if rc is not None and rc != 0:
                return False, f"{label} exited with error code {rc}."

        poll_idx += 1
        time.sleep(0.08)

    if direct_proc is not None and direct_proc.poll() is None:
        return True, f"Opened {label}."
    if activated_pid > 0:
        return True, f"Opened {label}."
    return False, f"Windows did not show an active window or running process for {label}."


def _read_start_apps_disk_cache() -> tuple[list[dict[str, str]] | None, bool]:
    """Return (entries, is_fresh) from local JSON cache to avoid blocking startup on PowerShell."""
    try:
        if not _START_APPS_CACHE_PATH.is_file():
            return None, False
        raw = json.loads(_START_APPS_CACHE_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None, False
        saved_at = float(raw.get("saved_at", 0.0) or 0.0)
        items = raw.get("apps")
        if not isinstance(items, list) or not items:
            return None, False
        cleaned = [
            {"Name": str(it.get("Name", "")).strip(), "AppID": str(it.get("AppID", "")).strip()}
            for it in items
            if isinstance(it, dict) and it.get("Name") and it.get("AppID")
        ]
        if not cleaned:
            return None, False
        is_fresh = (time.time() - saved_at) < _START_APPS_DISK_TTL_SEC
        return cleaned, is_fresh
    except Exception:  # noqa: BLE001
        return None, False


def _write_start_apps_disk_cache(entries: list[dict[str, str]]) -> None:
    try:
        tmp = _START_APPS_CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"saved_at": time.time(), "apps": entries}, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, _START_APPS_CACHE_PATH)
    except Exception:  # noqa: BLE001
        pass


def _refresh_start_apps_bg() -> None:
    global _START_APPS_REFRESHING
    try:
        _load_start_apps(force_refresh=True)
    finally:
        with _START_APPS_LOCK:
            _START_APPS_REFRESHING = False


def _schedule_start_apps_refresh() -> None:
    global _START_APPS_REFRESHING
    with _START_APPS_LOCK:
        if _START_APPS_REFRESHING:
            return
        _START_APPS_REFRESHING = True
    threading.Thread(
        target=_refresh_start_apps_bg,
        name="jarvis-startapps-cache",
        daemon=True,
    ).start()


def _load_start_apps(force_refresh: bool = False) -> list[dict[str, str]]:
    """Query and cache all Windows Start Apps (Win32 + Microsoft Store UWP/MSIX)."""
    global _START_APPS_CACHE
    if sys.platform != "win32":
        return []

    needs_bg_refresh = False
    with _START_APPS_LOCK:
        if _START_APPS_CACHE is not None and not force_refresh:
            return _START_APPS_CACHE
        if not force_refresh:
            disk_entries, is_fresh = _read_start_apps_disk_cache()
            if disk_entries:
                _START_APPS_CACHE = disk_entries
                needs_bg_refresh = not is_fresh
                cached_hit = _START_APPS_CACHE
            else:
                cached_hit = None
        else:
            cached_hit = None
    if cached_hit is not None:
        if needs_bg_refresh:
            _schedule_start_apps_refresh()
        return cached_hit

    with _START_APPS_LOCK:
        if _START_APPS_CACHE is not None and not force_refresh:
            return _START_APPS_CACHE
        try:
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
                    "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=8,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if res.returncode == 0 and res.stdout.strip():
                parsed = json.loads(res.stdout)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                if isinstance(parsed, list):
                    _START_APPS_CACHE = [
                        {
                            "Name": str(item.get("Name", "")).strip(),
                            "AppID": str(item.get("AppID", "")).strip(),
                        }
                        for item in parsed
                        if item.get("Name") and item.get("AppID")
                    ]
                    _write_start_apps_disk_cache(_START_APPS_CACHE)
                    return _START_APPS_CACHE
        except Exception:  # noqa: BLE001
            pass
        return _START_APPS_CACHE or []


def _find_start_app(app_name: str, refresh: bool = False) -> tuple[str, str] | None:
    """Find best matching installed Windows app (Win32 or UWP/Store) via Get-StartApps."""
    needle = " ".join(app_name.strip().lower().split())
    if not needle:
        return None

    apps = _load_start_apps(force_refresh=refresh)
    needle_tokens = set(needle.split())
    ignore_words = (
        "uninstall",
        "installer",
        "help",
        "support",
        "website",
        "documentation",
        "faq",
        "release notes",
        "manual",
        "guide",
        "readme",
        "changelog",
        "diagnostics",
        "configurator",
        "language preferences",
    )
    allow_ignored = any(w in needle for w in ignore_words)

    scored: list[tuple[int, int, str, str]] = []
    for entry in apps:
        name = entry["Name"]
        app_id = entry["AppID"]
        name_lower = name.lower()

        if app_id.lower().startswith(("http://", "https://")):
            continue
        if not allow_ignored and any(w in name_lower for w in ignore_words):
            continue

        if name_lower == needle:
            scored.append((0, len(name_lower), name, app_id))
        elif name_lower.startswith(needle):
            scored.append((1, len(name_lower), name, app_id))
        elif needle in name_lower and len(needle) >= 3:
            scored.append((2, len(name_lower), name, app_id))
        else:
            name_tokens = set(name_lower.split())
            if needle_tokens and needle_tokens.issubset(name_tokens):
                scored.append((3, len(name_lower), name, app_id))

    if not scored:
        # Rank 4: fuzzy phonetic similarity for STT mishearings (e.g. 'valorent' -> 'VALORANT')
        best_ratio = 0.0
        best_fuzzy: tuple[str, str] | None = None
        for entry in apps:
            name = entry["Name"]
            app_id = entry["AppID"]
            name_lower = name.lower()
            if app_id.lower().startswith(("http://", "https://")):
                continue
            if not allow_ignored and any(w in name_lower for w in ignore_words):
                continue
            ratio = difflib.SequenceMatcher(None, needle, name_lower).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_fuzzy = (name, app_id)
        if best_ratio >= 0.78 and best_fuzzy is not None:
            return best_fuzzy
        return None
    scored.sort(key=lambda item: (item[0], item[1]))
    return scored[0][2], scored[0][3]


def get_installed_app_names_hint(limit: int = 120) -> str:
    """Return a comma-separated list of installed Start Apps without blocking startup."""
    global _START_APPS_CACHE
    if _START_APPS_CACHE is not None:
        apps = _START_APPS_CACHE
    else:
        disk_entries, is_fresh = _read_start_apps_disk_cache()
        if disk_entries:
            apps = disk_entries
            with _START_APPS_LOCK:
                if _START_APPS_CACHE is None:
                    _START_APPS_CACHE = disk_entries
            if not is_fresh:
                _schedule_start_apps_refresh()
        else:
            _schedule_start_apps_refresh()
            return ""
    names: list[str] = []
    seen: set[str] = set()
    skip = ("uninstall", "installer", "help", "support", "website")
    priority_keywords = (
        "whatsapp",
        "valorant",
        "riot",
        "spotify",
        "chrome",
        "code",
        "discord",
        "steam",
        "settings",
        "calculator",
        "camera",
        "clock",
        "maps",
        "explorer",
        "notepad",
        "edge",
        "terminal",
        "photos",
    )
    # List popular everyday apps first so alphabetical truncation never hides S/V/W apps.
    for pass_idx in (0, 1):
        for entry in apps:
            name = entry["Name"]
            lower = name.lower()
            if any(w in lower for w in skip) or lower in seen:
                continue
            is_priority = any(k in lower for k in priority_keywords)
            if pass_idx == 0 and not is_priority:
                continue
            seen.add(lower)
            names.append(name)
            if len(names) >= limit:
                return ", ".join(names)
    return ", ".join(names)


def _parse_riot_google_request(raw_name: str) -> tuple[bool, str, bool, bool] | None:
    """Parse Riot/Valorant Google-account launch intents like 'valorant::google:chidanandar'."""
    txt = (raw_name or "").strip()
    low = txt.lower()
    if "::" in low:
        parts = [p.strip() for p in txt.split("::")]
        base = parts[0].lower()
        if any(k in base for k in ("valorant", "riot")):
            acct = parts[1].split(":", 1)[-1].strip() if len(parts) > 1 else ""
            if acct.lower() == "google":
                acct = ""
            return True, acct, True, ("valorant" in base or "play" in low)
    if not any(k in low for k in ("valorant", "valorent", "valerant", "riot client", "royal client", "result client", "private client")):
        return None
    if not any(k in low for k in ("google", "account", "login", "sign in", "chidanand", "chethan", "robomanth")):
        return None
    stop_w = {
        "google", "account", "gmail", "the", "my", "riot", "valorant", "valorent", "valerant",
        "client", "or", "and", "open", "using", "with", "choose", "pick", "select", "via",
        "that", "this", "login", "log", "sign", "in", "on", "to", "for", "from", "you",
    }
    acct = ""
    for pat in (
        r"(?:using|with|choose|pick|select|via|you)\s+(?:the\s+)?([a-z0-9._@-]{2,28}(?:\s+[a-z]{1,6})?)\s+(?:google\s+)?(?:account|gmail)",
        r"(?:using|with|choose|pick|select|via)\s+(?:the\s+)?([a-z0-9._@-]{2,28})\s+in\s+google",
        r"\b([a-z0-9._@-]{3,24})\s+(?:google\s+)?account\b",
    ):
        for m in re.finditer(pat, low):
            toks = [w for w in m.group(1).split() if w not in stop_w]
            cand = " ".join(toks).strip()
            if cand and cand != "aur":
                acct = cand
                break
        if acct:
            break
    if not acct:
        m2 = re.search(r"\b(chidanand[a-z]*|chethan[a-z]*|chetan[a-z]*|robomanthan[a-z]*)\b", low)
        if m2:
            acct = m2.group(1)
    return True, acct, ("google" in low or bool(acct)), ("valorant" in low or "valorent" in low or "valerant" in low)


def open_application(app_name: str) -> str:
    """Launch ANY installed Windows application (Win32 desktop, Store/UWP, folder path, or Valorant Google login).

    For Valorant or Riot Client with Google account login, pass 'valorant::google:<account>' (e.g.
    'valorant::google:chidanandar' or 'valorant::google:chethan') to launch Riot Client, click Google,
    pick the account in Chrome, and click Play automatically.
    """
    if not app_name or not app_name.strip():
        return "No application name was provided."

    riot_google = _parse_riot_google_request(app_name)
    if riot_google is not None:
        _ok, acct_hint, want_g, play_val = riot_google
        return _safety._launch_valorant_with_google(account_hint=acct_hint, want_google=want_g, launch_game=play_val)

    key = app_name.strip().lower()
    stt_app_aliases = {
        "what's up": "whatsapp",
        "whats up": "whatsapp",
        "was app": "whatsapp",
        "what app": "whatsapp",
        "spot if i": "spotify",
        "spotty": "spotify",
        "valorent": "valorant",
        "valerant": "valorant",
        "valor": "valorant",
        "valo": "valorant",
        "violent": "valorant",
        "wall rant": "valorant",
        "well rent": "valorant",
        "valorant client": "valorant",
        "riot client": "riot client",
        "private client": "riot client",
        "royal client": "riot client",
        "result client": "riot client",
        "riot cline": "riot client",
        "riot": "riot client",
        "we s code": "vscode",
        "vs cold": "vscode",
        "bs code": "vscode",
        "calci": "calculator",
    }
    raw_strip = app_name.strip().strip("\"'")
    dir_probe = re.sub(r"^(?:explorer|folder)\s*:\s*", "", raw_strip, flags=re.IGNORECASE).strip("\"'")
    if dir_probe and sys.platform == "win32" and Path(os.path.expanduser(dir_probe)).is_dir():
        from . import productivity as _prod
        return _prod.open_folder_in_explorer(dir_probe)
    key = stt_app_aliases.get(key, key)
    shortcut_hit = resolve_shortcut_target(app_name)
    if shortcut_hit is not None:
        s_label, s_val = shortcut_hit
        if s_val.lower().startswith(("http://", "https://")):
            webbrowser.open(s_val, new=2)
            return f"Opened remembered shortcut '{s_label}' ({s_val})."
        if os.path.exists(s_val) and sys.platform == "win32":
            try:
                os.startfile(s_val)  # type: ignore[attr-defined]
                return f"Opened remembered shortcut '{s_label}' ({s_val})."
            except OSError:
                pass
    if key in ("valorant", "riot valorant"):
        return _launch_valorant()
    if key in ("riot client", "riot"):
        riot_services = Path(r"C:\Riot Games\Riot Client\RiotClientServices.exe")
        if riot_services.is_file():
            before_h = _win._snapshot_visible_hwnds()
            before_p = _win._snapshot_running_pids()
            try:
                proc = subprocess.Popen(
                    [str(riot_services), "--launch-product=valorant", "--launch-patchline=live"],
                    cwd=str(riot_services.parent),
                )
                ok, vmsg = _verify_app_launch(
                    before_h, before_p, "Riot Client",
                    process_hints=("RiotClientUx.exe", "Riot Client.exe", "RiotClientServices.exe"),
                    direct_proc=proc, timeout_seconds=5.0,
                )
                return vmsg if ok else f"Started Riot Client, though Windows didn't show its window yet ({vmsg})."
            except OSError:
                pass
        return _launch_valorant()

    uri_schemes: dict[str, tuple[str, str]] = {
        "settings": ("Windows Settings", "ms-settings:"),
        "windows settings": ("Windows Settings", "ms-settings:"),
        "location": ("Location Settings", "ms-settings:privacy-location"),
        "location settings": ("Location Settings", "ms-settings:privacy-location"),
        "gps": ("Location Settings", "ms-settings:privacy-location"),
        "wifi": ("Wi-Fi Settings", "ms-settings:network-wifi"),
        "wi-fi": ("Wi-Fi Settings", "ms-settings:network-wifi"),
        "bluetooth": ("Bluetooth Settings", "ms-settings:bluetooth"),
        "display settings": ("Display Settings", "ms-settings:display"),
        "sound settings": ("Sound Settings", "ms-settings:sound"),
        "store": ("Microsoft Store", "ms-windows-store:"),
        "microsoft store": ("Microsoft Store", "ms-windows-store:"),
    }
    if key in uri_schemes and sys.platform == "win32":
        label, uri = uri_schemes[key]
        before_hwnds = _win._snapshot_visible_hwnds()
        before_pids = _win._snapshot_running_pids()
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
        except OSError as exc:
            return f"Failed to launch {label}: {exc}"
        ok, msg = _verify_app_launch(
            before_hwnds,
            before_pids,
            label,
            process_hints=("SystemSettings.exe", "ApplicationFrameHost.exe", "WinStore.App.exe"),
            timeout_seconds=2.5,
        )
        if ok:
            return msg
        return f"Tried to open {label}, but Windows did not confirm it opened ({msg})."

    app_catalog: dict[str, dict[str, Any]] = {
        "vscode": {
            "label": "Visual Studio Code",
            "candidates": [
                r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
                r"%ProgramFiles%\Microsoft VS Code\Code.exe",
                r"%ProgramFiles(x86)%\Microsoft VS Code\Code.exe",
                "code.exe",
                "code",
            ],
            "no_window_for_shim": True,
        },
        "vs code": {
            "label": "Visual Studio Code",
            "candidates": [
                r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
                r"%ProgramFiles%\Microsoft VS Code\Code.exe",
                "code.exe",
                "code",
            ],
            "no_window_for_shim": True,
        },
        "visual studio code": {
            "label": "Visual Studio Code",
            "candidates": [
                r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
                r"%ProgramFiles%\Microsoft VS Code\Code.exe",
                "code.exe",
                "code",
            ],
            "no_window_for_shim": True,
        },
        "eclipse": {
            "label": "Eclipse IDE",
            "candidates": [
                "eclipse.exe",
                "eclipse",
                r"C:\eclipse\eclipse.exe",
                r"%ProgramFiles%\Eclipse\eclipse.exe",
                r"%USERPROFILE%\eclipse\java-2024-12\eclipse\eclipse.exe",
                r"%USERPROFILE%\eclipse\java-2025-03\eclipse\eclipse.exe",
                r"%USERPROFILE%\eclipse\java-2025-09\eclipse\eclipse.exe",
            ],
        },
        "chrome": {"label": "Google Chrome", "candidates": ["chrome.exe", r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe", r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe", "chrome"]},
        "google chrome": {"label": "Google Chrome", "candidates": ["chrome.exe", r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe", r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe", "chrome"]},
        "edge": {"label": "Microsoft Edge", "candidates": ["msedge.exe", r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe", r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"]},
        "microsoft edge": {"label": "Microsoft Edge", "candidates": ["msedge.exe", r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe", r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"]},
        "whatsapp": {"label": "WhatsApp", "candidates": [r"%LOCALAPPDATA%\WhatsApp\WhatsApp.exe"], "procs": ("WhatsApp.exe", "WhatsApp.Root.exe")},
        "spotify": {"label": "Spotify", "candidates": [r"%APPDATA%\Spotify\Spotify.exe"], "procs": ("Spotify.exe",)},
        "discord": {"label": "Discord", "candidates": [r"%LOCALAPPDATA%\Discord\app-*\Discord.exe"], "procs": ("Discord.exe",)},
        "telegram": {"label": "Telegram", "candidates": [r"%APPDATA%\Telegram Desktop\Telegram.exe"], "procs": ("Telegram.exe",)},
        "notepad": {
            "label": "Notepad",
            "candidates": ["notepad.exe", "notepad"],
            "procs": ("Notepad.exe", "notepad.exe"),
        },
        "calculator": {
            "label": "Calculator",
            "candidates": ["calc.exe", "calc"],
            "procs": ("CalculatorApp.exe", "calc.exe"),
        },
        "calc": {
            "label": "Calculator",
            "candidates": ["calc.exe", "calc"],
            "procs": ("CalculatorApp.exe", "calc.exe"),
        },
        "terminal": {
            "label": "Windows Terminal",
            "candidates": ["wt.exe", "wt", "cmd.exe"],
            "procs": ("WindowsTerminal.exe", "cmd.exe"),
            "new_console_if_cmd": True,
        },
        "windows terminal": {
            "label": "Windows Terminal",
            "candidates": ["wt.exe", "wt", "cmd.exe"],
            "procs": ("WindowsTerminal.exe", "cmd.exe"),
            "new_console_if_cmd": True,
        },
        "cmd": {
            "label": "Command Prompt",
            "candidates": ["cmd.exe"],
            "new_console": True,
        },
        "command prompt": {
            "label": "Command Prompt",
            "candidates": ["cmd.exe"],
            "new_console": True,
        },
        "powershell": {
            "label": "PowerShell",
            "candidates": ["pwsh.exe", "powershell.exe"],
            "new_console": True,
        },
        "explorer": {
            "label": "File Explorer",
            "candidates": ["explorer.exe"],
        },
        "file explorer": {
            "label": "File Explorer",
            "candidates": ["explorer.exe"],
        },
        "paint": {
            "label": "Paint",
            "candidates": ["mspaint.exe"],
            "procs": ("mspaint.exe", "PaintApp.exe"),
        },
        "mspaint": {
            "label": "Paint",
            "candidates": ["mspaint.exe"],
            "procs": ("mspaint.exe", "PaintApp.exe"),
        },
        "task manager": {
            "label": "Task Manager",
            "candidates": ["taskmgr.exe"],
        },
        "control panel": {
            "label": "Control Panel",
            "candidates": ["control.exe"],
        },
        "snipping tool": {
            "label": "Snipping Tool",
            "candidates": ["snippingtool.exe"],
            "procs": ("SnippingTool.exe", "ScreenClippingHost.exe"),
        },
        "word": {
            "label": "Microsoft Word",
            "candidates": ["winword.exe"],
        },
        "excel": {
            "label": "Microsoft Excel",
            "candidates": ["excel.exe"],
        },
        "powerpoint": {
            "label": "Microsoft PowerPoint",
            "candidates": ["powerpnt.exe"],
        },
    }

    spec = app_catalog.get(key)
    label = spec["label"] if spec else app_name.strip()
    candidates = spec["candidates"] if spec else [app_name.strip(), f"{app_name.strip()}.exe"]
    proc_hints = tuple(spec.get("procs", ())) if spec else ()
    if not proc_hints:
        proc_hints = tuple(Path(c).name for c in candidates if c.lower().endswith(".exe"))

    # If the app is already running, restore/focus its window by process name cleanly.
    if proc_hints:
        existing = _win._find_window_by_process_or_title(proc_hints, title_substr="")
        if existing is not None and "j.a.r.v.i.s." not in _win._get_window_title(existing[0]).lower():
            _win._focus_window(existing[0])
            return f"Opened {label}."

    # Dynamic Eclipse folder scan in standard Eclipse directories if fixed paths were not found.
    if key == "eclipse" and _find_first_existing(candidates) is None:
        eclipse_dirs = [
            Path.home() / "eclipse",
            Path("C:/eclipse"),
            Path("C:/Program Files/Eclipse"),
        ]
        for base in eclipse_dirs:
            if base.is_dir():
                for match in base.rglob("eclipse.exe"):
                    candidates.append(str(match))
                    break
            if len(candidates) > 7:
                break

    executable = _find_first_existing(candidates)
    before_hwnds = _win._snapshot_visible_hwnds()
    before_pids = _win._snapshot_running_pids()
    errors: list[str] = []

    if executable is not None:
        creationflags = 0
        if sys.platform == "win32":
            is_console_app = executable.lower().endswith(("cmd.exe", "powershell.exe", "pwsh.exe"))
            if spec and (spec.get("new_console") or (spec.get("new_console_if_cmd") and is_console_app)):
                creationflags = subprocess.CREATE_NEW_CONSOLE
            elif spec and spec.get("no_window_for_shim") and executable.lower().endswith((".cmd", ".bat")):
                creationflags = subprocess.CREATE_NO_WINDOW

        try:
            proc = subprocess.Popen([executable], creationflags=creationflags)
            ok, vmsg = _verify_app_launch(
                before_hwnds,
                before_pids,
                label,
                process_hints=(Path(executable).name, *proc_hints),
                direct_proc=proc,
            )
            if ok:
                return vmsg
            errors.append(vmsg)
        except OSError as exc:
            if sys.platform == "win32":
                try:
                    os.startfile(executable)  # type: ignore[attr-defined]
                    ok, vmsg = _verify_app_launch(
                        before_hwnds,
                        before_pids,
                        label,
                        process_hints=(Path(executable).name, *proc_hints),
                    )
                    if ok:
                        return vmsg
                    errors.append(vmsg)
                except OSError as exc2:
                    errors.append(str(exc2))
            else:
                errors.append(str(exc))

    # Try Windows Start Apps (Win32 AUMIDs, KnownFolder GUID EXEs, and Microsoft Store UWP/MSIX apps).
    start_match = _find_start_app(label) or (
        _find_start_app(app_name) if label.lower() != key else None
    )
    if start_match is None and _START_APPS_CACHE is not None:
        start_match = _find_start_app(app_name, refresh=True)

    if start_match is not None and sys.platform == "win32":
        matched_name, app_id = start_match
        resolved_known = _resolve_known_folder_app_id(app_id)
        if Path(app_id).is_file():
            resolved_known = app_id

        if resolved_known:
            try:
                proc = subprocess.Popen([resolved_known])
                ok, vmsg = _verify_app_launch(
                    before_hwnds,
                    before_pids,
                    matched_name,
                    process_hints=(Path(resolved_known).name, *proc_hints),
                    direct_proc=proc,
                    timeout_seconds=2.8,
                )
                if ok:
                    return vmsg
                errors.append(vmsg)
            except OSError as exc:
                errors.append(str(exc))
        else:
            act_ok, act_pid, act_err = _activate_start_app(app_id)
            if act_ok:
                ok, vmsg = _verify_app_launch(
                    before_hwnds,
                    before_pids,
                    matched_name,
                    process_hints=proc_hints,
                    activated_pid=act_pid,
                    timeout_seconds=2.8,
                )
                if ok:
                    return vmsg
                errors.append(vmsg)
            else:
                errors.append(act_err)

    # Final fallback: Start Menu .lnk shortcut.
    shortcut = _find_start_menu_shortcut(label) or _find_start_menu_shortcut(app_name)
    if shortcut is not None and sys.platform == "win32":
        try:
            os.startfile(shortcut)  # type: ignore[attr-defined]
            ok, vmsg = _verify_app_launch(
                before_hwnds,
                before_pids,
                label,
                process_hints=proc_hints,
                timeout_seconds=2.6,
            )
            if ok:
                return vmsg
            errors.append(vmsg)
        except OSError as exc:
            errors.append(str(exc))

    if errors:
        return (
            f"I found {label}, tried starting it, but it did not actually open "
            f"({errors[-1]}). Check if {label} is broken or blocked."
        )
    return (
        f"I could not locate {label} installed on this system. "
        "If it is a website like YouTube or Instagram, say open website or I can open it in your browser."
    )


def search_web(query: str) -> str:
    """Open the default web browser and perform a Google search for the query."""
    cleaned = query.strip()
    if not cleaned:
        return "No search query was provided."

    url = f"https://www.google.com/search?q={urllib.parse.quote_plus(cleaned)}"
    opened = webbrowser.open(url, new=2)
    if opened:
        return f"Opened Google search results for '{cleaned}'."
    return f"Attempted to open browser for '{cleaned}', though the OS did not confirm launch."


def close_application(app_name: str) -> str:
    """Close an open Windows desktop or Store application cleanly by name."""
    if sys.platform != "win32":
        return "Closing applications is only supported on Windows."
    needle = " ".join((app_name or "").strip().lower().split())
    if not needle:
        return "Which app should I close?"

    guarded = _safety._maybe_defer_sensitive_action(
        "close_app",
        f"Close application '{app_name.strip()}'?",
        lambda: close_application(app_name),
    )
    if guarded is not None:
        return guarded

    process_aliases: dict[str, list[str]] = {
        "chrome": ["chrome.exe"],
        "google chrome": ["chrome.exe"],
        "edge": ["msedge.exe"],
        "whatsapp": ["WhatsApp.exe", "WhatsApp.Root.exe"],
        "spotify": ["Spotify.exe"],
        "vscode": ["Code.exe"],
        "vs code": ["Code.exe"],
        "notepad": ["notepad.exe"],
        "calculator": ["CalculatorApp.exe", "calc.exe"],
        "calc": ["CalculatorApp.exe", "calc.exe"],
        "discord": ["Discord.exe"],
        "steam": ["steam.exe"],
        "valorant": ["VALORANT-Win64-Shipping.exe", "RiotClientServices.exe", "Riot Client.exe"],
        "riot client": ["RiotClientServices.exe", "Riot Client.exe"],
        "paint": ["mspaint.exe"],
        "terminal": ["WindowsTerminal.exe"],
        "cmd": ["cmd.exe"],
    }
    blocked = {"explorer.exe", "csrss.exe", "winlogon.exe", "lsass.exe", "services.exe", "svchost.exe", "dwm.exe", "system", "pythonw.exe", "python.exe"}

    targets = process_aliases.get(needle, [])
    closed_names: list[str] = []
    if targets:
        for exe in targets:
            if exe.lower() in blocked:
                continue
            res = subprocess.run(
                ["taskkill", "/IM", exe, "/T"],
                capture_output=True,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if res.returncode == 0:
                closed_names.append(exe.removesuffix(".exe"))
    else:
        matched_exes: set[str] = set()
        for proc in psutil.process_iter(["name"]):
            try:
                pname = str(proc.info.get("name") or "")
                low = pname.lower()
                if not low or low in blocked:
                    continue
                if needle in low.removesuffix(".exe"):
                    matched_exes.add(pname)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        for exe in matched_exes:
            res = subprocess.run(
                ["taskkill", "/IM", exe, "/T"],
                capture_output=True,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if res.returncode == 0:
                closed_names.append(exe.removesuffix(".exe"))

    if closed_names:
        unique = ", ".join(dict.fromkeys(closed_names))
        return f"Closed {unique}."
    return f"I didn't find '{app_name}' open right now."


def open_website(site_or_url: str) -> str:
    """Open a website directly in the default browser (e.g., youtube, gmail, chatgpt, github, or any URL)."""
    raw = (site_or_url or "").strip()
    if not raw:
        return "Which website should I open?"
    shortcut_hit = resolve_shortcut_target(raw)
    if shortcut_hit is not None and shortcut_hit[1].lower().startswith(("http://", "https://")):
        webbrowser.open(shortcut_hit[1], new=2)
        return f"Opened remembered website shortcut '{shortcut_hit[0]}' ({shortcut_hit[1]})."
    key = raw.lower().strip()
    shortcuts = {
        "youtube": "https://www.youtube.com",
        "yt": "https://www.youtube.com",
        "gmail": "https://mail.google.com",
        "google": "https://www.google.com",
        "chatgpt": "https://chatgpt.com",
        "github": "https://github.com",
        "instagram": "https://www.instagram.com",
        "maps": "https://maps.google.com",
        "google maps": "https://maps.google.com",
        "netflix": "https://www.netflix.com",
        "whatsapp web": "https://web.whatsapp.com",
        "drive": "https://drive.google.com",
    }
    if key in shortcuts:
        url = shortcuts[key]
    elif key.startswith(("http://", "https://")):
        url = raw
    elif "." in key and " " not in key:
        url = "https://" + raw
    else:
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(raw)}"
    webbrowser.open(url, new=2)
    return f"Opened {raw} in your browser."
