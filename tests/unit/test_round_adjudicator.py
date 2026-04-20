"""Unit tests for the round adjudicator data contract and wrapper behavior."""

from app.negotiation_engine.models import AdjudicationResult
from app.negotiation_engine.round_adjudicator import adjudicate_round


def test_adjudication_result_supports_pause_fields():
    """The adjudicator result model should accept the minimal pause contract from the spec."""

    payload = AdjudicationResult(
        should_pause=True,
        pause_role="match_human",
        user_question_rewrite="The user is asking if Thursday at 9pm works for you.",
        adjudication_reason="The exact requested time is not explicitly confirmed.",
        confidence=0.82,
    )

    assert payload.should_pause is True
    assert payload.pause_role == "match_human"
    assert payload.user_question_rewrite == "The user is asking if Thursday at 9pm works for you."
    assert payload.adjudication_reason == "The exact requested time is not explicitly confirmed."
    assert payload.confidence == 0.82


def test_adjudicator_pauses_when_question_needs_human(monkeypatch):
    """The adjudicator should preserve a pause decision when the LLM returns one."""

    class _FakeResponse:
        content = [
            type(
                "ToolBlock",
                (),
                {
                    "type": "tool_use",
                    "input": {
                        "should_pause": True,
                        "pause_role": "match_human",
                        "user_question_rewrite": "The user is asking if Thursday at 9pm works for you.",
                        "adjudication_reason": "The exact requested time is not explicitly confirmed.",
                        "confidence": 0.91,
                    },
                },
            )()
        ]
        usage = type("Usage", (), {"input_tokens": 12, "output_tokens": 18})()

    fake_client = type(
        "Client",
        (),
        {"messages": type("Messages", (), {"create": lambda *args, **kwargs: _FakeResponse()})()},
    )()
    monkeypatch.setattr(
        "app.negotiation_engine.round_adjudicator._get_anthropic_client",
        lambda: fake_client,
    )

    result = adjudicate_round(
        {
            "thread_state": "aligning",
            "current_round": 2,
            "profile_context": {"availability": ["weekday evenings"]},
            "listing_context": {"availability": ["weeknights after 6pm"]},
            "thread_history": [{"role": "seeker_human", "content": "Weeknights usually work after 7."}],
            "seeker_message": "Would Thursday at 9pm work for you?",
            "seeker_terms": {"message_type": "question", "questions_asked": ["Would Thursday at 9pm work for you?"]},
            "match_message": "I am interested.",
            "match_terms": {"message_type": "response", "questions_asked": []},
        }
    )

    assert result.should_pause is True
    assert result.pause_role == "match_human"
    assert result.user_question_rewrite == "The user is asking if Thursday at 9pm works for you."


def test_adjudicator_does_not_pause_when_question_answerable_from_context(monkeypatch):
    """The adjudicator should keep the round moving when explicit context answers the question."""

    class _FakeResponse:
        content = [
            type(
                "ToolBlock",
                (),
                {
                    "type": "tool_use",
                    "input": {
                        "should_pause": False,
                        "pause_role": None,
                        "user_question_rewrite": None,
                        "adjudication_reason": "The transcript already explicitly answers the scheduling question.",
                        "confidence": 0.88,
                    },
                },
            )()
        ]
        usage = type("Usage", (), {"input_tokens": 10, "output_tokens": 16})()

    fake_client = type(
        "Client",
        (),
        {"messages": type("Messages", (), {"create": lambda *args, **kwargs: _FakeResponse()})()},
    )()
    monkeypatch.setattr(
        "app.negotiation_engine.round_adjudicator._get_anthropic_client",
        lambda: fake_client,
    )

    result = adjudicate_round(
        {
            "thread_state": "aligning",
            "current_round": 2,
            "profile_context": {"availability": ["weekday evenings"]},
            "listing_context": {"availability": ["weeknights after 6pm"]},
            "thread_history": [{"role": "seeker_human", "content": "I can do 9pm on weekdays."}],
            "seeker_message": "Can you do 9pm instead?",
            "seeker_terms": {"message_type": "question", "questions_asked": ["Can you do 9pm instead?"]},
            "match_message": "That works for me.",
            "match_terms": {"message_type": "response", "questions_asked": []},
        }
    )

    assert result.should_pause is False
    assert result.pause_role is None
    assert result.user_question_rewrite is None
