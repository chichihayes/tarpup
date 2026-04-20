"""Structured term extraction for agent-to-agent connection messages."""

from __future__ import annotations

import os
import threading
import time
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy.orm import Session

from app.negotiation_engine.events import log_event
from app.negotiation_engine.models import ConnectionTerms
from app.negotiation_engine.observability.cost_tracker import log_llm_cost_event, token_estimate
from app.negotiation_engine.runtime_config import get_runtime_config_value

if TYPE_CHECKING:  # pragma: no cover
    from anthropic import Anthropic


LLM_MODEL = os.getenv("LLM_MODEL", "claude-sonnet-4-20250514")
anthropic_client: "Anthropic | None" = None
_client_lock = threading.Lock()
logger = structlog.get_logger(__name__)


def _get_anthropic_client() -> "Anthropic":
    """Return the shared Anthropic client, creating it once even under concurrent access."""

    global anthropic_client
    if anthropic_client is None:
        with _client_lock:
            if anthropic_client is None:
                from anthropic import Anthropic

                anthropic_client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    return anthropic_client


def _safe_defaults(*, term_extraction_failed: bool = False) -> ConnectionTerms:
    """Return the neutral fallback payload used when extraction cannot complete safely."""

    return ConnectionTerms(
        message_type="response",
        interest_confirmed=None,
        availability_shared=[],
        location_shared=None,
        skill_level_shared=None,
        questions_asked=[],
        declined=False,
        term_extraction_failed=term_extraction_failed,
    )


def extract_terms(
    agent_message: str,
    role: str,
    *,
    owner_id: str | None = None,
    thread_id: str | None = None,
    db: Session | None = None,
) -> ConnectionTerms:
    """Extract structured connection terms using forced tool_use output."""
    model_name = str(get_runtime_config_value("llm_model", LLM_MODEL, db=db))
    tool_schema: dict[str, Any] = {
        "name": "extract_connection_terms",
        "description": "Extract structured connection terms from one agent message.",
        "input_schema": {
            "type": "object",
            "properties": {
                "message_type": {
                    "type": "string",
                    "enum": [
                        "introduction",
                        "response",
                        "availability",
                        "question",
                        "agreement",
                        "declination",
                        "system",
                    ],
                },
                "interest_confirmed": {"type": ["boolean", "null"]},
                "availability_shared": {"type": "array", "items": {"type": "string"}},
                "location_shared": {"type": ["string", "null"]},
                "skill_level_shared": {"type": ["string", "null"]},
                "questions_asked": {"type": "array", "items": {"type": "string"}},
                "declined": {"type": "boolean", "default": False},
            },
            "required": [
                "message_type",
                "interest_confirmed",
                "availability_shared",
                "location_shared",
                "skill_level_shared",
                "questions_asked",
                "declined",
            ],
        },
    }

    try:
        started = time.perf_counter()
        prompt_text = f"role={role}\nmessage={agent_message}"
        log_event(
            "llm_call_started",
            {
                "owner_id": str(owner_id or "system"),
                "thread_id": thread_id,
                "call_type": "term_extract",
                "model": model_name,
                "system_prompt_preview": (
                    "You extract structured ConnectionTerms for social connection threads. "
                    "Always call the provided tool and do not return free text."
                )[:200],
                "user_prompt_preview": prompt_text[:200],
                "context_token_estimate": token_estimate(prompt_text),
            },
            db=db,
            level="debug",
        )
        client = _get_anthropic_client()
        response = client.messages.create(
            model=model_name,
            max_tokens=128,
            system=(
                "You extract structured ConnectionTerms for social connection threads. "
                "Always call the provided tool and do not return free text."
            ),
            messages=[
                {
                    "role": "user",
                    "content": prompt_text,
                }
            ],
            tools=[tool_schema],
            tool_choice={"type": "tool", "name": "extract_connection_terms"},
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
            call_type="term_extract",
            model=model_name,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            db=db,
            thread_id=thread_id,
        )
        if tool_block is None:
            log_event(
                "llm_call_completed",
                {
                    "owner_id": str(owner_id or "system"),
                    "thread_id": thread_id,
                    "call_type": "term_extract",
                    "model": model_name,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "estimated_cost_usd": estimated_cost,
                    "latency_ms": int((time.perf_counter() - started) * 1000),
                    "output_preview": "",
                    "parsed_successfully": False,
                },
                db=db,
                level="debug",
            )
            return _safe_defaults()

        payload = getattr(tool_block, "input", None) or {}
        log_event(
            "llm_call_completed",
            {
                "owner_id": str(owner_id or "system"),
                "thread_id": thread_id,
                "call_type": "term_extract",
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
        return ConnectionTerms(
            message_type=str(payload.get("message_type") or "response"),
            interest_confirmed=payload.get("interest_confirmed"),
            availability_shared=list(payload.get("availability_shared") or []),
            location_shared=payload.get("location_shared"),
            skill_level_shared=payload.get("skill_level_shared"),
            questions_asked=list(payload.get("questions_asked") or []),
            declined=bool(payload.get("declined", False)),
            term_extraction_failed=False,
        )
    except Exception as exc:
        logger.warning("term_extraction_failed", error=str(exc), thread_id=thread_id, role=role)
        return _safe_defaults(term_extraction_failed=True)
