"""Thread-safe persistent long-term memory for contacts, shortcuts, and personal facts."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

from app_paths import data_path

DEFAULT_MEMORY_PATH = data_path("jarvis_memory.json")
_MEMORY_PATH = DEFAULT_MEMORY_PATH
_MEMORY_LOCK = threading.RLock()
_CHANGE_LISTENER: Callable[[list[dict[str, str]]], None] | None = None
_MAX_FACTS = 50


def set_memory_path(path: str | Path | None) -> Path:
    """Override the storage file path (used primarily by tests)."""
    global _MEMORY_PATH
    with _MEMORY_LOCK:
        _MEMORY_PATH = Path(path) if path else DEFAULT_MEMORY_PATH
        return _MEMORY_PATH


def get_memory_path() -> Path:
    with _MEMORY_LOCK:
        return _MEMORY_PATH


def set_memory_change_listener(callback: Callable[[list[dict[str, str]]], None] | None) -> None:
    """Register a listener notified whenever saved memory changes."""
    global _CHANGE_LISTENER
    with _MEMORY_LOCK:
        _CHANGE_LISTENER = callback


def _empty_store() -> dict[str, Any]:
    return {"contacts": {}, "shortcuts": {}, "facts": [], "meta": {"auto_extract": True}}


def _norm_key(raw: str) -> str:
    cleaned = re.sub(r"['\u2019]s\b", "", (raw or "").strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"^(?:my|the)\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


def _normalize_phone_digits_simple(raw: str) -> str | None:
    text = (raw or "").strip()
    if not text or re.search(r"[a-zA-Z]", text):
        return None
    digits = re.sub(r"\D", "", text)
    if 7 <= len(digits) <= 15:
        return text if text.startswith("+") else digits
    return None


def load_memory() -> dict[str, Any]:
    """Load persisted contacts, shortcuts, and facts safely."""
    with _MEMORY_LOCK:
        path = _MEMORY_PATH
        if not path.is_file():
            return _empty_store()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return _empty_store()
            contacts = raw.get("contacts") if isinstance(raw.get("contacts"), dict) else {}
            shortcuts = raw.get("shortcuts") if isinstance(raw.get("shortcuts"), dict) else {}
            facts = raw.get("facts") if isinstance(raw.get("facts"), list) else []
            meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {"auto_extract": True}
            return {
                "contacts": dict(contacts),
                "shortcuts": dict(shortcuts),
                "facts": list(facts),
                "meta": {"auto_extract": bool(meta.get("auto_extract", True))},
            }
        except (OSError, json.JSONDecodeError):
            return _empty_store()


def _save_memory_locked(data: dict[str, Any]) -> None:
    path = _MEMORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, path)


def _notify_listener() -> None:
    with _MEMORY_LOCK:
        cb = _CHANGE_LISTENER
    if cb is not None:
        try:
            cb(list_memory_entries())
        except Exception:  # noqa: BLE001
            pass


def is_auto_memory_enabled() -> bool:
    """Return True if automatic background long-term memory extraction is enabled."""
    data = load_memory()
    meta = data.get("meta") if isinstance(data, dict) else {}
    return bool(meta.get("auto_extract", True)) if isinstance(meta, dict) else True


def set_auto_memory_enabled(enabled: bool) -> bool:
    """Persist automatic long-term memory extraction toggle state."""
    flag = bool(enabled)
    with _MEMORY_LOCK:
        data = load_memory()
        meta = dict(data.get("meta") or {}) if isinstance(data.get("meta"), dict) else {}
        meta["auto_extract"] = flag
        data["meta"] = meta
        _save_memory_locked(data)
    return flag


def list_memory_entries() -> list[dict[str, str]]:
    """Return a UI-friendly flat list of saved contacts, shortcuts, and facts."""
    data = load_memory()
    entries: list[dict[str, str]] = []
    for k, item in data["contacts"].items():
        if isinstance(item, dict):
            entries.append(
                {
                    "id": f"contact:{k}",
                    "kind": "contact",
                    "label": str(item.get("name", k)),
                    "value": str(item.get("phone", "")),
                    "note": str(item.get("note", "")),
                    "source": str(item.get("source", "manual")),
                }
            )
    for k, item in data["shortcuts"].items():
        if isinstance(item, dict):
            entries.append(
                {
                    "id": f"shortcut:{k}",
                    "kind": "shortcut",
                    "label": str(item.get("name", k)),
                    "value": str(item.get("value", "")),
                    "note": str(item.get("category", "")),
                    "source": str(item.get("source", "manual")),
                }
            )
    for idx, item in enumerate(data["facts"]):
        txt = str(item.get("text", "") if isinstance(item, dict) else item).strip()
        if txt:
            fid = str(item.get("id", f"fact_{idx}")) if isinstance(item, dict) else f"fact_{idx}"
            src = str(item.get("source", "manual")) if isinstance(item, dict) else "manual"
            entries.append(
                {
                    "id": f"fact:{fid}",
                    "kind": "fact",
                    "label": txt,
                    "value": "",
                    "note": "",
                    "source": src,
                }
            )
    return entries


def merge_memory_entries(remote_entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Merge incoming contact, shortcut, and fact entries without losing existing data."""
    if not isinstance(remote_entries, list):
        return list_memory_entries()

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    changed = False
    with _MEMORY_LOCK:
        data = load_memory()
        existing_facts = {
            re.sub(
                r"\s+",
                " ",
                str(f.get("text", "") if isinstance(f, dict) else f),
            )
            .strip()
            .lower()
            for f in data["facts"]
        }

        for raw in remote_entries:
            if not isinstance(raw, dict):
                continue
            kind = str(raw.get("kind", "")).strip().lower()
            label = re.sub(r"\s+", " ", str(raw.get("label", "")).strip())
            value = str(raw.get("value", "")).strip()
            note = str(raw.get("note", "")).strip()
            if not label and not value:
                continue

            if kind == "contact" and label and value:
                phone = _normalize_phone_digits_simple(value)
                if not phone:
                    continue
                norm = _norm_key(label)
                if norm and norm not in data["contacts"]:
                    data["contacts"][norm] = {
                        "name": label,
                        "phone": phone,
                        "note": note,
                        "updated_at": stamp,
                    }
                    changed = True
            elif kind == "shortcut" and label and value:
                norm = _norm_key(label)
                if norm and norm not in data["shortcuts"]:
                    cat = "url" if value.startswith(("http://", "https://")) else "path"
                    data["shortcuts"][norm] = {
                        "name": label,
                        "value": value,
                        "category": note or cat,
                        "updated_at": stamp,
                    }
                    changed = True
            else:
                fact_text = f"{label}: {value}" if (label and value) else (label or value)
                norm_fact = re.sub(r"\s+", " ", fact_text).strip().lower()
                if norm_fact and norm_fact not in existing_facts:
                    existing_facts.add(norm_fact)
                    fid = f"f_{int(datetime.now().timestamp() * 1000)}_{len(data['facts'])}"
                    data["facts"].append({"id": fid, "text": fact_text, "updated_at": stamp})
                    changed = True

        if changed:
            data["facts"] = data["facts"][-_MAX_FACTS:]
            _save_memory_locked(data)

    if changed:
        _notify_listener()
    return list_memory_entries()


