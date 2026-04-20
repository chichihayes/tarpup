"""Unit tests for app/manager_agent/mandate_builder.py — Part 1.

Tests cover _build_mandate_fields only.
All tests are pure in-memory — no database, no network calls.
"""

from unittest.mock import MagicMock, patch

import pytest

from app.manager_agent.mandate_builder import (
    _build_mandate_fields,
    _load_and_validate_profile,
    _write_mandate_to_db,
    build_mandate,
)
from app.manager_agent.models import DelegationLevel, NegotiationMandate


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_profile(**overrides):
    """Return a mock InterestProfile with Jordan's full details by default."""
    profile = MagicMock()
    profile.activity = "5-a-side football"
    profile.activity_category = "sports"
    profile.intent = "find_player"
    profile.skill_level_self = "intermediate"
    profile.skill_level_wanted = "any"
    profile.availability = ["weekends", "sunday_mornings"]
    profile.location = "Victoria Island, Lagos"
    profile.location_type = "in_person"
    profile.vibe = "casual"
    profile.notes = "Sunday morning partner"
    profile.autonomy_level = "supervised"
    profile.is_active = True
    for key, value in overrides.items():
        setattr(profile, key, value)
    return profile


def _make_minimal_profile():
    """Return a mock InterestProfile with only the required fields set."""
    profile = MagicMock()
    profile.activity = "5-a-side football"
    profile.activity_category = "sports"
    profile.intent = "find_player"
    profile.skill_level_self = None
    profile.skill_level_wanted = None
    profile.availability = []
    profile.location = None
    profile.location_type = None
    profile.vibe = None
    profile.notes = None
    profile.autonomy_level = "supervised"
    profile.is_active = True
    return profile


# ---------------------------------------------------------------------------
# TEST 1: user_goal contains activity and location
# ---------------------------------------------------------------------------

def test_user_goal_contains_activity_and_location():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert "5-a-side football" in fields["user_goal"]
    assert "Victoria Island" in fields["user_goal"]


def test_user_goal_contains_availability():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert "weekends" in fields["user_goal"]


def test_user_goal_contains_skill_and_vibe():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert "intermediate" in fields["user_goal"]
    assert "casual" in fields["user_goal"]


# ---------------------------------------------------------------------------
# TEST 2: non_negotiables is always empty
# ---------------------------------------------------------------------------

def test_non_negotiables_always_empty():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert fields["non_negotiables"] == []


def test_non_negotiables_empty_even_for_minimal_profile():
    profile = _make_minimal_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert fields["non_negotiables"] == []


# ---------------------------------------------------------------------------
# TEST 3: soft_preferences built correctly from profile fields
# ---------------------------------------------------------------------------

def test_soft_preferences_contains_activity():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert any("5-a-side football" in p for p in fields["soft_preferences"])


def test_soft_preferences_contains_location():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert any("Victoria Island" in p for p in fields["soft_preferences"])


def test_soft_preferences_contains_skill_level():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert any("intermediate" in p for p in fields["soft_preferences"])


def test_soft_preferences_contains_vibe():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert any("casual" in p for p in fields["soft_preferences"])


def test_soft_preferences_contains_availability():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert any("weekends" in p for p in fields["soft_preferences"])


def test_soft_preferences_contains_intent():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert any("find_player" in p for p in fields["soft_preferences"])


# ---------------------------------------------------------------------------
# TEST 4: flexibility_ranges has correct keys
# ---------------------------------------------------------------------------

def test_flexibility_ranges_has_all_required_keys():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")
    ranges = fields["flexibility_ranges"]

    assert "activity_similarity_threshold" in ranges
    assert "location_type" in ranges
    assert "location" in ranges
    assert "availability" in ranges
    assert "skill_level" in ranges
    assert "vibe" in ranges


# ---------------------------------------------------------------------------
# TEST 5: activity_similarity_threshold is exactly 0.70
# ---------------------------------------------------------------------------

def test_activity_similarity_threshold_is_0_70():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert fields["flexibility_ranges"]["activity_similarity_threshold"] == 0.70


# ---------------------------------------------------------------------------
# TEST 6: location_type copied from profile
# ---------------------------------------------------------------------------

def test_location_type_copied_from_profile():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert fields["flexibility_ranges"]["location_type"] == "in_person"


