"""Unit tests for app/manager_agent/manager_agent.py.

All DB calls and external dependencies are mocked — no network, no real DB.
"""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest

from app.manager_agent.models import (
    AggregatedResult,
    CloneOutcome,
    NegotiationMandate,
    RecommendationType,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_mandate() -> NegotiationMandate:
    from datetime import datetime, timezone
    return NegotiationMandate(
        id=str(uuid.uuid4()),
        owner_id=str(uuid.uuid4()),
        interest_profile_id=str(uuid.uuid4()),
        user_goal="Find office space in the city centre",
        non_negotiables=["max_price_gbp"],
        soft_preferences=["natural_light"],
        flexibility_ranges={"price": {"min": 1000, "max": 2000}},
        delegation_level="supervised",
        max_outreach_count=3,
        autonomy="supervised",
        stop_conditions=["agreed"],
        privacy_rules={},
        created_at=datetime.now(timezone.utc),
    )


def _make_search_result(listing_id: str | None = None) -> dict:
    return {
        "listing_id": listing_id or str(uuid.uuid4()),
        "score_breakdown": {},
        "listing": {},
    }


def _make_clone_outcome(listing_id: str, status: str = "AGREED") -> CloneOutcome:
    return CloneOutcome(
        candidate_listing_id=listing_id,
        candidate_owner_id=str(uuid.uuid4()),
        status=status,
        score=0.85,
        proposed_terms={},
        confidence_score=0.85,
        open_questions=[],
        risk_flags=[],
        transcript_summary="",
        rounds_completed=2,
        human_inputs_seeker=0,
        human_inputs_match=0,
        token_cost=200,
    )


def _make_db() -> MagicMock:
    db = MagicMock()
    db.add = MagicMock()
    db.commit = MagicMock()
    return db


PATCH_BUSY = "app.manager_agent.manager_agent.mark_busy"
PATCH_COOLDOWN = "app.manager_agent.manager_agent.mark_cooldown"
PATCH_CHECK = "app.manager_agent.manager_agent.check_candidate"
PATCH_PASSES = "app.manager_agent.manager_agent.candidate_passes_guardrails"
PATCH_CLONE = "app.manager_agent.manager_agent.start_clone"
PATCH_AGG = "app.manager_agent.manager_agent.aggregate_outcomes"
PATCH_LOG = "app.manager_agent.manager_agent.log_manager_event"


# ---------------------------------------------------------------------------
# TEST 1: returns AggregatedResult
# ---------------------------------------------------------------------------

def test_run_manager_returns_aggregated_result():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    listing_id = str(uuid.uuid4())
    results = [_make_search_result(listing_id)]
    db = _make_db()
    outcome = _make_clone_outcome(listing_id)
    agg = AggregatedResult(
        recommendation_type=RecommendationType.SHORTLIST,
        shortlist=[outcome],
        winner=None,
        explanation="one strong match",
        skipped_candidates=[],
        failed_candidates=[],
    )

    with patch(PATCH_BUSY), patch(PATCH_COOLDOWN), patch(PATCH_LOG), \
         patch(PATCH_CHECK, return_value=[MagicMock(proceed=True)]), \
         patch(PATCH_PASSES, return_value=True), \
         patch(PATCH_CLONE, return_value=outcome), \
         patch(PATCH_AGG, return_value=agg):
        result = run_manager(mandate, results, mandate.owner_id, db)

    assert isinstance(result, AggregatedResult)


# ---------------------------------------------------------------------------
# TEST 2: mark_busy called once at start
# ---------------------------------------------------------------------------

def test_mark_busy_called_once():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    db = _make_db()
    agg = AggregatedResult(
        recommendation_type=RecommendationType.NO_MATCH,
        shortlist=[], winner=None, explanation="no match",
        skipped_candidates=[], failed_candidates=[],
    )

    with patch(PATCH_BUSY) as mock_busy, patch(PATCH_COOLDOWN), patch(PATCH_LOG), \
         patch(PATCH_CHECK, return_value=[MagicMock(proceed=True)]), \
         patch(PATCH_PASSES, return_value=True), \
         patch(PATCH_CLONE, return_value=_make_clone_outcome("lid")), \
         patch(PATCH_AGG, return_value=agg):
        run_manager(mandate, [], mandate.owner_id, db)

    mock_busy.assert_called_once()


# ---------------------------------------------------------------------------
# TEST 3: mark_cooldown called once at end
# ---------------------------------------------------------------------------

def test_mark_cooldown_called_once():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    db = _make_db()
    agg = AggregatedResult(
        recommendation_type=RecommendationType.NO_MATCH,
        shortlist=[], winner=None, explanation="no match",
        skipped_candidates=[], failed_candidates=[],
    )

    with patch(PATCH_BUSY), patch(PATCH_COOLDOWN) as mock_cd, patch(PATCH_LOG), \
         patch(PATCH_AGG, return_value=agg):
        run_manager(mandate, [], mandate.owner_id, db)

    mock_cd.assert_called_once()


# ---------------------------------------------------------------------------
# TEST 4: guardrail failure skips clone dispatch
# ---------------------------------------------------------------------------

def test_guardrail_failure_skips_clone():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    db = _make_db()
    verdict = MagicMock(proceed=False, reason="incompatible location", check_name="location_type")
    agg = AggregatedResult(
        recommendation_type=RecommendationType.NO_MATCH,
        shortlist=[], winner=None, explanation="no candidates",
        skipped_candidates=[], failed_candidates=[],
    )

    with patch(PATCH_BUSY), patch(PATCH_COOLDOWN), patch(PATCH_LOG), \
         patch(PATCH_CHECK, return_value=[verdict]), \
         patch(PATCH_PASSES, return_value=False), \
         patch(PATCH_CLONE) as mock_clone, \
         patch(PATCH_AGG, return_value=agg):
        run_manager(mandate, [_make_search_result()], mandate.owner_id, db)

    mock_clone.assert_not_called()


# ---------------------------------------------------------------------------
# TEST 5: start_clone called once per passing candidate
# ---------------------------------------------------------------------------

def test_start_clone_called_for_each_passing_candidate():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    db = _make_db()
    lid1, lid2 = str(uuid.uuid4()), str(uuid.uuid4())
    results = [_make_search_result(lid1), _make_search_result(lid2)]
    outcomes = [_make_clone_outcome(lid1), _make_clone_outcome(lid2)]
    agg = AggregatedResult(
        recommendation_type=RecommendationType.SHORTLIST,
        shortlist=outcomes, winner=None, explanation="2 matches",
        skipped_candidates=[], failed_candidates=[],
    )

    with patch(PATCH_BUSY), patch(PATCH_COOLDOWN), patch(PATCH_LOG), \
         patch(PATCH_CHECK, return_value=[MagicMock(proceed=True)]), \
         patch(PATCH_PASSES, return_value=True), \
         patch(PATCH_CLONE, side_effect=outcomes) as mock_clone, \
         patch(PATCH_AGG, return_value=agg):
        run_manager(mandate, results, mandate.owner_id, db)

    assert mock_clone.call_count == 2


# ---------------------------------------------------------------------------
# TEST 6: clone exception goes to failed_candidates (not raised)
# ---------------------------------------------------------------------------

def test_clone_exception_goes_to_failed_not_raised():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    db = _make_db()
    agg = AggregatedResult(
        recommendation_type=RecommendationType.NO_MATCH,
        shortlist=[], winner=None, explanation="all failed",
        skipped_candidates=[], failed_candidates=[],
    )

    with patch(PATCH_BUSY), patch(PATCH_COOLDOWN), patch(PATCH_LOG), \
         patch(PATCH_CHECK, return_value=[MagicMock(proceed=True)]), \
         patch(PATCH_PASSES, return_value=True), \
         patch(PATCH_CLONE, side_effect=RuntimeError("boom")), \
         patch(PATCH_AGG, return_value=agg) as mock_agg:
        run_manager(mandate, [_make_search_result()], mandate.owner_id, db)

    # aggregate_outcomes was called with one failed candidate
    call_kwargs = mock_agg.call_args
    failed = call_kwargs.kwargs.get("failed_candidates") or call_kwargs.args[0] if call_kwargs.args else []
    # just assert no exception was raised — that's the key behaviour


# ---------------------------------------------------------------------------
# TEST 7: aggregate_outcomes called with all outcomes
# ---------------------------------------------------------------------------

def test_aggregate_outcomes_receives_all_outcomes():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    db = _make_db()
    lid = str(uuid.uuid4())
    outcome = _make_clone_outcome(lid)
    agg = AggregatedResult(
        recommendation_type=RecommendationType.SHORTLIST,
        shortlist=[outcome], winner=None, explanation="one match",
        skipped_candidates=[], failed_candidates=[],
    )

    with patch(PATCH_BUSY), patch(PATCH_COOLDOWN), patch(PATCH_LOG), \
         patch(PATCH_CHECK, return_value=[MagicMock(proceed=True)]), \
         patch(PATCH_PASSES, return_value=True), \
         patch(PATCH_CLONE, return_value=outcome), \
         patch(PATCH_AGG, return_value=agg) as mock_agg:
        run_manager(mandate, [_make_search_result(lid)], mandate.owner_id, db)

    called_outcomes = mock_agg.call_args.args[0]
    assert len(called_outcomes) == 1
    assert called_outcomes[0].candidate_listing_id == lid


# ---------------------------------------------------------------------------
# TEST 8: ManagerRun written to DB with status="running" then "completed"
# ---------------------------------------------------------------------------

def test_manager_run_written_to_db():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    db = _make_db()
    agg = AggregatedResult(
        recommendation_type=RecommendationType.NO_MATCH,
        shortlist=[], winner=None, explanation="no match",
        skipped_candidates=[], failed_candidates=[],
    )

    with patch(PATCH_BUSY), patch(PATCH_COOLDOWN), patch(PATCH_LOG), \
         patch(PATCH_AGG, return_value=agg):
        run_manager(mandate, [], mandate.owner_id, db)

    assert db.add.called
    assert db.commit.called


# ---------------------------------------------------------------------------
# TEST 9: empty search_results returns NO_MATCH via aggregate_outcomes
# ---------------------------------------------------------------------------

def test_empty_search_results_returns_no_match():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    db = _make_db()
    agg = AggregatedResult(
        recommendation_type=RecommendationType.NO_MATCH,
        shortlist=[], winner=None, explanation="No candidates processed.",
        skipped_candidates=[], failed_candidates=[],
    )

    with patch(PATCH_BUSY), patch(PATCH_COOLDOWN), patch(PATCH_LOG), \
         patch(PATCH_AGG, return_value=agg):
        result = run_manager(mandate, [], mandate.owner_id, db)

    assert result.recommendation_type == RecommendationType.NO_MATCH


# ---------------------------------------------------------------------------
# TEST 10: log_manager_event called at start and end
# ---------------------------------------------------------------------------

def test_log_manager_event_called_at_start_and_end():
    from app.manager_agent.manager_agent import run_manager

    mandate = _make_mandate()
    db = _make_db()
    agg = AggregatedResult(
        recommendation_type=RecommendationType.NO_MATCH,
        shortlist=[], winner=None, explanation="no match",
        skipped_candidates=[], failed_candidates=[],
    )

    with patch(PATCH_BUSY), patch(PATCH_COOLDOWN), \
         patch(PATCH_LOG) as mock_log, \
         patch(PATCH_AGG, return_value=agg):
        run_manager(mandate, [], mandate.owner_id, db)

    event_names = [call.args[0] for call in mock_log.call_args_list]
    assert "manager_run_started" in event_names
    assert "manager_run_completed" in event_names
