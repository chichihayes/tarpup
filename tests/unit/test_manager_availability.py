"""Unit tests for app/manager_agent/availability.py.

All database interactions are mocked — no live Supabase connection required.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.manager_agent.availability import (
    check_availability,
    mark_available,
    mark_busy,
    mark_cooldown,
)
from app.manager_agent.models import AvailabilityStatus
from app.db.models import ManagerAvailability


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_row(status: str, cooldown_until=None, current_run_id=None, active_clone_count=0):
    """Build a mock ManagerAvailability ORM row."""
    row = MagicMock(spec=ManagerAvailability)
    row.owner_id = "test-owner-uuid"
    row.status = status
    row.cooldown_until = cooldown_until
    row.current_run_id = current_run_id
    row.active_clone_count = active_clone_count
    return row


def _make_db(row=None):
    """Build a mock SQLAlchemy session that returns `row` from .first()."""
    db = MagicMock()
    query_mock = MagicMock()
    filter_mock = MagicMock()
    filter_mock.first.return_value = row
    query_mock.filter.return_value = filter_mock
    db.query.return_value = query_mock
    return db


# ---------------------------------------------------------------------------
# TEST 1: check_availability returns proceed=True when status is available
# ---------------------------------------------------------------------------

def test_check_availability_available():
    row = _make_row(status="available")
    db = _make_db(row=row)

    decision = check_availability("test-owner-uuid", db)

    assert decision.proceed is True
    assert decision.reason == "available"
    assert decision.candidate_id == "test-owner-uuid"
    assert decision.retry_after is None


# ---------------------------------------------------------------------------
# TEST 2: check_availability returns proceed=False when status is busy
# ---------------------------------------------------------------------------

def test_check_availability_busy():
    row = _make_row(status="busy", current_run_id="some-run-uuid", active_clone_count=2)
    db = _make_db(row=row)

    decision = check_availability("test-owner-uuid", db)

    assert decision.proceed is False
    assert "busy" in decision.reason
    assert decision.retry_after is None


# ---------------------------------------------------------------------------
# TEST 3: mark_busy updates status to busy and sets current_run_id
# ---------------------------------------------------------------------------

def test_mark_busy_updates_row():
    row = _make_row(status="available")
    db = _make_db(row=row)

    mark_busy("test-owner-uuid", "run-uuid-001", 3, db)

    assert row.status == AvailabilityStatus.BUSY
    assert row.current_run_id == "run-uuid-001"
    assert row.active_clone_count == 3
    db.commit.assert_called_once()


def test_mark_busy_creates_row_if_missing():
    db = _make_db(row=None)

    mark_busy("new-owner-uuid", "run-uuid-002", 1, db)

    db.add.assert_called_once()
    db.commit.assert_called_once()
    # Verify the added row has the correct status
    added_row = db.add.call_args[0][0]
    assert added_row.status == AvailabilityStatus.BUSY
    assert added_row.current_run_id == "run-uuid-002"
    assert added_row.active_clone_count == 1


# ---------------------------------------------------------------------------
# TEST 4: mark_cooldown sets status to cooldown with a future cooldown_until
# ---------------------------------------------------------------------------

def test_mark_cooldown_sets_future_cooldown():
    row = _make_row(status="busy", current_run_id="run-uuid-001")
    db = _make_db(row=row)

    before = datetime.now(timezone.utc)
    mark_cooldown("test-owner-uuid", db, cooldown_minutes=30)
    after = datetime.now(timezone.utc)

    assert row.status == AvailabilityStatus.COOLDOWN
    assert row.current_run_id is None
    assert row.active_clone_count == 0
    assert row.cooldown_until is not None

    # cooldown_until should be ~30 minutes in the future
    expected_lower = before + timedelta(minutes=29)
    expected_upper = after + timedelta(minutes=31)
    assert expected_lower <= row.cooldown_until <= expected_upper

    db.commit.assert_called_once()


def test_mark_cooldown_creates_row_if_missing():
    db = _make_db(row=None)

    mark_cooldown("new-owner-uuid", db, cooldown_minutes=15)

    db.add.assert_called_once()
    db.commit.assert_called_once()
    added_row = db.add.call_args[0][0]
    assert added_row.status == AvailabilityStatus.COOLDOWN
    assert added_row.current_run_id is None
    assert added_row.active_clone_count == 0


# ---------------------------------------------------------------------------
# TEST 5: mark_available resets all fields to available state
# ---------------------------------------------------------------------------

def test_mark_available_resets_all_fields():
    future = datetime.now(timezone.utc) + timedelta(minutes=20)
    row = _make_row(status="cooldown", cooldown_until=future, current_run_id="old-run-uuid")
    db = _make_db(row=row)

    mark_available("test-owner-uuid", db)

    assert row.status == AvailabilityStatus.AVAILABLE
    assert row.current_run_id is None
    assert row.active_clone_count == 0
    assert row.cooldown_until is None
    db.commit.assert_called_once()


def test_mark_available_creates_row_if_missing():
    db = _make_db(row=None)

    mark_available("new-owner-uuid", db)

    db.add.assert_called_once()
    db.commit.assert_called_once()
    added_row = db.add.call_args[0][0]
    assert added_row.status == AvailabilityStatus.AVAILABLE


# ---------------------------------------------------------------------------
# TEST 6: check_availability with expired cooldown auto-resets to available
# ---------------------------------------------------------------------------

def test_check_availability_expired_cooldown_resets():
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    row = _make_row(status="cooldown", cooldown_until=past)
    db = _make_db(row=row)

    # mark_available will be called internally — mock it to record the side effect
    with patch("app.manager_agent.availability.mark_available") as mock_mark_available:
        decision = check_availability("test-owner-uuid", db)

    mock_mark_available.assert_called_once_with("test-owner-uuid", db)
    assert decision.proceed is True
    assert decision.reason == "cooldown expired"


def test_check_availability_active_cooldown_blocks():
    future = datetime.now(timezone.utc) + timedelta(minutes=25)
    row = _make_row(status="cooldown", cooldown_until=future)
    db = _make_db(row=row)

    decision = check_availability("test-owner-uuid", db)

    assert decision.proceed is False
    assert "cooldown" in decision.reason
    assert decision.retry_after == future


# ---------------------------------------------------------------------------
# TEST 7: check_availability returns proceed=False when status is offline
# ---------------------------------------------------------------------------

def test_check_availability_offline():
    row = _make_row(status="offline")
    db = _make_db(row=row)

    decision = check_availability("test-owner-uuid", db)

    assert decision.proceed is False
    assert decision.reason == "manager offline"
    assert decision.retry_after is None


# ---------------------------------------------------------------------------
# TEST 8: check_availability creates row when none exists
# ---------------------------------------------------------------------------

def test_check_availability_creates_row_when_missing():
    db = _make_db(row=None)

    decision = check_availability("brand-new-owner-uuid", db)

    db.add.assert_called_once()
    db.commit.assert_called_once()
    assert decision.proceed is True
    assert decision.reason == "available"