def test_location_type_defaults_to_in_person_when_none():
    profile = _make_profile(location_type=None)
    fields = _build_mandate_fields(profile, "supervised")

    assert fields["flexibility_ranges"]["location_type"] == "in_person"


# ---------------------------------------------------------------------------
# TEST 7: stop_conditions and privacy_rules set correctly
# ---------------------------------------------------------------------------

def test_stop_conditions_not_empty():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert len(fields["stop_conditions"]) > 0


def test_stop_conditions_mentions_score():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert any("0.75" in c for c in fields["stop_conditions"])


def test_privacy_rules_has_share_contact():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert "share_contact" in fields["privacy_rules"]
    assert fields["privacy_rules"]["share_contact"] == "only after CONNECTED"


def test_privacy_rules_has_all_keys():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert "share_full_name" in fields["privacy_rules"]
    assert "share_exact_address" in fields["privacy_rules"]
    assert fields["privacy_rules"]["share_exact_address"] == "never"


# ---------------------------------------------------------------------------
# TEST 8: missing optional fields do not crash
# ---------------------------------------------------------------------------

def test_minimal_profile_does_not_raise():
    profile = _make_minimal_profile()

    try:
        fields = _build_mandate_fields(profile, "supervised")
    except Exception as exc:
        pytest.fail(f"_build_mandate_fields raised with minimal profile: {exc}")


def test_minimal_profile_user_goal_has_activity():
    profile = _make_minimal_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert "5-a-side football" in fields["user_goal"]


def test_minimal_profile_non_negotiables_empty():
    profile = _make_minimal_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert fields["non_negotiables"] == []


def test_minimal_profile_flexibility_ranges_has_threshold():
    profile = _make_minimal_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert fields["flexibility_ranges"]["activity_similarity_threshold"] == 0.70


def test_minimal_profile_location_defaults_to_flexible():
    profile = _make_minimal_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert "flexible" in fields["flexibility_ranges"]["location"]


# ---------------------------------------------------------------------------
# TEST 9: autonomy parameter is respected
# ---------------------------------------------------------------------------

def test_autonomy_field_uses_passed_value():
    profile = _make_profile()

    fields_supervised = _build_mandate_fields(profile, "supervised")
    fields_full = _build_mandate_fields(profile, "full")
    fields_manual = _build_mandate_fields(profile, "manual")

    assert fields_supervised["autonomy"] == "supervised"
    assert fields_full["autonomy"] == "full"
    assert fields_manual["autonomy"] == "manual"


# ---------------------------------------------------------------------------
# TEST 10: fixed fields are always set correctly
# ---------------------------------------------------------------------------

def test_delegation_level_always_delegated_negotiator():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert fields["delegation_level"] == "delegated_negotiator"


def test_max_outreach_count_always_3():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    assert fields["max_outreach_count"] == 3


# ---------------------------------------------------------------------------
# TEST 9: _load_and_validate_profile returns profile when found and active
# ---------------------------------------------------------------------------

def test_load_and_validate_profile_returns_profile_when_found_and_active():
    profile = _make_profile()
    profile.id = "profile-uuid-001"
    profile.owner_id = "owner-uuid-001"
    profile.is_active = True

    db = MagicMock()
    query_mock = MagicMock()
    filter_mock = MagicMock()
    filter_mock.first.return_value = profile
    query_mock.filter.return_value = filter_mock
    db.query.return_value = query_mock

    result = _load_and_validate_profile("owner-uuid-001", "profile-uuid-001", db)

    assert result is profile


# ---------------------------------------------------------------------------
# TEST 10: _load_and_validate_profile raises ValueError when profile not found
# ---------------------------------------------------------------------------

def test_load_and_validate_profile_raises_when_not_found():
    db = MagicMock()
    query_mock = MagicMock()
    filter_mock = MagicMock()
    filter_mock.first.return_value = None
    query_mock.filter.return_value = filter_mock
    db.query.return_value = query_mock

    with pytest.raises(ValueError, match="not found"):
        _load_and_validate_profile("owner-uuid-001", "missing-profile-uuid", db)


# ---------------------------------------------------------------------------
# TEST 11: _load_and_validate_profile raises ValueError when profile not active
# ---------------------------------------------------------------------------

