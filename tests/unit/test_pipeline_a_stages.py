from unittest.mock import MagicMock

from app.negotiation_engine.pipelines.elicitation.stages import (
    stage_ask_question,
    stage_confirm,
    stage_extract,
    stage_gap_analyze,
    stage_score,
)


class FakeExecutor:
    def __init__(self, payload_by_tool):
        self.payload_by_tool = payload_by_tool

    def execute(self, name: str, **kwargs):
        result = MagicMock()
        payload = self.payload_by_tool[name]
        result.success = True
        result.data = payload(kwargs) if callable(payload) else payload
        result.error_message = None
        return result


def test_stage_extract_merges_profile_delta():
    executor = FakeExecutor(
        {
            "profile_extract": {
                "activity": "play football",
                "activity_category": "sports",
            }
        }
    )
    context = {"owner_id": "owner-1", "user_message": "football", "profile": {}, "profile_delta": {}}

    result = stage_extract(context, executor)

    assert result["profile_delta"]["activity"] == "play football"
    assert result["profile"]["activity_category"] == "sports"


def test_stage_gap_analyze_sets_flags():
    executor = FakeExecutor(
        {
            "gap_analyze": {
                "completeness_score": 0.71,
                "gaps_remaining": ["vibe"],
                "next_gap_field": "vibe",
                "ready_to_match": True,
            }
        }
    )
    context = {
        "profile": {
            "activity": "play football",
            "activity_category": "sports",
            "intent": "find_player",
        }
    }

    result = stage_gap_analyze(context, executor)

    assert result["completeness_score"] == 0.71
    assert result["ready_to_match"] is True


def test_stage_ask_question_sets_agent_response_when_not_ready(monkeypatch):
    monkeypatch.setattr(
        "app.negotiation_engine.pipelines.elicitation.stages._generate_gap_question",
        lambda next_gap_field, profile, **kwargs: "What days are you available?",
    )
    context = {
        "ready_to_match": False,
        "next_gap_field": "availability",
        "profile": {},
    }

    result = stage_ask_question(context, executor=MagicMock())

    assert result["agent_response"] == "What days are you available?"


def test_stage_confirm_uses_profile_confirm_tool():
    executor = FakeExecutor({"profile_confirm": {"summary": "Great profile summary."}})
    context = {"ready_to_match": True, "profile": {"activity": "football"}}

    result = stage_confirm(context, executor)

    assert result["agent_response"] == "Great profile summary."


def test_stage_score_persists_profile_events_with_db(monkeypatch):
    captured = []

    def fake_log_event(event_type, payload, *, db=None, level="info"):
        captured.append((event_type, db, level, payload))

    monkeypatch.setattr("app.negotiation_engine.pipelines.elicitation.stages.log_event", fake_log_event)

    profile_row = MagicMock()
    profile_row.owner_id = "owner-1"
    profile_row.id = "profile-1"
    profile_row.activity = ""
    profile_row.completeness_score = 0.0
    session = MagicMock()
    context = {
        "db": session,
        "profile_row": profile_row,
        "profile_delta": {"activity": "football"},
        "completeness_score": 0.8,
        "gaps_remaining": [],
        "message_id": "msg-1",
        "user_message": "I want football",
    }

    stage_score(context, executor=MagicMock())

    persisted = {event_type: db for event_type, db, _level, _payload in captured}
    assert persisted["profile_updated"] is session
    assert persisted["extraction_completed"] is session
