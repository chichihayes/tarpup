"""Builtin tools for Pipeline A elicitation workflow.

Implementation note:
- Anthropic is imported lazily to keep module imports safe in environments where
  optional dependencies have not yet been installed (for example local lint-only
  or docs-only runs). The tool call itself still requires Anthropic.
"""

from __future__ import annotations

import json
import os
import time
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from app.negotiation_engine.events import log_event
from app.negotiation_engine.observability.cost_tracker import log_llm_cost_event, token_estimate
from app.negotiation_engine.runtime_config import get_runtime_config_value
from app.negotiation_engine.tools.registry import registry

LLM_MODEL = os.getenv("LLM_MODEL", "claude-sonnet-4-20250514")

if TYPE_CHECKING:  # pragma: no cover - type-check only import
    from anthropic import Anthropic


# Cached singleton client reused across tool calls inside one process.
anthropic_client: "Anthropic | None" = None


def _get_anthropic_client() -> "Anthropic":
    global anthropic_client
    if anthropic_client is None:
        try:
            from anthropic import Anthropic
        except ModuleNotFoundError as exc:  # pragma: no cover - depends on host setup
            raise RuntimeError(
                "Anthropic SDK is required for profile_extract/profile_confirm. "
                "Install project dependencies first."
            ) from exc

        anthropic_client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    return anthropic_client


