"""Unit tests for app/api/manager.py.

All manager agent functions and DB queries are mocked.
No live database, no live LLM.

Auth pattern (same as test_events_endpoint.py):
  - monkeypatch _get_supabase_client to return a fake user
  - app.dependency_overrides[get_db] injects a mock DB session
  - requests carry Authorization: Bearer fake-token
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app

OWNER_ID = "jordan-uuid-001"
FAKE_TOKEN = "fake-test-token"


# ---------------------------------------------------------------------------
# Auth + DB helpers
# ---------------------------------------------------------------------------

class _FakeSupabaseClient:
    def __init__(self, user_id: str = OWNER_ID):
        self.auth = SimpleNamespace(
            get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id))
        )


def _auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {FAKE_TOKEN}"}


def _setup_db_override(mock_db: MagicMock) -> None:
    from app.api.manager import get_db

    def override_get_db():
        yield mock_db

    app.dependency_overrides[get_db] = override_get_db


def _clear_overrides() -> None:
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_mandate():
    from app.manager_agent.models import DelegationLevel, NegotiationMandate
    return NegotiationMandate(
        id=str(uuid.uuid4()),
        owner_id=OWNER_ID,
        interest_profile_id=str(uuid.uuid4()),
        user_goal="find football partner",
        non_negotiables=[],
        soft_preferences=[],
        flexibility_ranges={},
        delegation_level=DelegationLevel.SUPERVISED,
        max_outreach_count=3,
        autonomy="supervised",
        stop_conditions=[],
        privacy_rules={},
        created_at=datetime.now(timezone.utc),
    )


def _make_agg(rec_type: str, shortlist_count: int = 0):
    from app.manager_agent.models import AggregatedResult, CloneOutcome, RecommendationType
    shortlist = []
    for _ in range(shortlist_count):
        shortlist.append(CloneOutcome(
            candidate_listing_id=str(uuid.uuid4()),
            candidate_owner_id=str(uuid.uuid4()),
            status="AGREED",
            score=0.91,
            proposed_terms={},
            confidence_score=0.91,
            open_questions=[],
            risk_flags=[],
            transcript_summary="done",
            rounds_completed=2,
            human_inputs_seeker=0,
            human_inputs_match=0,
            token_cost=500,
        ))
    return AggregatedResult(
        recommendation_type=RecommendationType(rec_type),
        shortlist=shortlist,
        winner=None,
        explanation="test explanation",
        skipped_candidates=[],
        failed_candidates=[],
    )


def _make_manager_run(run_id: str = "run-uuid-001") -> MagicMock:
    run = MagicMock()
    run.id = run_id
    run.owner_id = OWNER_ID
    run.mandate_id = str(uuid.uuid4())
    run.status = "completed"
    run.candidate_count = 2
    run.started_at = datetime.now(timezone.utc)
    run.completed_at = datetime.now(timezone.utc)
    run.recommendation = {
        "recommendation_type": "shortlist",
        "explanation": "found 2",
        "winner": None,
        "shortlist": [{"x": 1}],
        "skipped_count": 0,
    }
    return run


def _make_clone_run(thread_id: str | None = None) -> MagicMock:
    c = MagicMock()
    c.id = str(uuid.uuid4())
    c.candidate_listing_id = str(uuid.uuid4())
    c.thread_id = thread_id or str(uuid.uuid4())
    c.clone_role = "seeker"
    c.status = "completed"
    c.outcome = {"status": "AGREED", "score": 0.91, "token_cost": 500}
    c.created_at = datetime.now(timezone.utc)
    c.completed_at = datetime.now(timezone.utc)
    return c


def _make_thread(state: str = "agreed", seeker_id: str = OWNER_ID) -> MagicMock:
    t = MagicMock()
    t.id = str(uuid.uuid4())
    t.state = state
    t.seeker_id = seeker_id
    t.match_id = str(uuid.uuid4())
    t.listing_id = str(uuid.uuid4())
    return t


@pytest.fixture(autouse=True)
def teardown():
    yield
    _clear_overrides()


# ---------------------------------------------------------------------------
# TEST 1: POST /brief with empty search_results returns 200 NO_MATCH
# ---------------------------------------------------------------------------

def test_brief_empty_search_returns_no_match(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    agg = _make_agg("no_match")
    mandate = _make_mandate()
    mock_db = MagicMock()
    _setup_db_override(mock_db)

    with patch("app.api.manager.build_mandate", return_value=mandate), \
         patch("app.api.manager.run_manager", return_value=agg):
        client = TestClient(app)
        response = client.post(
            "/api/v1/manager/brief",
            json={"profile_id": "profile-uuid", "search_results": []},
            headers=_auth_headers(),
        )

    assert response.status_code == 200
    assert response.json()["recommendation_type"] == "no_match"


# ---------------------------------------------------------------------------
# TEST 2: POST /brief with results returns 200 SHORTLIST
# ---------------------------------------------------------------------------

def test_brief_with_results_returns_shortlist(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    agg = _make_agg("shortlist", shortlist_count=1)
    mandate = _make_mandate()
    mock_db = MagicMock()
    _setup_db_override(mock_db)

    mock_result = {
        "listing_id": str(uuid.uuid4()),
        "alignment_score": 0.87,
        "score_breakdown": {},
        "listing": {"owner_id": str(uuid.uuid4())},
    }

    with patch("app.api.manager.build_mandate", return_value=mandate), \
         patch("app.api.manager.run_manager", return_value=agg):
        client = TestClient(app)
        response = client.post(
            "/api/v1/manager/brief",
            json={"profile_id": "profile-uuid", "search_results": [mock_result]},
            headers=_auth_headers(),
        )

    assert response.status_code == 200
    data = response.json()
    assert data["recommendation_type"] == "shortlist"
    assert len(data["shortlist"]) == 1


# ---------------------------------------------------------------------------
# TEST 3: GET /runs/{run_id} returns 200 with run summary
# ---------------------------------------------------------------------------

def test_get_run_returns_summary(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    run = _make_manager_run("run-uuid-001")
    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.first.return_value = run
    _setup_db_override(mock_db)

    client = TestClient(app)
    response = client.get("/api/v1/manager/runs/run-uuid-001", headers=_auth_headers())

    assert response.status_code == 200
    data = response.json()
    assert data["run_id"] == "run-uuid-001"
    assert "status" in data


# ---------------------------------------------------------------------------
# TEST 4: GET /runs/{run_id} returns 404 when run not found
# ---------------------------------------------------------------------------

def test_get_run_returns_404_when_not_found(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.first.return_value = None
    _setup_db_override(mock_db)

    client = TestClient(app)
    response = client.get("/api/v1/manager/runs/bad-uuid", headers=_auth_headers())

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# TEST 5: GET /runs/{run_id}/clones returns 200 with clone list
# ---------------------------------------------------------------------------

def test_get_run_clones_returns_list(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    run = _make_manager_run("run-uuid-001")
    clone = _make_clone_run()

    mock_db = MagicMock()
    # First .first() returns the run; .all() returns clone list
    mock_db.query.return_value.filter.return_value.first.return_value = run
    mock_db.query.return_value.filter.return_value.all.return_value = [clone]
    _setup_db_override(mock_db)

    client = TestClient(app)
    response = client.get("/api/v1/manager/runs/run-uuid-001/clones", headers=_auth_headers())

    assert response.status_code == 200
    assert isinstance(response.json(), list)


# ---------------------------------------------------------------------------
# TEST 6: POST /reply returns 404 when thread not found
# ---------------------------------------------------------------------------

def test_reply_returns_404_when_thread_not_found(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.first.return_value = None
    _setup_db_override(mock_db)

    client = TestClient(app)
    response = client.post(
        "/api/v1/manager/reply",
        json={"thread_id": "bad-uuid", "answer_text": "yes that works"},
        headers=_auth_headers(),
    )

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# TEST 7: POST /reply returns 422 when thread not awaiting human input
# ---------------------------------------------------------------------------

def test_reply_returns_422_when_not_awaiting(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    thread = _make_thread(state="aligning")
    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.first.return_value = thread
    _setup_db_override(mock_db)

    client = TestClient(app)
    response = client.post(
        "/api/v1/manager/reply",
        json={"thread_id": "thread-uuid", "answer_text": "yes that works"},
        headers=_auth_headers(),
    )

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# TEST 8: POST /reply returns 200, routes to De Bruyne for seeker input
# ---------------------------------------------------------------------------

def test_reply_routes_to_debruyne_for_seeker(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    thread_id = str(uuid.uuid4())
    thread = _make_thread(state="awaiting_seeker_human_input", seeker_id=OWNER_ID)
    thread.id = thread_id

    clone_run = MagicMock()
    clone_run.mandate_id = str(uuid.uuid4())
    clone_run.thread_id = thread_id

    mandate_row = MagicMock()
    mandate_row.id = clone_run.mandate_id
    mandate_row.owner_id = OWNER_ID
    mandate_row.interest_profile_id = str(uuid.uuid4())
    mandate_row.user_goal = "find partner"
    mandate_row.non_negotiables = []
    mandate_row.soft_preferences = []
    mandate_row.flexibility_ranges = {}
    mandate_row.max_outreach_count = 3
    mandate_row.autonomy = "supervised"
    mandate_row.stop_conditions = []
    mandate_row.privacy_rules = {}
    mandate_row.created_at = datetime.now(timezone.utc)

    # gap_field lookup: ConnectionMessage query returns None
    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.first.side_effect = [
        thread, clone_run, mandate_row, None
    ]
    mock_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = None
    _setup_db_override(mock_db)

    with patch("app.api.manager.receive_jordan_answer", return_value={"gap_field": "location"}), \
         patch("app.api.manager.resume_clone"), \
         patch("app.api.manager.SessionLocal", return_value=MagicMock()):
        client = TestClient(app)
        response = client.post(
            "/api/v1/manager/reply",
            json={"thread_id": thread_id, "answer_text": "yes Ikeja works"},
            headers=_auth_headers(),
        )

    assert response.status_code == 200
    data = response.json()
    assert data["answer_received"] is True
    assert data["resuming"] is True


# ---------------------------------------------------------------------------
# TEST 9: POST /confirm with agreed thread returns 200 confirmed list
# ---------------------------------------------------------------------------

def test_confirm_agreed_thread_returns_confirmed(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    thread_id = "thread-uuid-001"
    thread = _make_thread(state="agreed", seeker_id=OWNER_ID)
    thread.id = thread_id

    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.first.return_value = thread
    _setup_db_override(mock_db)

    with patch("app.api.manager.log_manager_event"):
        client = TestClient(app)
        response = client.post(
            "/api/v1/manager/confirm",
            json={"thread_ids": [thread_id]},
            headers=_auth_headers(),
        )

    assert response.status_code == 200
    data = response.json()
    assert thread_id in data["confirmed"]


# ---------------------------------------------------------------------------
# TEST 10: POST /confirm with non-agreed thread returns it in failed
# ---------------------------------------------------------------------------

def test_confirm_non_agreed_thread_goes_to_failed(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    thread_id = "thread-uuid-001"
    thread = _make_thread(state="aligning", seeker_id=OWNER_ID)
    thread.id = thread_id

    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.first.return_value = thread
    _setup_db_override(mock_db)

    with patch("app.api.manager.log_manager_event"):
        client = TestClient(app)
        response = client.post(
            "/api/v1/manager/confirm",
            json={"thread_ids": [thread_id]},
            headers=_auth_headers(),
        )

    assert response.status_code == 200
    data = response.json()
    assert len(data["failed"]) == 1
