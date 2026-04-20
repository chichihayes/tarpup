"""Filters for Pipeline B negotiation round execution."""

from __future__ import annotations

from app.negotiation_engine.constants import TERMINAL_STATES
from app.negotiation_engine.models import ConnectionState
from app.negotiation_engine.events import log_event
from app.negotiation_engine.privacy_gate import privacy_gate


def privacy_filter(context: dict) -> dict:
    """Apply the privacy gate to both agent messages in context.

    This filter is attached after generation stages so no unfiltered text can be
    persisted later in the round.
    """

    thread_id = str(context.get("thread_id", "unknown-thread"))

    seeker_message = context.get("seeker_message")
    if seeker_message:
        filtered, decisions = privacy_gate.filter(
            str(seeker_message),
            thread_id=thread_id,
            role="seeker_agent",
            db=context.get("db"),
            owner_id=str(context.get("profile", {}).get("owner_id", "system")),
            profile_id=str(context.get("profile", {}).get("id")) if context.get("profile", {}).get("id") else None,
            listing_id=str(context.get("listing", {}).get("id")) if context.get("listing", {}).get("id") else None,
        )
        context["seeker_message"] = filtered
        context["seeker_privacy_decisions"] = decisions

    match_message = context.get("match_message")
    if match_message:
        filtered, decisions = privacy_gate.filter(
            str(match_message),
            thread_id=thread_id,
            role="match_agent",
            db=context.get("db"),
            owner_id=str(context.get("profile", {}).get("owner_id", "system")),
            profile_id=str(context.get("profile", {}).get("id")) if context.get("profile", {}).get("id") else None,
            listing_id=str(context.get("listing", {}).get("id")) if context.get("listing", {}).get("id") else None,
        )
        context["match_message"] = filtered
        context["match_privacy_decisions"] = decisions

    return context


def round_limit_guard(context: dict) -> dict:
    """Force INCOMPATIBLE when max rounds are exhausted without agreement/decline."""

    current_round = int(context.get("current_round", 0))
    max_rounds = int(context.get("max_rounds", 3))
    new_state = str(context.get("new_state", ""))

    if current_round >= max_rounds and new_state not in TERMINAL_STATES.union(
        {ConnectionState.awaiting_human_confirmation.value}
    ):
        previous_state = context.get("new_state", context.get("thread", {}).get("state", "unknown"))
        context["new_state"] = ConnectionState.incompatible.value
        context["transition_reason"] = "Maximum rounds reached before agreement."
        owner_id = str(context.get("profile", {}).get("owner_id", "system"))
        thread_id = str(context.get("thread", {}).get("id", "unknown-thread"))
        log_event(
            "state_transitioned",
            {
                "owner_id": owner_id,
                "thread_id": thread_id,
                "from_state": previous_state,
                "to_state": ConnectionState.incompatible.value,
                "reason": context["transition_reason"],
                "round": current_round,
            },
            db=context.get("db"),
        )
        log_event(
            "thread_incompatible",
            {
                "owner_id": owner_id,
                "thread_id": thread_id,
                "blocking_dimension": "max_rounds",
                "final_score": float(context.get("alignment_score", 0.0)),
                "rounds_completed": current_round,
            },
            db=context.get("db"),
        )

    return context
