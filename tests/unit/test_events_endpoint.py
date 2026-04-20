"""Unit tests for the GET /events endpoint and activity_log DB persistence.

Verifies:
- log_event() calls _persist_to_db when db is supplied
- log_event() still emits to stdout without db (no crash)
- _persist_to_db swallows DB errors without raising
- GET /events requires auth (401 without token)
- GET /events with valid auth returns 200
- GET /events with thread_id that caller doesn't participate in returns 404
- limit parameter is capped at 200
- GET /events serialises ActivityLog rows correctly
- All required event types are present in REQUIRED_EVENT_TYPES
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.negotiation import get_db
from app.main import app
from app.negotiation_engine.events import REQUIRED_EVENT_TYPES, _persist_to_db, log_event

# ── Shared auth helper ────────────────────────────────────────────────────────

OWNER_ID = "00000000-0000-0000-0000-000000000001"
FAKE_TOKEN = "fake-test-token"


class _FakeSupabaseClient:
    def __init__(self, user_id: str = OWNER_ID):
        self.auth = SimpleNamespace(
            get_user=lambda token: SimpleNamespace(user=SimpleNamespace(id=user_id))
        )


def _auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {FAKE_TOKEN}"}


def _make_mock_db(rows: list | None = None) -> MagicMock:
    """Build a mock DB session with chainable query methods."""
    mock_db = MagicMock()
    mock_query = MagicMock()
    mock_db.query.return_value = mock_query
    mock_query.filter.return_value = mock_query
    mock_query.order_by.return_value = mock_query
    mock_query.limit.return_value = mock_query
    mock_query.all.return_value = rows or []
    return mock_db


# ── log_event unit tests ─────────────────────────────────────────────────────

class TestLogEventDbPersistence:
    def test_log_event_without_db_does_not_call_persist(self):
        """log_event() without db kwarg must not attempt DB write."""
        with patch("app.negotiation_engine.events._persist_to_db") as mock_persist:
            log_event("profile_created", {"owner_id": "user-1", "profile_id": "p-1"})
        mock_persist.assert_not_called()

    def test_log_event_with_db_calls_persist(self):
        """log_event() with db kwarg must call _persist_to_db exactly once."""
        mock_db = MagicMock()
        with patch("app.negotiation_engine.events._persist_to_db") as mock_persist:
            log_event(
                "thread_created",
                {"owner_id": "user-1", "thread_id": str(uuid.uuid4())},
                db=mock_db,
            )
        mock_persist.assert_called_once()
        args = mock_persist.call_args
        assert args[0][0] is mock_db
        assert args[0][1] == "thread_created"

    def test_log_event_normalises_owner_id_default(self):
        """Payload missing owner_id gets defaulted to 'system' before persist."""
        mock_db = MagicMock()
        captured: dict = {}

        def capture(db, event_type, payload, level="info"):
            captured.update(payload)

        with patch("app.negotiation_engine.events._persist_to_db", side_effect=capture):
            log_event("tool_called", {"tool_name": "listing_search"}, db=mock_db)

        assert captured.get("owner_id") == "system"

    def test_log_event_sanitises_nested_payloads_before_persist_and_publish(self):
        """Nested datetime and UUID values must be JSON-safe before logging fan-out."""
        mock_db = MagicMock()
        nested_listing_id = uuid.uuid4()
        nested_created_at = datetime(2026, 4, 11, 12, 30, 0, tzinfo=timezone.utc)

        with patch("app.negotiation_engine.events._persist_to_db") as mock_persist, patch(
            "app.ws.event_bus.publish_sync"
        ) as mock_publish:
            log_event(
                "search_run",
                {
                    "owner_id": "user-1",
                    "profile_id": str(uuid.uuid4()),
                    "search_id": str(uuid.uuid4()),
                    "results": [
                        {
                            "listing_id": nested_listing_id,
                            "listing": {
                                "id": nested_listing_id,
                                "created_at": nested_created_at,
                                "updated_at": nested_created_at,
                            },
                        }
                    ],
                },
                db=mock_db,
            )

        persisted_payload = mock_persist.call_args.args[2]
        published_frame = mock_publish.call_args.args[1]
        published_payload = published_frame["payload"]

        assert persisted_payload["results"][0]["listing_id"] == str(nested_listing_id)
        assert persisted_payload["results"][0]["listing"]["created_at"] == nested_created_at.isoformat()
        assert persisted_payload["results"][0]["listing"]["updated_at"] == nested_created_at.isoformat()
        assert published_payload["results"][0]["listing"]["id"] == str(nested_listing_id)
        assert published_payload["results"][0]["listing"]["created_at"] == nested_created_at.isoformat()

    def test_persist_to_db_swallows_db_error(self):
        """_persist_to_db must not raise even when the DB insert fails."""
        mock_db = MagicMock()
        mock_db.add.side_effect = RuntimeError("DB connection failed")
        # Must not raise
        _persist_to_db(mock_db, "profile_created", {"owner_id": "user-1"})

    def test_persist_to_db_handles_invalid_thread_id_gracefully(self):
        """_persist_to_db must not raise when thread_id is not a valid UUID."""
        mock_db = MagicMock()
        mock_db.add.return_value = None
        mock_db.flush.return_value = None
        # thread_id is not a UUID — should be silently coerced to None
        _persist_to_db(
            mock_db,
            "state_transitioned",
            {"owner_id": "user-1", "thread_id": "not-a-uuid"},
        )

    def test_persist_to_db_uses_nested_transaction_for_failed_insert(self):
        """A failed activity_log insert must not poison the caller session."""
        mock_db = MagicMock()
        mock_db.begin_nested.return_value.__enter__.return_value = mock_db
        mock_db.begin_nested.return_value.__exit__.return_value = False
        mock_db.flush.side_effect = RuntimeError("activity_log schema mismatch")

        _persist_to_db(mock_db, "profile_created", {"owner_id": "user-1"})

        mock_db.begin_nested.assert_called_once()
        mock_db.rollback.assert_not_called()


# ── GET /events endpoint tests ───────────────────────────────────────────────

class TestEventsEndpoint:
    """Tests for GET /api/v1/negotiation/events.

    Uses app.dependency_overrides to inject a mock DB session (correct
    FastAPI pattern).  Auth middleware is patched via monkeypatch on
    _get_supabase_client (same pattern as test_auth_middleware.py).
    """

    def teardown_method(self):
        app.dependency_overrides.clear()

    def _setup_db_override(self, rows: list | None = None) -> MagicMock:
        mock_db = _make_mock_db(rows)

        def override_get_db():
            yield mock_db

        app.dependency_overrides[get_db] = override_get_db
        return mock_db

    def test_get_events_requires_auth_without_token(self):
        """GET /events without Authorization header returns 401."""
        client = TestClient(app)
        response = client.get("/api/v1/negotiation/events")
        assert response.status_code == 401

    def test_get_events_returns_200_with_valid_auth(self, monkeypatch):
        """GET /events with valid auth returns 200 and a list."""
        monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
        self._setup_db_override([])

        client = TestClient(app)
        response = client.get("/api/v1/negotiation/events", headers=_auth_headers())

        assert response.status_code == 200
        assert isinstance(response.json(), list)

    def test_get_events_with_thread_id_missing_participant_returns_404(self, monkeypatch):
        """GET /events?thread_id=... for non-participant returns 404."""
        monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)

        mock_db = MagicMock()
        # ConnectionThread query returns None (caller not a participant)
        mock_db.query.return_value.filter.return_value.first.return_value = None

        def override_get_db():
            yield mock_db

        app.dependency_overrides[get_db] = override_get_db

        client = TestClient(app)
        response = client.get(
            f"/api/v1/negotiation/events?thread_id={uuid.uuid4()}",
            headers=_auth_headers(),
        )

        assert response.status_code == 404

    def test_get_events_limit_capped_at_200(self, monkeypatch):
        """limit param > 200 is silently capped to 200."""
        monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
        mock_db = self._setup_db_override([])

        client = TestClient(app)
        response = client.get(
            "/api/v1/negotiation/events?limit=9999",
            headers=_auth_headers(),
        )

        assert response.status_code == 200
        # Verify limit was called with exactly 200
        mock_db.query.return_value.filter.return_value.order_by.return_value.limit.assert_called_once_with(200)

    def test_get_events_serialises_rows_correctly(self, monkeypatch):
        """GET /events returns correctly shaped dicts for each ActivityLog row."""
        monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)

        row_id = uuid.uuid4()
        row_thread_id = uuid.uuid4()
        fake_row = MagicMock()
        fake_row.id = row_id
        fake_row.event_type = "thread_created"
        fake_row.owner_id = OWNER_ID
        fake_row.trace_id = "trace-1"
        fake_row.profile_id = None
        fake_row.search_id = None
        fake_row.listing_id = None
        fake_row.latency_ms = None
        fake_row.level = "info"
        fake_row.thread_id = row_thread_id
        fake_row.payload = {"owner_id": OWNER_ID, "thread_id": str(row_thread_id)}
        fake_row.created_at = datetime(2026, 3, 31, 12, 0, 0, tzinfo=timezone.utc)

        self._setup_db_override([fake_row])

        client = TestClient(app)
        response = client.get("/api/v1/negotiation/events", headers=_auth_headers())

        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["event_type"] == "thread_created"
        assert data[0]["owner_id"] == OWNER_ID
        assert data[0]["thread_id"] == str(row_thread_id)
        assert "payload" in data[0]
        assert "created_at" in data[0]

    def test_get_events_returns_empty_list_when_no_events(self, monkeypatch):
        """GET /events returns [] when no rows match."""
        monkeypatch.setattr("app.middleware.auth._get_supabase_client", _FakeSupabaseClient)
        self._setup_db_override([])

        client = TestClient(app)
        response = client.get("/api/v1/negotiation/events", headers=_auth_headers())

        assert response.status_code == 200
        assert response.json() == []


# ── Event catalog coverage ────────────────────────────────────────────────────

class TestEventCatalogCoverage:
    """Structural tests: all required event types must be in the catalog."""

    def test_all_required_event_types_in_catalog(self):
        expected = {
            "profile_created", "profile_updated", "extraction_completed",
            "profile_confirmed", "listing_created", "search_run",
            "thread_created", "negotiation_round_started", "tool_called",
            "seeker_message_generated", "match_message_generated", "terms_extracted",
            "alignment_scored", "state_transitioned", "privacy_gate_event",
            "negotiation_round_completed", "thread_connected", "thread_declined",
            "thread_incompatible", "thread_advance_failed", "match_generate_retry_exhausted",
            "contact_revealed", "term_extraction_failed", "round_adjudicated",
        }
        missing = expected - set(REQUIRED_EVENT_TYPES)
        assert not missing, f"Missing from REQUIRED_EVENT_TYPES: {missing}"
        assert len(REQUIRED_EVENT_TYPES) == 24

    def test_log_event_accepts_all_required_event_types(self):
        """log_event() must not raise for any required event type."""
        for et in REQUIRED_EVENT_TYPES:
            log_event(et, {"owner_id": "test", "thread_id": str(uuid.uuid4())})
