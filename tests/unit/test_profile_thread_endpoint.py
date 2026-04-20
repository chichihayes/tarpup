from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.negotiation import get_db
from app.db.models import ActivityLog, InterestProfile
from app.main import app

OWNER_ID = "00000000-0000-0000-0000-000000000001"


class _FakeSupabaseClient:
    def __init__(self, user_id: str = OWNER_ID):
        self.auth = SimpleNamespace(
            get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id))
        )


class _FakeQuery:
    def __init__(self, *, first_result=None, all_result=None):
        self._first_result = first_result
        self._all_result = all_result or []

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return self._first_result

    def all(self):
        return self._all_result


class _FakeDB:
    def __init__(self, *, profile, events):
        self.profile = profile
        self.events = events

    def query(self, model):
        if model is InterestProfile:
            return _FakeQuery(first_result=self.profile)
        if model is ActivityLog:
            return _FakeQuery(all_result=self.events)
        raise AssertionError(f"Unexpected model queried: {model}")


def _auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer fake-test-token"}


def test_get_profile_thread_reconstructs_recent_conversation(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    profile_id = uuid.uuid4()
    profile = SimpleNamespace(
        id=profile_id,
        owner_id=uuid.UUID(OWNER_ID),
        activity="pickleball",
        activity_category="sports",
        completeness_score=0.35,
    )
    events = [
        SimpleNamespace(
            event_type="profile_extraction_result",
            payload={"message_text": "I want to play pickleball this weekend."},
            created_at=datetime(2026, 4, 4, 20, 0, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            event_type="profile_gap_question_generated",
            payload={"question_preview": "What skill level are you at right now?"},
            created_at=datetime(2026, 4, 4, 20, 0, 1, tzinfo=timezone.utc),
        ),
    ]
    db = _FakeDB(profile=profile, events=events)

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.get(f"/api/v1/negotiation/profiles/{profile_id}/thread", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == str(profile_id)
    assert data["activity_category"] == "sports"
    assert data["completeness_score"] == 0.35
    assert data["messages"] == [
        {"role": "agent", "content": "Hi! Tell me what activity you want to do and who you'd like to connect with."},
        {"role": "user", "content": "I want to play pickleball this weekend."},
        {"role": "agent", "content": "What skill level are you at right now?"},
    ]


def test_get_profile_thread_preserves_multi_turn_message_order(monkeypatch):
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
    profile_id = uuid.uuid4()
    profile = SimpleNamespace(
        id=profile_id,
        owner_id=uuid.UUID(OWNER_ID),
        activity="pickleball",
        activity_category="sports",
        completeness_score=0.62,
    )
    events = [
        SimpleNamespace(
            event_type="profile_extraction_result",
            payload={"message_text": "I want to play pickleball this weekend."},
            created_at=datetime(2026, 4, 4, 20, 0, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            event_type="profile_gap_question_generated",
            payload={"question_preview": "What skill level are you at right now?"},
            created_at=datetime(2026, 4, 4, 20, 0, 1, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            event_type="profile_extraction_result",
            payload={"message_text": "I'm an intermediate player."},
            created_at=datetime(2026, 4, 4, 20, 0, 2, tzinfo=timezone.utc),
        ),
        SimpleNamespace(
            event_type="profile_gap_question_generated",
            payload={"question_preview": "Do you prefer singles or doubles?"},
            created_at=datetime(2026, 4, 4, 20, 0, 3, tzinfo=timezone.utc),
        ),
    ]
    db = _FakeDB(profile=profile, events=events)

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.get(f"/api/v1/negotiation/profiles/{profile_id}/thread", headers=_auth_headers())
    app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["messages"] == [
        {"role": "agent", "content": "Hi! Tell me what activity you want to do and who you'd like to connect with."},
        {"role": "user", "content": "I want to play pickleball this weekend."},
        {"role": "agent", "content": "What skill level are you at right now?"},
        {"role": "user", "content": "I'm an intermediate player."},
        {"role": "agent", "content": "Do you prefer singles or doubles?"},
    ]
