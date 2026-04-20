"""Negotiation pipeline tools registered in the global ToolRegistry."""

from __future__ import annotations

import math
from typing import Any

from app.negotiation_engine.agents.match_agent import generate_match_message
from app.negotiation_engine.agents.seeker_agent import generate_seeker_message
from app.negotiation_engine.alignment_scorer import AlignmentScorer
from app.negotiation_engine.models import ConnectionTerms, ConnectionState
from app.negotiation_engine.round_adjudicator import adjudicate_round
from app.negotiation_engine.runtime_config import get_runtime_config_value
from app.negotiation_engine.state_machine import advance_state
from app.negotiation_engine.term_extractor import extract_terms
from app.negotiation_engine.tools.builtin.search_tools import _embed_text
from app.negotiation_engine.tools.registry import registry


def seeker_agent_generate(
    profile: dict[str, Any],
    listing: dict[str, Any],
    thread_history: list[dict[str, Any]],
    state: str,
    round: int,
    db: Any | None = None,
    owner_id: str | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """Generate seeker message through the seeker agent module."""
    agent_message = generate_seeker_message(
        profile=profile,
        listing=listing,
        thread_history=thread_history,
        current_state=state,
        round_number=round,
        owner_id=owner_id,
        thread_id=thread_id,
        db=db,
    )
    message_type = "introduction" if int(round) == 1 else "response"
    return {"agent_message": agent_message, "message_type": message_type}


def match_agent_generate(
    listing: dict[str, Any],
    match_user: dict[str, Any],
    thread_history: list[dict[str, Any]],
    seeker_message: str,
    state: str,
    round_number: int,
    db: Any | None = None,
    owner_id: str | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """Generate match message through the match agent module."""
    agent_message = generate_match_message(
        listing=listing,
        match_user=match_user,
        thread_history=thread_history,
        seeker_message=seeker_message,
        current_state=state,
        round_number=round_number,
        owner_id=owner_id,
        thread_id=thread_id,
        db=db,
    )
    return {"agent_message": agent_message, "message_type": "response"}


def term_extract(
    agent_message: str,
    role: str,
    db: Any | None = None,
    owner_id: str | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """Tool wrapper around ConnectionTerms extraction."""
    terms = extract_terms(agent_message=agent_message, role=role, db=db, owner_id=owner_id, thread_id=thread_id)
    return {
        "message_type": terms.message_type,
        "interest_confirmed": terms.interest_confirmed,
        "availability_shared": terms.availability_shared,
        "location_shared": terms.location_shared,
        "skill_level_shared": terms.skill_level_shared,
        "questions_asked": terms.questions_asked,
        "declined": terms.declined,
        "term_extraction_failed": bool(getattr(terms, "term_extraction_failed", False)),
    }


def _cosine_similarity(vec1: list[float], vec2: list[float]) -> float:
    numerator = sum(a * b for a, b in zip(vec1, vec2))
    norm1 = math.sqrt(sum(a * a for a in vec1))
    norm2 = math.sqrt(sum(b * b for b in vec2))
    if norm1 == 0 or norm2 == 0:
        return 0.0
    value = numerator / (norm1 * norm2)
    return max(0.0, min(1.0, float(value)))


def alignment_score(
    profile: dict[str, Any],
    listing: dict[str, Any],
    seeker_terms: dict[str, Any],
    match_terms: dict[str, Any],
    db: Any | None = None,
) -> dict[str, Any]:
    """Compute weighted alignment using embeddings + deterministic dimensions."""
    del db
    profile_text = f"{profile.get('activity', '')} {profile.get('notes', '')}".strip()
    listing_text = f"{listing.get('activity', '')} {listing.get('about', '')}".strip()
    activity_similarity = 0.0
    if profile_text and listing_text:
        activity_similarity = _cosine_similarity(_embed_text(profile_text), _embed_text(listing_text))

    profile_availability = list(profile.get("availability") or []) + list(seeker_terms.get("availability_shared") or [])
    listing_availability = list(listing.get("availability") or []) + list(match_terms.get("availability_shared") or [])

    scorer = AlignmentScorer()
    computed = scorer.compute(
        profile={**profile, "availability": profile_availability},
        listing={**listing, "availability": listing_availability},
        activity_similarity=activity_similarity,
    )

    # Keep terms available to downstream stages for reasoning/debugging even though
    # scoring dimensions are deterministic.
    computed["terms"] = {
        "seeker": seeker_terms,
        "match": match_terms,
    }
    return {
        "alignment_score": computed["score"],
        "score_breakdown": computed["breakdown"],
        "score_confidence": computed["score_confidence"],
        "activity_similarity": activity_similarity,
    }


def thread_advance(
    thread: dict[str, Any],
    seeker_terms: dict[str, Any],
    match_terms: dict[str, Any],
    alignment_score: float,
    current_round: int,
    db: Any | None = None,
) -> dict[str, Any]:
    """Advance connection state using deterministic state machine rules."""
    seeker = ConnectionTerms(**seeker_terms)
    match = ConnectionTerms(**match_terms)
    base_threshold = float(get_runtime_config_value("alignment_agreement_threshold", 0.65, db=db))
    score_confidence = float(thread.get("score_confidence", 1.0))
    effective_threshold = round(base_threshold + (0.10 * (1.0 - score_confidence)), 4)
    new_state, reason = advance_state(
        thread=thread,
        seeker_terms=seeker,
        match_terms=match,
        alignment_score=alignment_score,
        current_round=current_round,
        autonomy_level=str(thread.get("autonomy_level", "supervised")),
        agreement_threshold=effective_threshold,
    )
    requires_human_confirmation = new_state == ConnectionState.awaiting_human_confirmation
    score_breakdown = dict(thread.get("score_breakdown") or {})
    score_breakdown["score_confidence"] = score_confidence
    score_breakdown["effective_threshold"] = effective_threshold
    return {
        "new_state": new_state.value,
        "reason": reason,
        "requires_human_confirmation": requires_human_confirmation,
        "score_confidence": score_confidence,
        "effective_threshold": effective_threshold,
        "score_breakdown": score_breakdown,
    }


def round_adjudicate(
    context: dict[str, Any],
    db: Any | None = None,
    owner_id: str | None = None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """Run post-round adjudication and return the serialized pause decision.

    The tool keeps the LLM call behind the ToolExecutor boundary so pipeline stages never invoke
    Anthropic clients directly. Returning a plain dictionary preserves the existing ToolResult
    contract used everywhere else in the negotiation engine.
    """

    adjudication = adjudicate_round(context, db=db, owner_id=owner_id, thread_id=thread_id)
    return adjudication.model_dump()


def register_tools() -> None:
    registry.register(
        "seeker_agent_generate",
        seeker_agent_generate,
        "Generate seeker agent message for negotiation round",
    )
    registry.register(
        "match_agent_generate",
        match_agent_generate,
        "Generate match agent response for negotiation round",
    )
    registry.register(
        "term_extract",
        term_extract,
        "Extract ConnectionTerms from an agent message using forced structured tool output",
    )
    registry.register(
        "alignment_score",
        alignment_score,
        "Compute weighted alignment score and per-dimension breakdown",
    )
    registry.register(
        "thread_advance",
        thread_advance,
        "Advance connection thread state using terms and score",
    )
    registry.register(
        "round_adjudicate",
        round_adjudicate,
        "Adjudicate whether a completed round should pause for human input",
    )
