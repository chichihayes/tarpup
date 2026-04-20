from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.api.negotiation import get_db
from app.db.models import ConnectionThread
from app.main import app

OWNER_ID = "00000000-0000-0000-0000-000000000001"
OTHER_ID = "00000000-0000-0000-0000-000000000002"


class _FakeSupabaseClient:
    """Provide a deterministic authenticated user for endpoint tests."""

    def __init__(self, user_id: str = OWNER_ID):
        """Expose the minimal auth shape expected by the middleware."""
        self.auth = SimpleNamespace(
            get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id))
        )


def _auth_headers() -> dict[str, str]:
    """Return the bearer token header used by the auth dependency override."""
    return {"Authorization": "Bearer fake-test-token"}


def _thread(
    *,
    state: str = "aligning",
    current_round: int = 2,
    last_round_idempotency_key: str | None = None,
) -> SimpleNamespace:
    """Build a minimal connection-thread object with the fields the route reads."""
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
        last_round_idempotency_key=last_round_idempotency_key,
    )


def _db_for_advance(thread: SimpleNamespace) -> MagicMock:
    """Return a session double that serves the locked thread lookup used by `/advance`."""
    db = MagicMock()
    query = MagicMock()
    query.filter.return_value = query
    query.with_for_update.return_value = query
    query.first.return_value = thread
    db.query.return_value = query
    return db


def _serialized_thread_snapshot(thread: SimpleNamespace) -> dict:
    """Return a minimal response-model-compatible snapshot for duplicate retries."""
    return {
        "id": str(thread.id),
        "state": thread.state,
        "current_round": int(thread.current_round),
        "alignment_score": float(thread.alignment_score),
        "score_breakdown": None,
        "viewer_role": "seeker_human",
        "awaiting_human_role": None,
        "pending_question_text": thread.pending_question_text,
        "messages": [],
    }


def test_idempotency_key_returns_current_state_on_duplicate(monkeypatch):
    """A duplicate `/advance` retry should return the current thread snapshot without rerunning the pipeline."""
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    thread = _thread()
    thread.last_round_idempotency_key = f"{thread.id}:round:{thread.current_round}"
    db = _db_for_advance(thread)
    pipeline_calls: list[dict] = []
    monkeypatch.setattr(
        "app.api.negotiation.run_negotiation_round",
        lambda context: pipeline_calls.append(context) or {},
    )
    monkeypatch.setattr(
        "app.api.negotiation._serialize_thread",
        lambda *_args, **_kwargs: _serialized_thread_snapshot(thread),
    )

    def override_get_db():
        """Yield the mocked DB session to the FastAPI dependency system."""
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(f"/api/v1/negotiation/connections/{thread.id}/advance", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["current_round"] == thread.current_round
    assert pipeline_calls == []
    db.flush.assert_not_called()


def test_advance_persists_idempotency_key_before_pipeline_runs(monkeypatch):
    """A fresh `/advance` call should store the round key before the pipeline can create side effects."""
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    monkeypatch.setattr(
        "app.api.negotiation.get_runtime_config_value",
        lambda key, default, db=None: False if key == "async_round_execution_enabled" else default,
    )
    thread = _thread(last_round_idempotency_key=None)
    db = _db_for_advance(thread)
    call_order: list[str] = []
    db.flush.side_effect = lambda: call_order.append("flush")
    db.refresh.side_effect = lambda obj: setattr(obj, "current_round", 3)
    monkeypatch.setattr(
        "app.api.negotiation.run_negotiation_round",
        lambda context: call_order.append(f"pipeline:{thread.last_round_idempotency_key}") or {"new_state": "declined"},
    )
    monkeypatch.setattr(
        "app.api.negotiation._serialize_thread",
        lambda *_args, **_kwargs: _serialized_thread_snapshot(thread),
    )

    def override_get_db():
        """Yield the mocked DB session to the FastAPI dependency system."""
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(f"/api/v1/negotiation/connections/{thread.id}/advance", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 200
    assert thread.last_round_idempotency_key == f"{thread.id}:round:2"
    assert call_order == ["flush", f"pipeline:{thread.id}:round:2"]
