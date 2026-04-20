from unittest.mock import MagicMock, patch

from app.negotiation_engine.tools.builtin.profile_tools import (
    gap_analyze,
    profile_confirm,
    profile_extract,
)


def test_gap_analyze_football_profile_completeness():
    profile = {
        "activity": "play football",
        "activity_category": "sports",
        "intent": "find_player",
        "availability": ["weekends"],
        "location": "Houston",
    }
    result = gap_analyze(current_profile=profile)
    assert result["completeness_score"] >= 0.70
    assert result["ready_to_match"] is True


def test_gap_analyze_empty_profile():
    result = gap_analyze(current_profile={})
    assert result["completeness_score"] == 0.05
    assert result["ready_to_match"] is False
    assert result["next_gap_field"] == "activity"


def test_gap_analyze_missing_availability():
    profile = {
        "activity": "play guitar",
        "activity_category": "music",
        "intent": "find_collaborator",
        "location": "Houston",
    }
    result = gap_analyze(current_profile=profile)
    assert result["ready_to_match"] is False
    assert "availability" in result["gaps_remaining"]


def test_gap_analyze_priority_order():
    result = gap_analyze(current_profile={})
    assert result["next_gap_field"] == "activity"


@patch("app.negotiation_engine.tools.builtin.profile_tools.anthropic_client")
def test_profile_extract_football_use_case(mock_client):
    mock_response = MagicMock()
    mock_response.content = [
        MagicMock(
            type="text",
            text='{"activity": "play 5-a-side football", "activity_category": "sports", "intent": "find_player", "availability": ["weekends"], "location": "Houston"}',
        )
    ]
    mock_client.messages.create.return_value = mock_response

    result = profile_extract(
        owner_id="test-uuid",
        user_message="I want to find someone to play 5-a-side football with on weekends in Houston",
        current_profile={},
    )
    assert result["activity"] == "play 5-a-side football"
    assert result["activity_category"] == "sports"
    assert result["availability"] == ["weekends"]


@patch("app.negotiation_engine.tools.builtin.profile_tools.anthropic_client")
def test_profile_confirm_returns_non_empty_summary(mock_client):
    mock_response = MagicMock()
    mock_response.content = [MagicMock(type="text", text="You are looking for a weekend football partner in Houston.")]
    mock_client.messages.create.return_value = mock_response

    result = profile_confirm(
        {
            "activity": "play 5-a-side football",
            "availability": ["weekends"],
            "location": "Houston",
            "skill_level_self": "intermediate",
            "completeness_score": 0.8,
        }
    )

    assert isinstance(result["summary"], str)
    assert result["summary"].strip() != ""