def test_load_and_validate_profile_raises_when_not_active():
    profile = _make_profile(is_active=False)
    profile.id = "profile-uuid-002"
    profile.owner_id = "owner-uuid-001"

    db = MagicMock()
    query_mock = MagicMock()
    filter_mock = MagicMock()
    filter_mock.first.return_value = profile
    query_mock.filter.return_value = filter_mock
    db.query.return_value = query_mock

    with pytest.raises(ValueError, match="confirmed and active"):
        _load_and_validate_profile("owner-uuid-001", "profile-uuid-002", db)


# ---------------------------------------------------------------------------
# TEST 12: _write_mandate_to_db calls db.add, db.commit, db.refresh
# ---------------------------------------------------------------------------

def test_write_mandate_to_db_calls_add_commit_refresh():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    db = MagicMock()

    _write_mandate_to_db("owner-uuid-001", "profile-uuid-001", fields, db)

    db.add.assert_called_once()
    db.commit.assert_called_once()
    db.refresh.assert_called_once()


# ---------------------------------------------------------------------------
# TEST 13: _write_mandate_to_db creates row with correct field values
# ---------------------------------------------------------------------------

def test_write_mandate_to_db_row_has_correct_fields():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    db = MagicMock()

    _write_mandate_to_db("owner-uuid-001", "profile-uuid-001", fields, db)

    added_row = db.add.call_args[0][0]
    assert str(added_row.owner_id) == "owner-uuid-001"
    assert str(added_row.interest_profile_id) == "profile-uuid-001"
    assert added_row.user_goal == fields["user_goal"]
    assert added_row.delegation_level == "delegated_negotiator"
    assert added_row.max_outreach_count == 3
    assert added_row.autonomy == "supervised"
    assert added_row.completed_at is None


# ---------------------------------------------------------------------------
# TEST 14: _write_mandate_to_db stores flexibility_ranges correctly
# ---------------------------------------------------------------------------

def test_write_mandate_to_db_stores_flexibility_ranges():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    db = MagicMock()

    _write_mandate_to_db("owner-uuid-001", "profile-uuid-001", fields, db)

    added_row = db.add.call_args[0][0]
    assert added_row.flexibility_ranges["activity_similarity_threshold"] == 0.70
    assert added_row.flexibility_ranges["location_type"] == "in_person"


# ---------------------------------------------------------------------------
# TEST 15: _write_mandate_to_db stores stop_conditions correctly
# ---------------------------------------------------------------------------

def test_write_mandate_to_db_stores_stop_conditions():
    profile = _make_profile()
    fields = _build_mandate_fields(profile, "supervised")

    db = MagicMock()

    _write_mandate_to_db("owner-uuid-001", "profile-uuid-001", fields, db)

    added_row = db.add.call_args[0][0]
    assert len(added_row.stop_conditions) > 0
    assert any("0.75" in c for c in added_row.stop_conditions)


# ---------------------------------------------------------------------------
# Helpers for Part 3 tests
# ---------------------------------------------------------------------------

def _make_db_for_build_mandate(profile):
    """Return a mock db session that yields `profile` from .first()
    and also supports db.add/commit/refresh for _write_mandate_to_db."""
    db = MagicMock()
    query_mock = MagicMock()
    filter_mock = MagicMock()
    filter_mock.first.return_value = profile
    query_mock.filter.return_value = filter_mock
    db.query.return_value = query_mock
    # Simulate refresh populating mandate_row.id and created_at
    import uuid
    from datetime import datetime, timezone

    def _refresh_side_effect(row):
        row.id = uuid.uuid4()
        row.created_at = datetime(2026, 4, 17, 10, 0, 0, tzinfo=timezone.utc)

    db.refresh.side_effect = _refresh_side_effect
    return db


# ---------------------------------------------------------------------------
# TEST 16: build_mandate returns NegotiationMandate
# ---------------------------------------------------------------------------

def test_build_mandate_returns_negotiation_mandate():
    profile = _make_profile()
    profile.id = "profile-uuid-001"
    profile.owner_id = "jordan-uuid-001"
    db = _make_db_for_build_mandate(profile)

    with patch("app.manager_agent.mandate_builder.log_manager_event"):
        result = build_mandate("jordan-uuid-001", "profile-uuid-001", db)

    assert isinstance(result, NegotiationMandate)
    assert result.owner_id == "jordan-uuid-001"
    assert result.interest_profile_id == "profile-uuid-001"
    assert result.delegation_level == DelegationLevel.DELEGATED_NEGOTIATOR
    assert result.max_outreach_count == 3
    assert result.autonomy == "supervised"


