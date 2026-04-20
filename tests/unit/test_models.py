import pytest
from sqlalchemy.orm import configure_mappers

from app.db.base import Base
from app.db import models as db_models  # noqa: F401
from app.negotiation_engine.models import (
    ActivityCategory,
    ConfirmConnectionResponse,
    ConnectionState,
    ConnectionTerms,
    InterestProfileCreate,
    ToolResult,
)


def test_interest_profile_create_valid():
    profile = InterestProfileCreate(
        activity="play 5-a-side football",
        activity_category=ActivityCategory.sports,
        intent="find_player",
        availability=["weekends"],
        location="Houston",
    )
    assert profile.activity == "play 5-a-side football"


def test_interest_profile_requires_activity():
    with pytest.raises(Exception):
        InterestProfileCreate(activity_category=ActivityCategory.sports, intent="find_player")


def test_connection_terms_defaults():
    terms = ConnectionTerms(message_type="introduction")
    assert terms.interest_confirmed is None
    assert terms.declined is False
    assert terms.availability_shared == []


def test_tool_result_success():
    result = ToolResult(
        success=True,
        tool_name="profile_extract",
        data={"category": "sports"},
        error_code=None,
        error_message=None,
        trace_id="abc-123",
        latency_ms=45,
    )
    assert result.success is True


def test_tool_result_failure():
    result = ToolResult(
        success=False,
        tool_name="alignment_score",
        data=None,
        error_code="TOOL_FAILED",
        error_message="query timed out",
        trace_id="def-456",
        latency_ms=5001,
    )
    assert result.error_code == "TOOL_FAILED"


def test_all_connection_states_defined():
    states = [s.value for s in ConnectionState]
    assert "connected" in states
    assert "awaiting_human_confirmation" in states
    assert "awaiting_seeker_human_input" in states
    assert "awaiting_match_human_input" in states
    assert "incompatible" in states


def test_users_table_is_present_for_fk_resolution():
    assert "users" in Base.metadata.tables
    configure_mappers()


def test_user_full_name_joins_first_and_last_name():
    user = db_models.User(first_name="Alex", last_name="Morgan")

    assert user.full_name == "Alex Morgan"


def test_confirm_connection_response_exposes_username_instead_of_display_name():
    response = ConfirmConnectionResponse(
        thread_id="123e4567-e89b-12d3-a456-426614174000",
        state=ConnectionState.connected,
        username="alexm",
        email="alex@example.com",
    )

    assert response.username == "alexm"
