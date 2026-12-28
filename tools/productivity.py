"""Memory, alarms, routines, clipboard, local file/document search, chat search, and phone bridge tools."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import difflib
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
import xml.etree.ElementTree as ET
import zipfile

from history_store import search_hud_history
from memory_store import (
    forget_item,
    list_memory_entries,
    recall_items,
    remember_item,
    resolve_shortcut_target,
)
from routines_store import (
    add_or_update_alarm,
    delete_routine_entry,
    find_routine,
    list_routine_entries,
    remove_or_cancel_alarm,
    save_routine_entry,
    start_alarm_scheduler,
)

from . import win_input as _win
from . import safety_vision as _safety
from . import system_power as _power
from . import apps as _apps
from . import media as _media
from . import ui_automation as _ui

def remember_contact_or_fact(kind: str, key: str, value: str = "", note: str = "") -> str:
    """Save a contact number, folder/URL shortcut, or personal fact permanently across restarts.

    Args:
        kind: 'contact' (person/nickname + phone), 'shortcut' (name + folder path or URL), or 'fact'.
        key: Contact name, shortcut alias, or fact text.
        value: Phone number, path/URL, or fact value.
        note: Optional relation/extra note (e.g. 'mother', 'college friend').
    """
    return remember_item(kind=kind, key=key, value=value, note=note)


def recall_memory(query: str = "") -> str:
    """Search or list remembered contacts, shortcuts, and personal facts."""
    return recall_items(query=query)


def forget_memory(target: str) -> str:
    """Remove a remembered contact, shortcut, or fact by name or 'all'."""
    if (target or "").strip().lower() in ("all", "*"):
        guarded = _safety._maybe_defer_sensitive_action(
            "forget_all_memory",
            "Forget ALL saved contacts, shortcuts, and memories?",
            lambda: forget_memory(target),
        )
        if guarded is not None:
            return guarded
    return forget_item(target=target)


def set_alarm(time_str: str, label: str = "Alarm", repeat: str = "once") -> str:
    """Set a wall-clock or recurring daily alarm (e.g. time_str='7:00 AM', repeat='daily' or 'weekdays')."""
    if _power._TIMER_ALERT_CALLBACK is not None:
        start_alarm_scheduler(
            on_fire=_power._on_wall_clock_alarm_fire,
            on_changed=_power._notify_timers_changed,
        )
    _ok, _item, msg = add_or_update_alarm(time_str=time_str, label=label, repeat=repeat)
    _power._notify_timers_changed()
    return msg


def cancel_alarm(target: str = "all") -> str:
    """Cancel a scheduled clock alarm by label/time/id, or 'all'."""
    _cnt, msg = remove_or_cancel_alarm(target=target)
    _power._notify_timers_changed()
    return msg


def execute_routine_steps(
    routine: dict[str, Any],
    on_command_step: Callable[[str], str] | None = None,
) -> str:
    """Run all steps inside a custom routine locally and summarize what ran."""
    rname = str(routine.get("name") or routine.get("id") or "Routine")
    steps = list(routine.get("steps") or [])
    if not steps:
        return f"Routine '{rname}' has no steps configured."

    results: list[str] = []
    for step in steps:
        act = str(step.get("action", "command")).strip().lower()
        arg = str(step.get("arg", "")).strip()
        raw = str(step.get("raw", arg)).strip()
        if act == "open_app" and arg:
            results.append(_apps.open_application(arg))
        elif act == "close_app" and arg:
            results.append(_apps.close_application(arg))
        elif act == "open_website" and arg:
            results.append(_apps.open_website(arg))
        elif act == "play_music":
            results.append(_media.play_music(query=arg))
        elif act == "keep_awake":
            results.append(_power.control_keep_awake(action="off" if arg == "off" else "on"))
        elif act == "media":
            results.append(_power.control_media(arg or "play_pause"))
        elif act == "volume" and arg:
            results.append(_power.control_volume(arg if arg in ("up", "down", "mute") else "up"))
        elif act == "brightness" and arg:
            if arg.isdigit():
                results.append(_power.control_brightness(action="set", level=int(arg)))
            else:
                results.append(_power.control_brightness(action=arg))
        elif act == "wait":
            try:
                sec = float(arg)
            except ValueError:
                sec = 1.0
            results.append(_ui.wait_seconds(sec))
        elif act == "command" and raw:
            if on_command_step is not None:
                results.append(on_command_step(raw))
            else:
                results.append(f"Step note: {raw}")

    if not results:
        return f"Activated routine '{rname}'."
    compact = " ".join(results[:4])
    return f"Activated {rname}: {compact}"


def save_routine(name: str, actions: str, trigger_phrases: str = "") -> str:
    """Create or update a multi-step custom routine triggered by a voice phrase.

    Args:
        name: Routine name/trigger phrase, e.g. 'Coding Mode'.
        actions: Semicolon- or comma-separated steps (or JSON list), e.g. 'open VS Code; start lo-fi music; enable Stay Awake'.
        trigger_phrases: Optional extra comma-separated trigger phrases.
    """
    _ok, _entry, msg = save_routine_entry(
        name=name,
        actions=actions,
        trigger_phrases=trigger_phrases,
    )
    return msg


def run_routine(name_or_trigger: str) -> str:
    """Execute a saved multi-step custom routine by name or trigger phrase."""
    routine = find_routine(name_or_trigger)
    if routine is None:
        return f"I couldn't find a saved routine named '{name_or_trigger}'."
    return execute_routine_steps(routine)


def list_routines() -> str:
    """List all saved custom multi-step routines and their trigger phrases."""
    entries = list_routine_entries()
    if not entries:
        return "You don't have any custom routines saved yet."
    parts = [
        f"{item['name']} (say: {', '.join(item.get('triggers', [])[:2])})"
        for item in entries[:15]
    ]
    return "Your saved routines: " + "; ".join(parts)


def delete_routine(name_or_id: str) -> str:
    """Delete a saved custom routine by name, trigger phrase, or 'all'."""
    if (name_or_id or "").strip().lower() in ("all", "*"):
        guarded = _safety._maybe_defer_sensitive_action(
            "delete_all_routines",
            "Delete ALL saved custom routines?",
            lambda: delete_routine(name_or_id),
        )
        if guarded is not None:
            return guarded
    _ok, msg = delete_routine_entry(name_or_id)
    return msg


_CF_UNICODETEXT = 13

_CF_HDROP = 15

_GMEM_MOVEABLE_ZERO = 0x0042

_DOC_SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "appdata",
    "$recycle.bin",
    "windows",
    "programdata",
    "dist",
    "build",
    "recovery",
}

_SENSITIVE_READ_BLOCKLIST = {
    ".env",
    "jarvis_prefs.json",
    "jarvis_history.json",
    "lan_sync_key.pem",
}

_DOC_TYPE_EXTS: dict[str, set[str]] = {
    "pdf": {".pdf"},
    "doc": {".doc", ".docx", ".rtf", ".odt", ".txt", ".md"},
    "word": {".doc", ".docx"},
    "text": {".txt", ".md", ".log", ".csv", ".json"},
    "image": {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"},
    "audio": {".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
}


def _read_windows_clipboard() -> tuple[str, str]:
    """Return (kind, text) from the Windows clipboard using ctypes User32/Kernel32."""
    if sys.platform != "win32":
        return "empty", ""

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    shell32 = ctypes.windll.shell32

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    shell32.DragQueryFileW.restype = wintypes.UINT

    opened = False
    for _ in range(4):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if not opened:
        return "error", "Clipboard is currently locked by another application."

    try:
        if user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            handle = user32.GetClipboardData(_CF_UNICODETEXT)
            if handle:
                ptr = kernel32.GlobalLock(handle)
                if ptr:
                    try:
                        txt = ctypes.wstring_at(ptr)
                        if txt:
                            return "text", txt
                    finally:
                        kernel32.GlobalUnlock(handle)

        if user32.IsClipboardFormatAvailable(_CF_HDROP):
            hdrop = user32.GetClipboardData(_CF_HDROP)
            if hdrop:
                count = int(shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0))
                files: list[str] = []
                for idx in range(min(count, 25)):
                    buf = ctypes.create_unicode_buffer(1024)
                    if shell32.DragQueryFileW(hdrop, idx, buf, 1024):
                        files.append(buf.value)
                if files:
                    return "files", "\n".join(files)
        return "empty", ""
    finally:
        user32.CloseClipboard()


def _write_windows_clipboard(text: str) -> bool:
    """Copy Unicode text cleanly onto the Windows clipboard."""
    if sys.platform != "win32":
        return False

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p

    raw_bytes = ((text or "") + "\0").encode("utf-16-le")
    h_mem = kernel32.GlobalAlloc(_GMEM_MOVEABLE_ZERO, len(raw_bytes))
    if not h_mem:
        return False
    ptr = kernel32.GlobalLock(h_mem)
    if not ptr:
        kernel32.GlobalFree(h_mem)
        return False
    ctypes.memmove(ptr, raw_bytes, len(raw_bytes))
    kernel32.GlobalUnlock(h_mem)

    opened = False
    for _ in range(4):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if not opened:
        kernel32.GlobalFree(h_mem)
        return False

    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(_CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
            return False
        # Clipboard owns h_mem once SetClipboardData succeeds.
        return True
    finally:
        user32.CloseClipboard()


def read_clipboard() -> str:
    """Read and return what the user currently copied on the Windows clipboard."""
    kind, content = _read_windows_clipboard()
    if kind == "error":
        return content
    if kind == "empty" or not content:
        return "Your clipboard is empty right now."
    if kind == "files":
        return f"Copied file path(s) on clipboard:\n{content}"
    if len(content) > 12000:
        return f"Clipboard text ({len(content)} chars, showing first 12000):\n{content[:12000]}"
    return f"Clipboard text ({len(content)} chars):\n{content}"


def paste_into_active_window(
    text: str,
    paste_now: bool = True,
    press_enter: bool = False,
) -> str:
    """Clean text, copy it to the clipboard, and optionally paste (Ctrl+V) into the active non-Jarvis window."""
    cleaned = re.sub(
        r"^\s*\[(?:happy|sad|caring|excited|neutral)\]\s*",
        "",
        (text or ""),
        flags=re.IGNORECASE,
    ).strip()
    if not cleaned:
        return "Nothing to copy or paste."
    if not _write_windows_clipboard(cleaned):
        return "Couldn't write text to the Windows clipboard."
    if not paste_now or sys.platform != "win32":
        return "Copied cleaned text to your clipboard."

    target = _win._resolve_target_window("", wait_up_to=0.5)
    target_title = target[1] if target is not None else "active window"
    time.sleep(0.08)
    ok, err = _win._send_key_combo(["ctrl", "v"])
    if not ok:
        return f"Copied to clipboard, but couldn't paste automatically: {err}"
    if press_enter:
        time.sleep(0.06)
        _win._press_virtual_key(0x0D)
    return f"Pasted cleaned text into '{target_title}'."


def _collect_search_roots(folder: str = "") -> list[Path]:
    roots: list[Path] = []
    if folder and folder.strip():
        raw_f = folder.strip().strip("\"'")
        hit = resolve_shortcut_target(raw_f)
        if hit is not None and os.path.isdir(hit[1]):
            roots.append(Path(hit[1]))
        cand = Path(os.path.expanduser(raw_f))
        if not cand.is_absolute():
            for base in (Path.home(), Path.home() / "Documents", Path.home() / "Desktop", Path.home() / "Downloads"):
                joined = base / cand
                if joined.is_dir():
                    roots.append(joined)
        elif cand.is_dir():
            roots.append(cand)

    if not roots:
        home = Path.home()
        for sub in (
            home / "Desktop",
            home / "Documents",
            home / "Downloads",
            home / "OneDrive" / "Desktop",
            home / "OneDrive" / "Documents",
            home / "OneDrive" / "Downloads",
            home / "Pictures",
        ):
            if sub.is_dir():
                roots.append(sub)
        for mem in list_memory_entries():
            if mem.get("kind") == "shortcut":
                val = str(mem.get("value", "")).strip()
                if val and os.path.isdir(val):
                    roots.append(Path(val))
        cwd = Path.cwd()
        if cwd.is_dir():
            roots.append(cwd)

    deduped: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        try:
            norm = str(r.resolve()).lower()
        except OSError:
            norm = str(r).lower()
        if norm not in seen:
            seen.add(norm)
            deduped.append(r)
    return deduped


def _search_files_internal(
    query: str,
    folder: str = "",
    file_type: str = "",
    max_results: int = 10,
) -> list[dict[str, Any]]:
    q_clean = re.sub(r"^(?:my|the|a|an)\s+", "", (query or "").strip(), flags=re.IGNORECASE).strip()
    q_low = q_clean.lower()
    tokens = [t for t in re.split(r"[\s_\-.]+", q_low) if t and t not in ("file", "document", "doc", "folder")]

    allowed_exts: set[str] | None = None
    ft = (file_type or "").strip().lower()
    if ft:
        if ft in _DOC_TYPE_EXTS:
            allowed_exts = _DOC_TYPE_EXTS[ft]
        elif ft.startswith("."):
            allowed_exts = {ft}
        else:
            allowed_exts = {f".{ft}"}

    roots = _collect_search_roots(folder)
    candidates: list[tuple[float, float, dict[str, Any]]] = []
    seen_files: set[str] = set()

    for root in roots:
        base_depth = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root):
            cur = Path(dirpath)
            if len(cur.parts) - base_depth >= 5:
                dirnames[:] = []
            else:
                dirnames[:] = [
                    d
                    for d in dirnames
                    if d.lower() not in _DOC_SKIP_DIRS and not d.startswith(".")
                ]

            for fname in filenames:
                fpath = cur / fname
                low_name = fname.lower()
                if low_name in _SENSITIVE_READ_BLOCKLIST:
                    continue
                ext = fpath.suffix.lower()
                if allowed_exts is not None and ext not in allowed_exts:
                    continue
                try:
                    resolved_key = str(fpath.resolve()).lower()
                except OSError:
                    resolved_key = str(fpath).lower()
                if resolved_key in seen_files:
                    continue

                stem_low = fpath.stem.lower()
                rel_low = low_name
                if q_low and q_low == low_name or q_low == stem_low:
                    score = 1.0
                elif tokens and all(tok in rel_low for tok in tokens):
                    score = 0.90 if ext == ".pdf" or not allowed_exts else 0.88
                elif tokens and any(tok in rel_low for tok in tokens):
                    matched = sum(1 for tok in tokens if tok in rel_low)
                    score = 0.60 + 0.25 * (matched / max(1, len(tokens)))
                elif q_low:
                    ratio = difflib.SequenceMatcher(None, q_low, stem_low).ratio()
                    if ratio < 0.56:
                        continue
                    score = ratio * 0.75
                else:
                    score = 0.50

                try:
                    st = fpath.stat()
                    seen_files.add(resolved_key)
                    candidates.append(
                        (
                            score,
                            float(st.st_mtime),
                            {
                                "name": fname,
                                "path": str(fpath),
                                "size_kb": max(1, int(round(st.st_size / 1024))),
                                "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                            },
                        )
                    )
                except OSError:
                    continue

    candidates.sort(key=lambda item: (round(item[0], 2), item[1]), reverse=True)
    return [item[2] for item in candidates[: max(1, min(25, int(max_results)))]]


def find_local_files(
    query: str,
    folder: str = "",
    file_type: str = "",
    max_results: int = 8,
) -> str:
    """Search Desktop, Documents, Downloads, and remembered folders for files/PDFs (e.g. 'resume', 'notes.pdf')."""
    matches = _search_files_internal(
        query=query,
        folder=folder,
        file_type=file_type,
        max_results=max_results,
    )
    if not matches:
        return f"I couldn't find any local files matching '{query}'."
    lines = [
        f"{idx}. {m['name']} ({m['size_kb']} KB, modified {m['modified']}) -> {m['path']}"
        for idx, m in enumerate(matches, start=1)
    ]
    return f"Found {len(matches)} matching file(s):\n" + "\n".join(lines)


def _extract_pdf_text(path: Path, max_chars: int) -> tuple[str, str]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if getattr(reader, "is_encrypted", False):
        return "", "This PDF is password-encrypted."
    pages_total = len(reader.pages)
    chunks: list[str] = []
    total_chars = 0
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if not txt:
            continue
        block = f"--- Page {idx} ---\n{txt}"
        chunks.append(block)
        total_chars += len(block)
        if total_chars >= max_chars:
            break
    joined = "\n\n".join(chunks)
    if len(joined) > max_chars:
        joined = joined[:max_chars] + "\n...[truncated]"
    return joined, f"{pages_total} page(s)"


def _extract_docx_text(path: Path, max_chars: int) -> str:
    with zipfile.ZipFile(path, "r") as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for p in root.iter():
        if p.tag.endswith("}p"):
            texts = [t.text for t in p.iter() if t.tag.endswith("}t") and t.text]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
    joined = "\n".join(paragraphs)
    if len(joined) > max_chars:
        return joined[:max_chars] + "\n...[truncated]"
    return joined


def read_document_file(file_path_or_name: str, max_chars: int = 12000) -> str:
    """Read text from a local PDF, DOCX, TXT, Markdown, CSV, or code file to summarize or answer questions."""
    raw = (file_path_or_name or "").strip().strip("\"'")
    if not raw:
        return "Tell me which file name or path you want me to read."

    bounded = max(500, min(24000, int(max_chars)))
    cand = Path(os.path.expanduser(raw))
    target: Path | None = cand if cand.is_file() else None
    if target is None:
        hits = _search_files_internal(raw, max_results=3)
        if hits:
            target = Path(hits[0]["path"])

    if target is None or not target.is_file():
        return f"I couldn't find a readable file matching '{file_path_or_name}'."

    if target.name.lower() in _SENSITIVE_READ_BLOCKLIST:
        return f"Refusing to read protected config/secret file '{target.name}'."

    ext = target.suffix.lower()
    try:
        if ext == ".pdf":
            text, meta = _extract_pdf_text(target, bounded)
            if meta == "This PDF is password-encrypted.":
                return f"'{target.name}' is password-encrypted so I can't extract its text."
            if not text.strip():
                return f"'{target.name}' ({meta}) didn't contain selectable text (it may be scanned images)."
            return f"File: {target} ({meta})\n\n{text}"

        if ext == ".docx":
            text = _extract_docx_text(target, bounded)
            if not text.strip():
                return f"'{target.name}' appears to have no readable paragraph text."
            return f"File: {target}\n\n{text}"

        # Plain text / structured code / markdown / CSV / JSON
        text = target.read_text(encoding="utf-8", errors="replace")
        if "\x00" in text[:1024]:
            return f"'{target.name}' is a binary file ({ext}), not plain text."
        if len(text) > bounded:
            text = text[:bounded] + "\n...[truncated]"
        return f"File: {target}\n\n{text}"
    except Exception as exc:  # noqa: BLE001
        return f"Couldn't read '{target.name}': {exc}"


def search_chat_history(query: str = "", max_results: int = 10) -> str:
    """Search past saved J.A.R.V.I.S. conversation transcripts across sessions and days."""
    bounded = max(1, min(30, int(max_results)))
    hits = search_hud_history(query=query, limit=bounded)
    if not hits:
        return (
            f"No past messages found matching '{query}'."
            if query.strip()
            else "No saved chat transcript history yet."
        )
    lines = [
        f"[{item.get('date', '')} {item.get('timestamp', '')}] {item.get('sender', 'SYSTEM')}: {item.get('text', '')}"
        for item in hits
    ]
    return "\n".join(lines)


_LAN_SYNC_BRIDGE: Any = None


def set_lan_sync_bridge(server: Any) -> None:
    """Register the live LanSyncServer bridge so laptop tools can reach the paired Android phone."""
    global _LAN_SYNC_BRIDGE
    _LAN_SYNC_BRIDGE = server


def save_dropped_file_to_downloads(filename: str, data: bytes) -> Path:
    """Save an incoming phone file safely into Downloads/JarvisDrops without collisions or traversal."""
    drop_dir = Path.home() / "Downloads" / "JarvisDrops"
    drop_dir.mkdir(parents=True, exist_ok=True)
    safe = Path(filename or "phone_file").name
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", safe).strip(" .") or f"phone_drop_{int(time.time())}.bin"
    if safe.lower() in _SENSITIVE_READ_BLOCKLIST:
        safe = f"drop_{safe}"
    stem = Path(safe).stem
    suffix = Path(safe).suffix
    target = drop_dir / safe
    idx = 1
    while target.exists():
        target = drop_dir / f"{stem}_{idx}{suffix}"
        idx += 1
    target.write_bytes(data)
    return target


def resolve_sharable_file(file_path_or_name: str) -> Path | None:
    """Resolve a non-secret local file path or fuzzy filename for sharing with the paired phone."""
    raw = (file_path_or_name or "").strip().strip("\"'")
    if not raw:
        return None
    cand = Path(os.path.expanduser(raw))
    is_explicit = cand.is_absolute() or ("/" in raw) or ("\\" in raw)
    target: Path | None = cand if cand.is_file() else None
    if target is None and not is_explicit:
        hits = _search_files_internal(raw, max_results=2)
        if hits:
            target = Path(hits[0]["path"])
    if target is None or not target.is_file():
        return None
    if target.name.lower() in _SENSITIVE_READ_BLOCKLIST or target.suffix.lower() in (".pem", ".key"):
        return None
    return target


def check_phone_status() -> str:
    """Check paired Android phone connection status, battery level, charging state, and notification count."""
    bridge = _LAN_SYNC_BRIDGE
    if bridge is None or not bridge.is_running():
        return "Laptop-Phone Wi-Fi Sync is currently OFF. Turn ON LAN Sync in Settings first."
    ok, msg, _data = bridge.send_phone_command("get_status", {}, wait_timeout=4.0)
    snap = bridge.get_phone_status_snapshot()
    if not ok and not snap.get("last_seen_ts"):
        return msg
    dev = snap.get("device_name") or "Android Phone"
    bat = int(snap.get("battery_percent", -1))
    chg = "charging" if snap.get("charging") else "on battery"
    notifs = len(snap.get("notifications") or [])
    bat_str = f"{bat}% ({chg})" if bat >= 0 else "unknown battery"
    live_tag = "online" if snap.get("online") else f"last seen {int(max(0, snap.get('age_seconds', 0)))}s ago"
    return f"{dev} ({live_tag}): {bat_str}, {notifs} recent captured notification(s)."


def _format_cached_phone_notifications(snap: dict[str, Any], filter_text: str, limit: int) -> str:
    items = list(snap.get("notifications") or [])
    q = (filter_text or "").strip().lower()
    want_otp = q in ("otp", "code", "codes")
    matched: list[dict[str, Any]] = []
    for item in items:
        if want_otp and not str(item.get("otp", "")).strip():
            continue
        if q and not want_otp:
            hay = " ".join(
                [str(item.get("app_name", "")), str(item.get("title", "")), str(item.get("text", ""))]
            ).lower()
            if q not in hay:
                continue
        matched.append(item)
        if len(matched) >= max(1, min(15, int(limit))):
            break
    if not matched:
        return (
            "No recent OTP codes found on your phone."
            if want_otp
            else (f"No recent phone notifications matching '{filter_text}'." if q else "No recent notifications synced from your phone.")
        )
    lines = []
    for idx, n in enumerate(matched, start=1):
        otp_note = f" (OTP: {n['otp']})" if n.get("otp") else ""
        title_part = f"{n['title']}: " if n.get("title") else ""
        lines.append(f"{idx}. [{n.get('app_name', 'App')}] {title_part}{n.get('text', '')}{otp_note}")
    return "\n".join(lines)


def read_phone_notifications(filter_text: str = "", limit: int = 5) -> str:
    """Read incoming WhatsApp/SMS/OTP/app notifications from your paired Android phone."""
    bridge = _LAN_SYNC_BRIDGE
    if bridge is None or not bridge.is_running():
        return "Laptop-Phone Wi-Fi Sync is currently OFF. Turn ON LAN Sync in Settings first."
    bounded = max(1, min(12, int(limit)))
    ok, msg, _data = bridge.send_phone_command(
        "read_notifications",
        {"filter": filter_text or "", "limit": bounded},
        wait_timeout=5.0,
    )
    if ok and msg:
        return msg
    snap = bridge.get_phone_status_snapshot()
    if snap.get("notifications"):
        return _format_cached_phone_notifications(snap, filter_text, bounded)
    return msg


def reply_phone_notification(target: str, message: str) -> str:
    """Send a quick reply from the laptop directly to a notification on the paired Android phone."""
    bridge = _LAN_SYNC_BRIDGE
    if bridge is None or not bridge.is_running():
        return "Laptop-Phone Wi-Fi Sync is currently OFF. Turn ON LAN Sync in Settings first."
    clean_msg = (message or "").strip()
    if not clean_msg:
        return "Tell me what reply message to send on your phone."

    guarded = _safety._maybe_defer_sensitive_action(
        "phone_reply_notification",
        f"Reply on phone to '{target or 'latest notification'}': \"{clean_msg[:80]}\"?",
        lambda: reply_phone_notification(target=target, message=clean_msg),
    )
    if guarded is not None:
        return guarded

    ok, msg, _data = bridge.send_phone_command(
        "reply_notification",
        {"target": (target or "").strip(), "message": clean_msg},
        wait_timeout=7.0,
    )
    return msg


def ring_my_phone(action: str = "ring", duration_seconds: int = 12) -> str:
    """Ring your paired Android phone aloud to find it (action='ring' or 'stop')."""
    bridge = _LAN_SYNC_BRIDGE
    if bridge is None or not bridge.is_running():
        return "Laptop-Phone Wi-Fi Sync is currently OFF. Turn ON LAN Sync in Settings first."
    mode = "stop" if (action or "").strip().lower() in ("stop", "off", "quiet", "silence") else "ring"
    dur = max(3, min(30, int(duration_seconds)))
    _ok, msg, _data = bridge.send_phone_command(
        "ring_phone",
        {"mode": mode, "duration_seconds": dur},
        wait_timeout=5.0,
    )
    return msg


def sync_phone_clipboard(action: str = "push", text: str = "") -> str:
    """Share clipboard text between Windows laptop and paired Android phone (action='push' or 'pull')."""
    bridge = _LAN_SYNC_BRIDGE
    if bridge is None or not bridge.is_running():
        return "Laptop-Phone Wi-Fi Sync is currently OFF. Turn ON LAN Sync in Settings first."
    norm = (action or "push").strip().lower()
    if norm in ("pull", "from_phone", "get"):
        ok, msg, data = bridge.send_phone_command("get_clipboard", {}, wait_timeout=5.0)
        clip_txt = str(data.get("text", "") if isinstance(data, dict) else "").strip()
        if ok and clip_txt:
            _write_windows_clipboard(clip_txt)
            return f"Copied phone clipboard to Windows ({len(clip_txt)} chars): {clip_txt[:140]}"
        return msg or "Phone clipboard was empty."

    payload_text = (text or "").strip()
    if not payload_text:
        _kind, clip = _read_windows_clipboard()
        payload_text = clip.strip()
    if not payload_text:
        return "Nothing is on your Windows clipboard to send to your phone."
    _ok, msg, _data = bridge.send_phone_command(
        "set_clipboard",
        {"text": payload_text},
        wait_timeout=5.0,
    )
    return msg


def send_file_to_phone(file_path_or_name: str) -> str:
    """Send a local document, PDF, or screenshot from this laptop to the paired Android phone Downloads/JARVIS."""
    bridge = _LAN_SYNC_BRIDGE
    if bridge is None or not bridge.is_running():
        return "Laptop-Phone Wi-Fi Sync is currently OFF. Turn ON LAN Sync in Settings first."
    target = resolve_sharable_file(file_path_or_name)
    if target is None:
        return f"Couldn't find a sharable non-secret file matching '{file_path_or_name}'."
    size_bytes = target.stat().st_size
    if size_bytes > 16 * 1024 * 1024:
        return f"'{target.name}' is {size_bytes // (1024 * 1024)} MB, which exceeds the 16 MB Wi-Fi quick-drop limit."
    fid, meta = bridge.stage_outgoing_file(target)
    _ok, msg, _data = bridge.send_phone_command(
        "fetch_file",
        {
            "id": fid,
            "filename": meta["filename"],
            "size_bytes": meta["size_bytes"],
        },
        wait_timeout=12.0,
    )
    return msg


def _match_child_dir(parent: Path, raw_name: str) -> Path | None:
    """Find a child directory of parent matching raw_name ignoring case, spaces, underscores, and hyphens."""
    target = re.sub(r"[\s_\-]+", "", (raw_name or "").strip().lower())
    if not target or not parent.is_dir():
        return None
    try:
        for entry in parent.iterdir():
            if not entry.is_dir():
                continue
            norm = re.sub(r"[\s_\-]+", "", entry.name.lower())
            if norm == target:
                return entry
    except OSError:
        return None
    return None


def _resolve_explorer_folder_chain(raw_text: str) -> Path | None:
    """Resolve spoken File Explorer folder chains (e.g. 'open file explorer in that go to vs code folder ... open Jarvis folder')."""
    txt = (raw_text or "").strip()
    if not txt:
        return None
    direct = Path(os.path.expanduser(txt.strip("\"'")))
    if (direct.is_absolute() or re.match(r"^[a-zA-Z]:[/\\]", txt)) and direct.is_dir():
        return direct.resolve()

    low = re.sub(r"\s+", " ", txt.lower()).strip().rstrip(".!,")
    if not re.search(r"\b(?:file\s*explorer|explorer)\b", low):
        return None

    # Handle comma-separated tail (e.g. 'open explorer and go to vs code, internship, jarvis')
    steps: list[str] = []
    if "," in low:
        after_dir_verb = re.findall(r"\b(?:go\s+to|goto|navigate\s+to|enter|into)\s+([^.?!]+)$", low)
        if after_dir_verb and "," in after_dir_verb[-1]:
            comma_parts = [
                re.sub(r"\s+(?:folder|directory)$", "", p.strip()).strip()
                for p in after_dir_verb[-1].split(",")
            ]
            comma_parts = [
                p for p in comma_parts if p and p not in ("file explorer", "explorer", "it", "that")
            ]
            if len(comma_parts) >= 2:
                steps = comma_parts
    # Extract ordered folder segments from phrases like 'go to X', 'open X', 'into X', 'in X folder'
    if not steps:
        raw_steps = re.findall(
            r"\b(?:go\s+to|goto|open|navigate\s+to|enter|into)\s+(?:the\s+|my\s+)?([a-z0-9][a-z0-9 _\-]{0,36}?)(?:\s+folder|\s+directory|\s+in\b|\s+and\b|\s+then\b|,|$)",
            low,
        )
        skip_tokens = {"file", "file explorer", "explorer", "it", "that", "there", "this", "windows explorer"}
        for seg in raw_steps:
            cleaned = re.sub(r"\s+(?:folder|directory)$", "", seg.strip()).strip()
            if not cleaned or cleaned in skip_tokens or cleaned in ("in that", "that folder"):
                continue
            if not steps or steps[-1] != cleaned:
                steps.append(cleaned)
    if not steps:
        return None

    known_roots: list[Path] = [
        Path.home() / "Desktop",
        Path.home() / "Documents",
        Path.home() / "Downloads",
        Path.home() / "Videos",
        Path.home() / "Pictures",
        Path.home() / "Music",
        Path.home(),
    ]
    if sys.platform == "win32":
        for drv in ("C:\\", "D:\\", "E:\\"):
            dp = Path(drv)
            if dp.is_dir():
                known_roots.insert(0, dp)

    special_first: dict[str, Path] = {
        "desktop": Path.home() / "Desktop",
        "documents": Path.home() / "Documents",
        "downloads": Path.home() / "Downloads",
        "videos": Path.home() / "Videos",
        "pictures": Path.home() / "Pictures",
        "music": Path.home() / "Music",
        "home": Path.home(),
        "c drive": Path("C:\\"),
        "d drive": Path("D:\\"),
    }

    first_norm = steps[0].lower()
    candidates: list[Path] = []
    if first_norm in special_first and special_first[first_norm].is_dir():
        candidates.append(special_first[first_norm])
    for root in known_roots:
        hit = _match_child_dir(root, steps[0])
        if hit is not None and hit not in candidates:
            candidates.append(hit)

    for start in candidates:
        curr = start
        ok = True
        for seg in steps[1:]:
            nxt = _match_child_dir(curr, seg)
            if nxt is None:
                ok = False
                break
            curr = nxt
        if ok and curr.is_dir():
            return curr.resolve()
    return None


def open_folder_in_explorer(target: str) -> str:
    """Open an existing directory explicitly in Windows File Explorer (never VS Code)."""
    if sys.platform != "win32":
        return "File Explorer is only supported on Windows."
    resolved = _resolve_explorer_folder_chain(target)
    if resolved is None or not resolved.is_dir():
        return f"I couldn't find a matching folder for '{target}' on disk."
    try:
        subprocess.Popen(["explorer.exe", str(resolved)])
        time.sleep(0.35)
        win = _win._find_window_by_process_or_title(("explorer.exe",), title_substr=resolved.name)
        if win is not None:
            _win._focus_window(win[0])
        return f"Opened {resolved} in File Explorer."
    except OSError as exc:
        return f"Failed to open {resolved} in File Explorer: {exc}"
