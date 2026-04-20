from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api import negotiation as negotiation_module
from app.api.negotiation import get_db
from app.db.models import ActivityListing, ConnectionThread, InterestProfile
from app.main import app
from app.negotiation_engine.constants import TERMINAL_STATES


class _FakeSupabaseClient:
    def __init__(self, user_id: str):
        self.auth = SimpleNamespace(
            get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id))
        )


def _auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer seeker-token"}


@pytest.fixture
def user_ids() -> tuple[uuid.UUID, uuid.UUID]:
    return uuid.UUID("00000000-0000-0000-0000-000000000001"), uuid.UUID("00000000-0000-0000-0000-000000000002")


@pytest.fixture
def seeded_profile(user_ids):
    seeker_id, _ = user_ids
    return SimpleNamespace(
        id=uuid.uuid4(),
        owner_id=seeker_id,
        activity="Tennis",
        activity_category="sports",
        intent="find_friend",
        availability=["weeknights"],
        location_type="in_person",
        autonomy_level="supervised",
        completeness_score=1.0,
        is_active=True,
    )


@pytest.fixture
def open_listing(user_ids):
    _, match_id = user_ids
    return SimpleNamespace(
        id=uuid.uuid4(),
        owner_id=match_id,
        activity="Tennis",
        activity_category="sports",
        availability=["weeknights"],
        location_type="in_person",
        about="Looking for a reliable tennis partner.",
        is_open=True,
    )


@pytest.fixture
def client(monkeypatch, user_ids, seeded_profile, open_listing):
    seeker_id, _ = user_ids
    fake_supabase = _FakeSupabaseClient(str(seeker_id))
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", lambda: fake_supabase)

    db = MagicMock()
    db._added_objects = []

    def _add(obj):
        db._added_objects.append(obj)

    def _flush():
        if db._added_objects:
            candidate = db._added_objects[-1]
            if getattr(candidate, "id", None) is None:
                candidate.id = uuid.uuid4()

    db.add.side_effect = _add
    db.flush.side_effect = _flush
    db.commit.return_value = None
    db.refresh.return_value = None

    def _query(model):
        query = MagicMock()
        query.filter.return_value = query
        query.order_by.return_value = query
        if model is InterestProfile:
            query.first.return_value = seeded_profile
        elif model is ActivityListing:
            query.first.return_value = open_listing
        elif model is ConnectionThread:
            query.first.return_value = None
        else:
            query.first.return_value = None
        return query

    db.query.side_effect = _query

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_create_connection_returns_before_round_one_runs(client, seeded_profile, open_listing, monkeypatch):
    called = {"async_kickoff": False, "round_started": False}
    background_thread = SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=seeded_profile.owner_id,
        match_id=open_listing.owner_id,
        interest_profile_id=seeded_profile.id,
        listing_id=open_listing.id,
        state="open",
        max_rounds=3,
        current_round=0,
        alignment_score=None,
        awaiting_human_role=None,
        pending_question_text=None,
    )
    background_profile = SimpleNamespace(
        id=seeded_profile.id,
        owner_id=seeded_profile.owner_id,
        is_active=True,
    )
    background_listing = SimpleNamespace(
        id=open_listing.id,
        owner_id=open_listing.owner_id,
        is_open=True,
    )
    background_db = MagicMock()
    background_query = MagicMock()
    background_db.query.return_value = background_query
    background_query.filter.return_value = background_query
    background_query.order_by.return_value = background_query

    def background_query_side_effect(model):
        if model is ConnectionThread:
            background_query.first.return_value = background_thread
        elif model is InterestProfile:
            background_query.first.return_value = background_profile
        elif model is ActivityListing:
            background_query.first.return_value = background_listing
        else:
            background_query.first.return_value = None
        return background_query

    background_db.query.side_effect = background_query_side_effect
    background_db.commit.return_value = None
    background_db.rollback.return_value = None
    background_db.close.return_value = None

    monkeypatch.setattr("app.api.negotiation.SessionLocal", lambda: background_db)
    monkeypatch.setattr("app.api.negotiation.log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.api.negotiation.get_runtime_config_value", lambda *args, **kwargs: 3)

    def fake_run_negotiation_round(context):
        called["round_started"] = True
        return {"state": "aligning"}

    monkeypatch.setattr("app.api.negotiation.run_negotiation_round", fake_run_negotiation_round)

    def fake_start_round_one_async(thread_id, owner_id):
        called["async_kickoff"] = True
        background_thread.current_round = 1
        negotiation_module._run_round_one_for_thread(thread_id, owner_id)

    monkeypatch.setattr("app.api.negotiation._start_round_one_async", fake_start_round_one_async)
    response = client.post(
        "/api/v1/negotiation/connections",
        json={"interest_profile_id": str(seeded_profile.id), "listing_id": str(open_listing.id)},
        headers=_auth_headers(),
    )

    assert response.status_code == 201
    assert response.json()["id"]
    assert response.json()["current_round"] == 0
    assert called["async_kickoff"] is True
    assert called["round_started"] is True
    background_db.commit.assert_called_once()
    background_db.rollback.assert_not_called()
    background_db.close.assert_called_once()