def remember_item(
    kind: str,
    key: str,
    value: str = "",
    note: str = "",
    source: str = "manual",
) -> str:
    """Persist a contact number, workspace/URL shortcut, or personal fact across restarts."""
    raw_kind = (kind or "auto").strip().lower()
    clean_key = re.sub(r"\s+", " ", (key or "").strip())
    clean_val = (value or "").strip()
    clean_note = (note or "").strip()
    clean_src = "auto" if str(source).strip().lower() == "auto" else "manual"
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    if not clean_key and not clean_val:
        return "Tell me what contact, shortcut, or fact you want me to remember."

    # Auto-classify if generic kind is passed.
    phone_cand = _normalize_phone_digits_simple(clean_val)
    if raw_kind in ("contact", "person", "phone", "number") or (
        raw_kind in ("auto", "memory", "") and phone_cand is not None and clean_key
    ):
        if not clean_key or not phone_cand:
            return "To save a contact, give both a name/nickname and a valid phone number."
        norm = _norm_key(clean_key)
        with _MEMORY_LOCK:
            data = load_memory()
            data["contacts"][norm] = {
                "name": clean_key,
                "phone": phone_cand,
                "note": clean_note,
                "source": clean_src,
                "updated_at": stamp,
            }
            _save_memory_locked(data)
        _notify_listener()
        extra = f" ({clean_note})" if clean_note else ""
        return f"Remembered contact {clean_key}{extra}: {phone_cand}"

    looks_like_target = bool(
        clean_val
        and (
            clean_val.startswith(("http://", "https://", "\\\\"))
            or re.match(r"^[a-zA-Z]:[/\\]", clean_val)
            or ("." in clean_val and " " not in clean_val)
            or os.sep in clean_val
            or "/" in clean_val
        )
    )
    if raw_kind in ("shortcut", "path", "folder", "workspace", "url", "link", "alias") or (
        raw_kind in ("auto", "memory", "") and looks_like_target and clean_key
    ):
        if not clean_key or not clean_val:
            return "To save a shortcut, give both a shortcut name and a path or URL."
        norm = _norm_key(clean_key)
        category = "url" if clean_val.lower().startswith(("http://", "https://")) else "path"
        with _MEMORY_LOCK:
            data = load_memory()
            data["shortcuts"][norm] = {
                "name": clean_key,
                "value": clean_val,
                "category": category,
                "source": clean_src,
                "updated_at": stamp,
            }
            _save_memory_locked(data)
        _notify_listener()
        return f"Remembered shortcut '{clean_key}' -> {clean_val}"

    # Fact / general preference memory
    fact_text = f"{clean_key}: {clean_val}" if (clean_key and clean_val) else (clean_key or clean_val)
    norm_fact = re.sub(r"\s+", " ", fact_text).strip().lower()
    with _MEMORY_LOCK:
        data = load_memory()
        facts = [
            f
            for f in data["facts"]
            if str(f.get("text", "") if isinstance(f, dict) else f).strip().lower() != norm_fact
        ]
        fid = f"f_{int(datetime.now().timestamp() * 1000)}"
        facts.append({"id": fid, "text": fact_text, "source": clean_src, "updated_at": stamp})
        data["facts"] = facts[-_MAX_FACTS:]
        _save_memory_locked(data)
    _notify_listener()
    return f"Got it, I will remember that: {fact_text}"


