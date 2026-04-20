"""Unit tests for app/manager_agent/models.py.

All tests are pure in-memory — no database, no network calls.
"""

from datetime import datetime, timezone

import pytest

from app.manager_agent.models import (
    AggregatedResult,
    AvailabilityDecision,
    AvailabilityStatus,
    CloneLifecycleState,
    CloneOutcome,
    CloneRole,
    DelegationLevel,
    ManagerRunSummary,
    NegotiationMandate,
    RecommendationType,
)


# ---------------------------------------------------------------------------
# TEST 1: Enum values
# ---------------------------------------------------------------------------

def test_availability_status_values():
    assert AvailabilityStatus.AVAILABLE == "available"
    assert AvailabilityStatus.BUSY == "busy"
    assert AvailabilityStatus.COOLDOWN == "cooldown"
    assert AvailabilityStatus.OFFLINE == "offline"


def test_clone_lifecycle_state_values():
    assert CloneLifecycleState.QUEUED == "queued"
    assert CloneLifecycleState.RUNNING == "running"
    assert CloneLifecycleState.WAITING_ON_AVAILABILITY == "waiting_on_availability"
    assert CloneLifecycleState.AWAITING_MANAGER_REVIEW == "awaiting_manager_review"
    assert CloneLifecycleState.COMPLETED == "completed"
    assert CloneLifecycleState.CANCELLED == "cancelled"
    assert CloneLifecycleState.FAILED == "failed"


def test_recommendation_type_values():
    assert RecommendationType.BEST_OPTION == "best_option"
    assert RecommendationType.SHORTLIST == "shortlist"
    assert RecommendationType.NO_MATCH == "no_match"
    assert RecommendationType.ESCALATION == "escalation"


def test_clone_role_values():
    assert CloneRole.SEEKER == "seeker"
    assert CloneRole.MATCH == "match"


def test_delegation_level_values():
    assert DelegationLevel.DELEGATED_NEGOTIATOR == "delegated_negotiator"
    assert DelegationLevel.SUPERVISED == "supervised"
    assert DelegationLevel.MANUAL == "manual"


# ---------------------------------------------------------------------------
# TEST 2: NegotiationMandate instantiation
# ---------------------------------------------------------------------------

def test_negotiation_mandate_instantiation():
    mandate = NegotiationMandate(
        id="mandate-uuid-001",
        owner_id="owner-uuid-001",
        interest_profile_id="profile-uuid-001",
        user_goal="Find a casual Sunday morning 5-a-side football partner on Victoria Island",
        non_negotiables=["must be in Lagos", "weekends only"],
        soft_preferences=["intermediate level preferred", "casual vibe"],
        flexibility_ranges={"skill_level": ["beginner", "intermediate", "advanced"]},
        delegation_level=DelegationLevel.DELEGATED_NEGOTIATOR,
        max_outreach_count=3,
        autonomy="supervised",
        stop_conditions=["first agreement reached"],
        privacy_rules={"share_contact": "only_after_agreement"},
        created_at=datetime(2026, 4, 16, 10, 0, 0, tzinfo=timezone.utc),
    )

    assert mandate.id == "mandate-uuid-001"
    assert mandate.owner_id == "owner-uuid-001"
    assert mandate.interest_profile_id == "profile-uuid-001"
    assert mandate.user_goal == "Find a casual Sunday morning 5-a-side football partner on Victoria Island"
    assert mandate.non_negotiables == ["must be in Lagos", "weekends only"]
    assert mandate.soft_preferences == ["intermediate level preferred", "casual vibe"]
    assert mandate.flexibility_ranges == {"skill_level": ["beginner", "intermediate", "advanced"]}
    assert mandate.delegation_level == DelegationLevel.DELEGATED_NEGOTIATOR
    assert mandate.max_outreach_count == 3
    assert mandate.autonomy == "supervised"
    assert mandate.stop_conditions == ["first agreement reached"]
    assert mandate.privacy_rules == {"share_contact": "only_after_agreement"}


# ---------------------------------------------------------------------------
# TEST 3: CloneOutcome instantiation
# ---------------------------------------------------------------------------

