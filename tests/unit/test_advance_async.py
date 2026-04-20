from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.api import negotiation as negotiation_module
from app.api.negotiation import get_db
from app.db.models import ActivityListing, ConnectionThread, InterestProfile
from app.main import app

OWNER_ID = "00000000-0000-0000-0000-000000000001"
OTHER_ID = "00000000-0000-0000-0000-000000000002"


class _FakeSupabaseClient:
    """Return a stable authenticated user ID for route tests."""

    def __init__(self, user_id: str = OWNER_ID):
        """Expose the same auth surface as the production Supabase client."""

        self.auth = SimpleNamespace(
            get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id))
        )


class _FakeExecutor:
    """Capture submitted background jobs without executing them."""

    def __init__(self) -> None:
        """Initialize the executor capture list used by assertions."""

        self.submissions: list[tuple[object, tuple[object, ...]]] = []

    def submit(self, fn, *args):
        """Record the queued callable and arguments like ThreadPoolExecutor.submit()."""

        self.submissions.append((fn, args))
        return MagicMock()


def _auth_headers() -> dict[str, str]:
    """Build the authorization header used by the test client."""

    return {"Authorization": "Bearer fake-test-token"}


def _thread(state: str = "aligning", current_round: int = 2) -> SimpleNamespace:
    """Create a minimal thread row matching the endpoint's read requirements."""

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
        last_round_idempotency_key=None,
        pause_expires_at=None,
    )


def _profile(thread: SimpleNamespace) -> SimpleNamespace:
    """Create the InterestProfile row the endpoint loads before executing a round."""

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
    """Create the ActivityListing row the endpoint loads before executing a round."""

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
    """Build a mocked DB session with the row-loading pattern used by /advance."""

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


def test_advance_returns_202_and_queues_round_when_async_execution_enabled(monkeypatch):
    """Async round execution should queue work and return 202 immediately."""

    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    thread = _thread(current_round=2)
    db = _db_for_advance(thread)
    fake_executor = _FakeExecutor()

    def override_get_db():
        yield db

    monkeypatch.setattr("app.api.negotiation._round_executor", fake_executor, raising=False)
    monkeypatch.setattr(
        "app.api.negotiation.get_runtime_config_value",
        lambda key, default, db=None: True if key == "async_round_execution_enabled" else default,
    )
    monkeypatch.setattr(
        "app.api.negotiation.run_negotiation_round",
        lambda context: {
            "new_state": "aligning",
            "score_breakdown": {"activity_similarity": 0.8},
            "score_confidence": 1.0,
            "persisted_message_ids": [],
        },
    )
    app.dependency_overrides[get_db] = override_get_db

    client = TestClient(app)
    response = client.post(f"/api/v1/negotiation/connections/{thread.id}/advance", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 202
    assert response.json() == {
        "status": "round_queued",
        "thread_id": str(thread.id),
        "current_state": thread.state,
    }
    assert len(fake_executor.submissions) == 1
    queued_fn, queued_args = fake_executor.submissions[0]
    assert queued_fn.__name__ == "_run_round_sync"
    assert queued_args == (str(thread.id), OWNER_ID)


def test_shutdown_round_executor_allows_recreation(monkeypatch):
    """Executor shutdown should not permanently disable future async round submissions."""

    creation_count = 0

    class _FakeThreadPoolExecutor:
        """Record construction and shutdown so the recreation path is observable."""

        def __init__(self, **kwargs):  # noqa: ARG002
            """Count each new executor instance created by _get_round_executor()."""

            nonlocal creation_count
            creation_count += 1
            self.shutdown_calls = 0

        def shutdown(self, wait: bool = True) -> None:  # noqa: ARG002
            """Track shutdown calls without touching any real thread resources."""

            self.shutdown_calls += 1

    original_executor = negotiation_module._round_executor
    monkeypatch.setattr(negotiation_module, "ThreadPoolExecutor", _FakeThreadPoolExecutor)
    monkeypatch.setattr(negotiation_module, "_round_executor", None)

    try:
        first_executor = negotiation_module._get_round_executor()
        negotiation_module.shutdown_round_executor()
        second_executor = negotiation_module._get_round_executor()
    finally:
        negotiation_module._round_executor = original_executor

    assert creation_count == 2
    assert first_executor is not second_executor
