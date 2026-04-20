from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.api.negotiation import _expire_stale_thread_if_needed
from app.api.negotiation import expire_stale_threads
from app.api.negotiation import get_db
from app.main import app
from app.negotiation_engine.models import ConnectionState
from app.negotiation_engine.pipelines.negotiation.stages import stage_log_event


class _DbForUnitTests:
    def __init__(self, rows: list[SimpleNamespace] | None = None):
        self.rows = rows or []
        self.added: list[object] = []
        self.commits = 0

    def query(self, _model):  # noqa: ARG002
        return self

    def filter(self, *_, **__):  # noqa: ARG002
        return self

    def all(self) -> list[SimpleNamespace]:
        return self.rows

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def commit(self) -> None:
        self.commits += 1


class _FakeDbSession:
    def __init__(self):
        self.added: list[object] = []
        self.flush_calls = 0
        self.refresh_calls = 0

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        self.flush_calls += 1

    def begin_nested(self):
        class _Nested:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, exc_type, exc, tb):  # noqa: ARG002
                return False

        return _Nested()


class _FakeSupabaseClient:
    def __init__(self, user_id: str = "00000000-0000-0000-0000-000000000001"):
        self.auth = SimpleNamespace(get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id)))


def _auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer fake-test-token"}


def _expired_thread() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=uuid.uuid4(),
        state=ConnectionState.awaiting_match_human_input.value,
        pause_expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )


def test_stage_log_event_sets_pause_fields_when_entering_awaiting_state(monkeypatch):
    db = _FakeDbSession()
    thread_row = SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=uuid.uuid4(),
        state=ConnectionState.aligning.value,
        current_round=1,
        alignment_score=None,
        agreed_terms=None,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
        paused_at=None,
        pause_expires_at=None,
        termination_reason=None,
    )
    context = {
        "db": db,
        "thread_row": thread_row,
        "current_round": 1,
        "new_state": ConnectionState.awaiting_human_confirmation.value,
        "alignment_score": 0.66,
        "seeker_message": "Can we do Friday?",
        "match_message": "That could work.",
        "seeker_terms": {"message_type": "response"},
        "match_terms": {"message_type": "response"},
    }

    monkeypatch.setattr(
        "app.negotiation_engine.pipelines.negotiation.stages.get_runtime_config_value",
        lambda *_args, **_kwargs: 24,
    )

    stage_log_event(context, executor=None)

    assert thread_row.paused_at is not None
    assert thread_row.pause_expires_at is not None
    assert thread_row.pause_expires_at - thread_row.paused_at == timedelta(hours=24)
    assert thread_row.termination_reason is None
    assert len(context["persisted_message_ids"]) == 2


def test_expire_stale_threads_transitions_waiting_threads_to_incompatible(monkeypatch):
    thread = _expired_thread()
    db = _DbForUnitTests([thread])
    events: list[dict] = []
    monkeypatch.setattr(
        "app.api.negotiation.log_event",
        lambda *args, **kwargs: events.append(args[1] if len(args) > 1 else kwargs["payload"]),
    )

    expired_count = expire_stale_threads(db)

    assert expired_count == 1
    assert thread.state == ConnectionState.incompatible.value
    assert thread.termination_reason == "Connection expired: no response received within the allowed window."
    assert events and events[0]["reason"] == "expired"
    assert db.commits == 1


def test_expire_stale_thread_if_needed_ignores_non_awaiting_state():
    db = _DbForUnitTests()
    thread = SimpleNamespace(
        id=uuid.uuid4(),
        state=ConnectionState.aligning.value,
        pause_expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )

    assert _expire_stale_thread_if_needed(db, thread) is False
    assert thread.state == ConnectionState.aligning.value


def test_expire_threads_endpoint_marks_stale_threads_incompatible(monkeypatch):
    stale = _expired_thread()
    thread_list_query = MagicMock()
    thread_list_query.filter.return_value = thread_list_query
    thread_list_query.all.return_value = [stale]

    def _query(_model):  # noqa: ARG001
        return thread_list_query

    db = MagicMock()
    db.query.side_effect = _query
    db.commit = MagicMock()
    monkeypatch.setenv("ADMIN_KEY", "admin-test-key")

    def override_get_db():
        yield db

    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(
        "/api/v1/negotiation/connections/expire-threads",
        headers={**_auth_headers(), "X-Admin-Key": "admin-test-key"},
    )
    app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["expired_threads"] == 1
    assert stale.state == ConnectionState.incompatible.value
