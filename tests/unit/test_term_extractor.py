from unittest.mock import MagicMock, patch

from app.negotiation_engine.term_extractor import extract_terms


@patch("app.negotiation_engine.term_extractor.anthropic_client")
def test_declined_message_parsed_correctly(mock_client):
    mock_tool_use = MagicMock()
    mock_tool_use.type = "tool_use"
    mock_tool_use.input = {
        "message_type": "declination",
        "interest_confirmed": False,
        "declined": True,
        "availability_shared": [],
        "location_shared": None,
        "skill_level_shared": None,
        "questions_asked": [],
    }
    mock_client.messages.create.return_value.content = [mock_tool_use]
    terms = extract_terms("Sorry, that doesn't work for me.", role="match_agent")
    assert terms.declined is True
    assert terms.interest_confirmed is False


@patch("app.negotiation_engine.term_extractor.anthropic_client")
def test_parse_failure_returns_safe_defaults(mock_client):
    mock_client.messages.create.side_effect = Exception("API error")
    with patch("app.negotiation_engine.term_extractor.logger.warning") as mock_warning:
        terms = extract_terms("Some message", role="seeker_agent", thread_id="thread-1")
    assert terms.declined is False
    assert terms.interest_confirmed is None
    assert terms.availability_shared == []
    assert terms.term_extraction_failed is True
    mock_warning.assert_called_once()