def _tokenize_search_terms(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{2,}", (text or "").lower()))


def _rrf_rank_score(query: str, q_tokens: set[str], text: str, recency_idx: int, total_items: int) -> tuple[bool, float]:
    """Combine exact/BM25-like token rank and fuzzy similarity via Reciprocal Rank Fusion."""
    low = (text or "").lower()
    q_low = (query or "").strip().lower()
    if not q_low:
        return True, 1.0

    # Exact substring or full token intersection scores highest immediately.
    if q_low in low or (q_tokens and all(tok in low for tok in q_tokens)):
        return True, 2.0 + (1.0 / (60.0 + max(0, total_items - recency_idx)))

    doc_tokens = _tokenize_search_terms(low)
    overlap = len(q_tokens & doc_tokens) if (q_tokens and doc_tokens) else 0
    fuzzy = SequenceMatcher(None, q_low, low[:160]).ratio()
    if not overlap and fuzzy < 0.48:
        return False, 0.0

    # RRF fusion of sparse overlap rank + fuzzy rank + mild recency boost
    sparse_rank = max(1, (len(q_tokens) - overlap) * 3 + 1) if overlap else 100
    fuzzy_rank = max(1, int((1.0 - fuzzy) * 30.0) + 1)
    recency_rank = max(1, total_items - recency_idx)
    rrf = (1.2 / (60.0 + sparse_rank)) + (1.0 / (60.0 + fuzzy_rank)) + (0.25 / (60.0 + recency_rank))
    return True, rrf


def recall_items(query: str = "") -> str:
    """Search or list remembered contacts, shortcuts, and facts using RRF hybrid ranking."""
    data = load_memory()
    q = (query or "").strip().lower()
    q_tokens = _tokenize_search_terms(q)

    candidates: list[tuple[float, str]] = []
    idx_counter = 0
    total_est = len(data["contacts"]) + len(data["shortcuts"]) + len(data["facts"])

    for k, item in data["contacts"].items():
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", k))
        phone = str(item.get("phone", ""))
        note = str(item.get("note", ""))
        suffix = f" ({note})" if note else ""
        display = f"Contact: {name}{suffix} = {phone}"
        matched, score = _rrf_rank_score(q, q_tokens, f"{name} {phone} {note}", idx_counter, total_est)
        if matched:
            candidates.append((score, display))
        idx_counter += 1

    for k, item in data["shortcuts"].items():
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", k))
        val = str(item.get("value", ""))
        display = f"Shortcut: {name} = {val}"
        matched, score = _rrf_rank_score(q, q_tokens, f"{name} {val}", idx_counter, total_est)
        if matched:
            candidates.append((score, display))
        idx_counter += 1

    for item in data["facts"]:
        txt = str(item.get("text", "") if isinstance(item, dict) else item).strip()
        if not txt:
            continue
        display = f"Fact: {txt}"
        matched, score = _rrf_rank_score(q, q_tokens, txt, idx_counter, total_est)
        if matched:
            candidates.append((score, display))
        idx_counter += 1

    if not candidates:
        return (
            f"No saved contacts, shortcuts, or facts matched '{query}'."
            if q
            else "I don't have any saved contacts, shortcuts, or facts yet."
        )
    if q:
        candidates.sort(key=lambda pair: pair[0], reverse=True)
    return "\n".join(line for _score, line in candidates[:30])


def forget_item(target: str) -> str:
    """Forget a saved contact, shortcut, fact, or explicit entry id ('contact:mom', 'fact:...', etc.)."""
    raw = (target or "").strip()
    if not raw:
        return "Tell me which contact, shortcut, or fact to forget."

    low = raw.lower()
    with _MEMORY_LOCK:
        data = load_memory()
        if low in ("all", "everything", "all memory"):
            data = _empty_store()
            _save_memory_locked(data)
            removed_label = "all saved contacts, shortcuts, and facts"
        elif low.startswith("contact:"):
            key = low[len("contact:") :].strip()
            removed = data["contacts"].pop(key, None)
            if removed is None:
                return f"No saved contact found for '{target}'."
            _save_memory_locked(data)
            removed_label = f"contact {removed.get('name', key)}"
        elif low.startswith("shortcut:"):
            key = low[len("shortcut:") :].strip()
            removed = data["shortcuts"].pop(key, None)
            if removed is None:
                return f"No saved shortcut found for '{target}'."
            _save_memory_locked(data)
            removed_label = f"shortcut {removed.get('name', key)}"
        elif low.startswith("fact:"):
            fid = raw[len("fact:") :].strip()
            new_facts = [
                f
                for f in data["facts"]
                if not (isinstance(f, dict) and str(f.get("id", "")) == fid)
            ]
            if len(new_facts) == len(data["facts"]):
                return f"No saved fact found for '{target}'."
            data["facts"] = new_facts
            _save_memory_locked(data)
            removed_label = "saved fact"
        else:
            norm = _norm_key(raw)
            removed_parts: list[str] = []
            if norm in data["contacts"]:
                c = data["contacts"].pop(norm)
                removed_parts.append(f"contact {c.get('name', norm)}")
            if norm in data["shortcuts"]:
                s = data["shortcuts"].pop(norm)
                removed_parts.append(f"shortcut {s.get('name', norm)}")
            kept_facts: list[Any] = []
            for f in data["facts"]:
                txt = str(f.get("text", "") if isinstance(f, dict) else f)
                if low in txt.lower() or (norm and norm in txt.lower()):
                    removed_parts.append(f"fact '{txt[:40]}'")
                else:
                    kept_facts.append(f)
            if not removed_parts:
                return f"Could not find any saved memory matching '{target}'."
            data["facts"] = kept_facts
            _save_memory_locked(data)
            removed_label = ", ".join(removed_parts)

    _notify_listener()
    return f"Forgot {removed_label}."


def resolve_contact_phone(recipient: str) -> tuple[str, str] | None:
    """Resolve a contact alias like 'Mom' or 'my mom' to (display_name, phone_number)."""
    norm = _norm_key(recipient)
    if not norm:
        return None
    data = load_memory()
    contacts = data["contacts"]
    if not contacts:
        return None

    if norm in contacts and isinstance(contacts[norm], dict):
        item = contacts[norm]
        return str(item.get("name", recipient)), str(item.get("phone", ""))

    best_score = 0.0
    best_item: dict[str, Any] | None = None
    for k, item in contacts.items():
        if not isinstance(item, dict):
            continue
        disp = str(item.get("name", k))
        for cand in (k, _norm_key(disp)):
            if not cand:
                continue
            if norm == cand:
                return disp, str(item.get("phone", ""))
            score = SequenceMatcher(None, norm, cand).ratio()
            if (len(norm) >= 3 and cand.startswith(norm)) or (len(cand) >= 3 and norm.startswith(cand)):
                score = max(score, 0.85)
            if score > best_score:
                best_score = score
                best_item = item

    if best_item is not None and best_score >= 0.82:
        return str(best_item.get("name", recipient)), str(best_item.get("phone", ""))
    return None


def resolve_shortcut_target(name: str) -> tuple[str, str] | None:
    """Resolve a saved shortcut like 'main workspace' or 'college portal' to (label, target_value)."""
    norm = _norm_key(name)
    if not norm:
        return None
    data = load_memory()
    shortcuts = data["shortcuts"]
    if not shortcuts:
        return None

    if norm in shortcuts and isinstance(shortcuts[norm], dict):
        item = shortcuts[norm]
        return str(item.get("name", name)), str(item.get("value", ""))

    best_score = 0.0
    best_item: dict[str, Any] | None = None
    for k, item in shortcuts.items():
        if not isinstance(item, dict):
            continue
        disp = str(item.get("name", k))
        for cand in (k, _norm_key(disp)):
            if not cand:
                continue
            if norm == cand:
                return disp, str(item.get("value", ""))
            score = SequenceMatcher(None, norm, cand).ratio()
            if (len(norm) >= 4 and (norm in cand or cand in norm)) and min(len(norm), len(cand)) / max(len(norm), len(cand)) >= 0.55:
                score = max(score, 0.84)
            if score > best_score:
                best_score = score
                best_item = item

    if best_item is not None and best_score >= 0.82:
        return str(best_item.get("name", name)), str(best_item.get("value", ""))
    return None


def format_memory_prompt_block(limit: int = 35) -> str:
    """Format remembered contacts, shortcuts, and facts for Gemini's system instruction."""
    data = load_memory()
    lines: list[str] = []
    for k, item in data["contacts"].items():
        if isinstance(item, dict) and item.get("phone"):
            note = f" ({item['note']})" if item.get("note") else ""
            lines.append(f"- Contact '{item.get('name', k)}'{note}: {item['phone']}")
    for k, item in data["shortcuts"].items():
        if isinstance(item, dict) and item.get("value"):
            lines.append(f"- Shortcut '{item.get('name', k)}': {item['value']}")
    for item in data["facts"]:
        txt = str(item.get("text", "") if isinstance(item, dict) else item).strip()
        if txt:
            lines.append(f"- Fact: {txt}")

    if not lines:
        return ""
    trimmed = lines[: max(1, limit)]
    return (
        "REMEMBERED LONG-TERM CONTACTS, SHORTCUTS & FACTS (persists across restarts):\n"
        + "\n".join(trimmed)
    )


# -------------------- Passive Auto-Extract Memory Engine --------------------

_SENSITIVE_KEYWORDS_RE = re.compile(
    r"\b(?:password|passcode|passphrase|pin\s*(?:is|code|number)|otp|cvv|secret\s*key|"
    r"api[_\s-]*key|access[_\s-]*token|auth[_\s-]*token|bearer\s+token|private\s*key)\b",
    re.IGNORECASE,
)
_SECRET_TOKEN_SHAPE_RE = re.compile(
    r"(?:AIza[0-9A-Za-z_\-]{12,}|sk-[0-9A-Za-z_\-]{12,}|gh[pousr]_[0-9A-Za-z]{16,}|"
    r"github_pat_[0-9A-Za-z_]{16,}|\b(?:\d[ -]?){16}\b)"
)
_CONTACT_STOPWORDS = {
    "a", "an", "and", "the", "my", "our", "your", "his", "her", "this", "that", "it",
    "number", "phone", "mobile", "whatsapp", "contact", "new", "old", "otp", "code",
    "pin", "timer", "alarm", "here", "there", "someone", "anyone", "nobody",
}
_NAME_STOPWORDS = {
    "later", "tomorrow", "today", "tonight", "soon", "now", "back", "on", "at",
    "up", "down", "maybe", "please", "bro", "dude", "yaar", "sir", "boss", "master",
    "madam", "hey", "jarvis", "when", "if",
}
_EPHEMERAL_STATE_WORDS = (
    "tired", "sleepy", "hungry", "busy", "bored", "happy right now", "sad right now",
    "angry", "upset", "fine", "good", "okay", "ok", "sick", "late", "early", "ready",
    "done", "outside", "going out", "leaving", "coming", "playing", "watching",
    "listening", "opening", "closing", "testing", "working on", "in a game",
)

_RE_CONTACT_NAMED = re.compile(
    r"(?:my|our)?\s*\b([A-Za-z][a-zA-Z]{1,22})(?:'s|\u2019s)?\s+"
    r"(?:new\s+|alternate\s+)?(?:phone\s+number|whatsapp\s+number|mobile\s+number|phone|number|whatsapp|mobile)"
    r"\s+(?:is|as|:|=)\s*(\+?\d[\d\s\-]{7,16}\d)\b",
    re.IGNORECASE,
)
_RE_CONTACT_REL = re.compile(
    r"\bmy\s+(?:friend|brother|bro|sister|sis|cousin|colleague|boss|manager|doctor|mom|dad)\s+"
    r"([A-Za-z][a-zA-Z]{1,22})(?:'s|\u2019s)?\s+(?:is|number\s+is|phone\s+is|:|=)\s*"
    r"(\+?\d[\d\s\-]{7,16}\d)\b",
    re.IGNORECASE,
)
_RE_CONTACT_INLINE = re.compile(
    r"\b(?:call|text|message|whatsapp)\s+(?:my\s+)?([A-Za-z][a-zA-Z]{1,22})\s+(?:on|at)\s+"
    r"(\+?\d[\d\s\-]{7,16}\d)\b",
    re.IGNORECASE,
)
_RE_CONTACT_REVERSE = re.compile(
    r"(\+?\d[\d\s\-]{7,16}\d)\s+(?:is|that's|thats)\s+(?:my\s+)?([A-Za-z][a-zA-Z]{1,22})"
    r"(?:'s|\u2019s)?(?:\s+(?:phone|number|whatsapp|mobile))?\b",
    re.IGNORECASE,
)
_RE_SHORTCUT_PATH = re.compile(
    r"\bmy\s+(?:([a-zA-Z][a-zA-Z0-9 _\-]{1,32}?)\s+)?"
    r"(folder|workspace|directory|repo|path|link|portal|site|url)\s+(?:is|at|:|=)\s*"
    r"([a-zA-Z]:\\[^\n,;!?\"']+|https?://[^\s,;\"']+|\\\\[^\n,;!?\"']+)",
    re.IGNORECASE,
)
_RE_BOOKMARK_URL = re.compile(
    r"\b(?:bookmark|save)\s+(https?://[^\s,;\"']+)\s+as\s+(?:my\s+)?([a-zA-Z0-9 _\-]{2,32})",
    re.IGNORECASE,
)
_RE_FACT_NAME = re.compile(
    r"\b(?:my name is|call me)\s+([A-Za-z][a-zA-Z]{1,20}(?:\s+[A-Za-z][a-zA-Z]{1,20})?)\b",
    re.IGNORECASE,
)
_RE_FACT_FAVORITE = re.compile(
    r"\bmy\s+favou?rite\s+([a-zA-Z][a-zA-Z ]{1,24}?)\s+is\s+([^.,;!\n]{2,48})",
    re.IGNORECASE,
)
_RE_FACT_CONDITION = re.compile(
    r"\b(?:i am|i'm|im)\s+(allergic\s+to\s+[^.,;!\n]{2,42}|vegetarian|vegan|lactose intolerant|gluten[- ]free)\b",
    re.IGNORECASE,
)
_RE_FACT_BIO = re.compile(
    r"\bi\s+(live in|work at|work as|study at|studying at|speak)\s+([^.,;!\n]{2,48})",
    re.IGNORECASE,
)
_RE_FACT_BIRTHDAY = re.compile(
    r"\bmy\s+birthday\s+is\s+(?:on\s+)?([A-Za-z0-9 ,]{3,24})",
    re.IGNORECASE,
)
_RE_FACT_PREFER = re.compile(
    r"\bi\s+(?:always\s+)?prefer\s+([^.,;!\n]{3,56})",
    re.IGNORECASE,
)


def contains_sensitive_secret(text: str) -> bool:
    """Return True if text appears to contain passwords, OTPs, API keys, or card numbers."""
    raw = (text or "").strip()
    if not raw:
        return False
    if _SENSITIVE_KEYWORDS_RE.search(raw):
        return True
    if _SECRET_TOKEN_SHAPE_RE.search(raw):
        return True
    return False


def _valid_auto_phone(raw_phone: str) -> str | None:
    digits = re.sub(r"\D", "", raw_phone or "")
    if not (10 <= len(digits) <= 15):
        return None
    return _normalize_phone_digits_simple(raw_phone)


def _format_contact_name(raw_name: str) -> str | None:
    clean = re.sub(r"\s+", " ", (raw_name or "").strip())
    low = clean.lower()
    if not clean or len(clean) < 2 or low in _CONTACT_STOPWORDS:
        return None
    return clean.title() if clean.islower() else clean


def extract_memories_from_text(user_text: str) -> list[dict[str, str]]:
    """Deterministically extract high-confidence durable contacts, shortcuts, and facts."""
    raw = (user_text or "").strip()
    if not raw or contains_sensitive_secret(raw):
        return []

    clauses = [c.strip() for c in re.split(r"(?<=[.!?])\s+|[;\n]+", raw) if c.strip()]
    results: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str, str]] = set()

    def _add(kind: str, key: str, value: str = "", note: str = "") -> None:
        k_clean = re.sub(r"\s+", " ", key.strip())
        v_clean = value.strip()
        if not k_clean or contains_sensitive_secret(f"{k_clean} {v_clean}"):
            return
        sig = (kind, k_clean.lower(), v_clean.lower())
        if sig not in seen_keys:
            seen_keys.add(sig)
            results.append({"kind": kind, "key": k_clean, "value": v_clean, "note": note})

    for clause in clauses:
        low_c = clause.lower().strip()
        # Skip questions and explicit deletion commands.
        if low_c.startswith(("what ", "who ", "where ", "when ", "which ", "how ", "can you ", "do you ", "did ", "forget ", "delete ", "remove ")):
            continue
        if f"{clause}?" in raw and not re.search(r"\b(?:is|as|=)\s*\+?\d{10,}", low_c):
            continue

        # 1. Contacts
        for pat in (_RE_CONTACT_NAMED, _RE_CONTACT_REL, _RE_CONTACT_INLINE):
            for m in pat.finditer(clause):
                name = _format_contact_name(m.group(1))
                phone = _valid_auto_phone(m.group(2))
                if name and phone:
                    _add("contact", name, phone)
        for m in _RE_CONTACT_REVERSE.finditer(clause):
            phone = _valid_auto_phone(m.group(1))
            name = _format_contact_name(m.group(2))
            if name and phone:
                _add("contact", name, phone)

        # 2. Folder & URL Shortcuts
        for m in _RE_SHORTCUT_PATH.finditer(clause):
            prefix = re.sub(r"\s+", " ", (m.group(1) or "").strip())
            noun = m.group(2).strip().lower()
            target = m.group(3).strip().rstrip(".,")
            label = (
                noun
                if not prefix
                else (prefix if noun in prefix.lower() else f"{prefix} {noun}")
            )
            _add("shortcut", label, target)

        for m in _RE_BOOKMARK_URL.finditer(clause):
            target = m.group(1).strip().rstrip(".,")
            label = re.sub(r"\s+", " ", m.group(2).strip())
            _add("shortcut", label, target)

        # 3. Durable Personal Facts & Preferences
        for m in _RE_FACT_NAME.finditer(clause):
            cand = re.sub(r"\s+", " ", m.group(1).strip())
            words = cand.lower().split()
            if words and not any(w in _NAME_STOPWORDS for w in words):
                disp = " ".join(w.capitalize() for w in cand.split())
                _add("fact", f"User's name is {disp}")

        for m in _RE_FACT_FAVORITE.finditer(clause):
            topic = re.sub(r"\s+", " ", m.group(1).strip())
            val = re.sub(r"\s+", " ", m.group(2).strip())
            if topic and val and not any(bad in val.lower() for bad in ("?", "what", "which")):
                _add("fact", f"Favorite {topic}: {val}")

        for m in _RE_FACT_CONDITION.finditer(clause):
            cond = re.sub(r"\s+", " ", m.group(1).strip())
            _add("fact", f"User is {cond}")

        for m in _RE_FACT_BIO.finditer(clause):
            verb = re.sub(r"\s+", " ", m.group(1).strip().lower())
            val = re.sub(r"\s+", " ", m.group(2).strip())
            if val and not any(ep in val.lower() for ep in _EPHEMERAL_STATE_WORDS):
                _add("fact", f"User {verb} {val}")

        for m in _RE_FACT_BIRTHDAY.finditer(clause):
            bday = re.sub(r"\s+", " ", m.group(1).strip(" ,."))
            if bday:
                _add("fact", f"User's birthday is {bday}")

        for m in _RE_FACT_PREFER.finditer(clause):
            pref = re.sub(r"\s+", " ", m.group(1).strip())
            if pref and not any(ep in pref.lower() for ep in ("right now", "for now", "this time")):
                _add("fact", f"User prefers {pref}")

    return results


