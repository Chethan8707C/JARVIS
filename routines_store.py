"""Persistent wall-clock/daily alarms and custom multi-step routines for J.A.R.V.I.S."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable

from app_paths import data_path

DEFAULT_ALARMS_PATH = data_path("jarvis_alarms.json")
DEFAULT_ROUTINES_PATH = data_path("jarvis_routines.json")

_ALARMS_PATH = DEFAULT_ALARMS_PATH
_ROUTINES_PATH = DEFAULT_ROUTINES_PATH

_SCHED_LOCK = threading.RLock()
_ROUTINE_LOCK = threading.RLock()
_ALARM_SEQ = 0

_SCHED_THREAD: threading.Thread | None = None
_SCHED_STOP = threading.Event()
_SCHED_WAKE = threading.Event()
_ALARM_FIRE_CALLBACK: Callable[[dict[str, Any]], None] | None = None
_ALARM_CHANGE_CALLBACK: Callable[[], None] | None = None
_ROUTINE_CHANGE_CALLBACK: Callable[[list[dict[str, Any]]], None] | None = None


def set_alarms_path(path: str | Path | None) -> Path:
    """Override alarms persistence file path (used primarily by isolated tests)."""
    global _ALARMS_PATH
    with _SCHED_LOCK:
        _ALARMS_PATH = Path(path) if path else DEFAULT_ALARMS_PATH
    _SCHED_WAKE.set()
    return _ALARMS_PATH


def get_alarms_path() -> Path:
    with _SCHED_LOCK:
        return _ALARMS_PATH


def set_routines_path(path: str | Path | None) -> Path:
    """Override routines persistence file path (used primarily by isolated tests)."""
    global _ROUTINES_PATH
    with _ROUTINE_LOCK:
        _ROUTINES_PATH = Path(path) if path else DEFAULT_ROUTINES_PATH
        return _ROUTINES_PATH


def get_routines_path() -> Path:
    with _ROUTINE_LOCK:
        return _ROUTINES_PATH


def set_alarm_callbacks(
    on_fire: Callable[[dict[str, Any]], None] | None = None,
    on_changed: Callable[[], None] | None = None,
) -> None:
    """Register listeners for wall-clock alarm firing and alarm list updates."""
    global _ALARM_FIRE_CALLBACK, _ALARM_CHANGE_CALLBACK
    _ALARM_FIRE_CALLBACK = on_fire
    _ALARM_CHANGE_CALLBACK = on_changed


def set_routine_change_listener(
    callback: Callable[[list[dict[str, Any]]], None] | None,
) -> None:
    """Register listener notified whenever saved custom routines change."""
    global _ROUTINE_CHANGE_CALLBACK
    _ROUTINE_CHANGE_CALLBACK = callback


def _notify_alarms_changed() -> None:
    cb = _ALARM_CHANGE_CALLBACK
    if cb is not None:
        try:
            cb()
        except Exception:  # noqa: BLE001
            pass


def _notify_routines_changed() -> None:
    cb = _ROUTINE_CHANGE_CALLBACK
    if cb is not None:
        try:
            cb(list_routine_entries())
        except Exception:  # noqa: BLE001
            pass


# -------------------- Wall-Clock & Daily Alarms --------------------


def normalize_repeat(repeat: str) -> str:
    """Normalize repeat cadence to 'once', 'daily', 'weekdays', or 'weekends'."""
    low = (repeat or "once").strip().lower()
    if any(k in low for k in ("weekday", "workday", "mon-fri", "mon to fri")):
        return "weekdays"
    if any(k in low for k in ("weekend", "sat-sun")):
        return "weekends"
    if any(k in low for k in ("daily", "everyday", "every day", "each day", "recurring", "always")):
        return "daily"
    return "once"


def parse_clock_time(raw_time: str) -> tuple[int, int, int] | None:
    """Parse wall-clock strings ('7:00 AM', '7am', '21:30', '14:05:10', '7.15 pm') -> (H24, M, S)."""
    raw = (raw_time or "").strip()
    if not raw:
        return None
    low = raw.lower().strip()
    if low == "noon":
        return 12, 0, 0
    if low == "midnight":
        return 0, 0, 0

    cleaned = re.sub(r"^(?:at|for|by|around)\s+", "", low)
    m = re.match(
        r"^(\d{1,2})(?:[:.](\d{1,2}))?(?::(\d{1,2}))?\s*(a\.?m\.?|p\.?m\.?)?$",
        cleaned.strip(),
    )
    if not m:
        return None

    hour = int(m.group(1))
    minute = int(m.group(2)) if m.group(2) is not None else 0
    second = int(m.group(3)) if m.group(3) is not None else 0
    ampm = (m.group(4) or "").replace(".", "")

    if minute < 0 or minute > 59 or second < 0 or second > 59:
        return None
    if ampm:
        if hour < 1 or hour > 12:
            return None
        if ampm == "am":
            hour = 0 if hour == 12 else hour
        elif ampm == "pm":
            hour = 12 if hour == 12 else hour + 12
    else:
        if hour < 0 or hour > 23:
            return None
    return hour, minute, second


def format_time_12h(hour24: int, minute: int, second: int = 0) -> str:
    """Return human-friendly clock time like '7:00 AM' or '9:15 PM'."""
    suffix = "AM" if hour24 < 12 else "PM"
    h12 = hour24 % 12
    if h12 == 0:
        h12 = 12
    if second:
        return f"{h12}:{minute:02d}:{second:02d} {suffix}"
    return f"{h12}:{minute:02d} {suffix}"


def _matches_repeat_day(dt: datetime, repeat: str) -> bool:
    wd = dt.weekday()
    if repeat == "weekdays":
        return wd < 5
    if repeat == "weekends":
        return wd >= 5
    return True


def compute_next_fire_ts(
    hour24: int,
    minute: int,
    second: int = 0,
    repeat: str = "once",
    now_dt: datetime | None = None,
) -> float:
    """Compute the next local wall-clock Unix timestamp matching (hour24, minute, second, repeat)."""
    now = now_dt or datetime.now()
    rep = normalize_repeat(repeat)
    candidate = now.replace(hour=hour24, minute=minute, second=second, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    if rep in ("weekdays", "weekends"):
        for _ in range(8):
            if _matches_repeat_day(candidate, rep):
                break
            candidate += timedelta(days=1)
    return candidate.timestamp()


def _load_alarms_locked() -> list[dict[str, Any]]:
    path = _ALARMS_PATH
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [dict(item) for item in raw if isinstance(item, dict)]
    except (OSError, json.JSONDecodeError):
        pass
    return []


def _save_alarms_locked(alarms: list[dict[str, Any]]) -> None:
    path = _ALARMS_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(alarms, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def reconcile_alarms(now_dt: datetime | None = None) -> list[dict[str, Any]]:
    """Advance stale recurring alarms cleanly and prune stale expired one-shot alarms."""
    now = now_dt or datetime.now()
    now_ts = now.timestamp()
    today_str = now.strftime("%Y-%m-%d")
    changed = False

    with _SCHED_LOCK:
        alarms = _load_alarms_locked()
        kept: list[dict[str, Any]] = []
        for al in alarms:
            if not al.get("enabled", True):
                continue
            repeat = normalize_repeat(str(al.get("repeat", "once")))
            h24 = int(al.get("hour", 0))
            minute = int(al.get("minute", 0))
            sec = int(al.get("second", 0))
            next_ts = float(al.get("next_fire_ts", 0.0) or 0.0)

            if next_ts <= now_ts - 120.0:
                changed = True
                if repeat == "once":
                    continue
                al["next_fire_ts"] = compute_next_fire_ts(h24, minute, sec, repeat, now)
            elif al.get("last_fired_date") == today_str and next_ts <= now_ts + 5.0:
                if repeat == "once":
                    changed = True
                    continue
                al["next_fire_ts"] = compute_next_fire_ts(
                    h24, minute, sec, repeat, now + timedelta(seconds=60)
                )
                changed = True
            kept.append(al)

        if changed:
            _save_alarms_locked(kept)
        return kept


def add_or_update_alarm(
    time_str: str,
    label: str = "Alarm",
    repeat: str = "once",
    now_dt: datetime | None = None,
) -> tuple[bool, dict[str, Any] | None, str]:
    """Create or update a persistent wall-clock / recurring alarm."""
    global _ALARM_SEQ
    parsed = parse_clock_time(time_str)
    if parsed is None:
        return (
            False,
            None,
            f"I couldn't understand clock time '{time_str}'. Try something like '7:00 AM' or '21:30'.",
        )
    h24, minute, sec = parsed
    rep = normalize_repeat(repeat)
    now = now_dt or datetime.now()
    fire_ts = compute_next_fire_ts(h24, minute, sec, rep, now)
    clean_label = (label or "Alarm").strip()
    display_time = format_time_12h(h24, minute, sec)

    with _SCHED_LOCK:
        _ALARM_SEQ += 1
        alarms = reconcile_alarms(now)
        aid = f"al_{int(now.timestamp() * 1000)}_{_ALARM_SEQ}"
        item = {
            "id": aid,
            "label": clean_label,
            "hour": h24,
            "minute": minute,
            "second": sec,
            "time_24h": f"{h24:02d}:{minute:02d}" + (f":{sec:02d}" if sec else ""),
            "time_display": display_time,
            "repeat": rep,
            "enabled": True,
            "next_fire_ts": fire_ts,
            "last_fired_date": "",
        }
        # Avoid duplicate alarm with identical clock time & label
        alarms = [
            existing
            for existing in alarms
            if not (
                existing.get("hour") == h24
                and existing.get("minute") == minute
                and existing.get("second", 0) == sec
                and str(existing.get("label", "")).strip().lower() == clean_label.lower()
            )
        ]
        alarms.append(item)
        _save_alarms_locked(alarms)

    _SCHED_WAKE.set()
    _notify_alarms_changed()
    rep_phrase = "" if rep == "once" else f" ({rep})"
    return True, item, f"Got it, set {clean_label} alarm for {display_time}{rep_phrase}."


def list_scheduled_alarms(now_ts: float | None = None) -> list[dict[str, Any]]:
    """Return active scheduled alarms sorted soonest-first."""
    now = time.time() if now_ts is None else float(now_ts)
    with _SCHED_LOCK:
        alarms = [al for al in _load_alarms_locked() if al.get("enabled", True)]
    out: list[dict[str, Any]] = []
    for al in alarms:
        fire_ts = float(al.get("next_fire_ts", 0.0) or 0.0)
        rem_sec = max(0, int(round(fire_ts - now)))
        rep = str(al.get("repeat", "once"))
        rep_tag = "" if rep == "once" else f" [{rep}]"
        disp = str(al.get("time_display") or al.get("time_24h") or "")
        out.append(
            {
                "id": str(al.get("id", "")),
                "label": f"{al.get('label', 'Alarm')} ({disp}{rep_tag})",
                "raw_label": str(al.get("label", "Alarm")),
                "time_display": disp,
                "time_24h": str(al.get("time_24h", "")),
                "repeat": rep,
                "next_fire_ts": fire_ts,
                "remaining_seconds": rem_sec,
                "kind": "alarm",
            }
        )
    out.sort(key=lambda item: item["remaining_seconds"])
    return out


def remove_or_cancel_alarm(target: str = "all") -> tuple[int, str]:
    """Cancel one alarm by id, time, or label, or 'all' scheduled alarms."""
    q = (target or "all").strip().lower()
    cancelled = 0
    with _SCHED_LOCK:
        alarms = _load_alarms_locked()
        if q in ("all", "*"):
            cancelled = len(alarms)
            kept: list[dict[str, Any]] = []
        else:
            kept = []
            for al in alarms:
                aid = str(al.get("id", "")).lower()
                lbl = str(al.get("label", "")).lower()
                disp = str(al.get("time_display", "")).lower()
                t24 = str(al.get("time_24h", "")).lower()
                if q == aid or q in lbl or q in disp or q == t24:
                    cancelled += 1
                else:
                    kept.append(al)
        if cancelled > 0:
            _save_alarms_locked(kept)

    if cancelled <= 0:
        return 0, f"No matching alarm found for '{target}'."
    _SCHED_WAKE.set()
    _notify_alarms_changed()
    return cancelled, f"Cancelled {cancelled} alarm(s)."


def check_and_fire_due_alarms(now_dt: datetime | None = None) -> list[dict[str, Any]]:
    """Evaluate all alarms against wall-clock time, advancing recurring ones and firing callbacks."""
    now = now_dt or datetime.now()
    now_ts = now.timestamp()
    today_str = now.strftime("%Y-%m-%d")
    due_list: list[dict[str, Any]] = []
    changed = False

    with _SCHED_LOCK:
        alarms = _load_alarms_locked()
        kept: list[dict[str, Any]] = []
        for al in alarms:
            if not al.get("enabled", True):
                continue
            fire_ts = float(al.get("next_fire_ts", 0.0) or 0.0)
            if fire_ts > now_ts:
                kept.append(al)
                continue

            changed = True
            rep = normalize_repeat(str(al.get("repeat", "once")))
            h24 = int(al.get("hour", 0))
            minute = int(al.get("minute", 0))
            sec = int(al.get("second", 0))
            already_today = str(al.get("last_fired_date", "")) == today_str
            # Only fire if due within the last 120 seconds and not already fired today (or sec precision)
            if (now_ts - fire_ts) <= 120.0 and (not already_today or sec > 0):
                due_list.append(dict(al))

            if rep != "once":
                al["last_fired_date"] = today_str
                al["next_fire_ts"] = compute_next_fire_ts(
                    h24,
                    minute,
                    sec,
                    rep,
                    now + timedelta(seconds=1),
                )
                kept.append(al)

        if changed:
            _save_alarms_locked(kept)

    if changed:
        _notify_alarms_changed()
    for al in due_list:
        if _ALARM_FIRE_CALLBACK is not None:
            try:
                _ALARM_FIRE_CALLBACK(al)
            except Exception:  # noqa: BLE001
                pass
    return due_list


def start_alarm_scheduler(
    on_fire: Callable[[dict[str, Any]], None] | None = None,
    on_changed: Callable[[], None] | None = None,
) -> None:
    """Start the background wall-clock alarm monitor thread cleanly."""
    global _SCHED_THREAD
    if on_fire is not None or on_changed is not None:
        set_alarm_callbacks(on_fire=on_fire, on_changed=on_changed)

    reconcile_alarms()
    if _SCHED_THREAD is not None and _SCHED_THREAD.is_alive():
        _SCHED_WAKE.set()
        return

    _SCHED_STOP.clear()
    _SCHED_WAKE.clear()

    def _loop() -> None:
        while not _SCHED_STOP.is_set():
            check_and_fire_due_alarms()
            now_ts = time.time()
            with _SCHED_LOCK:
                next_times = [
                    float(a.get("next_fire_ts", 0.0) or 0.0)
                    for a in _load_alarms_locked()
                    if a.get("enabled", True)
                ]
            if next_times:
                soonest = min(next_times)
                wait_s = max(0.2, min(10.0, soonest - now_ts))
            else:
                wait_s = 10.0
            _SCHED_WAKE.wait(timeout=wait_s)
            _SCHED_WAKE.clear()

    _SCHED_THREAD = threading.Thread(
        target=_loop,
        name="jarvis-alarm-scheduler",
        daemon=True,
    )
    _SCHED_THREAD.start()


def stop_alarm_scheduler() -> None:
    """Stop the background alarm scheduler cleanly on shutdown."""
    _SCHED_STOP.set()
    _SCHED_WAKE.set()


def format_alarms_prompt_block(limit: int = 8) -> str:
    """Summarize scheduled wall-clock alarms for Gemini awareness."""
    alarms = list_scheduled_alarms()[:limit]
    if not alarms:
        return ""
    summary = "; ".join(f"{a['raw_label']} at {a['time_display']} ({a['repeat']})" for a in alarms)
    return f"Active scheduled alarms: {summary}."


# -------------------- Custom Multi-Step Routines --------------------


def _slugify_routine_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")
    return slug or f"routine_{int(time.time())}"


def parse_single_step(raw_step: str) -> dict[str, str]:
    """Parse one plain-English routine action into a structured local action dict."""
    text = re.sub(r"^(?:then|and|also)\s+", "", (raw_step or "").strip(), flags=re.IGNORECASE).strip()
    low = text.lower()

    if not text:
        return {"action": "noop", "arg": "", "raw": ""}

    # Stay awake
    if "stay awake" in low or "keep awake" in low or "prevent sleep" in low or "don't sleep" in low:
        arg = "off" if any(k in low for k in ("disable", "off", "stop", "turn off")) else "on"
        return {"action": "keep_awake", "arg": arg, "raw": text}

    # Music playback
    m_music = re.match(
        r"^(?:play|start|put on|put)\s+(.+?)(?:\s+(?:music|songs?|playlist|tracks?))?$",
        text,
        flags=re.IGNORECASE,
    )
    if (
        any(k in low for k in ("music", "lo-fi", "lofi", "song", "playlist", "track"))
        and not low.startswith(("open spotify", "close spotify"))
    ):
        query = m_music.group(1).strip() if m_music else text
        query = re.sub(r"\b(?:some|my|a|the)\b", "", query, flags=re.IGNORECASE).strip() or "lofi"
        return {"action": "play_music", "arg": query, "raw": text}

    # Media pause/next/prev
    if re.match(r"^(?:pause|resume|stop music|next song|previous song|next track)\b", low):
        if "pause" in low:
            return {"action": "media", "arg": "pause", "raw": text}
        if "next" in low:
            return {"action": "media", "arg": "next", "raw": text}
        if "prev" in low:
            return {"action": "media", "arg": "previous", "raw": text}
        return {"action": "media", "arg": "play_pause", "raw": text}

    # Volume / brightness
    m_vol = re.search(r"\bvolume\b.*?(mute|unmute|up|down|\d{1,3})", low)
    if m_vol:
        return {"action": "volume", "arg": m_vol.group(1), "raw": text}

    m_bri = re.search(r"\bbrightness\b.*?(up|down|max|min|\d{1,3})", low)
    if m_bri:
        return {"action": "brightness", "arg": m_bri.group(1), "raw": text}

    # Wait
    m_wait = re.match(r"^wait\s+(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)?$", low)
    if m_wait:
        return {"action": "wait", "arg": m_wait.group(1), "raw": text}

    # Close app
    m_close = re.match(r"^(?:close|quit|exit|kill)\s+(.+)$", text, flags=re.IGNORECASE)
    if m_close:
        return {"action": "close_app", "arg": m_close.group(1).strip(), "raw": text}

    # Open website or URL
    m_open = re.match(r"^(?:open|launch|start)\s+(.+)$", text, flags=re.IGNORECASE)
    if m_open:
        target = m_open.group(1).strip()
        t_low = target.lower()
        if t_low.startswith(("http://", "https://")) or (
            "." in t_low and " " not in t_low and not t_low.endswith(".exe")
        ):
            return {"action": "open_website", "arg": target, "raw": text}
        if t_low in ("youtube", "gmail", "github", "chatgpt", "netflix", "drive", "whatsapp web"):
            return {"action": "open_website", "arg": target, "raw": text}
        return {"action": "open_app", "arg": target, "raw": text}

    return {"action": "command", "arg": text, "raw": text}


def parse_routine_steps(raw_steps: str | list[Any]) -> list[dict[str, str]]:
    """Parse structured JSON/list steps OR English step text into normalized step dicts."""
    if isinstance(raw_steps, list):
        items = raw_steps
    else:
        raw_str = (raw_steps or "").strip()
        if not raw_str:
            return []
        if raw_str.startswith("["):
            try:
                loaded = json.loads(raw_str)
                items = loaded if isinstance(loaded, list) else [raw_str]
            except json.JSONDecodeError:
                items = [raw_str]
        else:
            # Split by newline, semicolon, pipe, ', then ', or ', and ' / ','
            normalized = re.sub(r"\s*,\s*(?:and\s+then|then|and)\s+", "|", raw_str, flags=re.IGNORECASE)
            normalized = re.sub(r"\s+\band\b\s+", "|", normalized, flags=re.IGNORECASE)
            parts = re.split(r"[;\n|]+|,\s+", normalized)
            items = [p.strip() for p in parts if p.strip()]

    parsed_steps: list[dict[str, str]] = []
    for item in items:
        if isinstance(item, dict):
            act = str(item.get("action", "command")).strip()
            arg = str(item.get("arg", "")).strip()
            raw = str(item.get("raw", f"{act} {arg}")).strip()
            if act:
                parsed_steps.append({"action": act, "arg": arg, "raw": raw})
        elif isinstance(item, str) and item.strip():
            step = parse_single_step(item)
            if step["action"] != "noop":
                parsed_steps.append(step)
    return parsed_steps


def _load_routines_locked() -> dict[str, dict[str, Any]]:
    path = _ROUTINES_PATH
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _save_routines_locked(data: dict[str, dict[str, Any]]) -> None:
    path = _ROUTINES_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def save_routine_entry(
    name: str,
    actions: str | list[Any],
    trigger_phrases: str = "",
) -> tuple[bool, dict[str, Any] | None, str]:
    """Create or update a persistent custom multi-step routine."""
    clean_name = (name or "").strip().strip("\"'")
    if not clean_name:
        return False, None, "Give the routine a name, like 'Coding Mode'."

    steps = parse_routine_steps(actions)
    if not steps:
        return False, None, f"Couldn't find any steps to save for '{clean_name}'."

    rid = _slugify_routine_id(clean_name)
    triggers: list[str] = []
    for cand in [clean_name, *re.split(r"[,;\n|]+", trigger_phrases or "")]:
        norm = re.sub(r"\s+", " ", cand.strip().strip("\"'").lower())
        if norm and norm not in triggers:
            triggers.append(norm)

    entry = {
        "id": rid,
        "name": clean_name,
        "triggers": triggers,
        "steps": steps,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    with _ROUTINE_LOCK:
        data = _load_routines_locked()
        data[rid] = entry
        _save_routines_locked(data)

    _notify_routines_changed()
    steps_desc = ", ".join(s.get("raw") or f"{s['action']} {s['arg']}" for s in steps)
    return (
        True,
        entry,
        f"Saved routine '{clean_name}' ({len(steps)} steps: {steps_desc}). Just say '{triggers[0]}' anytime!",
    )


def list_routine_entries() -> list[dict[str, Any]]:
    """Return all saved custom routines cleanly."""
    with _ROUTINE_LOCK:
        data = _load_routines_locked()
    entries = list(data.values())
    entries.sort(key=lambda r: str(r.get("name", "")).lower())
    return entries


def find_routine(name_or_trigger: str) -> dict[str, Any] | None:
    """Find a routine by id, name, or trigger phrase."""
    q = re.sub(r"\s+", " ", (name_or_trigger or "").strip().strip("\"'").lower())
    if not q:
        return None
    q_stripped = re.sub(
        r"^(?:run|start|activate|enable|turn on|trigger)\s+(?:routine\s+)?",
        "",
        q,
    ).strip()

    with _ROUTINE_LOCK:
        data = _load_routines_locked()

    for rid, item in data.items():
        name_low = str(item.get("name", "")).strip().lower()
        trigs = [str(t).strip().lower() for t in item.get("triggers", [])]
        if q in (rid.lower(), name_low, *trigs) or q_stripped in (rid.lower(), name_low, *trigs):
            return dict(item)
    return None


def match_routine_trigger(user_text: str) -> dict[str, Any] | None:
    """Match direct spoken/typed invocation of a saved routine without hijacking edits/definitions."""
    raw = re.sub(r"\s+", " ", (user_text or "").strip())
    if not raw:
        return None
    low = raw.lower().strip(" .!?,\"'")
    # Never intercept routine creation/editing/deletion requests!
    if re.match(
        r"^(?:when\s+i\s+say|whenever\s+i\s+say|create|make|add|save|edit|update|delete|remove|forget|list|show)\b",
        low,
    ):
        return None
    if "when i say" in low or "whenever i say" in low:
        return None
    return find_routine(low)


def delete_routine_entry(name_or_id: str) -> tuple[bool, str]:
    """Delete one routine by id/name/trigger or 'all'."""
    q = (name_or_id or "").strip().lower()
    if not q:
        return False, "Which routine should I delete?"

    with _ROUTINE_LOCK:
        data = _load_routines_locked()
        if q in ("all", "*"):
            count = len(data)
            _save_routines_locked({})
            removed = count > 0
            msg = f"Deleted {count} routine(s)." if count else "No saved routines to delete."
        else:
            hit = find_routine(q)
            if hit and hit["id"] in data:
                rname = hit.get("name", hit["id"])
                del data[hit["id"]]
                _save_routines_locked(data)
                removed = True
                msg = f"Deleted routine '{rname}'."
            else:
                removed = False
                msg = f"Couldn't find routine '{name_or_id}'."

    if removed:
        _notify_routines_changed()
    return removed, msg


def format_routines_prompt_block(limit: int = 20) -> str:
    """Format saved routines for Gemini system prompt awareness."""
    entries = list_routine_entries()[:limit]
    if not entries:
        return ""
    lines = []
    for item in entries:
        trigs = ", ".join(item.get("triggers", [])[:3])
        steps = "; ".join(s.get("raw") or s.get("action", "") for s in item.get("steps", [])[:5])
        lines.append(f"  * {item.get('name')} (say: {trigs}) -> [{steps}]")
    return "SAVED CUSTOM ROUTINES (call run_routine when requested):\n" + "\n".join(lines)