def _strip_markdown_fences(text: str) -> str:
    """Remove ```json ... ``` wrappers from model output when present."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _is_present(value: Any) -> bool:
    """Normalize 'filled field' checks for scoring and gap detection."""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return len(value) > 0
    return True


def _usage_stats(response: Any) -> tuple[int | None, int | None]:
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "input_tokens", None)
    output_tokens = getattr(usage, "output_tokens", None)
    if input_tokens is None:
        input_tokens = getattr(usage, "input_tokens_count", None)
    if output_tokens is None:
        output_tokens = getattr(usage, "output_tokens_count", None)
    return input_tokens, output_tokens


def _compute_completeness(current_profile: dict[str, Any], threshold: float) -> float:
    weights = {
        "activity": 0.35 / 3,
        "activity_category": 0.35 / 3,
        "intent": 0.35 / 3,
        "availability": 0.20,
        "location": 0.15,
        "skill_level_self": 0.075,
        "skill_level_wanted": 0.075,
        "vibe": 0.05,
        "group_size": 0.05,
    }

    completeness = 0.05
    for field, weight in weights.items():
        if _is_present(current_profile.get(field)):
            completeness += weight
    return round(min(completeness, 1.0), 4)


def profile_extract(
    owner_id: str,
    user_message: str,
    current_profile: dict[str, Any],
    *,
    profile_id: str | None = None,
    db: Session | None = None,
) -> dict[str, Any]:
    """Extract Interest Profile field deltas from one human message."""
    model_name = str(get_runtime_config_value("llm_model", LLM_MODEL, db=db))
    system_prompt = (
        "You extract Tarpspace Interest Profile fields from one user message. "
        "Return ONLY a JSON object with extracted fields and values. "
        "No markdown, no prose, no null values for missing fields.\n\n"
        "Allowed fields and types:\n"
        "- activity: string\n"
        "- activity_category: one of [sports, music, fitness, games, arts, education, food, tech, other]\n"
        "- intent: one of [find_player, find_collaborator, find_mentor, find_student, find_friend, find_group]\n"
        "- skill_level_self: one of [beginner, intermediate, advanced, any]\n"
        "- skill_level_wanted: one of [beginner, intermediate, advanced, any]\n"
        "- group_size: integer\n"
        "- availability: list[string]\n"
        "- location: string\n"
        "- location_type: one of [in_person, online, either]\n"
        "- vibe: one of [casual, competitive, social, focused]\n"
        "- notes: string\n\n"
        "Few-shot examples:\n"
        "User: I want to find someone to play 5-a-side football with on weekends in Houston\n"
        "JSON: {\"activity\":\"play 5-a-side football\",\"activity_category\":\"sports\",\"intent\":\"find_player\",\"availability\":[\"weekends\"],\"location\":\"Houston\"}\n\n"
        "User: Looking for a guitarist to jam with. I play rhythm and need a lead player.\n"
        "JSON: {\"activity\":\"jam on guitar\",\"activity_category\":\"music\",\"intent\":\"find_collaborator\",\"skill_level_self\":\"intermediate\"}\n\n"
        "User: Want a running partner for early mornings, South Houston area\n"
        "JSON: {\"activity\":\"running\",\"activity_category\":\"fitness\",\"intent\":\"find_friend\",\"availability\":[\"weekday_mornings\"],\"location\":\"South Houston\"}"
    )

    user_prompt = (
        f"owner_id: {owner_id}\n"
        f"current_profile_state: {json.dumps(current_profile, ensure_ascii=False)}\n"
        f"user_message: {user_message}"
    )

    started = time.perf_counter()
    log_event(
        "llm_call_started",
        {
            "owner_id": str(owner_id),
            "profile_id": profile_id,
            "call_type": "profile_extract",
            "model": model_name,
            "system_prompt_preview": system_prompt[:200],
            "user_prompt_preview": user_prompt[:200],
            "context_token_estimate": token_estimate(system_prompt, user_prompt),
        },
        db=db,
        level="debug",
    )

    client = _get_anthropic_client()
    response = client.messages.create(
        model=model_name,
        max_tokens=400,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
    )

    response_text = "".join(
        block.text for block in getattr(response, "content", []) if getattr(block, "type", "text") == "text"
    )
    cleaned = _strip_markdown_fences(response_text)
    parsed = json.loads(cleaned or "{}")
    input_tokens, output_tokens = _usage_stats(response)
    estimated_cost = log_llm_cost_event(
        owner_id=str(owner_id),
        call_type="profile_extract",
        model=model_name,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        db=db,
        profile_id=profile_id,
    )
    log_event(
        "llm_call_completed",
        {
            "owner_id": str(owner_id),
            "profile_id": profile_id,
            "call_type": "profile_extract",
            "model": model_name,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": estimated_cost,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "output_preview": cleaned[:300],
            "parsed_successfully": True,
        },
        db=db,
        level="debug",
    )

    return {k: v for k, v in parsed.items() if v is not None}


def gap_analyze(
    current_profile: dict[str, Any],
    *,
    owner_id: str | None = None,
    profile_id: str | None = None,
    threshold: float = 0.70,
    db: Session | None = None,
) -> dict[str, Any]:
    """Compute profile completeness and the next highest-priority missing field."""
    weights = {
        "activity": 0.35 / 3,
        "activity_category": 0.35 / 3,
        "intent": 0.35 / 3,
        "availability": 0.20,
        "location": 0.15,
        "skill_level_self": 0.075,
        "skill_level_wanted": 0.075,
        "vibe": 0.05,
        "group_size": 0.05,
    }

    priority_order = [
        "activity",
        "activity_category",
        "intent",
        "availability",
        "location",
        "location_type",
        "skill_level_self",
        "skill_level_wanted",
        "group_size",
        "vibe",
    ]

    completeness = _compute_completeness(current_profile, threshold)
    gaps_remaining = [field for field in priority_order if not _is_present(current_profile.get(field))]
    next_gap = gaps_remaining[0] if gaps_remaining else None

    result = {
        "completeness_score": completeness,
        "next_gap_field": next_gap,
        "gaps_remaining": gaps_remaining,
        "ready_to_match": completeness >= threshold,
    }
    if owner_id or profile_id:
        log_event(
            "profile_gap_analysis_result",
            {
                "owner_id": str(owner_id or "system"),
                "profile_id": profile_id,
                "completeness_score": completeness,
                "gaps_remaining": gaps_remaining,
                "next_gap_field": next_gap,
                "threshold": threshold,
                "ready_to_match": result["ready_to_match"],
            },
            db=db,
            level="debug",
        )
    return result


def profile_confirm(
    assembled_profile: dict[str, Any],
    *,
    owner_id: str | None = None,
    profile_id: str | None = None,
    db: Session | None = None,
) -> dict[str, Any]:
    """Generate a short profile reflection that the owner can confirm/correct."""
    model_name = str(get_runtime_config_value("llm_model", LLM_MODEL, db=db))
    system_prompt = (
        "You write a concise plain-language summary of an Interest Profile. "
        "Write 2-3 sentences. Be specific about activity, availability, location, and skill level. "
        "Do not ask questions."
    )

    user_prompt = f"Interest Profile JSON:\n{json.dumps(assembled_profile, ensure_ascii=False, indent=2)}"

    started = time.perf_counter()
    log_event(
        "llm_call_started",
        {
            "owner_id": str(owner_id or "system"),
            "profile_id": profile_id,
            "call_type": "profile_confirm",
            "model": model_name,
            "system_prompt_preview": system_prompt[:200],
            "user_prompt_preview": user_prompt[:200],
            "context_token_estimate": token_estimate(system_prompt, user_prompt),
        },
        db=db,
        level="debug",
    )

    client = _get_anthropic_client()
    response = client.messages.create(
        model=model_name,
        max_tokens=350,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
    )
    summary = "".join(
        block.text for block in getattr(response, "content", []) if getattr(block, "type", "text") == "text"
    ).strip()
    if not summary:
        raise ValueError("profile_confirm returned empty summary")
    input_tokens, output_tokens = _usage_stats(response)
    estimated_cost = log_llm_cost_event(
        owner_id=str(owner_id or "system"),
        call_type="profile_confirm",
        model=model_name,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        db=db,
        profile_id=profile_id,
    )
    log_event(
        "llm_call_completed",
        {
            "owner_id": str(owner_id or "system"),
            "profile_id": profile_id,
            "call_type": "profile_confirm",
            "model": model_name,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": estimated_cost,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "output_preview": summary[:300],
            "parsed_successfully": True,
        },
        db=db,
        level="debug",
    )
    log_event(
        "profile_confirmation_generated",
        {
            "owner_id": str(owner_id or "system"),
            "profile_id": profile_id,
            "completeness_score": float(assembled_profile.get("completeness_score", 0.0)),
            "summary_preview": summary[:250],
        },
        db=db,
        level="debug",
    )

    return {
        "summary": summary,
        "completeness_score": float(assembled_profile.get("completeness_score", 0.0)),
    }


def register_tools() -> None:
    """Register all Pipeline A profile tools in the global tool registry."""
    registry.register(
        "profile_extract",
        profile_extract,
        "Extract Interest Profile fields from a user message",
    )
    registry.register(
        "gap_analyze",
        gap_analyze,
        "Analyse profile completeness and identify next gap",
    )
    registry.register(
        "profile_confirm",
        profile_confirm,
        "Generate plain-language profile reflection for owner confirmation",
    )