def _make_create_connection_db(
    seeded_profile,
    open_listing,
    *,
    existing_thread=None,
):
    """Build a mock session for create-connection endpoint tests."""
    db = MagicMock()
    db._added_objects = []

    def _add(obj):
        db._added_objects.append(obj)

    def _flush():
        if db._added_objects:
            candidate = db._added_objects[-1]
            if getattr(candidate, "id", None) is None:
                candidate.id = uuid.uuid4()

    def _query(model):
        query = MagicMock()
        query.filter.return_value = query
        query.order_by.return_value = query
        query.with_for_update.return_value = query
        if model is InterestProfile:
            query.first.return_value = seeded_profile
        elif model is ActivityListing:
            query.first.return_value = open_listing
        elif model is ConnectionThread:
            if existing_thread is not None and getattr(existing_thread, "state", None) not in TERMINAL_STATES:
                query.first.return_value = existing_thread
            else:
                query.first.return_value = None
        else:
            query.all.return_value = []
            query.first.return_value = None
        return query

    db.add.side_effect = _add
    db.flush.side_effect = _flush
    db.commit.return_value = None
    db.refresh.return_value = None
    db.query.side_effect = _query
    return db


def test_create_connection_returns_409_for_duplicate_active_thread(monkeypatch, user_ids, seeded_profile, open_listing):
    """An existing non-terminal thread for the same seeker and listing must block a duplicate create."""
    seeker_id, _ = user_ids
    fake_supabase = _FakeSupabaseClient(str(seeker_id))
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", lambda: fake_supabase)

    existing_thread = SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=seeded_profile.owner_id,
        match_id=open_listing.owner_id,
        interest_profile_id=uuid.uuid4(),
        listing_id=open_listing.id,
        state="aligning",
    )
    db = _make_create_connection_db(seeded_profile, open_listing, existing_thread=existing_thread)

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr("app.api.negotiation.log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.api.negotiation._start_round_one_async", lambda *args, **kwargs: None)

    client = TestClient(app)
    response = client.post(
        "/api/v1/negotiation/connections",
        json={"interest_profile_id": str(seeded_profile.id), "listing_id": str(open_listing.id)},
        headers=_auth_headers(),
    )
    app.dependency_overrides.clear()

    assert response.status_code == 409
    assert response.headers["X-Existing-Thread-Id"] == str(existing_thread.id)
    assert "active connection thread already exists" in response.text.lower()


def test_create_connection_ignores_terminal_duplicate_threads(monkeypatch, user_ids, seeded_profile, open_listing):
    """A prior terminal thread must not block creating a fresh connection."""
    seeker_id, _ = user_ids
    fake_supabase = _FakeSupabaseClient(str(seeker_id))
    monkeypatch.setattr("app.middleware.auth._get_supabase_client", lambda: fake_supabase)

    terminal_thread = SimpleNamespace(
        id=uuid.uuid4(),
        seeker_id=seeded_profile.owner_id,
        match_id=open_listing.owner_id,
        interest_profile_id=seeded_profile.id,
        listing_id=open_listing.id,
        state="declined",
    )
    db = _make_create_connection_db(seeded_profile, open_listing, existing_thread=terminal_thread)

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr("app.api.negotiation.log_event", lambda *args, **kwargs: None)
    monkeypatch.setattr("app.api.negotiation.get_runtime_config_value", lambda *args, **kwargs: 3)
    monkeypatch.setattr("app.api.negotiation._start_round_one_async", lambda *args, **kwargs: None)

    client = TestClient(app)
    response = client.post(
        "/api/v1/negotiation/connections",
        json={"interest_profile_id": str(seeded_profile.id), "listing_id": str(open_listing.id)},
        headers=_auth_headers(),
    )
    app.dependency_overrides.clear()

    assert response.status_code == 201
