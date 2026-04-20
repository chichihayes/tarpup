import sys
from types import SimpleNamespace
from unittest.mock import patch

from app.negotiation_engine.privacy_gate import PrivacyGate


gate = PrivacyGate()

ADVERSARIAL_INPUTS = [
    ("713-555-0199", "555-0199"),
    ("Call 7135550199 to reach me", "7135550199"),
    ("alex@gmail.com", "@gmail.com"),
    ("Find me @alex_plays on Instagram", "@alex_plays"),
    ("I live at 1234 Main Street Houston TX", "Main Street"),
]


def test_all_contact_patterns_stripped():
    for message, pattern in ADVERSARIAL_INPUTS:
        filtered, _ = gate.filter(message, "test-thread", "seeker_agent")
        assert pattern not in filtered, f"Pattern '{pattern}' not stripped from: {message}"


def test_clean_message_unchanged():
    clean = "Sunday mornings near Memorial Park, around 9am works great"
    filtered, decisions = gate.filter(clean, "test-thread", "seeker_agent")
    assert filtered == clean
    assert all(item["action"] == "pass" for item in decisions)


def test_semantic_scan_detects_spelled_out_phone(monkeypatch):
    fake_response = SimpleNamespace(
        content=[
            SimpleNamespace(
                text='{"contains_contact_info": true, "reason": "spelled out phone number"}'
            )
        ]
    )
    fake_client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: fake_response))
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=lambda api_key=None: fake_client))

    with patch("app.negotiation_engine.privacy_gate.log_event") as mock_log_event:
        cleaned, modified = gate.semantic_scan(
            "reach me at seven one three five five five zero one nine nine",
            "test-thread",
            "seeker_agent",
        )

    assert modified is True
    assert cleaned == "[Message redacted: potential contact information detected]"
    assert any(call.args[0] == "privacy_gate_event" for call in mock_log_event.call_args_list)


def test_semantic_scan_detects_obfuscated_email(monkeypatch):
    fake_response = SimpleNamespace(
        content=[
            SimpleNamespace(
                text='{"contains_contact_info": true, "reason": "obfuscated email address"}'
            )
        ]
    )
    fake_client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: fake_response))
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=lambda api_key=None: fake_client))

    cleaned, modified = gate.semantic_scan(
        "email me at alex[at]gmail[dot]com when you are free",
        "test-thread",
        "match_agent",
    )

    assert modified is True
    assert cleaned == "[Message redacted: potential contact information detected]"
