"""Pipeline B stages for one negotiation round."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.db.models import ConnectionMessage
from app.negotiation_engine.constants import AWAITING_STATES, TERMINAL_STATES
from app.negotiation_engine.events import log_event
from app.negotiation_engine.models import ConnectionState
from app.negotiation_engine.runtime_config import get_runtime_config_value
from app.negotiation_engine.privacy_gate import privacy_gate
from app.negotiation_engine.tools.executor import ToolExecutor


def _safe_tool_data(result) -> dict:
    if not result.success:
        raise RuntimeError(result.error_message or f"Tool call failed: {result.tool_name}")
    return result.data or {}


def _owner_id_from_context(context: dict) -> str:
    profile = context.get("profile", {})
    if isinstance(profile, dict) and profile.get("owner_id"):
        return str(profile["owner_id"])
    thread = context.get("thread", {})
    if isinstance(thread, dict) and thread.get("owner_id"):
        return str(thread["owner_id"])
    return "system"


def _has_explicit_declination_message(context: dict) -> bool:
    seeker_terms = context.get("seeker_terms") or {}
    match_terms = context.get("match_terms") or {}
    return (
        seeker_terms.get("message_type") == "declination"
        or match_terms.get("message_type") == "declination"
    )


def _legacy_pause_payload(context: dict) -> dict:
    """Derive the pre-adjudicator pause decision from raw extracted question signals.

    This helper preserves the existing question-detection behavior so the pipeline can fall back
    cleanly when the adjudicator feature flag is disabled or when a defensive fallback is required.
    The payload shape mirrors the fields consumed later by ``stage_log_event`` and other stages.
    """

    seeker_terms = context.get("seeker_terms", {}) or {}
    match_terms = context.get("match_terms", {}) or {}

    if (
        seeker_terms.get("declined") is True
        or match_terms.get("declined") is True
        or _has_explicit_declination_message(context)
    ):
        return {
            "requires_human_input": False,
            "awaiting_human_role": None,
            "pending_question_text": None,
            "pending_question_source": None,
        }

    seeker_is_question = (
        context.get("seeker_message_type") == "question" or seeker_terms.get("message_type") == "question"
    )
    match_is_question = (
        context.get("match_message_type") == "question" or match_terms.get("message_type") == "question"
    )

    pending_role = None
    pending_text = None
    pending_question_source = None
    transition_reason = None
    new_state = None

    if seeker_is_question:
        pending_role = "match_human"
        pending_text = (seeker_terms.get("questions_asked") or [context.get("seeker_message", "")])[0]
        pending_question_source = "seeker_agent"
        transition_reason = "Awaiting match human input."
        new_state = ConnectionState.awaiting_match_human_input.value

    if match_is_question:
        pending_role = "seeker_human"
        pending_text = (match_terms.get("questions_asked") or [context.get("match_message", "")])[0]
        pending_question_source = "match_agent"
        transition_reason = "Awaiting seeker human input."
        new_state = ConnectionState.awaiting_seeker_human_input.value

    payload = {
        "requires_human_input": pending_role is not None,
        "awaiting_human_role": pending_role,
        "pending_question_text": pending_text,
        "pending_question_source": pending_question_source,
    }
    if transition_reason is not None:
        payload["transition_reason"] = transition_reason
    if new_state is not None:
        payload["new_state"] = new_state
    return payload


def _conservative_adjudication_result(context: dict) -> dict:
    """Build the safe fallback adjudication payload used when the tool call fails.

    The fallback intentionally reuses the legacy question-detection rules to determine whether a
    round should pause and which participant should answer. This keeps the workflow safe and
    user-visible even when the LLM adjudicator is unavailable.
    """

    legacy_payload = _legacy_pause_payload(context)
    return {
        "should_pause": bool(legacy_payload.get("requires_human_input")),
        "pause_role": legacy_payload.get("awaiting_human_role"),
        "user_question_rewrite": legacy_payload.get("pending_question_text"),
        "adjudication_reason": (
            "Adjudicator unavailable; paused conservatively because a question was detected."
            if legacy_payload.get("requires_human_input")
            else "Adjudicator unavailable; continued because no question was detected."
        ),
        "confidence": 0.0,
        "fallback": True,
    }


def _get_context_label(role: str) -> str:
    """Return a stable human-readable label describing how agents should interpret a history row."""

    if role in {"seeker_human", "match_human"}:
        return "Direct human answer to prior agent question"
    if role in {"seeker_agent", "match_agent"}:
        return "Agent message"
    return "System"


def _build_history_window(history_rows: list, max_messages: int = 8) -> list[dict]:
    """Build the structured round-aware history window passed into downstream agent tools."""

    labeled_history: list[dict] = []
    for row in history_rows:
        row_role = row["role"] if isinstance(row, dict) else row.role
        row_content = row["content"] if isinstance(row, dict) else row.content
        row_message_type = row["message_type"] if isinstance(row, dict) else getattr(row, "message_type", None)
        row_round_number = row["round_number"] if isinstance(row, dict) else getattr(row, "round_number", None)
        labeled_history.append(
            {
                "role": row_role,
                "content": row_content,
                "message_type": row_message_type,
                "round": row_round_number,
                "context_label": _get_context_label(row_role),
            }
        )
    return labeled_history[-max_messages:]


def _build_incompatible_reason_summary(score_breakdown: dict | None) -> str:
    """Translate the weakest alignment dimensions into a short user-facing summary."""

    dim_labels = {
        "availability_overlap": "scheduling",
        "location_compatibility": "location",
        "skill_level_compatibility": "skill level",
        "activity_similarity": "activity type",
        "vibe_compatibility": "vibe",
        "intent_compatibility": "intent",
    }
    weak_dimensions = [
        dim_labels[dimension]
        for dimension, score in (score_breakdown or {}).items()
        if dimension in dim_labels and isinstance(score, (float, int)) and float(score) < 0.5
    ]
    if weak_dimensions:
        return f"Your {' and '.join(weak_dimensions[:2])} didn't align after three rounds."
    return "Preferences didn't align after three rounds."


def _default_term_payload() -> dict:
    """Return safe extractor defaults so the round can continue after extraction issues."""

    return {
        "message_type": "response",
        "interest_confirmed": None,
        "availability_shared": [],
        "location_shared": None,
        "skill_level_shared": None,
        "questions_asked": [],
        "declined": False,
    }


def _stage_term_payload(context: dict, role_key: str, result) -> dict:
    """Normalize term extraction output while flagging both hard and soft extraction failures."""

    term_data = result.data or {}
    extraction_failed = (not result.success) or bool(term_data.get("term_extraction_failed"))
    if extraction_failed:
        context[f"{role_key}_term_extraction_failed"] = True
        log_event(
            "term_extraction_failed",
            {
                "role": role_key,
                "thread_id": context["thread"]["id"],
                "error": result.error_message or "Term extraction returned safe defaults after an internal failure.",
            },
            db=context.get("db"),
            level="warning",
        )
        return _default_term_payload()

    return {
        **_default_term_payload(),
        **{key: value for key, value in term_data.items() if key in _default_term_payload()},
    }


def stage_context_assembly(context: dict, executor: ToolExecutor) -> dict:
    """Load and sanitize round context objects for both agents (LLM-free)."""

    del executor  # Tool calls are not required in this deterministic stage.

    thread = context["thread_row"]
    profile = context["profile_row"]
    listing = context["listing_row"]

    # Build sanitized thread history from persisted messages.
    history_rows = context["db"].query(ConnectionMessage).filter(ConnectionMessage.thread_id == thread.id).all()
    sanitized_history_rows: list[dict] = []
    for row in history_rows:
        filtered, _ = privacy_gate.filter(
            row.content,
            thread_id=str(thread.id),
            role=row.role,
            db=context["db"],
            owner_id=str(profile.owner_id),
            profile_id=str(profile.id),
            listing_id=str(listing.id),
        )
        sanitized_history_rows.append(
            {
                "role": row.role,
                "content": filtered,
                "message_type": row.message_type,
                "round_number": getattr(row, "round_number", None),
            }
        )

    thread_history = _build_history_window(sanitized_history_rows, max_messages=8)
    for history_entry in thread_history:
        if history_entry["role"] in {"seeker_human", "match_human"}:
            history_entry["answers_question"] = str(thread.pending_question_text or "")

    context["thread_id"] = str(thread.id)
    context["thread"] = {
        "id": str(thread.id),
        "state": thread.state,
        "max_rounds": int(thread.max_rounds),
        "current_round": int(thread.current_round),
        "autonomy_level": profile.autonomy_level,
    }
    context["profile"] = {
        "id": str(profile.id),
        "owner_id": str(profile.owner_id),
        "activity": profile.activity,
        "activity_category": profile.activity_category,
        "intent": profile.intent,
        "skill_level_self": profile.skill_level_self,
        "skill_level_wanted": profile.skill_level_wanted,
        "availability": profile.availability,
        "location": profile.location,
        "location_type": profile.location_type,
        "vibe": profile.vibe,
        "notes": profile.notes,
        "autonomy_level": profile.autonomy_level,
    }
    context["listing"] = {
        "id": str(listing.id),
        "owner_id": str(listing.owner_id),
        "activity": listing.activity,
        "activity_category": listing.activity_category,
        "skill_level": listing.skill_level,
        "availability": listing.availability,
        "location": listing.location,
        "location_type": listing.location_type,
        "vibe": listing.vibe,
        "about": listing.about,
    }
    context["match_user"] = context.get("match_user", {})
    context["thread_history"] = thread_history
    log_event(
        "negotiation_context_assembled",
        {
            "owner_id": str(profile.owner_id),
            "thread_id": str(thread.id),
            "profile_id": str(profile.id),
            "listing_id": str(listing.id),
            "current_state": thread.state,
            "current_round": int(context.get("current_round", 1)),
            "thread_history_count": len(thread_history),
            "autonomy_level": profile.autonomy_level,
        },
        db=context["db"],
        level="debug",
    )

    return context


def stage_seeker_generate(context: dict, executor: ToolExecutor) -> dict:
    """Generate seeker-side agent message for this round."""
    result = executor.execute(
        "seeker_agent_generate",
        profile=context["profile"],
        listing=context["listing"],
        thread_history=context.get("thread_history", []),
        state=context["thread"]["state"],
        round=context["current_round"],
        db=context.get("db"),
        owner_id=_owner_id_from_context(context),
        thread_id=context["thread"]["id"],
    )
    retry_used = False
    if not result.success:
        # Required retry path for transient LLM generation failures.
        retry_result = executor.execute(
            "seeker_agent_generate",
            profile=context["profile"],
            listing=context["listing"],
            thread_history=context.get("thread_history", []),
            state=context["thread"]["state"],
            round=context["current_round"],
            db=context.get("db"),
            owner_id=_owner_id_from_context(context),
            thread_id=context["thread"]["id"],
        )
        if not retry_result.success:
            context["halt"] = True
            context["error_code"] = "SEEKER_GENERATE_RETRY_EXHAUSTED"
            context["error"] = retry_result.error_message or "seeker_agent_generate failed twice"
            return context
        result = retry_result
        retry_used = True

    data = _safe_tool_data(result)
    context["seeker_message"] = data.get("agent_message", "")
    context["seeker_message_type"] = data.get("message_type", "response")
    log_event(
        "seeker_generation_result",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "current_round": int(context["current_round"]),
            "message_type": context["seeker_message_type"],
            "token_count": len(context["seeker_message"].split()),
            "latency_ms": result.latency_ms,
            "output_preview": context["seeker_message"][:250],
            "retry_used": retry_used,
        },
        db=context.get("db"),
        level="debug",
    )
    log_event(
        "seeker_message_generated",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "round": int(context["current_round"]),
            "message_type": context["seeker_message_type"],
            "token_count": len(context["seeker_message"].split()),
            "latency_ms": result.latency_ms,
        },
        db=context.get("db"),
    )
    return context


def stage_seeker_term_extract(context: dict, executor: ToolExecutor) -> dict:
    """Extract structured terms from seeker message."""

    result = executor.execute(
        "term_extract",
        agent_message=context.get("seeker_message", ""),
        role="seeker_agent",
        db=context.get("db"),
        owner_id=_owner_id_from_context(context),
        thread_id=context["thread"]["id"],
    )
    context["seeker_terms"] = _stage_term_payload(context, "seeker", result)
    context["seeker_message_type"] = context["seeker_terms"].get("message_type", context.get("seeker_message_type", "response"))
    log_event(
        "term_extraction_result",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "role": "seeker_agent",
            "interest_confirmed": context["seeker_terms"].get("interest_confirmed"),
            "declined": context["seeker_terms"].get("declined", False),
            "availability_shared": context["seeker_terms"].get("availability_shared", []),
            "location_shared": context["seeker_terms"].get("location_shared"),
            "skill_level_shared": context["seeker_terms"].get("skill_level_shared"),
            "questions_asked": context["seeker_terms"].get("questions_asked", []),
        },
        db=context.get("db"),
        level="debug",
    )
    log_event(
        "terms_extracted",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "role": "seeker_agent",
            "interest_confirmed": context["seeker_terms"].get("interest_confirmed"),
            "declined": context["seeker_terms"].get("declined", False),
            "availability_shared": context["seeker_terms"].get("availability_shared", []),
        },
        db=context.get("db"),
    )
    return context


def stage_match_generate(context: dict, executor: ToolExecutor) -> dict:
    """Generate match-side response using seeker message + context."""

    result = executor.execute(
        "match_agent_generate",
        listing=context["listing"],
        match_user=context.get("match_user", {}),
        thread_history=context.get("thread_history", []),
        seeker_message=context.get("seeker_message", ""),
        state=context["thread"]["state"],
        round_number=int(context.get("current_round", 1)),
        db=context.get("db"),
        owner_id=str(context["listing"].get("owner_id") or "system"),
        thread_id=context["thread"]["id"],
    )
    retry_used = False
    if not result.success:
        # Mirror the seeker generation retry path so transient tool failures
        # never persist an empty match response into thread history.
        retry_result = executor.execute(
            "match_agent_generate",
            listing=context["listing"],
            match_user=context.get("match_user", {}),
            thread_history=context.get("thread_history", []),
            seeker_message=context.get("seeker_message", ""),
            state=context["thread"]["state"],
            round_number=int(context.get("current_round", 1)),
            db=context.get("db"),
            owner_id=str(context["listing"].get("owner_id") or "system"),
            thread_id=context["thread"]["id"],
        )
        if not retry_result.success:
            context["halt"] = True
            context["error_code"] = "MATCH_GENERATE_RETRY_EXHAUSTED"
            context["error"] = retry_result.error_message or "match_agent_generate failed twice"
            log_event(
                "match_generate_retry_exhausted",
                {
                    "owner_id": str(context["listing"].get("owner_id") or "system"),
                    "thread_id": context["thread"]["id"],
                    "round": int(context.get("current_round", 1)),
                },
                db=context.get("db"),
                level="warning",
            )
            return context
        result = retry_result
        retry_used = True

    data = _safe_tool_data(result)
    context["match_message"] = data.get("agent_message", "")
    context["match_message_type"] = data.get("message_type", "response")
    context["match_generate_retry_used"] = retry_used
    log_event(
        "match_generation_result",
        {
            "owner_id": str(context["listing"].get("owner_id") or "system"),
            "thread_id": context["thread"]["id"],
            "current_round": int(context["current_round"]),
            "message_type": context["match_message_type"],
            "token_count": len(context["match_message"].split()),
            "latency_ms": result.latency_ms,
            "output_preview": context["match_message"][:250],
            "retry_used": retry_used,
        },
        db=context.get("db"),
        level="debug",
    )
    log_event(
        "match_message_generated",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "round": int(context["current_round"]),
            "message_type": context["match_message_type"],
            "token_count": len(context["match_message"].split()),
            "latency_ms": result.latency_ms,
        },
        db=context.get("db"),
    )
    return context


def stage_match_term_extract(context: dict, executor: ToolExecutor) -> dict:
    """Extract match terms and short-circuit immediately on decline."""

    result = executor.execute(
        "term_extract",
        agent_message=context.get("match_message", ""),
        role="match_agent",
        db=context.get("db"),
        owner_id=str(context["listing"].get("owner_id") or "system"),
        thread_id=context["thread"]["id"],
    )
    terms = _stage_term_payload(context, "match", result)
    context["match_terms"] = terms
    context["match_message_type"] = terms.get("message_type", context.get("match_message_type", "response"))
    log_event(
        "term_extraction_result",
        {
            "owner_id": str(context["listing"].get("owner_id") or "system"),
            "thread_id": context["thread"]["id"],
            "role": "match_agent",
            "interest_confirmed": terms.get("interest_confirmed"),
            "declined": terms.get("declined", False),
            "availability_shared": terms.get("availability_shared", []),
            "location_shared": terms.get("location_shared"),
            "skill_level_shared": terms.get("skill_level_shared"),
            "questions_asked": terms.get("questions_asked", []),
        },
        db=context.get("db"),
        level="debug",
    )
    log_event(
        "terms_extracted",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "role": "match_agent",
            "interest_confirmed": terms.get("interest_confirmed"),
            "declined": terms.get("declined", False),
            "availability_shared": terms.get("availability_shared", []),
        },
        db=context.get("db"),
    )

    if terms.get("declined") is True:
        context["halt"] = True
        context["new_state"] = ConnectionState.declined.value
        context["transition_reason"] = "Match agent declined the connection."

    return context


def stage_round_adjudication(context: dict, executor: ToolExecutor) -> dict:
    """Run the post-generation adjudicator and store its structured pause decision on context.

    The feature flag keeps rollout reversible. When the adjudicator is disabled the stage becomes a
    no-op so the downstream pause stage can continue using the legacy question-detection logic.
    """

    adjudicator_enabled = bool(get_runtime_config_value("round_adjudicator_enabled", True, db=context.get("db")))
    if not adjudicator_enabled:
        return context

    adjudication_context = {
        "thread_state": context.get("thread", {}).get("state"),
        "current_round": context.get("current_round"),
        "profile_context": context.get("profile", {}),
        "listing_context": context.get("listing", {}),
        "thread_history": context.get("thread_history", []),
        "seeker_message": context.get("seeker_message"),
        "seeker_terms": context.get("seeker_terms", {}),
        "match_message": context.get("match_message"),
        "match_terms": context.get("match_terms", {}),
    }
    result = executor.execute(
        "round_adjudicate",
        context=adjudication_context,
        db=context.get("db"),
        owner_id=_owner_id_from_context(context),
        thread_id=context.get("thread", {}).get("id") or context.get("thread_id"),
    )
    if not result.success:
        context["adjudication_result"] = _conservative_adjudication_result(context)
        return context

    context["adjudication_result"] = result.data or {}
    log_event(
        "round_adjudicated",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context.get("thread", {}).get("id") or context.get("thread_id"),
            "round": int(context.get("current_round", 1)),
            **context["adjudication_result"],
        },
        db=context.get("db"),
    )
    return context


def stage_human_input_pause(context: dict, executor: ToolExecutor | None) -> dict:
    """Pause the thread when adjudication says the round needs a direct human answer.

    When the adjudicator feature flag is disabled, or a direct unit test calls this stage without
    first running ``stage_round_adjudication``, the function falls back to the legacy question-based
    pause logic so existing behavior remains available behind the runtime switch.
    """

    del executor
    adjudicator_enabled = bool(get_runtime_config_value("round_adjudicator_enabled", True, db=context.get("db")))
    if not adjudicator_enabled or not isinstance(context.get("adjudication_result"), dict):
        context.update(_legacy_pause_payload(context))
        return context

    adjudication_result = context.get("adjudication_result", {})
    if not adjudication_result.get("should_pause"):
        context["requires_human_input"] = False
        context["awaiting_human_role"] = None
        context["pending_question_text"] = None
        context["pending_question_source"] = None
        return context

    pause_role = adjudication_result.get("pause_role")
    context["requires_human_input"] = True
    context["awaiting_human_role"] = pause_role
    context["pending_question_text"] = adjudication_result.get("user_question_rewrite")
    context["pending_question_source"] = "seeker_agent" if pause_role == "match_human" else "match_agent"
    context["transition_reason"] = adjudication_result.get(
        "adjudication_reason",
        "Awaiting direct human input.",
    )

    if pause_role == "seeker_human":
        context["new_state"] = ConnectionState.awaiting_seeker_human_input.value
    elif pause_role == "match_human":
        context["new_state"] = ConnectionState.awaiting_match_human_input.value

    return context


def stage_alignment_score(context: dict, executor: ToolExecutor) -> dict:
    """Compute deterministic weighted alignment score."""

    extraction_incomplete = bool(
        context.get("seeker_term_extraction_failed") or context.get("match_term_extraction_failed")
    )
    if context.get("requires_human_input") is True:
        context["alignment_score"] = float(context.get("alignment_score", 0.0))
        context["score_breakdown"] = context.get("score_breakdown", {})
        context["score_confidence"] = float(context.get("score_confidence", 1.0))
        context["extraction_incomplete"] = extraction_incomplete
        context["alignment_unavailable"] = False
        return context

    result = executor.execute(
        "alignment_score",
        profile=context["profile"],
        listing=context["listing"],
        seeker_terms=context.get("seeker_terms", {}),
        match_terms=context.get("match_terms", {}),
        db=context.get("db"),
    )
    if not result.success:
        context["alignment_score"] = 0.0
        context["score_breakdown"] = {"unavailable": True}
        context["score_confidence"] = 0.25
        context["extraction_incomplete"] = extraction_incomplete
        context["alignment_unavailable"] = True
        return context

    data = _safe_tool_data(result)
    context["alignment_score"] = float(data.get("alignment_score", 0.0))
    context["score_breakdown"] = data.get("score_breakdown", {})
    context["score_confidence"] = float(data.get("score_confidence", 1.0))
    context["extraction_incomplete"] = extraction_incomplete
    if extraction_incomplete:
        # Confidence bottoms out at 0.25 in the existing scoring contract, so
        # extraction gaps shave one confidence tier without collapsing the score.
        context["score_confidence"] = max(0.25, round(context["score_confidence"] - 0.25, 4))
    context["alignment_unavailable"] = False
    log_event(
        "alignment_scored",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "score": context["alignment_score"],
            "activity_sim": context["score_breakdown"].get("activity_similarity"),
            "availability_overlap": context["score_breakdown"].get("availability_overlap"),
            "location_compat": context["score_breakdown"].get("location_compatibility"),
            "skill_compat": context["score_breakdown"].get("skill_level_compatibility"),
        },
        db=context.get("db"),
    )
    log_event(
        "alignment_score_result",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "current_round": int(context.get("current_round", 1)),
            "alignment_score": context["alignment_score"],
            "score_breakdown": context["score_breakdown"],
            "score_confidence": context["score_confidence"],
            "extraction_incomplete": context["extraction_incomplete"],
            "alignment_unavailable": context["alignment_unavailable"],
        },
        db=context.get("db"),
        level="debug",
    )
    return context


def stage_thread_advance(context: dict, executor: ToolExecutor) -> dict:
    """Run deterministic thread transition logic based on terms + score."""

    if _has_explicit_declination_message(context):
        context["new_state"] = ConnectionState.declined.value
        context["transition_reason"] = "Match agent declined the connection."
        context["requires_human_confirmation"] = False
        log_event(
            "state_transitioned",
            {
                "owner_id": _owner_id_from_context(context),
                "thread_id": context["thread"]["id"],
                "from_state": context["thread"]["state"],
                "to_state": context["new_state"],
                "reason": context["transition_reason"],
                "round": int(context.get("current_round", 1)),
            },
            db=context.get("db"),
        )
        return context

    if context.get("requires_human_input") is True:
        context["requires_human_confirmation"] = False
        log_event(
            "state_transitioned",
            {
                "owner_id": _owner_id_from_context(context),
                "thread_id": context["thread"]["id"],
                "from_state": context["thread"]["state"],
                "to_state": context["new_state"],
                "reason": context.get("transition_reason", "Awaiting human input."),
                "round": int(context.get("current_round", 1)),
            },
            db=context.get("db"),
        )
        return context

    current_state = context["thread"]["state"]
    # This stage executes after both seeker and match messages exist for the round.
    # Round 1 starts from OPEN at thread creation, but transition evaluation for the
    # same round should behave as MATCH_RESPONDING after the match message is parsed.
    if current_state == ConnectionState.open.value:
        current_state = ConnectionState.match_responding.value

    thread_payload = {
        "id": context["thread"]["id"],
        "state": current_state,
        "max_rounds": context["thread"].get("max_rounds", 3),
        "autonomy_level": context["thread"].get("autonomy_level", "supervised"),
        "score_confidence": float(context.get("score_confidence", 1.0)),
        "score_breakdown": context.get("score_breakdown", {}),
    }
    previous_state = context["thread"]["state"]

    result = executor.execute(
        "thread_advance",
        thread=thread_payload,
        seeker_terms=context.get("seeker_terms", {}),
        match_terms=context.get("match_terms", {}),
        alignment_score=float(context.get("alignment_score", 0.0)),
        current_round=int(context.get("current_round", 1)),
        db=context.get("db"),
    )
    if not result.success:
        context["halt"] = True
        context["error_code"] = "THREAD_ADVANCE_FAILED"
        context["error"] = result.error_message or "thread_advance failed"
        log_event(
            "thread_advance_failed",
            {
                "owner_id": _owner_id_from_context(context),
                "thread_id": context["thread"]["id"],
                "round": int(context.get("current_round", 1)),
                "from_state": previous_state,
                "error": context["error"],
            },
            db=context.get("db"),
            level="warning",
        )
        return context
    data = _safe_tool_data(result)
    context["new_state"] = data.get("new_state", context["thread"]["state"])
    context["transition_reason"] = data.get("reason", "No transition reason provided")
    context["requires_human_confirmation"] = bool(data.get("requires_human_confirmation", False))
    context["score_confidence"] = float(data.get("score_confidence", context.get("score_confidence", 1.0)))
    context["score_breakdown"] = data.get("score_breakdown", context.get("score_breakdown", {}))
    if context["new_state"] == ConnectionState.incompatible.value:
        context["termination_reason_summary"] = _build_incompatible_reason_summary(context.get("score_breakdown"))
    log_event(
        "state_transitioned",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "from_state": previous_state,
            "to_state": context["new_state"],
            "reason": context["transition_reason"],
            "round": int(context.get("current_round", 1)),
        },
        db=context.get("db"),
    )
    log_event(
        "thread_state_advanced",
        {
            "owner_id": _owner_id_from_context(context),
            "thread_id": context["thread"]["id"],
            "from_state": previous_state,
            "to_state": context["new_state"],
            "reason": context["transition_reason"],
            "current_round": int(context.get("current_round", 1)),
            "requires_human_confirmation": context["requires_human_confirmation"],
        },
        db=context.get("db"),
        level="debug",
    )
    if context["new_state"] == ConnectionState.incompatible.value:
        log_event(
            "thread_incompatible",
            {
                "owner_id": _owner_id_from_context(context),
                "thread_id": context["thread"]["id"],
                "blocking_dimension": "alignment",
                "final_score": float(context.get("alignment_score", 0.0)),
                "rounds_completed": int(context.get("current_round", 1)),
                "termination_reason_summary": context.get("termination_reason_summary"),
            },
            db=context.get("db"),
        )
    return context


def stage_privacy_filter(context: dict, executor: ToolExecutor) -> dict:
    """Final privacy validation on both generated messages before persistence."""

    del executor
    thread_id = str(context.get("thread_id", "unknown-thread"))
    context["privacy_gate_passed"] = True

    seeker_filtered, seeker_decisions = privacy_gate.filter(
        str(context.get("seeker_message", "")),
        thread_id=thread_id,
        role="seeker_agent",
        db=context.get("db"),
        owner_id=_owner_id_from_context(context),
        profile_id=str(context["profile"].get("id")) if context.get("profile") else None,
        listing_id=str(context["listing"].get("id")) if context.get("listing") else None,
    )
    if seeker_filtered != context.get("seeker_message", ""):
        log_event(
            "privacy_gate_event",
            {
                "thread_id": thread_id,
                "message_role": "seeker_agent",
                "rule_applied": "late_stage_strip",
                "action": "strip",
                "field_stripped": "multiple",
                "severity": "WARNING",
            },
            db=context.get("db"),
        )
        context["privacy_gate_passed"] = False
    context["seeker_message"] = seeker_filtered
    context["seeker_privacy_decisions"] = seeker_decisions

    match_filtered, match_decisions = privacy_gate.filter(
        str(context.get("match_message", "")),
        thread_id=thread_id,
        role="match_agent",
        db=context.get("db"),
        owner_id=_owner_id_from_context(context),
        profile_id=str(context["profile"].get("id")) if context.get("profile") else None,
        listing_id=str(context["listing"].get("id")) if context.get("listing") else None,
    )
    if match_filtered != context.get("match_message", ""):
        log_event(
            "privacy_gate_event",
            {
                "thread_id": thread_id,
                "message_role": "match_agent",
                "rule_applied": "late_stage_strip",
                "action": "strip",
                "field_stripped": "multiple",
                "severity": "WARNING",
            },
            db=context.get("db"),
        )
        context["privacy_gate_passed"] = False
    context["match_message"] = match_filtered
    context["match_privacy_decisions"] = match_decisions

    if get_runtime_config_value("semantic_privacy_scan_enabled", False, db=context.get("db")):
        semantic_context = {
            "db": context.get("db"),
            "owner_id": _owner_id_from_context(context),
            "profile_id": str(context["profile"].get("id")) if context.get("profile") else None,
            "listing_id": str(context["listing"].get("id")) if context.get("listing") else None,
        }
        seeker_semantic, seeker_modified = privacy_gate.semantic_scan(
            context.get("seeker_message", ""),
            thread_id=thread_id,
            role="seeker_agent",
            **semantic_context,
        )
        context["seeker_message"] = seeker_semantic
        if seeker_modified:
            context["privacy_gate_passed"] = False

        match_semantic, match_modified = privacy_gate.semantic_scan(
            context.get("match_message", ""),
            thread_id=thread_id,
            role="match_agent",
            **semantic_context,
        )
        context["match_message"] = match_semantic
        if match_modified:
            context["privacy_gate_passed"] = False

    return context


def stage_log_event(context: dict, executor: ToolExecutor) -> dict:
    """Persist round outputs and emit round-completed observability payload."""

    del executor
    db = context["db"]
    thread_row = context["thread_row"]

    seeker_message = ConnectionMessage(
        thread_id=thread_row.id,
        role="seeker_agent",
        message_type=context.get("seeker_message_type", "response"),
        content=context.get("seeker_message", ""),
        round_number=int(context.get("current_round", 1)),
        structured_terms=context.get("seeker_terms"),
        alignment_score=None,
    )
    match_message = ConnectionMessage(
        thread_id=thread_row.id,
        role="match_agent",
        message_type=context.get("match_message_type", "response"),
        content=context.get("match_message", ""),
        round_number=int(context.get("current_round", 1)),
        structured_terms=context.get("match_terms"),
        alignment_score=float(context.get("alignment_score", 0.0)),
    )
    db.add(seeker_message)
    db.add(match_message)

    thread_row.state = context.get("new_state", thread_row.state)
    round_just_ran = int(context.get("current_round", 1))
    if context.get("new_state") in AWAITING_STATES:
        now = datetime.utcnow()
        expiry_hours = int(get_runtime_config_value("thread_pause_expiry_hours", 48, db=context.get("db")))
        thread_row.paused_at = now
        thread_row.pause_expires_at = now + timedelta(hours=expiry_hours)
        thread_row.termination_reason = None
    else:
        thread_row.paused_at = None
        thread_row.pause_expires_at = None
        thread_row.termination_reason = context.get("termination_reason_summary")

    thread_row.current_round = round_just_ran
    if context.get("new_state") not in TERMINAL_STATES:
        thread_row.current_round = round_just_ran + 1
    thread_row.alignment_score = float(context.get("alignment_score", 0.0))
    if context.get("new_state") in {ConnectionState.agreed.value, ConnectionState.connected.value}:
        thread_row.agreed_terms = {
            "seeker": context.get("seeker_terms", {}),
            "match": context.get("match_terms", {}),
        }

    db.add(thread_row)
    db.flush()

    if context.get("requires_human_input") is True:
        thread_row.awaiting_human_role = context.get("awaiting_human_role")
        thread_row.pending_question_text = context.get("pending_question_text")
        if context.get("pending_question_source") == "seeker_agent":
            thread_row.pending_question_message_id = seeker_message.id
        elif context.get("pending_question_source") == "match_agent":
            thread_row.pending_question_message_id = match_message.id
        log_event(
            "thread_human_input_requested",
            {
                "owner_id": str(thread_row.seeker_id),
                "thread_id": str(thread_row.id),
                "current_round": int(context.get("current_round", 1)),
                "awaiting_human_role": thread_row.awaiting_human_role,
                "pending_question_text": thread_row.pending_question_text,
            },
            db=db,
        )
    else:
        thread_row.awaiting_human_role = None
        thread_row.pending_question_message_id = None
        thread_row.pending_question_text = None

    log_event(
        "negotiation_round_completed",
        {
            "owner_id": str(thread_row.seeker_id),
            "thread_id": str(thread_row.id),
            "round": int(context.get("current_round", 1)),
            "state": thread_row.state,
            "alignment_score": thread_row.alignment_score,
            "latency_ms": int(context.get("round_latency_ms", 0)),
        },
        db=db,
    )

    log_event(
        "negotiation_round_persisted",
        {
            "owner_id": str(thread_row.seeker_id),
            "thread_id": str(thread_row.id),
            "current_round": int(context.get("current_round", 1)),
            "final_state": thread_row.state,
            "alignment_score": thread_row.alignment_score,
            "seeker_message_type": context.get("seeker_message_type", "response"),
            "match_message_type": context.get("match_message_type", "response"),
            "messages_persisted": 2,
            "latency_ms": int(context.get("round_latency_ms", 0)),
        },
        db=db,
        level="debug",
    )

    context["persisted_message_ids"] = [str(seeker_message.id), str(match_message.id)]
    context["updated_at"] = datetime.now(timezone.utc).isoformat()
    return context
