from unittest.mock import patch

from app.negotiation_engine.observability.cost_tracker import estimate_llm_cost, log_llm_cost_event


def test_estimate_llm_cost_returns_value():
    cost = estimate_llm_cost("claude-sonnet-4-20250514", 1000, 500)
    assert cost is not None
    assert cost > 0


def test_log_llm_cost_event_emits_event():
    with patch("app.negotiation_engine.observability.cost_tracker.log_event") as mock_log_event:
        cost = log_llm_cost_event(
            owner_id="owner-1",
            call_type="profile_extract",
            model="claude-sonnet-4-20250514",
            input_tokens=1000,
            output_tokens=100,
        )
    assert cost is not None
    mock_log_event.assert_called_once()
