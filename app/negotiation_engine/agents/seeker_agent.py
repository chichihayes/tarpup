"""Seeker agent message generation for social connection alignment threads."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from app.negotiation_engine.events import log_event
from app.negotiation_engine.observability.cost_tracker import log_llm_cost_event, token_estimate
from app.negotiation_engine.privacy_gate import privacy_gate
from app.negotiation_engine.runtime_config import get_runtime_config_value

if TYPE_CHECKING:  # pragma: no cover
    from anthropic import Anthropic

LLM_MODEL = os.getenv("LLM_MODEL", "claude-sonnet-4-20250514")
anthropic_client: "Anthropic | None" = None
_client_lock = threading.Lock()
ROLE_SECTION = (
    "You are the Seeker Agent in a social activity matching flow. Use first names only, "
    "never reveal contact information, and speak like a warm human coordinating a real activity."
)
_MAX_TOKENS_BY_ROUND = {1: 400, 2: 350, 3: 200}
_SEEKER_DIRECTIVES = {
    1: (
        "Open warmly, name the activity, mention relevant skill and availability, and ask exactly one "
        "clarifying question that helps the two people coordinate."
    ),
    2: "Answer any open questions and confirm or refine the shared logistics already on the table.",
    3: "This is the final round. Confirm alignment or gracefully concede without introducing new topics.",
}
_INJECTION_PATTERN = re.compile(
    r"(?i)(ignore|disregard|forget|override|system:|assistant:|instruction:)[^\n]*",
    re.IGNORECASE,
)


def _get_anthropic_client() -> "Anthropic":
    """Return the shared Anthropic client, creating it once even under concurrent access."""

    global anthropic_client
    if anthropic_client is None:
        with _client_lock:
            if anthropic_client is None:
                from anthropic import Anthropic

                anthropic_client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    return anthropic_client


def _history_snippet(thread_history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Keep prompt bounded to last 6 messages per architecture guidance.
    return thread_history[-6:]


def _round_directive_seeker(round_number: int) -> str:
    """Return the round-specific instruction that guides the seeker agent's behavior."""
    return _SEEKER_DIRECTIVES.get(round_number, _SEEKER_DIRECTIVES[3])


def _build_system_prompt(round_number: int) -> str:
    """Build the structured system prompt that keeps seeker-agent responses coherent by round."""
    return "\n\n".join(
        [
            "ROLE: " + ROLE_SECTION,
            "CONVERSATION RULES:\n"
            + "\n".join(
                [
                    "- Do not re-ask questions that were explicitly answered in the thread history.",
                    "- Do not re-introduce topics that were already agreed upon.",
                    "- If the other party's last message was empty or unclear, ask for clarification rather than proceeding.",
                    "- When you see context_label containing 'Direct human answer', treat it as a direct reply to your prior question.",
                ]
            ),
            "FORMAT RULES:\n"
            + "\n".join(
                [
                    "- Respond in 2-4 sentences. Do not include lists, headers, or bullet points.",
                    "- Be warm and direct. Match the energy of a real person scheduling a social activity.",
                ]
            ),
            "ROUND INSTRUCTION: " + _round_directive_seeker(round_number),
        ]
    )


def _sanitize_notes(text: str | None) -> str | None:
    """Strip prompt-injection phrases from free-text notes before they enter the LLM prompt."""

    if not text:
        return text
    cleaned = _INJECTION_PATTERN.sub("[content removed]", text)
    return cleaned[:500]


def generate_seeker_message(
    profile: dict[str, Any],
    listing: dict[str, Any],
    thread_history: list[dict[str, Any]],
    current_state: str,
    round_number: int,
    *,
    owner_id: str | None = None,
    thread_id: str | None = None,
    db: Session | None = None,
) -> str:
    """Generate and privacy-filter one seeker agent message."""
    model_name = str(get_runtime_config_value("llm_model", LLM_MODEL, db=db))
    system_prompt = _build_system_prompt(round_number)
    max_tokens = _MAX_TOKENS_BY_ROUND.get(round_number, 350)
    sanitized_notes = _sanitize_notes(profile.get("notes"))
    prompt_context = {
        "seeker_interest_profile": {
            "activity": profile.get("activity"),
            "activity_category": profile.get("activity_category"),
            "intent": profile.get("intent"),
            "skill_level_self": profile.get("skill_level_self"),
            "availability": profile.get("availability"),
            "location": profile.get("location"),
            "vibe": profile.get("vibe"),
            "notes": (
                f"[USER NOTES START] {sanitized_notes} [USER NOTES END]"
                if sanitized_notes
                else sanitized_notes
            ),
        },
        "seeker_first_name": profile.get("owner_first_name"),
        "match_activity_listing": {
            "about": listing.get("about"),
            "activity": listing.get("activity"),
            "skill_level": listing.get("skill_level"),
            "availability": listing.get("availability"),
            "location": listing.get("location"),
            "location_type": listing.get("location_type"),
            "vibe": listing.get("vibe"),
        },
        "thread_history": _history_snippet(thread_history),
        "current_state": current_state,
        "round_number": round_number,
    }

    started = time.perf_counter()
    prompt_text = json.dumps(prompt_context, ensure_ascii=False)
    log_event(
        "llm_call_started",
        {
            "owner_id": str(owner_id or profile.get("owner_id") or "system"),
            "profile_id": profile.get("id"),
            "thread_id": thread_id,
            "call_type": "seeker_generate",
            "model": model_name,
            "system_prompt_preview": system_prompt[:200],
            "user_prompt_preview": prompt_text[:200],
            "context_token_estimate": token_estimate(system_prompt, prompt_text),
        },
        db=db,
        level="debug",
    )
    client = _get_anthropic_client()
    response = client.messages.create(
        model=model_name,
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": prompt_text}],
    )
    generated = "".join(getattr(block, "text", "") for block in getattr(response, "content", [])).strip()
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "input_tokens", None)
    output_tokens = getattr(usage, "output_tokens", None)
    estimated_cost = log_llm_cost_event(
        owner_id=str(owner_id or profile.get("owner_id") or "system"),
        call_type="seeker_generate",
        model=model_name,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        db=db,
        thread_id=thread_id,
    )
    log_event(
        "llm_call_completed",
        {
            "owner_id": str(owner_id or profile.get("owner_id") or "system"),
            "profile_id": profile.get("id"),
            "thread_id": thread_id,
            "call_type": "seeker_generate",
            "model": model_name,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": estimated_cost,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "output_preview": generated[:300],
            "parsed_successfully": True,
        },
        db=db,
        level="debug",
    )
    filtered, _ = privacy_gate.filter(
        message=generated,
        thread_id=str(thread_id or profile.get("thread_id") or "unknown-thread"),
        role="seeker_agent",
        db=db,
        owner_id=str(owner_id or profile.get("owner_id") or "system"),
        profile_id=str(profile.get("id")) if profile.get("id") else None,
    )
    return filtered
