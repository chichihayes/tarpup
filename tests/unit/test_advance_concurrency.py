from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.api.negotiation import get_db
from app.db.models import ActivityListing, ConnectionThread, InterestProfile
from app.main import app

OWNER_ID = "00000000-0000-0000-0000-000000000001"
OTHER_ID = "00000000-0000-0000-0000-000000000002"


class _FakeSupabaseClient:
    def __init__(self, user_id: str = OWNER_ID):
        self.auth = SimpleNamespace(
            get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id))
        )


def _auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer fake-test-token"}


def _thread(state: str = "aligning", current_round: int = 2) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=uuid.UUID(OWNER_ID),
        match_id=uuid.UUID(OTHER_ID),
        interest_profile_id=uuid.uuid4(),
        listing_id=uuid.uuid4(),
        state=state,
        max_rounds=3,
        current_round=current_round,
        alignment_score=0.71,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
    )


def _profile(thread: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        id=thread.interest_profile_id,
        owner_id=thread.seeker_id,
        activity="Tennis",
        activity_category="sports",
        intent="find_friend",
        skill_level_self="intermediate",
        skill_level_wanted="intermediate",
        availability=["weeknights"],
        location="Houston",
        location_type="in_person",
        vibe="casual",
        notes="Weekend play works too.",
        autonomy_level="supervised",
    )


def _listing(thread: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        id=thread.listing_id,
        owner_id=thread.match_id,
        activity="Tennis",
        activity_category="sports",
        skill_level="intermediate",
        availability=["weeknights"],
        location="Houston",
        location_type="in_person",
        vibe="casual",
        about="Looking for a steady tennis partner.",
    )


def _db_for_advance(thread: SimpleNamespace) -> MagicMock:
    db = MagicMock()
    db._queries = {}

    def query_side_effect(model):
        query = db._queries.get(model)
        if query is not None:
            return query
        query = MagicMock()
        query.filter.return_value = query
        query.with_for_update.return_value = query
        query.order_by.return_value = query
        if model is ConnectionThread:
            query.first.return_value = thread
        elif model is InterestProfile:
            query.first.return_value = _profile(thread)
        elif model is ActivityListing:
            query.first.return_value = _listing(thread)
        else:
            query.first.return_value = None
        db._queries[model] = query
        return query

    db.query.side_effect = query_side_effect
    return db


def test_advance_returns_409_for_terminal_state_and_uses_row_lock(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    monkeypatch.setattr(
        "app.api.negotiation.get_runtime_config_value",
        lambda key, default, db=None: False if key == "async_round_execution_enabled" else default,
    )
    thread = _thread(state="declined")
    db = _db_for_advance(thread)

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(f"/api/v1/negotiation/connections/{thread.id}/advance", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 409
    assert "terminal state" in response.text.lower()
    db._queries[ConnectionThread].with_for_update.assert_called_once()


def test_advance_returns_503_when_match_generation_retry_is_exhausted(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    monkeypatch.setattr(
        "app.api.negotiation.get_runtime_config_value",
        lambda key, default, db=None: False if key == "async_round_execution_enabled" else default,
    )
    thread = _thread()
    db = _db_for_advance(thread)
    monkeypatch.setattr(
        "app.api.negotiation.run_negotiation_round",
        lambda context: {
            "error": "match_agent_generate failed twice",
            "error_code": "MATCH_GENERATE_RETRY_EXHAUSTED",
        },
    )

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(f"/api/v1/negotiation/connections/{thread.id}/advance", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"
    assert "match agent unavailable" in response.text.lower()


def test_advance_returns_409_when_round_was_already_advanced(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    monkeypatch.setattr(
        "app.api.negotiation.get_runtime_config_value",
        lambda key, default, db=None: False if key == "async_round_execution_enabled" else default,
    )
    thread = _thread(current_round=2)
    db = _db_for_advance(thread)
    monkeypatch.setattr("app.api.negotiation.run_negotiation_round", lambda context: {})

    def refresh_side_effect(obj):
        if obj is thread:
            thread.current_round = 5

    db.refresh.side_effect = refresh_side_effect

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(f"/api/v1/negotiation/connections/{thread.id}/advance", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 409
    assert "already advanced" in response.text.lower()
    db.rollback.assert_called_once()
