"""Pipeline A stage implementations."""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Any

from app.db.models import InterestProfile
from app.negotiation_engine.events import log_event
from app.negotiation_engine.observability.cost_tracker import log_llm_cost_event, token_estimate
from app.negotiation_engine.runtime_config import get_runtime_config_value

if TYPE_CHECKING:  # pragma: no cover
    from anthropic import Anthropic


_QUESTION_BY_GAP = {
    "activity": "What activity are you looking to do together?",
    "activity_category": "Which activity category best fits this activity?",
    "intent": "Are you looking for a partner, collaborator, mentor, student, friend, or group?",
    "availability": "What days or times are you available?",
    "location": "What location should we use for this activity?",
    "location_type": "Would you prefer in person, online, or either?",
    "skill_level_self": "What is your current skill level?",
    "skill_level_wanted": "What skill level are you hoping to connect with?",
    "group_size": "Are you looking for one person or a small group?",
    "vibe": "What vibe are you looking for (casual, competitive, social, or focused)?",
}

_anthropic_client: "Anthropic | None" = None


def _get_anthropic_client() -> "Anthropic":
    global _anthropic_client
    if _anthropic_client is None:
        try:
            from anthropic import Anthropic
        except ModuleNotFoundError as exc:  # pragma: no cover
            raise RuntimeError("Anthropic SDK is required for ask_question generation") from exc
        _anthropic_client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    return _anthropic_client


def _profile_to_dict(profile: InterestProfile) -> dict[str, Any]:
    return {
        "activity": profile.activity,
        "activity_category": profile.activity_category,
        "intent": profile.intent,
        "skill_level_self": profile.skill_level_self,
        "skill_level_wanted": profile.skill_level_wanted,
        "group_size": profile.group_size,
        "availability": profile.availability,
        "location": profile.location,
        "location_type": profile.location_type,
        "vibe": profile.vibe,
        "notes": profile.notes,
        "autonomy_level": profile.autonomy_level,
        "completeness_score": profile.completeness_score,
        "is_active": profile.is_active,
    }


def _normalize_for_gap_analysis(profile: dict[str, Any]) -> dict[str, Any]:
    """Treat bootstrap defaults as empty until owner provides specifics."""
    normalized = dict(profile)
    if not (normalized.get("activity") or "").strip():
        normalized["activity"] = None
        # category/intent are required at DB-level, but defaults should not score as user-provided.
        if normalized.get("activity_category") == "other":
            normalized["activity_category"] = None
        if normalized.get("intent") == "find_friend":
            normalized["intent"] = None
    return normalized


def _generate_gap_question(
    next_gap_field: str | None,
    profile: dict[str, Any],
    *,
    owner_id: str | None = None,
    profile_id: str | None = None,
    db=None,
) -> str:
    """Generate one targeted question for the current highest-priority gap."""
    if not next_gap_field:
        return "Could you share one more detail to help me refine your Interest Profile?"

    # Graceful fallback for local environments without API credentials.
    if not os.getenv("ANTHROPIC_API_KEY"):
        return _QUESTION_BY_GAP.get(next_gap_field, "What detail should we clarify next?")

    client = _get_anthropic_client()
    model = str(get_runtime_config_value("llm_model", os.getenv("LLM_MODEL", "claude-sonnet-4-20250514"), db=db))
    prompt = (
        "You are a social matching assistant. Ask exactly one short clarifying question "
        "for the highest-priority missing Interest Profile field. "
        "No preamble, no bullet points, one sentence ending in '?'.\n\n"
        f"missing_field: {next_gap_field}\n"
        f"current_profile: {profile}"
    )
    started = time.perf_counter()
    log_event(
        "llm_call_started",
        {
            "owner_id": str(owner_id or "system"),
            "profile_id": profile_id,
            "call_type": "gap_question",
            "model": model,
            "system_prompt_preview": "",
            "user_prompt_preview": prompt[:200],
            "context_token_estimate": token_estimate(prompt),
        },
        db=db,
        level="debug",
    )

    response = client.messages.create(
        model=model,
        max_tokens=200,
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(
        block.text for block in getattr(response, "content", []) if getattr(block, "type", "text") == "text"
    ).strip()
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "input_tokens", None)
    output_tokens = getattr(usage, "output_tokens", None)
    estimated_cost = log_llm_cost_event(
        owner_id=str(owner_id or "system"),
        call_type="gap_question",
        model=model,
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
            "call_type": "gap_question",
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost_usd": estimated_cost,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "output_preview": text[:300],
            "parsed_successfully": True,
        },
        db=db,
        level="debug",
    )
    return text or _QUESTION_BY_GAP.get(next_gap_field, "What detail should we clarify next?")


