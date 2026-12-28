"""SQLite + FTS5 local execution trace store, efficiency telemetry, and user feedback.

Inspired by OpenJarvis's traces/store.py and cost-savings analytics.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any
import uuid

from app_paths import data_path
from security_guard import redact_credentials

DEFAULT_TRACES_PATH = data_path("jarvis_traces.db")
_TRACES_PATH = DEFAULT_TRACES_PATH
_TRACES_LOCK = threading.RLock()

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    started_at REAL NOT NULL DEFAULT 0.0,
    ended_at REAL NOT NULL DEFAULT 0.0,
    query TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT '',
    backend TEXT NOT NULL DEFAULT 'gemini',
    model TEXT NOT NULL DEFAULT '',
    complexity_tier TEXT NOT NULL DEFAULT 'simple',
    routing_mode TEXT NOT NULL DEFAULT 'auto',
    total_latency_ms REAL NOT NULL DEFAULT 0.0,
    ttft_ms REAL NOT NULL DEFAULT 0.0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
    estimated_savings_usd REAL NOT NULL DEFAULT 0.0,
    tools_used TEXT NOT NULL DEFAULT '[]',
    security_flags TEXT NOT NULL DEFAULT '[]',
    loop_triggers TEXT NOT NULL DEFAULT '[]',
    feedback INTEGER,
    feedback_note TEXT NOT NULL DEFAULT ''
);

CREATE VIRTUAL TABLE IF NOT EXISTS traces_fts USING fts5(
    trace_id,
    query,
    result,
    backend,
    model,
    content='traces',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS traces_fts_ai AFTER INSERT ON traces BEGIN
    INSERT INTO traces_fts(rowid, trace_id, query, result, backend, model)
    VALUES (new.id, new.trace_id, new.query, new.result, new.backend, new.model);
END;

CREATE TRIGGER IF NOT EXISTS traces_fts_ad AFTER DELETE ON traces BEGIN
    INSERT INTO traces_fts(traces_fts, rowid, trace_id, query, result, backend, model)
    VALUES ('delete', old.id, old.trace_id, old.query, old.result, old.backend, old.model);
END;

CREATE TRIGGER IF NOT EXISTS traces_fts_au AFTER UPDATE ON traces BEGIN
    INSERT INTO traces_fts(traces_fts, rowid, trace_id, query, result, backend, model)
    VALUES ('delete', old.id, old.trace_id, old.query, old.result, old.backend, old.model);
    INSERT INTO traces_fts(rowid, trace_id, query, result, backend, model)
    VALUES (new.id, new.trace_id, new.query, new.result, new.backend, new.model);
END;
"""


def set_traces_path(path: str | Path | None) -> Path:
    """Override SQLite traces database location cleanly (used primarily in tests)."""
    global _TRACES_PATH
    with _TRACES_LOCK:
        _TRACES_PATH = Path(path) if path else DEFAULT_TRACES_PATH
        return _TRACES_PATH


def get_traces_path() -> Path:
    with _TRACES_LOCK:
        return _TRACES_PATH


@contextmanager
def _connect_locked():
    path = _TRACES_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(_SCHEMA_SQL)
        yield conn
    finally:
        conn.close()