def test_clone_outcome_instantiation():
    outcome = CloneOutcome(
        candidate_listing_id="listing-uuid-001",
        candidate_owner_id="alex-uuid-001",
        status="completed",
        score=0.82,
        proposed_terms={
            "activity": "5-a-side football",
            "location": "Ikeja City Mall pitch",
            "day": "Sunday",
            "time": "8:00am",
        },
        confidence_score=0.75,
        open_questions=["Can Jordan travel to Ikeja?"],
        risk_flags=[],
        transcript_summary="Both agents agreed on Sunday morning football in Ikeja.",
        rounds_completed=2,
        human_inputs_seeker=0,
        human_inputs_match=0,
        token_cost=1200,
    )

    assert outcome.candidate_listing_id == "listing-uuid-001"
    assert outcome.candidate_owner_id == "alex-uuid-001"
    assert outcome.status == "completed"
    assert outcome.score == 0.82
    assert outcome.proposed_terms["day"] == "Sunday"
    assert outcome.confidence_score == 0.75
    assert outcome.open_questions == ["Can Jordan travel to Ikeja?"]
    assert outcome.risk_flags == []
    assert outcome.rounds_completed == 2
    assert outcome.token_cost == 1200
    assert outcome.deferred_reason is None


def test_clone_outcome_with_deferred_reason():
    outcome = CloneOutcome(
        candidate_listing_id="listing-uuid-002",
        candidate_owner_id="chidi-uuid-001",
        status="failed",
        score=0.0,
        proposed_terms={},
        confidence_score=0.0,
        open_questions=[],
        risk_flags=["vibe mismatch: competitive vs casual"],
        transcript_summary="Negotiation failed after round 3 — vibe incompatibility.",
        rounds_completed=3,
        human_inputs_seeker=0,
        human_inputs_match=0,
        token_cost=2100,
        deferred_reason="incompatible_vibe",
    )
    assert outcome.deferred_reason == "incompatible_vibe"
    assert outcome.risk_flags == ["vibe mismatch: competitive vs casual"]


# ---------------------------------------------------------------------------
# TEST 4: AggregatedResult with winner and empty shortlist
# ---------------------------------------------------------------------------

def test_aggregated_result_with_winner():
    winner = CloneOutcome(
        candidate_listing_id="listing-uuid-001",
        candidate_owner_id="alex-uuid-001",
        status="completed",
        score=0.88,
        proposed_terms={"day": "Sunday", "time": "8:00am"},
        confidence_score=0.80,
        open_questions=[],
        risk_flags=[],
        transcript_summary="Agreement reached in round 2.",
        rounds_completed=2,
        human_inputs_seeker=0,
        human_inputs_match=0,
        token_cost=900,
    )

    result = AggregatedResult(
        recommendation_type=RecommendationType.BEST_OPTION,
        winner=winner,
        shortlist=[],
        skipped_candidates=[],
        failed_candidates=[],
        explanation="Alex is the best match — same activity, similar skill level, Sunday availability.",
    )

    assert result.recommendation_type == RecommendationType.BEST_OPTION
    assert result.winner is not None
    assert result.winner.candidate_owner_id == "alex-uuid-001"
    assert result.winner.score == 0.88
    assert result.shortlist == []
    assert result.skipped_candidates == []
    assert result.failed_candidates == []


def test_aggregated_result_no_match():
    result = AggregatedResult(
        recommendation_type=RecommendationType.NO_MATCH,
        winner=None,
        shortlist=[],
        skipped_candidates=[{"owner_id": "sam-uuid", "reason": "beginner skill mismatch"}],
        failed_candidates=[{"owner_id": "chidi-uuid", "reason": "vibe incompatible"}],
        explanation="No candidates passed the alignment threshold.",
    )

    assert result.recommendation_type == RecommendationType.NO_MATCH
    assert result.winner is None
    assert len(result.skipped_candidates) == 1
    assert len(result.failed_candidates) == 1


# ---------------------------------------------------------------------------
# TEST 5: AvailabilityDecision with proceed=False and retry_after
# ---------------------------------------------------------------------------

def test_availability_decision_proceed_false_with_retry():
    retry_time = datetime(2026, 4, 16, 11, 30, 0, tzinfo=timezone.utc)
    decision = AvailabilityDecision(
        candidate_id="some-owner-uuid",
        proceed=False,
        reason="manager in cooldown",
        retry_after=retry_time,
    )

    assert decision.proceed is False
    assert decision.reason == "manager in cooldown"
    assert decision.retry_after == retry_time
    assert decision.candidate_id == "some-owner-uuid"


def test_availability_decision_proceed_true_no_retry():
    decision = AvailabilityDecision(
        candidate_id="jordan-uuid",
        proceed=True,
        reason="available",
    )
    assert decision.proceed is True
    assert decision.retry_after is None