def stage_extract(context: dict, executor) -> dict:
    existing_fields = [field for field, value in context["profile"].items() if _is_present_for_debug(value)]
    context["fields_already_present"] = existing_fields
    result = executor.execute(
        "profile_extract",
        owner_id=context["owner_id"],
        user_message=context["user_message"],
        current_profile=context["profile"],
        profile_id=str(context["profile_row"].id) if context.get("profile_row") else None,
        db=context.get("db"),
    )
    if not result.success:
        context["halt"] = True
        context["error"] = result.error_message or "profile_extract failed"
        return context

    delta = result.data or {}
    context["profile_delta"] = delta
    context["profile"].update(delta)
    return context


def stage_gap_analyze(context: dict, executor) -> dict:
    normalized = _normalize_for_gap_analysis(context["profile"])
    threshold = float(get_runtime_config_value("completeness_threshold", 0.70, db=context.get("db")))
    result = executor.execute(
        "gap_analyze",
        current_profile=normalized,
        owner_id=context.get("owner_id"),
        profile_id=str(context["profile_row"].id) if context.get("profile_row") else None,
        threshold=threshold,
        db=context.get("db"),
    )
    if not result.success:
        context["halt"] = True
        context["error"] = result.error_message or "gap_analyze failed"
        return context

    data = result.data or {}
    context["completeness_score"] = float(data.get("completeness_score", 0.0))
    context["gaps_remaining"] = data.get("gaps_remaining", [])
    context["next_gap_field"] = data.get("next_gap_field")
    context["ready_to_match"] = bool(data.get("ready_to_match", False))
    return context


def stage_ask_question(context: dict, executor) -> dict:  # noqa: ARG001 - signature standardised
    if context.get("ready_to_match"):
        return context

    started = time.perf_counter()
    used_llm = bool(os.getenv("ANTHROPIC_API_KEY"))
    question = _generate_gap_question(
        context.get("next_gap_field"),
        context.get("profile", {}),
        owner_id=context.get("owner_id"),
        profile_id=str(context["profile_row"].id) if context.get("profile_row") else None,
        db=context.get("db"),
    )
    context["agent_message_kind"] = "question"
    context["agent_response"] = question
    log_event(
        "profile_gap_question_generated",
        {
            "owner_id": str(context.get("owner_id", "system")),
            "profile_id": str(context["profile_row"].id) if context.get("profile_row") else None,
            "next_gap_field": context.get("next_gap_field"),
            "question_preview": question[:200],
            "used_llm": used_llm,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        },
        db=context.get("db"),
        level="debug",
    )
    return context


def stage_score(context: dict, executor) -> dict:  # noqa: ARG001 - signature standardised
    session = context["db"]
    profile_row: InterestProfile = context["profile_row"]
    delta = context.get("profile_delta", {})

    for field, value in delta.items():
        if hasattr(profile_row, field):
            old_value = getattr(profile_row, field)
            setattr(profile_row, field, value)
            log_event(
                "profile_updated",
                {
                    "owner_id": str(profile_row.owner_id),
                    "profile_id": str(profile_row.id),
                    "field_changed": field,
                    "old_value": old_value,
                    "new_value": value,
                    "source": "profile_extract",
                },
                db=session,
            )

    profile_row.completeness_score = float(context.get("completeness_score", 0.0))
    session.add(profile_row)
    session.flush()

    log_event(
        "extraction_completed",
        {
            "owner_id": str(profile_row.owner_id),
            "profile_id": str(profile_row.id),
            "message_id": context.get("message_id", "n/a"),
            "fields_extracted": list(delta.keys()),
            "fields_remaining": context.get("gaps_remaining", []),
            "completeness_score": profile_row.completeness_score,
            "latency_ms": 0,
        },
        db=session,
    )
    log_event(
        "profile_extraction_result",
        {
            "owner_id": str(profile_row.owner_id),
            "profile_id": str(profile_row.id),
            "message_text": str(context.get("user_message", ""))[:300],
            "fields_extracted": list(delta.keys()),
            "fields_already_present": context.get("fields_already_present", []),
            "fields_missed": context.get("fields_missed", []),
            "completeness_before": float(context.get("completeness_before", 0.0)),
            "completeness_after": float(context.get("completeness_score", 0.0)),
            "profile_delta": delta,
            "latency_ms": 0,
        },
        db=session,
        level="debug",
    )
    return context


def stage_confirm(context: dict, executor) -> dict:
    if not context.get("ready_to_match"):
        return context

    result = executor.execute(
        "profile_confirm",
        assembled_profile=context["profile"],
        owner_id=context.get("owner_id"),
        profile_id=str(context["profile_row"].id) if context.get("profile_row") else None,
        db=context.get("db"),
    )
    if not result.success:
        context["halt"] = True
        context["error"] = result.error_message or "profile_confirm failed"
        return context

    context["agent_message_kind"] = "confirm"
    context["agent_response"] = (result.data or {}).get("summary", "")
    return context


def _is_present_for_debug(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return bool(value)
    return True
