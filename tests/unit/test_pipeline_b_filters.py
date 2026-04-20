from app.negotiation_engine.models import ConnectionState
from app.negotiation_engine.pipelines.negotiation.filters import privacy_filter, round_limit_guard


def test_privacy_filter_strips_contact_details_from_both_messages():
    context = {
        "thread_id": "thread-1",
        "seeker_message": "Reach me at 713-555-1212",
        "match_message": "Email me: jam@example.com",
    }

    out = privacy_filter(context)

    assert "713" not in out["seeker_message"]
    assert "@example.com" not in out["match_message"]


def test_round_limit_guard_forces_incompatible_when_max_rounds_hit():
    context = {
        "current_round": 3,
        "max_rounds": 3,
        "new_state": ConnectionState.aligning.value,
    }

    out = round_limit_guard(context)

    assert out["new_state"] == ConnectionState.incompatible.value


def test_round_limit_guard_keeps_declined_terminal_state():
    context = {
        "current_round": 3,
        "max_rounds": 3,
        "new_state": ConnectionState.declined.value,
    }

    out = round_limit_guard(context)

    assert out["new_state"] == ConnectionState.declined.value