def record_trace(
    *,
    query: str,
    result: str,
    backend: str = "gemini",
    model: str = "",
    complexity_tier: str = "simple",
    routing_mode: str = "auto",
    total_latency_ms: float = 0.0,
    ttft_ms: float = 0.0,
    input_tokens: int = 0,
    output_tokens: int = 0,
    estimated_cost_usd: float = 0.0,
    estimated_savings_usd: float = 0.0,
    tools_used: list[str] | None = None,
    security_flags: list[str] | None = None,
    loop_triggers: list[str] | None = None,
    started_at: float | None = None,
    ended_at: float | None = None,
) -> str:
    """Persist one completed interaction trace locally and return its trace_id."""
    trace_id = f"tr_{uuid.uuid4().hex[:12]}"
    now_ts = time.time()
    s_at = float(started_at if started_at is not None else now_ts)
    e_at = float(ended_at if ended_at is not None else now_ts)
    clean_query = redact_credentials(query)[:4000]
    clean_result = redact_credentials(result)[:8000]
    created_at = datetime.now().isoformat(timespec="seconds")

    with _TRACES_LOCK:
        with _connect_locked() as conn:
            conn.execute(
                """
                INSERT INTO traces (
                    trace_id, created_at, started_at, ended_at, query, result,
                    backend, model, complexity_tier, routing_mode,
                    total_latency_ms, ttft_ms, input_tokens, output_tokens,
                    estimated_cost_usd, estimated_savings_usd,
                    tools_used, security_flags, loop_triggers
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trace_id,
                    created_at,
                    s_at,
                    e_at,
                    clean_query,
                    clean_result,
                    (backend or "gemini").strip().lower(),
                    str(model or ""),
                    str(complexity_tier or "simple"),
                    str(routing_mode or "auto"),
                    round(max(0.0, float(total_latency_ms)), 2),
                    round(max(0.0, float(ttft_ms)), 2),
                    max(0, int(input_tokens)),
                    max(0, int(output_tokens)),
                    round(max(0.0, float(estimated_cost_usd)), 6),
                    round(max(0.0, float(estimated_savings_usd)), 6),
                    json.dumps(list(tools_used or []), ensure_ascii=False),
                    json.dumps(list(security_flags or []), ensure_ascii=False),
                    json.dumps(list(loop_triggers or []), ensure_ascii=False),
                ),
            )
            conn.commit()
    return trace_id


def update_trace_query(trace_id: str, query: str) -> bool:
    """Replace placeholder '(Voice command)' query text once async STT resolves."""
    tid = (trace_id or "").strip()
    clean_q = redact_credentials(query or "").strip()[:4000]
    if not tid or not clean_q:
        return False
    with _TRACES_LOCK:
        with _connect_locked() as conn:
            cur = conn.execute(
                "UPDATE traces SET query = ? WHERE trace_id = ?",
                (clean_q, tid),
            )
            conn.commit()
            return cur.rowcount > 0


def set_trace_feedback(trace_id: str, rating: int, note: str = "") -> bool:
    """Attach user feedback (+1 helpful / -1 needs work) to a recorded trace."""
    tid = (trace_id or "").strip()
    if not tid:
        return False
    norm_rating = 1 if int(rating) > 0 else (-1 if int(rating) < 0 else 0)
    with _TRACES_LOCK:
        with _connect_locked() as conn:
            cur = conn.execute(
                "UPDATE traces SET feedback = ?, feedback_note = ? WHERE trace_id = ?",
                (norm_rating, str(note or "")[:300], tid),
            )
            conn.commit()
            return cur.rowcount > 0


def list_recent_traces(limit: int = 12) -> list[dict[str, Any]]:
    """Return most recent recorded traces ordered newest-first."""
    lim = max(1, min(100, int(limit)))
    with _TRACES_LOCK:
        with _connect_locked() as conn:
            rows = conn.execute(
                """
                SELECT trace_id, created_at, query, backend, model, complexity_tier,
                       routing_mode, total_latency_ms, ttft_ms, input_tokens,
                       output_tokens, estimated_cost_usd, estimated_savings_usd,
                       tools_used, security_flags, loop_triggers, feedback
                FROM traces
                ORDER BY id DESC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        for jkey in ("tools_used", "security_flags", "loop_triggers"):
            try:
                item[jkey] = json.loads(item.get(jkey) or "[]")
            except json.JSONDecodeError:
                item[jkey] = []
        out.append(item)
    return out


def search_traces(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Full-text FTS5 search over recorded queries, replies, backends, and models."""
    q = (query or "").strip()
    if not q:
        return list_recent_traces(limit=limit)
    lim = max(1, min(50, int(limit)))
    # Build safe FTS5 prefix tokens.
    tokens = re.findall(r"[A-Za-z0-9_]+", q)
    if not tokens:
        return list_recent_traces(limit=limit)
    fts_expr = " AND ".join(f'"{tok}"*' for tok in tokens[:8])
    with _TRACES_LOCK:
        with _connect_locked() as conn:
            rows = conn.execute(
                """
                SELECT t.trace_id, t.created_at, t.query, t.result, t.backend, t.model,
                       t.complexity_tier, t.total_latency_ms, t.feedback
                FROM traces_fts f
                JOIN traces t ON t.id = f.rowid
                WHERE traces_fts MATCH ?
                ORDER BY t.id DESC
                LIMIT ?
                """,
                (fts_expr, lim),
            ).fetchall()
    return [dict(r) for r in rows]


def get_trace_summary(window_hours: int = 24) -> dict[str, Any]:
    """Aggregate turn count, latency, local offload percentage, tokens, and savings."""
    cutoff = time.time() - max(1, int(window_hours)) * 3600.0
    with _TRACES_LOCK:
        with _connect_locked() as conn:
            rows = conn.execute(
                """
                SELECT backend, model, total_latency_ms, ttft_ms,
                       input_tokens, output_tokens, estimated_cost_usd,
                       estimated_savings_usd, security_flags, loop_triggers, feedback
                FROM traces
                WHERE started_at >= ? OR started_at = 0
                """,
                (cutoff,),
            ).fetchall()

    total = len(rows)
    if total == 0:
        return {
            "window_hours": int(window_hours),
            "total_turns": 0,
            "local_turns": 0,
            "cloud_turns": 0,
            "local_offload_pct": 0.0,
            "avg_latency_ms": 0.0,
            "avg_ttft_ms": 0.0,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "estimated_cost_usd": 0.0,
            "estimated_savings_usd": 0.0,
            "security_warnings": 0,
            "loop_blocks": 0,
            "positive_feedback": 0,
            "negative_feedback": 0,
        }

    local_turns = 0
    cloud_turns = 0
    sum_lat = 0.0
    sum_ttft = 0.0
    ttft_cnt = 0
    in_tok = 0
    out_tok = 0
    cost_usd = 0.0
    savings_usd = 0.0
    sec_warns = 0
    loop_blocks = 0
    pos_fb = 0
    neg_fb = 0

    for r in rows:
        backend = str(r["backend"] or "").lower()
        if backend in ("ollama", "fast_routine", "local"):
            local_turns += 1
        else:
            cloud_turns += 1
        sum_lat += float(r["total_latency_ms"] or 0.0)
        ttft = float(r["ttft_ms"] or 0.0)
        if ttft > 0:
            sum_ttft += ttft
            ttft_cnt += 1
        in_tok += int(r["input_tokens"] or 0)
        out_tok += int(r["output_tokens"] or 0)
        cost_usd += float(r["estimated_cost_usd"] or 0.0)
        savings_usd += float(r["estimated_savings_usd"] or 0.0)
        try:
            sec_warns += len(json.loads(r["security_flags"] or "[]"))
        except json.JSONDecodeError:
            pass
        try:
            loop_blocks += len(json.loads(r["loop_triggers"] or "[]"))
        except json.JSONDecodeError:
            pass
        fb = r["feedback"]
        if fb is not None:
            if int(fb) > 0:
                pos_fb += 1
            elif int(fb) < 0:
                neg_fb += 1

    return {
        "window_hours": int(window_hours),
        "total_turns": total,
        "local_turns": local_turns,
        "cloud_turns": cloud_turns,
        "local_offload_pct": round((local_turns / total) * 100.0, 1),
        "avg_latency_ms": round(sum_lat / total, 1),
        "avg_ttft_ms": round(sum_ttft / ttft_cnt, 1) if ttft_cnt else 0.0,
        "total_input_tokens": in_tok,
        "total_output_tokens": out_tok,
        "estimated_cost_usd": round(cost_usd, 4),
        "estimated_savings_usd": round(savings_usd, 4),
        "security_warnings": sec_warns,
        "loop_blocks": loop_blocks,
        "positive_feedback": pos_fb,
        "negative_feedback": neg_fb,
    }


def clear_all_traces() -> None:
    """Delete all stored execution traces cleanly."""
    with _TRACES_LOCK:
        with _connect_locked() as conn:
            conn.execute("DELETE FROM traces")
            conn.commit()
