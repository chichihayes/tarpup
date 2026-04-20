"""LLM cost tracking helpers.

Provides token estimation and cost event logging for all LLM call sites
in the negotiation engine. Cost figures are estimates based on published
model pricing — they are logged for observability, not billing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.negotiation_engine.events import log_event

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

# Approximate cost per 1 000 tokens (USD) by model prefix.
# Input and output are averaged here — good enough for observability.
_COST_PER_1K: dict[str, float] = {
    "claude-opus": 0.015,
    "claude-sonnet": 0.003,
    "claude-haiku": 0.00025,
}
_DEFAULT_COST_PER_1K = 0.003

# Rough characters-per-token ratio used for prompt size estimation.
_CHARS_PER_TOKEN = 4


def token_estimate(*texts: str) -> int:
    """Return a rough token count for one or more text strings.

    Uses a simple character-based heuristic (4 chars ≈ 1 token) which is
    accurate enough for context-window budget checks and observability logs.

    Args:
        *texts: One or more strings to estimate together.

    Returns:
        Estimated total token count as an integer.
    """
    total_chars = sum(len(t) for t in texts if t)
    return max(1, total_chars // _CHARS_PER_TOKEN)


def estimate_llm_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Return an estimated cost in USD for a given model and token counts.

    Args:
        model:         Model name string (e.g. "claude-sonnet-4-20250514").
        input_tokens:  Number of input tokens.
        output_tokens: Number of output tokens.

    Returns:
        Estimated cost in USD as a float.
    """
    total_tokens = input_tokens + output_tokens
    rate = _DEFAULT_COST_PER_1K
    model_lower = (model or "").lower()
    for prefix, cost in _COST_PER_1K.items():
        if prefix in model_lower:
            rate = cost
            break
    return round((total_tokens / 1000) * rate, 6)


def log_llm_cost_event(
    owner_id: str,
    call_type: str,
    model: str,
    input_tokens: int | None,
    output_tokens: int | None,
    *,
    db: "Session | None" = None,
    thread_id: Any = None,
) -> float:
    """Log an LLM cost event and return the estimated cost in USD.

    Computes an estimated cost from token counts and the model's approximate
    price per 1 000 tokens, then emits a structured 'llm_cost' event to the
    activity log.

    Args:
        owner_id:      UUID string of the user who owns this call.
        call_type:     Label identifying the call site (e.g. "round_adjudication").
        model:         Model name string (e.g. "claude-sonnet-4-20250514").
        input_tokens:  Actual input token count from the API response, or None.
        output_tokens: Actual output token count from the API response, or None.
        db:            SQLAlchemy session — event is persisted when provided.
        thread_id:     UUID of the ConnectionThread, if applicable.

    Returns:
        Estimated cost in USD as a float (0.0 if tokens unavailable).
    """
    total_tokens = (input_tokens or 0) + (output_tokens or 0)

    # Find cost rate by matching model name prefix
    rate = _DEFAULT_COST_PER_1K
    model_lower = (model or "").lower()
    for prefix, cost in _COST_PER_1K.items():
        if prefix in model_lower:
            rate = cost
            break

    estimated_cost = (total_tokens / 1000) * rate

    log_event(
        "llm_cost",
        {
            "owner_id": owner_id,
            "call_type": call_type,
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "estimated_cost_usd": round(estimated_cost, 6),
            "thread_id": str(thread_id) if thread_id is not None else None,
        },
        db=db,
        level="debug",
    )

    return round(estimated_cost, 6)
