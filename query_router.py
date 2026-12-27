"""Query complexity analyzer, adaptive model router, and cost/savings estimator.

Inspired by OpenJarvis's complexity scoring and routing architecture.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Iterable

VALID_ROUTING_MODES = ("auto", "speed", "quality")
DEFAULT_ROUTING_MODE = "auto"

_CODE_RE = re.compile(
    r"```|`[^`]+`|\b(?:def|class|import|from|function|const|let|var|SELECT|CREATE|async|await)\b|"
    r"=>|->|#include|traceback|exception|stack\s*trace",
    re.IGNORECASE,
)
_MATH_RE = re.compile(
    r"\b(?:solve|integral|equation|proof|derivative|matrix|theorem|calculate|compute|"
    r"probability|statistics|variance|regression|algorithm|complexity)\b",
    re.IGNORECASE,
)
_REASONING_RE = re.compile(
    r"\b(?:explain|analyze|compare|contrast|why|how does|step[- ]by[- ]step|trade-?offs?|"
    r"pros and cons|evaluate|architecture|design|debug|refactor|review|summarize|research)\b",
    re.IGNORECASE,
)
_MULTI_STEP_RE = re.compile(
    r"\b(?:step\s*\d|and also|after that|then\b.*\bthen\b|first\b.*\bthen|furthermore|in addition)\b",
    re.IGNORECASE | re.DOTALL,
)
_CREATIVE_RE = re.compile(
    r"\b(?:write|draft|compose|create|generate)\s+(?:a|an|the|some)?\s*"
    r"(?:code|script|program|essay|report|email|story|plan|briefing)\b",
    re.IGNORECASE,
)
_RESEARCH_RE = re.compile(
    r"\b(?:deep research|research|investigate|citations|sources|compare options|market analysis)\b",
    re.IGNORECASE,
)
_QUICK_CMD_RE = re.compile(
    r"^(?:hey|hi|hello|yo|ok|thanks|thank you|stop|pause|play|resume|next|previous|mute|unmute|"
    r"volume\s+(?:up|down)|open\s+\w+|close\s+\w+|time\b|what'?s the time|status)\b",
    re.IGNORECASE,
)
_THINKING_MODEL_RE = re.compile(
    r"qwen3|qwq|deepseek-r1|o1-|o3-|o4-|gemini-2\.5-pro|gemini-3.*pro",
    re.IGNORECASE,
)

# Output token headroom per tier (keeps casual voice snappy while giving code/research full room).
_TIER_MAX_TOKENS: dict[str, int] = {
    "trivial": 384,
    "simple": 768,
    "moderate": 2048,
    "complex": 4096,
    "very_complex": 8192,
}

# Approximate per-1M token pricing (USD) used only for local savings/spend estimates.
_MODEL_PRICING_PER_1M: tuple[tuple[str, float, float], ...] = (
    ("flash-lite", 0.10, 0.40),
    ("flash", 0.30, 2.50),
    ("pro", 1.25, 10.00),
)
_LOCAL_BASELINE_CLOUD_IN_1M = 0.30
_LOCAL_BASELINE_CLOUD_OUT_1M = 2.50


@dataclass(frozen=True)
class QueryComplexity:
    """Structured complexity assessment for one user prompt."""

    score: float
    tier: str
    suggested_max_tokens: int
    signals: dict[str, object] = field(default_factory=dict)


def normalize_routing_mode(mode: str | None) -> str:
    """Normalize adaptive routing mode to 'auto', 'speed', or 'quality'."""
    norm = (mode or DEFAULT_ROUTING_MODE).strip().lower()
    if norm in ("speed", "fast", "lite", "low_latency"):
        return "speed"
    if norm in ("quality", "best", "smart", "pro", "high"):
        return "quality"
    return "auto"


def adjust_tokens_for_model(base_tokens: int, model_name: str | None = None) -> int:
    """Double generation budget for reasoning/thinking models that spend hidden CoT tokens."""
    budget = max(256, int(base_tokens))
    if model_name and _THINKING_MODEL_RE.search(model_name):
        return min(16384, budget * 2)
    return budget


def analyze_query_complexity(query: str, model_hint: str | None = None) -> QueryComplexity:
    """Score prompt complexity in [0.0, 1.0] and pick a dynamic token tier."""
    text = (query or "").strip()
    if not text:
        return QueryComplexity(
            score=0.05,
            tier="trivial",
            suggested_max_tokens=adjust_tokens_for_model(_TIER_MAX_TOKENS["trivial"], model_hint),
            signals={"length": 0},
        )

    words = text.split()
    word_count = len(words)
    q_marks = text.count("?")

    has_code = bool(_CODE_RE.search(text))
    has_math = bool(_MATH_RE.search(text))
    has_reasoning = bool(_REASONING_RE.search(text))
    has_multi_step = bool(_MULTI_STEP_RE.search(text))
    has_creative = bool(_CREATIVE_RE.search(text))
    has_research = bool(_RESEARCH_RE.search(text))
    is_quick = bool(_QUICK_CMD_RE.match(text)) and word_count <= 7 and not (has_code or has_research)

    score = 0.0
    if word_count <= 5 and is_quick:
        score = 0.08
    else:
        score += min(0.22, word_count / 110.0)
        if has_code:
            score += 0.28
        if has_math:
            score += 0.20
        if has_reasoning:
            score += 0.18
        if has_multi_step:
            score += 0.16
        if has_creative:
            score += 0.14
        if has_research:
            score += 0.22
        if q_marks >= 2:
            score += 0.08
        if text.count("\n") >= 3:
            score += 0.10

    score = round(max(0.0, min(1.0, score)), 3)

    if score < 0.16:
        tier = "trivial"
    elif score < 0.34:
        tier = "simple"
    elif score < 0.56:
        tier = "moderate"
    elif score < 0.78:
        tier = "complex"
    else:
        tier = "very_complex"

    base_budget = _TIER_MAX_TOKENS[tier]
    return QueryComplexity(
        score=score,
        tier=tier,
        suggested_max_tokens=adjust_tokens_for_model(base_budget, model_hint),
        signals={
            "word_count": word_count,
            "has_code": has_code,
            "has_math": has_math,
            "has_reasoning": has_reasoning,
            "has_multi_step": has_multi_step,
            "has_creative": has_creative,
            "has_research": has_research,
            "is_quick": is_quick,
        },
    )


def select_gemini_model_order(
    complexity: QueryComplexity,
    candidates: Iterable[str],
    routing_mode: str = DEFAULT_ROUTING_MODE,
    env_override: str = "",
) -> list[str]:
    """Order candidate Gemini models to match query complexity and user routing mode."""
    ordered = [m.strip() for m in candidates if m and m.strip()]
    deduped: list[str] = []
    for m in ordered:
        if m not in deduped:
            deduped.append(m)
    if not deduped:
        return []

    if env_override.strip():
        env_m = env_override.strip()
        return [env_m, *[m for m in deduped if m != env_m]]

    mode = normalize_routing_mode(routing_mode)
    want_quality = mode == "quality" or (
        mode == "auto" and complexity.tier in ("complex", "very_complex")
    )

    if want_quality:
        # Prefer higher-capability Flash tiers first while retaining Lite fallbacks.
        def _rank_quality(model_name: str) -> tuple[int, int]:
            low = model_name.lower()
            if "pro" in low:
                tier_prio = 0
            elif "flash" in low and "lite" not in low:
                tier_prio = 1
            else:
                tier_prio = 2
            return (tier_prio, deduped.index(model_name))

        return sorted(deduped, key=_rank_quality)

    # Speed / auto-trivial / auto-moderate: keep low-latency Flash-Lite first.
    def _rank_speed(model_name: str) -> tuple[int, int]:
        low = model_name.lower()
        tier_prio = 0 if "lite" in low else 1
        return (tier_prio, deduped.index(model_name))

    return sorted(deduped, key=_rank_speed)


def estimate_token_count(text: str) -> int:
    """Fast heuristic token estimate (~4 chars/token) when provider omits token metadata."""
    cleaned = (text or "").strip()
    if not cleaned:
        return 0
    return max(1, (len(cleaned) + 3) // 4)


def estimate_turn_cost_and_savings(
    backend: str,
    model_name: str,
    input_tokens: int,
    output_tokens: int,
) -> tuple[float, float]:
    """Return (estimated_cost_usd, estimated_savings_usd) for one completed turn."""
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    b_low = (backend or "gemini").strip().lower()

    if b_low in ("ollama", "fast_routine", "local"):
        # Compute equivalent cloud spend saved by executing locally.
        saved = (
            (in_tok / 1_000_000.0) * _LOCAL_BASELINE_CLOUD_IN_1M
            + (out_tok / 1_000_000.0) * _LOCAL_BASELINE_CLOUD_OUT_1M
        )
        return 0.0, round(saved, 6)

    m_low = (model_name or "").lower()
    in_rate, out_rate = 0.30, 2.50
    for hint, r_in, r_out in _MODEL_PRICING_PER_1M:
        if hint in m_low:
            in_rate, out_rate = r_in, r_out
            break
    cost = (in_tok / 1_000_000.0) * in_rate + (out_tok / 1_000_000.0) * out_rate
    return round(cost, 6), 0.0
