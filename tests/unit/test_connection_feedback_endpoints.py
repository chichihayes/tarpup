from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.api.negotiation import get_db
from app.main import app
from app.negotiation_engine.models import ConnectionState

OWNER_ID = "00000000-0000-0000-0000-000000000001"
OTHER_ID = "00000000-0000-0000-0000-000000000002"


class _FakeSupabaseClient:
    def __init__(self, user_id: str = OWNER_ID):
        self.auth = SimpleNamespace(
            get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id))
        )


def _auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer fake-test-token"}


def _thread(
    state: str,
    awaiting_role: str | None = None,
    pause_expires_at: datetime | None = None,
):
    return SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=uuid.UUID(OWNER_ID),
        match_id=uuid.UUID(OTHER_ID),
        interest_profile_id=uuid.uuid4(),
        listing_id=uuid.uuid4(),
        state=state,
        pause_expires_at=pause_expires_at,
        max_rounds=3,
        current_round=1,
        alignment_score=0.71,
        agreed_terms=None,
        declined_reason=None,
        awaiting_human_role=awaiting_role,
        pending_question_message_id=uuid.uuid4(),
        pending_question_text="Would weekday evenings work for you?",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


def _message(role: str, content: str):
    return SimpleNamespace(
        id=uuid.uuid4(),
        thread_id=uuid.uuid4(),
        role=role,
        message_type="question" if "?" in content else "response",
        content=content,
        structured_terms=None,
        alignment_score=None,
        is_draft=False,
        requires_approval=False,
        approved_at=None,
        approved_by=None,
        created_at=datetime.now(timezone.utc),
    )


def _db_with_thread(thread):
    db = MagicMock()
    query = MagicMock()
    query.filter.return_value = query
    query.with_for_update.return_value = query
    query.first.return_value = thread
    db.query.return_value = query
    return db


def _db_for_confirm(thread, *, recent_reveal_count: int = 0, contact_row=None):
    """Build a mock DB session tailored to the confirm endpoint query pattern."""
    db = MagicMock()

    def _query(model):
        query = MagicMock()
        query.filter.return_value = query
        query.with_for_update.return_value = query
        if getattr(model, "__name__", "") == "ConnectionThread":
            query.first.return_value = thread
        elif getattr(model, "__name__", "") == "ActivityLog":
            query.count.return_value = recent_reveal_count
        else:
            query.first.return_value = None
        return query

    db.query.side_effect = _query
    db.execute.return_value.first.return_value = contact_row
    db.add.return_value = None
    db.commit.return_value = None
    db.refresh.return_value = None
    return db


def test_advance_rejects_when_waiting_for_human_input(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    db = _db_with_thread(_thread("awaiting_seeker_human_input", "seeker_human"))

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(f"/api/v1/negotiation/connections/{uuid.uuid4()}/advance", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 409
    assert "awaiting a human response" in response.text.lower()


def test_advance_rejects_stale_awaiting_thread(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    stale = datetime.now(timezone.utc) - timedelta(hours=2)
    db = _db_with_thread(_thread(ConnectionState.awaiting_seeker_human_input.value, "seeker_human", pause_expires_at=stale))

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(f"/api/v1/negotiation/connections/{uuid.uuid4()}/advance", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 409
    assert "expired" in response.text.lower()


def test_reply_rejects_when_wrong_participant_answers(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    db = _db_with_thread(_thread("awaiting_match_human_input", "match_human"))

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(
        f"/api/v1/negotiation/connections/{uuid.uuid4()}/reply",
        headers=_auth_headers(),
        json={"content": "Yes, evenings work."},
    )
    app.dependency_overrides.clear()

    assert response.status_code == 403


def test_reply_rejects_stale_awaiting_thread(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    stale = datetime.now(timezone.utc) - timedelta(hours=2)
    db = _db_with_thread(_thread(ConnectionState.awaiting_match_human_input.value, "match_human", pause_expires_at=stale))

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(
        f"/api/v1/negotiation/connections/{uuid.uuid4()}/reply",
        headers=_auth_headers(),
        json={"content": "Yes, this works."},
    )
    app.dependency_overrides.clear()

    assert response.status_code == 409
    assert "expired" in response.text.lower()


def test_resume_rejects_while_human_input_still_pending(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    db = _db_with_thread(_thread("awaiting_match_human_input", "match_human"))

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(f"/api/v1/negotiation/connections/{uuid.uuid4()}/resume", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 422
    assert "still waiting for human input" in response.text.lower()


def test_get_connection_rejects_invalid_thread_id(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    db = MagicMock()

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.get("/api/v1/negotiation/connections/demo", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 404
    assert "thread not found" in response.text.lower()
    db.query.assert_not_called()


def test_confirm_returns_429_after_hourly_contact_reveal_limit(monkeypatch):
    """The confirm endpoint must reject the 11th reveal attempt within one hour."""
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    thread = _thread(ConnectionState.awaiting_human_confirmation.value)
    db = _db_for_confirm(thread, recent_reveal_count=10)

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(
        f"/api/v1/negotiation/connections/{thread.id}/confirm",
        headers=_auth_headers(),
    )
    app.dependency_overrides.clear()

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "3600"
    assert "too many contact reveals" in response.text.lower()


def test_confirm_logs_contact_revealed_event_on_success(monkeypatch):
    """A successful confirm must emit the dedicated contact reveal event."""
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    thread = _thread(ConnectionState.awaiting_human_confirmation.value)
    contact_row = SimpleNamespace(username="match-user", email="match@example.com")
    db = _db_for_confirm(thread, recent_reveal_count=2, contact_row=contact_row)

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    with patch("app.api.negotiation.log_event") as mock_log_event:
        response = client.post(
            f"/api/v1/negotiation/connections/{thread.id}/confirm",
            headers=_auth_headers(),
        )
    app.dependency_overrides.clear()

    assert response.status_code == 200
    event_types = [call.args[0] for call in mock_log_event.call_args_list]
    assert "contact_revealed" in event_types


def test_confirm_rate_limit_window_ignores_reveals_older_than_one_hour(monkeypatch):
    """The confirm endpoint should allow reveals once the prior ones fall outside the hour window."""
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    thread = _thread(ConnectionState.awaiting_human_confirmation.value)
    contact_row = SimpleNamespace(username="match-user", email="match@example.com")
    db = _db_for_confirm(thread, recent_reveal_count=9, contact_row=contact_row)

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(
        f"/api/v1/negotiation/connections/{thread.id}/confirm",
        headers=_auth_headers(),
    )
    app.dependency_overrides.clear()

    assert response.status_code == 200
