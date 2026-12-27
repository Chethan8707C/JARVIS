"""Encrypted persistent chat transcript and LLM turn-history store for J.A.R.V.I.S."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
import threading
from typing import Any

from app_paths import data_path
from secrets_vault import dpapi_decrypt_text, dpapi_encrypt_text

DEFAULT_HISTORY_PATH = data_path("jarvis_history.json")
_HISTORY_PATH = DEFAULT_HISTORY_PATH
_HISTORY_LOCK = threading.RLock()
_MAX_HUD_MESSAGES = 400
_MAX_BRAIN_TURNS = 12


def set_history_path(path: str | Path | None) -> Path:
    """Override jarvis_history.json location cleanly (used in tests)."""
    global _HISTORY_PATH
    with _HISTORY_LOCK:
        _HISTORY_PATH = Path(path) if path else DEFAULT_HISTORY_PATH
        return _HISTORY_PATH


def get_history_path() -> Path:
    with _HISTORY_LOCK:
        return _HISTORY_PATH


def _empty_store() -> dict[str, Any]:
    return {"hud_messages": [], "brain_turns": []}


def _load_store_locked() -> dict[str, Any]:
    path = _HISTORY_PATH
    if not path.is_file():
        return _empty_store()
    try:
        outer = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_store()

    if not isinstance(outer, dict):
        return _empty_store()

    if outer.get("encrypted") and isinstance(outer.get("payload"), str):
        plain = dpapi_decrypt_text(outer["payload"])
        if not plain:
            return _empty_store()
        try:
            inner = json.loads(plain)
        except json.JSONDecodeError:
            return _empty_store()
    else:
        inner = outer

    if not isinstance(inner, dict):
        return _empty_store()
    hud_msgs = inner.get("hud_messages") if isinstance(inner.get("hud_messages"), list) else []
    brain_turns = inner.get("brain_turns") if isinstance(inner.get("brain_turns"), list) else []
    return {
        "hud_messages": [dict(m) for m in hud_msgs if isinstance(m, dict)],
        "brain_turns": [dict(t) for t in brain_turns if isinstance(t, dict)],
    }


def _save_store_locked(store: dict[str, Any]) -> None:
    path = _HISTORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    trimmed = {
        "hud_messages": list(store.get("hud_messages") or [])[-_MAX_HUD_MESSAGES:],
        "brain_turns": list(store.get("brain_turns") or [])[-(_MAX_BRAIN_TURNS * 2) :],
    }
    serialized = json.dumps(trimmed, ensure_ascii=False)
    envelope = {
        "version": 1,
        "encrypted": True,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "payload": dpapi_encrypt_text(serialized),
    }
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(envelope, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def get_hud_history(limit: int = 200) -> list[dict[str, Any]]:
    """Return persisted transcript entries sorted oldest-to-newest."""
    with _HISTORY_LOCK:
        msgs = _load_store_locked()["hud_messages"]
    if limit > 0:
        return msgs[-int(limit) :]
    return msgs


def append_hud_message(
    msg_id: int,
    sender: str,
    text: str,
    emotion: str = "",
    timestamp: str | None = None,
    date_str: str | None = None,
) -> dict[str, Any]:
    """Append one HUD transcript message and persist encrypted to disk."""
    now = datetime.now()
    entry = {
        "id": int(msg_id),
        "sender": (sender or "SYSTEM").upper(),
        "text": str(text or ""),
        "emotion": (emotion or "").lower().strip(),
        "timestamp": timestamp or now.strftime("%H:%M:%S"),
        "date": date_str or now.strftime("%Y-%m-%d"),
    }
    with _HISTORY_LOCK:
        store = _load_store_locked()
        store["hud_messages"].append(entry)
        store["hud_messages"] = store["hud_messages"][-_MAX_HUD_MESSAGES:]
        _save_store_locked(store)
    return entry


def update_hud_message(msg_id: int, text: str) -> bool:
    """Update text on a previously appended transcript message and re-save."""
    with _HISTORY_LOCK:
        store = _load_store_locked()
        updated = False
        for item in reversed(store["hud_messages"]):
            if item.get("id") == int(msg_id):
                item["text"] = str(text or "")
                updated = True
                break
        if updated:
            _save_store_locked(store)
        return updated


def search_hud_history(query: str = "", limit: int = 80) -> list[dict[str, Any]]:
    """Search persisted transcript messages case-insensitively across all days."""
    q = (query or "").strip().lower()
    with _HISTORY_LOCK:
        msgs = _load_store_locked()["hud_messages"]
    if not q:
        return msgs[-limit:] if limit > 0 else msgs
    tokens = [tok for tok in q.split() if tok]
    matches: list[dict[str, Any]] = []
    for item in msgs:
        haystack = " ".join(
            [
                str(item.get("sender", "")),
                str(item.get("text", "")),
                str(item.get("date", "")),
                str(item.get("timestamp", "")),
            ]
        ).lower()
        if all(tok in haystack for tok in tokens):
            matches.append(item)
    return matches[-limit:] if limit > 0 else matches


def load_brain_turns(max_turns: int = _MAX_BRAIN_TURNS) -> list[dict[str, str]]:
    """Load persisted normalized (user, model) conversational turns across reboots."""
    with _HISTORY_LOCK:
        raw_turns = _load_store_locked()["brain_turns"]

    cleaned: list[dict[str, str]] = []
    for item in raw_turns:
        role = str(item.get("role", "")).strip().lower()
        text = str(item.get("text", "")).strip()
        if role not in ("user", "model") or not text:
            continue
        if cleaned and cleaned[-1]["role"] == role:
            cleaned[-1]["text"] += "\n" + text
        else:
            cleaned.append({"role": role, "text": text})

    while cleaned and cleaned[0]["role"] != "user":
        cleaned.pop(0)
    while cleaned and cleaned[-1]["role"] != "model":
        cleaned.pop()

    cap = max(1, int(max_turns)) * 2
    return cleaned[-cap:]


def save_brain_turns(turns: list[dict[str, str]], max_turns: int = _MAX_BRAIN_TURNS) -> None:
    """Persist clean text-only conversational turns encrypted on disk."""
    normalized: list[dict[str, str]] = []
    for item in turns:
        role = str(item.get("role", "")).strip().lower()
        text = str(item.get("text", "")).strip()
        if role not in ("user", "model") or not text:
            continue
        if normalized and normalized[-1]["role"] == role:
            normalized[-1]["text"] += "\n" + text
        else:
            normalized.append({"role": role, "text": text})

    while normalized and normalized[0]["role"] != "user":
        normalized.pop(0)
    while normalized and normalized[-1]["role"] != "model":
        normalized.pop()

    cap = max(1, int(max_turns)) * 2
    with _HISTORY_LOCK:
        store = _load_store_locked()
        store["brain_turns"] = normalized[-cap:]
        _save_store_locked(store)


def clear_all_history() -> None:
    """Wipe persisted HUD transcript and Gemini multi-turn history."""
    with _HISTORY_LOCK:
        _save_store_locked(_empty_store())