# ---------------------------------------------------------------------------
# TEST 17: build_mandate user_goal contains key profile fields
# ---------------------------------------------------------------------------

def test_build_mandate_user_goal_contains_key_fields():
    profile = _make_profile()
    profile.id = "profile-uuid-001"
    profile.owner_id = "jordan-uuid-001"
    db = _make_db_for_build_mandate(profile)

    with patch("app.manager_agent.mandate_builder.log_manager_event"):
        result = build_mandate("jordan-uuid-001", "profile-uuid-001", db)

    assert "5-a-side football" in result.user_goal
    assert "Victoria Island" in result.user_goal


# ---------------------------------------------------------------------------
# TEST 18: build_mandate flexibility_ranges has correct threshold and location_type
# ---------------------------------------------------------------------------

def test_build_mandate_flexibility_ranges():
    profile = _make_profile()
    profile.id = "profile-uuid-001"
    profile.owner_id = "jordan-uuid-001"
    db = _make_db_for_build_mandate(profile)

    with patch("app.manager_agent.mandate_builder.log_manager_event"):
        result = build_mandate("jordan-uuid-001", "profile-uuid-001", db)

    assert result.flexibility_ranges["activity_similarity_threshold"] == 0.70
    assert result.flexibility_ranges["location_type"] == "in_person"


# ---------------------------------------------------------------------------
# TEST 19: build_mandate stop_conditions and privacy_rules are set
# ---------------------------------------------------------------------------

def test_build_mandate_stop_conditions_and_privacy_rules():
    profile = _make_profile()
    profile.id = "profile-uuid-001"
    profile.owner_id = "jordan-uuid-001"
    db = _make_db_for_build_mandate(profile)

    with patch("app.manager_agent.mandate_builder.log_manager_event"):
        result = build_mandate("jordan-uuid-001", "profile-uuid-001", db)

    assert len(result.stop_conditions) > 0
    assert result.privacy_rules["share_contact"] == "only after CONNECTED"


# ---------------------------------------------------------------------------
# TEST 20: build_mandate with custom autonomy and max_outreach_count
# ---------------------------------------------------------------------------

def test_build_mandate_custom_autonomy_and_outreach():
    profile = _make_profile()
    profile.id = "profile-uuid-001"
    profile.owner_id = "jordan-uuid-001"
    db = _make_db_for_build_mandate(profile)

    with patch("app.manager_agent.mandate_builder.log_manager_event"):
        result = build_mandate(
            "jordan-uuid-001",
            "profile-uuid-001",
            db,
            autonomy="full",
            max_outreach_count=5,
        )

    assert result.autonomy == "full"
    assert result.max_outreach_count == 5


# ---------------------------------------------------------------------------
# TEST 21: build_mandate raises ValueError when profile not found
# ---------------------------------------------------------------------------

def test_build_mandate_raises_when_profile_not_found():
    db = MagicMock()
    query_mock = MagicMock()
    filter_mock = MagicMock()
    filter_mock.first.return_value = None
    query_mock.filter.return_value = filter_mock
    db.query.return_value = query_mock

    with pytest.raises(ValueError) as exc:
        build_mandate("jordan-uuid-001", "wrong-uuid", db)

    assert "not found" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# TEST 22: build_mandate raises ValueError when profile not active
# ---------------------------------------------------------------------------

def test_build_mandate_raises_when_profile_not_active():
    profile = _make_profile(is_active=False)
    profile.id = "profile-uuid-001"
    profile.owner_id = "jordan-uuid-001"
    db = _make_db_for_build_mandate(profile)

    with pytest.raises(ValueError) as exc:
        build_mandate("jordan-uuid-001", "profile-uuid-001", db)

    assert "active" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# TEST 23: build_mandate calls log_manager_event
# ---------------------------------------------------------------------------

def test_build_mandate_calls_log_manager_event():
    profile = _make_profile()
    profile.id = "profile-uuid-001"
    profile.owner_id = "jordan-uuid-001"
    db = _make_db_for_build_mandate(profile)

    with patch("app.manager_agent.mandate_builder.log_manager_event") as mock_log:
        build_mandate("jordan-uuid-001", "profile-uuid-001", db)

    mock_log.assert_called_once()
    call_args = mock_log.call_args
    assert call_args[0][0] == "mandate_created"
    assert "activity" in call_args[0][1]
    assert "activity_similarity_threshold" in call_args[0][1]
