"""Structured LLM adjudication for deciding whether a negotiation round should pause.

This module is intentionally narrow: it evaluates the completed round after both agent messages
and both term-extraction payloads exist, then returns a compact ``AdjudicationResult`` describing
whether fresh human input is required. It does not mutate thread state or persist anything directly;
those responsibilities stay in the pipeline stages so workflow transitions remain deterministic.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy.orm import Session

from app.negotiation_engine.events import log_event
from app.negotiation_engine.models import AdjudicationResult
from app.negotiation_engine.observability.cost_tracker import log_llm_cost_event, token_estimate
from app.negotiation_engine.runtime_config import get_runtime_config_value

if TYPE_CHECKING:  # pragma: no cover
    from anthropic import Anthropic


LLM_MODEL = os.getenv("LLM_MODEL", "claude-sonnet-4-20250514")
anthropic_client: "Anthropic | None" = None
_client_lock = threading.Lock()
logger = structlog.get_logger(__name__)

_SYSTEM_PROMPT = (
    "You evaluate a completed negotiation round. "
    "Use structured context and transcript history as evidence. "
    "Treat a question as answered only when the answer is explicit in context or transcript. "
    "Do not infer, generalize, or guess from vague statements. "
    "If exact answer is missing, require human input. "
    "If human input is required, rewrite exactly one short user-facing question in plain language. "
    "Always call the provided tool and never return free text. "
    "When human input is required, also classify the gap_field from: location, availability, "
    "transport, skill_level, vibe, location_type, gender_preference, or general."
)


def _get_anthropic_client() -> "Anthropic":
    """Return the shared Anthropic client for adjudicator calls.

    The module uses the same double-checked locking pattern as the existing negotiation LLM
    wrappers so concurrent rounds do not race during first-use initialization.
    """

    global anthropic_client
    if anthropic_client is None:
        with _client_lock:
            if anthropic_client is None:
                from anthropic import Anthropic

                anthropic_client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    return anthropic_client


def adjudicate_round(
    context: dict[str, Any],
    *,
    owner_id: str | None = None,
    thread_id: str | None = None,
    db: Session | None = None,
) -> AdjudicationResult:
    """Evaluate one round and return a structured pause decision.

    The caller provides a normalized context dictionary so the adjudicator sees stable field names
    regardless of where the round originated. Any exception is allowed to bubble so the ToolExecutor
    can convert it into a failed ``ToolResult`` and let the pipeline apply the conservative fallback.
    """

    model_name = str(get_runtime_config_value("llm_model", LLM_MODEL, db=db))
    max_tokens = int(get_runtime_config_value("round_adjudicator_max_tokens", 256, db=db))
    prompt_payload = json.dumps(context, default=str, ensure_ascii=True, sort_keys=True)
    tool_schema: dict[str, Any] = {
        "name": "adjudicate_round_result",
        "description": "Return the structured pause decision for a completed negotiation round.",
        "input_schema": {
            "type": "object",
            "properties": {
                "should_pause": {"type": "boolean"},
                "pause_role": {
                    "type": ["string", "null"],
                    "enum": ["seeker_human", "match_human", None],
                },
                "user_question_rewrite": {"type": ["string", "null"]},
                "adjudication_reason": {"type": "string"},
                "confidence": {"type": "number"},
                "gap_field": {
                    "type": ["string", "null"],
                    "enum": [
                        "location", "availability", "transport",
                        "skill_level", "vibe", "location_type",
                        "gender_preference", "general", None,
                    ],
                },
                "fallback": {"type": "boolean"},
            },
            "required": [
                "should_pause",
                "pause_role",
                "user_question_rewrite",
                "adjudication_reason",
                "confidence",
            ],
        },
    }

    started = time.perf_counter()
    log_event(
        "llm_call_started",
        {
            "owner_id": str(owner_id or "system"),
            "thread_id": thread_id,
            "call_type": "round_adjudication",
            "model": model_name,
            "system_prompt_preview": _SYSTEM_PROMPT[:200],
            "user_prompt_preview": prompt_payload[:200],
            "context_token_estimate": token_estimate(prompt_payload),
        },
        db=db,
        level="debug",
    )

    client = _get_anthropic_client()
    response = client.messages.create(
        model=model_name,
        max_tokens=max_tokens,
        system=_SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": prompt_payload,
            }
        ],
        tools=[tool_schema],
        tool_choice={"type": "tool", "name": "adjudicate_round_result"},
    )

    tool_block = next(
        (block for block in getattr(response, "content", []) if getattr(block, "type", None) == "tool_use"),
        None,
    )
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "input_tokens", None)
    output_tokens = getattr(usage, "output_tokens", None)
    estimated_cost = log_llm_cost_event(
        owner_id=str(owner_id or "system"),
        call_type="round_adjudication",
        model=model_name,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        db=db,
        thread_id=thread_id,
    )

    if tool_block is None:
        logger.warning("round_adjudication_missing_tool_output", thread_id=thread_id)
        raise ValueError("round adjudicator did not return tool output")

    payload = getattr(tool_block, "input", None) or {}
    log_event(
        "llm_call_completed",
        {
            "owner_id": str(owner_id or "system"),
            "thread_id": thread_id,
            "call_type": "round_adjudication",
            "model": model_name,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": estimated_cost,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "output_preview": str(payload)[:300],
            "parsed_successfully": True,
        },
        db=db,
        level="debug",
    )
    return AdjudicationResult(**payload)
