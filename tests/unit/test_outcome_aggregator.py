"""Unit tests for app/manager_agent/outcome_aggregator.py.

All tests are pure in-memory — no database, no network calls, no mocking needed.
"""

import pytest

from app.manager_agent.models import CloneOutcome, RecommendationType
from app.manager_agent.outcome_aggregator import aggregate_outcomes


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def make_outcome(
    candidate_id: str = "owner-uuid",
    listing_id: str = "listing-uuid",
    status: str = "AGREED",
    score: float = 0.80,
    confidence: float = 0.80,
    questions: list[str] | None = None,
) -> CloneOutcome:
    return CloneOutcome(
        candidate_listing_id=listing_id,
        candidate_owner_id=candidate_id,
        status=status,
        score=score,
        proposed_terms={},
        confidence_score=confidence,
        open_questions=questions or [],
        risk_flags=[],
        transcript_summary="",
        rounds_completed=2,
        human_inputs_seeker=0,
        human_inputs_match=0,
        token_cost=500,
    )


# ---------------------------------------------------------------------------
# TEST 1: single AGREED returns SHORTLIST, winner is None, shortlist has one item
# ---------------------------------------------------------------------------

def test_single_agreed_returns_shortlist():
    outcome = make_outcome(status="AGREED", score=0.91)
    result = aggregate_outcomes([outcome])

    assert result.recommendation_type == RecommendationType.SHORTLIST
    assert result.winner is None
    assert len(result.shortlist) == 1
    assert result.shortlist[0].score == 0.91


# ---------------------------------------------------------------------------
# TEST 2: AGREED appears in shortlist, INCOMPATIBLE does not
# ---------------------------------------------------------------------------

def test_agreed_in_shortlist_incompatible_excluded():
    agreed = make_outcome(candidate_id="alex", status="AGREED", score=0.91)
    incompatible = make_outcome(candidate_id="chidi", status="INCOMPATIBLE", score=0.48)

    result = aggregate_outcomes([incompatible, agreed])

    assert result.recommendation_type == RecommendationType.SHORTLIST
    shortlist_ids = [o.candidate_owner_id for o in result.shortlist]
    assert "alex" in shortlist_ids
    assert "chidi" not in shortlist_ids


# ---------------------------------------------------------------------------
# TEST 3: two AGREED outcomes both appear in shortlist, winner is None
# ---------------------------------------------------------------------------

def test_two_agreed_both_in_shortlist():
    outcome1 = make_outcome(candidate_id="alex", status="AGREED", score=0.90)
    outcome2 = make_outcome(candidate_id="sam", status="AGREED", score=0.87)

    result = aggregate_outcomes([outcome1, outcome2])

    assert result.recommendation_type == RecommendationType.SHORTLIST
    assert result.winner is None
    assert len(result.shortlist) == 2


# ---------------------------------------------------------------------------
# TEST 4: AGREED and INCOMPATIBLE together — only AGREED in shortlist
# ---------------------------------------------------------------------------

def test_agreed_and_incompatible_only_agreed_in_shortlist():
    agreed = make_outcome(candidate_id="alex", status="AGREED", score=0.91)
    incompatible = make_outcome(candidate_id="sam", status="INCOMPATIBLE", score=0.50)

    result = aggregate_outcomes([agreed, incompatible])

    assert result.recommendation_type == RecommendationType.SHORTLIST
    assert len(result.shortlist) == 1
    assert result.shortlist[0].candidate_owner_id == "alex"


# ---------------------------------------------------------------------------
# TEST 5: all INCOMPATIBLE returns NO_MATCH, shortlist empty, winner None
# ---------------------------------------------------------------------------

def test_all_incompatible_returns_no_match():
    outcome1 = make_outcome(candidate_id="alex", status="INCOMPATIBLE", score=0.48)
    outcome2 = make_outcome(candidate_id="chidi", status="INCOMPATIBLE", score=0.41)

    result = aggregate_outcomes([outcome1, outcome2])

    assert result.recommendation_type == RecommendationType.NO_MATCH
    assert result.shortlist == []
    assert result.winner is None


# ---------------------------------------------------------------------------
# TEST 6: AWAITING_MANAGER_REVIEW with no AGREED returns ESCALATION
# ---------------------------------------------------------------------------

def test_awaiting_no_agreed_returns_escalation():
    outcome = make_outcome(status="AWAITING_MANAGER_REVIEW", score=0.65)

    result = aggregate_outcomes([outcome])

    assert result.recommendation_type == RecommendationType.ESCALATION
    assert len(result.shortlist) == 1
    assert result.shortlist[0].status == "AWAITING_MANAGER_REVIEW"


# ---------------------------------------------------------------------------
# TEST 7: empty outcomes returns NO_MATCH
# ---------------------------------------------------------------------------

def test_empty_outcomes_returns_no_match():
    result = aggregate_outcomes([])

    assert result.recommendation_type == RecommendationType.NO_MATCH
    assert result.winner is None
    assert "No candidates" in result.explanation


# ---------------------------------------------------------------------------
# TEST 8: duplicate same owner — kept once with higher score
# ---------------------------------------------------------------------------

def test_duplicate_owner_keeps_higher_score():
    outcome1 = make_outcome(
        candidate_id="alex", listing_id="listing-1", status="AGREED", score=0.91
    )
    outcome2 = make_outcome(
        candidate_id="alex", listing_id="listing-2", status="AGREED", score=0.75
    )

    result = aggregate_outcomes([outcome1, outcome2])

    assert result.recommendation_type == RecommendationType.SHORTLIST
    assert len(result.shortlist) == 1
    assert result.shortlist[0].score == 0.91


# ---------------------------------------------------------------------------
# TEST 9: skipped_candidates passed through to result
# ---------------------------------------------------------------------------

def test_skipped_candidates_passed_through():
    outcome = make_outcome(status="AGREED", score=0.91)
    skipped = [{"owner_id": "sam", "reason": "busy"}]

    result = aggregate_outcomes([outcome], skipped_candidates=skipped)

    assert len(result.skipped_candidates) == 1
    assert result.skipped_candidates[0]["reason"] == "busy"


# ---------------------------------------------------------------------------
# TEST 10: explanation for one AGREED contains "one strong match"
# ---------------------------------------------------------------------------

def test_explanation_one_agreed_contains_one_strong_match():
    outcome = make_outcome(status="AGREED", score=0.91)

    result = aggregate_outcomes([outcome])

    assert "one strong match" in result.explanation.lower()


# ---------------------------------------------------------------------------
# TEST 11: explanation for two AGREED mentions count
# ---------------------------------------------------------------------------

def test_explanation_two_agreed_mentions_count():
    outcome1 = make_outcome(candidate_id="alex", status="AGREED", score=0.90)
    outcome2 = make_outcome(candidate_id="sam", status="AGREED", score=0.87)

    result = aggregate_outcomes([outcome1, outcome2])

    assert "2" in result.explanation


# ---------------------------------------------------------------------------
# TEST 12: explanation for NO_MATCH contains reason from non-viable outcomes
# ---------------------------------------------------------------------------

def test_explanation_no_match_contains_reason():
    outcome1 = make_outcome(candidate_id="alex", status="INCOMPATIBLE", score=0.48)
    outcome2 = make_outcome(candidate_id="chidi", status="DECLINED", score=0.30)

    result = aggregate_outcomes([outcome1, outcome2])

    assert result.recommendation_type == RecommendationType.NO_MATCH
    assert "conflict" in result.explanation or "interested" in result.explanation
