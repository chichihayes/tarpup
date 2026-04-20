"""Unit tests for app/manager_agent/clone_runner.py.

All tests mock the database and Pipeline B.
No live Supabase or Anthropic calls.
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock, call, patch

import pytest

from app.manager_agent.clone_runner import (
    _build_clone_outcome,
    _run_loop,
    resume_clone,
)
from app.manager_agent.models import (
    CloneLifecycleState,
    DelegationLevel,
    NegotiationMandate,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_mock_mandate() -> NegotiationMandate:
    return NegotiationMandate(
        id="mandate-uuid-001",
        owner_id="jordan-uuid",
        interest_profile_id="profile-uuid",
        user_goal="find football partner",
        non_negotiables=[],
        soft_preferences=["Sunday mornings"],
        flexibility_ranges={
            "activity_similarity_threshold": 0.70,
            "location_type": "in_person",
        },
        delegation_level=DelegationLevel.DELEGATED_NEGOTIATOR,
        max_outreach_count=3,
        autonomy="supervised",
        stop_conditions=["one AGREED above 0.75"],
        privacy_rules={},
        created_at=datetime.now(timezone.utc),
    )


def make_mock_listing():
    listing = MagicMock()
    listing.id = "listing-uuid-001"
    listing.owner_id = "alex-uuid"
    listing.activity = "5-a-side football"
    listing.location = "Ikeja, Lagos"
    listing.availability = ["sunday_mornings"]
    listing.about = "Sunday footballer in Ikeja"
    listing.location_type = "in_person"
    listing.skill_level = "intermediate"
    listing.vibe = "casual"
    return listing


def make_mock_profile():
    profile = MagicMock()
    profile.id = "profile-uuid"
    profile.owner_id = "jordan-uuid"
    profile.activity = "5-a-side football"
    profile.location = "Victoria Island"
    profile.availability = ["weekends"]
    profile.autonomy_level = "supervised"
    return profile


def make_mock_thread(state: str = "aligning"):
    thread = MagicMock()
    thread.id = "thread-uuid-001"
    thread.state = state
    thread.current_round = 1
    thread.alignment_score = 0.91
    thread.agreed_terms = {}
    thread.clone_id = None
    thread.mandate_id = "mandate-uuid-001"
    thread.manager_run_id = "run-uuid-001"
    thread.listing_id = "listing-uuid-001"
    thread.interest_profile_id = "profile-uuid"
    thread.seeker_id = "jordan-uuid"
    thread.match_id = "alex-uuid"
    return thread


def make_mock_clone_run():
    clone_run = MagicMock()
    clone_run.id = "clone-uuid-001"
    clone_run.token_cost = 0
    clone_run.status = "running"
    clone_run.outcome = None
    clone_run.completed_at = None
    return clone_run


def make_mock_db_simple():
    """Minimal mock db with no-op add/commit/refresh."""
    db = MagicMock()
    db.refresh.return_value = None
    return db


# ---------------------------------------------------------------------------
# TEST 1: _build_clone_outcome maps agreed state to AGREED status
# ---------------------------------------------------------------------------

def test_build_clone_outcome_agreed():
    thread = make_mock_thread(state="agreed")
    listing = make_mock_listing()
    clone_run = make_mock_clone_run()

    outcome = _build_clone_outcome(
        thread=thread,
        listing=listing,
        clone_run=clone_run,
        human_inputs_seeker=0,
        human_inputs_match=0,
    )

    assert outcome.status == "AGREED"
    assert outcome.score == 0.91
    assert outcome.candidate_listing_id == "listing-uuid-001"


# ---------------------------------------------------------------------------
# TEST 2: _build_clone_outcome maps incompatible state to INCOMPATIBLE status
# ---------------------------------------------------------------------------

def test_build_clone_outcome_incompatible():
    thread = make_mock_thread(state="incompatible")
    thread.alignment_score = 0.48
    listing = make_mock_listing()
    clone_run = make_mock_clone_run()

    outcome = _build_clone_outcome(thread, listing, clone_run, 0, 0)

    assert outcome.status == "INCOMPATIBLE"
    assert outcome.score == 0.48


# ---------------------------------------------------------------------------
# TEST 3: _build_clone_outcome tracks human inputs correctly
# ---------------------------------------------------------------------------

def test_build_clone_outcome_human_inputs():
    thread = make_mock_thread(state="agreed")
    listing = make_mock_listing()
    clone_run = make_mock_clone_run()

    outcome = _build_clone_outcome(
        thread, listing, clone_run,
        human_inputs_seeker=1,
        human_inputs_match=1,
    )

    assert outcome.human_inputs_seeker == 1
    assert outcome.human_inputs_match == 1


# ---------------------------------------------------------------------------
# TEST 4: _run_loop stops immediately when thread already in terminal state
# ---------------------------------------------------------------------------

def test_run_loop_stops_on_terminal_state():
    mandate = make_mock_mandate()
    thread = make_mock_thread(state="agreed")
    listing = make_mock_listing()
    profile = make_mock_profile()
    clone_run = make_mock_clone_run()
    db = make_mock_db_simple()

    # db.refresh keeps state as "agreed"
    def _refresh_agreed(obj):
        if hasattr(obj, "state"):
            obj.state = "agreed"

    db.refresh.side_effect = _refresh_agreed

    with patch(
        "app.manager_agent.clone_runner.run_negotiation_round"
    ) as mock_pipeline, patch(
        "app.manager_agent.clone_runner.log_manager_event"
    ):
        outcome = _run_loop(mandate, thread, listing, profile, clone_run, db)

    mock_pipeline.assert_not_called()
    assert outcome.status == "AGREED"


# ---------------------------------------------------------------------------
# TEST 5: _run_loop calls De Bruyne when seeker_human input needed
# ---------------------------------------------------------------------------

def test_run_loop_calls_debruyne_on_seeker_human():
    mandate = make_mock_mandate()
    thread = make_mock_thread(state="aligning")
    listing = make_mock_listing()
    profile = make_mock_profile()
    clone_run = make_mock_clone_run()
    db = make_mock_db_simple()

    pipeline_result = {
        "thread_row": thread,
        "profile_row": profile,
        "listing_row": listing,
        "match_user": {"owner_id": "alex-uuid"},
        "current_round": 1,
        "db": db,
        "requires_human_input": True,
        "awaiting_human_role": "seeker_human",
        "pending_question_text": "Is Ikeja okay?",
        "adjudication_result": {"gap_field": "location"},
        "halt": False,
    }

    refresh_calls = [0]

    def _refresh(obj):
        if hasattr(obj, "state"):
            # First refresh: still aligning; second refresh: still aligning
            obj.state = "aligning"

    db.refresh.side_effect = _refresh

    with patch(
        "app.manager_agent.clone_runner.run_negotiation_round",
        return_value=pipeline_result,
    ), patch(
        "app.manager_agent.clone_runner.ask_jordan"
    ) as mock_debruyne, patch(
        "app.manager_agent.clone_runner.log_manager_event"
    ):
        outcome = _run_loop(mandate, thread, listing, profile, clone_run, db)

    mock_debruyne.assert_called_once()
    call_kwargs = mock_debruyne.call_args[1]
    assert call_kwargs["gap_field"] == "location"
    assert clone_run.status == CloneLifecycleState.AWAITING_MANAGER_REVIEW.value


# ---------------------------------------------------------------------------
# TEST 6: _run_loop calls Özil when match_human input needed
# ---------------------------------------------------------------------------

def test_run_loop_calls_ozil_on_match_human():
    mandate = make_mock_mandate()
    thread = make_mock_thread(state="aligning")
    listing = make_mock_listing()
    profile = make_mock_profile()
    clone_run = make_mock_clone_run()
    db = make_mock_db_simple()

    pipeline_result = {
        "thread_row": thread,
        "profile_row": profile,
        "listing_row": listing,
        "match_user": {"owner_id": "alex-uuid"},
        "current_round": 1,
        "db": db,
        "requires_human_input": True,
        "awaiting_human_role": "match_human",
        "pending_question_text": "Transport okay?",
        "adjudication_result": {"gap_field": "transport"},
        "halt": False,
    }

    def _refresh(obj):
        if hasattr(obj, "state"):
            obj.state = "aligning"

    db.refresh.side_effect = _refresh

    with patch(
        "app.manager_agent.clone_runner.run_negotiation_round",
        return_value=pipeline_result,
    ), patch(
        "app.manager_agent.clone_runner.ask_match_user"
    ) as mock_ozil, patch(
        "app.manager_agent.clone_runner.log_manager_event"
    ):
        outcome = _run_loop(mandate, thread, listing, profile, clone_run, db)

    mock_ozil.assert_called_once()
    call_kwargs = mock_ozil.call_args[1]
    assert call_kwargs["gap_field"] == "transport"


# ---------------------------------------------------------------------------
# TEST 7: _run_loop uses "general" as default gap_field when missing
# ---------------------------------------------------------------------------

def test_run_loop_defaults_gap_field_to_general():
    mandate = make_mock_mandate()
    thread = make_mock_thread(state="aligning")
    listing = make_mock_listing()
    profile = make_mock_profile()
    clone_run = make_mock_clone_run()
    db = make_mock_db_simple()

    pipeline_result = {
        "thread_row": thread,
        "profile_row": profile,
        "listing_row": listing,
        "match_user": {"owner_id": "alex-uuid"},
        "current_round": 1,
        "db": db,
        "requires_human_input": True,
        "awaiting_human_role": "seeker_human",
        "pending_question_text": "Something unclear",
        "adjudication_result": {},  # no gap_field
        "halt": False,
    }

    def _refresh(obj):
        if hasattr(obj, "state"):
            obj.state = "aligning"

    db.refresh.side_effect = _refresh

    with patch(
        "app.manager_agent.clone_runner.run_negotiation_round",
        return_value=pipeline_result,
    ), patch(
        "app.manager_agent.clone_runner.ask_jordan"
    ) as mock_debruyne, patch(
        "app.manager_agent.clone_runner.log_manager_event"
    ):
        _run_loop(mandate, thread, listing, profile, clone_run, db)

    call_kwargs = mock_debruyne.call_args[1]
    assert call_kwargs["gap_field"] == "general"


# ---------------------------------------------------------------------------
# TEST 8: _run_loop marks COMPLETED and logs clone_completed on terminal state
# ---------------------------------------------------------------------------

def test_run_loop_marks_completed_on_terminal():
    mandate = make_mock_mandate()
    thread = make_mock_thread(state="aligning")
    listing = make_mock_listing()
    profile = make_mock_profile()
    clone_run = make_mock_clone_run()
    db = make_mock_db_simple()

    pipeline_result = {
        "thread_row": thread,
        "profile_row": profile,
        "listing_row": listing,
        "match_user": {"owner_id": "alex-uuid"},
        "current_round": 1,
        "db": db,
        "requires_human_input": False,
        "halt": False,
    }

    refresh_count = [0]

    def _refresh(obj):
        if hasattr(obj, "state"):
            refresh_count[0] += 1
            # First refresh (STEP A): aligning — let Pipeline B run
            # Second refresh (STEP F): agreed — stop loop
            # Final refresh: agreed
            if refresh_count[0] >= 2:
                obj.state = "agreed"
            else:
                obj.state = "aligning"

    db.refresh.side_effect = _refresh

    with patch(
        "app.manager_agent.clone_runner.run_negotiation_round",
        return_value=pipeline_result,
    ), patch(
        "app.manager_agent.clone_runner.log_manager_event"
    ) as mock_log:
        outcome = _run_loop(mandate, thread, listing, profile, clone_run, db)

    assert clone_run.status == CloneLifecycleState.COMPLETED.value
    assert clone_run.completed_at is not None

    logged_events = [c[0][0] for c in mock_log.call_args_list]
    assert "clone_completed" in logged_events


# ---------------------------------------------------------------------------
# TEST 9: _build_clone_outcome maps declined state to DECLINED status
# ---------------------------------------------------------------------------

def test_build_clone_outcome_declined():
    thread = make_mock_thread(state="declined")
    thread.alignment_score = 0.0
    listing = make_mock_listing()
    clone_run = make_mock_clone_run()

    outcome = _build_clone_outcome(thread, listing, clone_run, 0, 0)

    assert outcome.status == "DECLINED"


# ---------------------------------------------------------------------------
# TEST 10: _build_clone_outcome maps unknown state to FAILED status
# ---------------------------------------------------------------------------

def test_build_clone_outcome_unknown_state_is_failed():
    thread = make_mock_thread(state="open")
    listing = make_mock_listing()
    clone_run = make_mock_clone_run()

    outcome = _build_clone_outcome(thread, listing, clone_run, 0, 0)

    assert outcome.status == "FAILED"


# ---------------------------------------------------------------------------
# TEST 11: _run_loop accumulates token cost after each round
# ---------------------------------------------------------------------------

def test_run_loop_accumulates_token_cost():
    mandate = make_mock_mandate()
    thread = make_mock_thread(state="aligning")
    listing = make_mock_listing()
    profile = make_mock_profile()
    clone_run = make_mock_clone_run()
    clone_run.token_cost = 0
    db = make_mock_db_simple()

    pipeline_result = {
        "thread_row": thread,
        "profile_row": profile,
        "listing_row": listing,
        "match_user": {"owner_id": "alex-uuid"},
        "current_round": 1,
        "db": db,
        "requires_human_input": False,
        "halt": False,
    }

    refresh_count = [0]

    def _refresh(obj):
        if hasattr(obj, "state"):
            refresh_count[0] += 1
            if refresh_count[0] >= 2:
                obj.state = "agreed"
            else:
                obj.state = "aligning"

    db.refresh.side_effect = _refresh

    with patch(
        "app.manager_agent.clone_runner.run_negotiation_round",
        return_value=pipeline_result,
    ), patch(
        "app.manager_agent.clone_runner.log_manager_event"
    ):
        _run_loop(mandate, thread, listing, profile, clone_run, db)

    assert clone_run.token_cost > 0


# ---------------------------------------------------------------------------
# TEST 12: resume_clone raises ValueError when thread not found
# ---------------------------------------------------------------------------

def test_resume_clone_raises_when_thread_not_found():
    mandate = make_mock_mandate()

    from app.db.models import ConnectionThread as CT

    db = MagicMock()

    def _router(model):
        mock_query = MagicMock()
        mock_filter = MagicMock()
        mock_filter.first.return_value = None
        mock_query.filter.return_value = mock_filter
        return mock_query

    db.query.side_effect = _router

    with pytest.raises(ValueError) as exc:
        resume_clone("bad-thread-id", mandate, db)

    assert "not found" in str(exc.value).lower()