def merge_auto_extracted_memories(
    candidates: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Persist genuinely new or updated auto-extracted memories without duplicating or leaking secrets."""
    if not isinstance(candidates, list) or not candidates:
        return []
    if not is_auto_memory_enabled():
        return []

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    added: list[dict[str, str]] = []
    changed = False

    with _MEMORY_LOCK:
        data = load_memory()
        existing_facts = {
            re.sub(
                r"\s+",
                " ",
                str(f.get("text", "") if isinstance(f, dict) else f),
            )
            .strip()
            .lower()
            for f in data["facts"]
        }

        for raw in candidates:
            if not isinstance(raw, dict):
                continue
            kind = str(raw.get("kind", "fact")).strip().lower()
            clean_key = re.sub(r"\s+", " ", str(raw.get("key") or raw.get("label") or "").strip())
            clean_val = str(raw.get("value") or "").strip()
            clean_note = str(raw.get("note") or "").strip()
            if not clean_key and not clean_val:
                continue
            if contains_sensitive_secret(f"{clean_key} {clean_val} {clean_note}"):
                continue

            phone_cand = _valid_auto_phone(clean_val) if clean_val else None
            if kind in ("contact", "person", "phone", "number") or (
                kind == "auto" and phone_cand is not None and clean_key
            ):
                if not clean_key or not phone_cand:
                    continue
                norm = _norm_key(clean_key)
                if not norm:
                    continue
                prev = data["contacts"].get(norm)
                prev_phone = str(prev.get("phone", "")) if isinstance(prev, dict) else ""
                if prev_phone == phone_cand:
                    continue
                data["contacts"][norm] = {
                    "name": clean_key,
                    "phone": phone_cand,
                    "note": clean_note or (str(prev.get("note", "")) if isinstance(prev, dict) else ""),
                    "source": "auto",
                    "updated_at": stamp,
                }
                changed = True
                added.append(
                    {
                        "kind": "contact",
                        "label": clean_key,
                        "value": phone_cand,
                        "action": "updated" if prev_phone else "saved",
                    }
                )
                continue

            looks_like_target = bool(
                clean_val
                and (
                    clean_val.startswith(("http://", "https://", "\\\\"))
                    or re.match(r"^[a-zA-Z]:[/\\]", clean_val)
                )
            )
            if kind in ("shortcut", "path", "folder", "workspace", "url", "link", "alias") or (
                kind == "auto" and looks_like_target and clean_key
            ):
                if not clean_key or not clean_val:
                    continue
                is_url = clean_val.lower().startswith(("http://", "https://"))
                if not is_url:
                    # Reject relative non-drive paths (e.g. 'vs code/internship/Jarvis') from auto-memory.
                    if not (
                        clean_val.startswith("\\\\")
                        or re.match(r"^[a-zA-Z]:[/\\]", clean_val)
                    ):
                        continue
                norm = _norm_key(clean_key)
                if not norm:
                    continue
                prev = data["shortcuts"].get(norm)
                prev_val = str(prev.get("value", "")) if isinstance(prev, dict) else ""
                if prev_val == clean_val:
                    continue
                cat = "url" if is_url else "path"
                data["shortcuts"][norm] = {
                    "name": clean_key,
                    "value": clean_val,
                    "category": clean_note or cat,
                    "source": "auto",
                    "updated_at": stamp,
                }
                changed = True
                added.append(
                    {
                        "kind": "shortcut",
                        "label": clean_key,
                        "value": clean_val,
                        "action": "updated" if prev_val else "saved",
                    }
                )
                continue

            fact_text = (
                f"{clean_key}: {clean_val}"
                if (clean_key and clean_val and clean_key.lower() not in clean_val.lower())
                else (clean_key or clean_val)
            )
            fact_text = re.sub(r"\s+", " ", fact_text).strip()
            norm_fact = fact_text.lower()
            if (
                len(fact_text) < 5
                or len(fact_text) > 140
                or norm_fact in existing_facts
                or contains_sensitive_secret(fact_text)
            ):
                continue
            existing_facts.add(norm_fact)
            fid = f"fa_{int(datetime.now().timestamp() * 1000)}_{len(data['facts'])}"
            data["facts"].append(
                {"id": fid, "text": fact_text, "source": "auto", "updated_at": stamp}
            )
            changed = True
            added.append(
                {"kind": "fact", "label": fact_text, "value": "", "action": "saved"}
            )

        if changed:
            data["facts"] = data["facts"][-_MAX_FACTS:]
            _save_memory_locked(data)

    if changed:
        _notify_listener()
    return added
