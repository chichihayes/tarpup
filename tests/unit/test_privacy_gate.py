from unittest.mock import patch

from app.negotiation_engine.privacy_gate import PrivacyGate


gate = PrivacyGate()


def test_strips_phone_number():
    message = "You can reach me at 713-555-0123"
    filtered, decisions = gate.filter(message, thread_id="t1", role="seeker_agent")
    assert "713-555-0123" not in filtered
    assert any(d["action"] == "strip" for d in decisions)


def test_strips_email():
    filtered, _ = gate.filter("Email me at jordan@gmail.com", "t1", "match_agent")
    assert "@gmail.com" not in filtered


def test_strips_social_handle():
    filtered, _ = gate.filter("Find me on Instagram @jordanplays", "t1", "seeker_agent")
    assert "@jordanplays" not in filtered


def test_clean_message_passes_through():
    msg = "Sunday mornings work great for me, around Memorial Park area"
    filtered, decisions = gate.filter(msg, "t1", "seeker_agent")
    assert filtered == msg
    assert all(d["action"] == "pass" for d in decisions)


def test_logs_pass_decisions():
    msg = "Sounds great, let us meet Sunday at Hermann Park"
    with patch("app.negotiation_engine.privacy_gate.log_event") as mock_log_event:
        _, decisions = gate.filter(msg, "t1", "seeker_agent")
    assert len(decisions) == 5
    assert mock_log_event.call_count == 11
    assert all(d["action"] == "pass" for d in decisions)


def test_filter_does_not_include_db_session_in_logged_payloads():
    fake_db = object()
    msg = "Reach me at jordan@gmail.com"

    with patch("app.negotiation_engine.privacy_gate.log_event") as mock_log_event:
        gate.filter(
            msg,
            "t1",
            "seeker_agent",
            db=fake_db,
            owner_id="owner-1",
            profile_id="profile-1",
        )

    for call in mock_log_event.call_args_list:
        event_type, payload = call.args
        assert "db" not in payload, f"{event_type} payload leaked db session"
        assert call.kwargs["db"] is fake_db
