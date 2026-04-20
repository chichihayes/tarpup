"""Unit tests for app/manager_agent/debruyne.py.

All tests mock the database and LLM.
No live Supabase or Anthropic calls.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from app.manager_agent.debruyne import ask_jordan, receive_jordan_answer


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_mock_mandate():
    mandate = MagicMock()
    mandate.id = "mandate-uuid-001"
    mandate.user_goal = "find 5-a-side football partner in Lagos"
    mandate.soft_preferences = [
        "Victoria Island preferred",
        "Sunday mornings",
    ]
    mandate.flexibility_ranges = {
        "location": "Lagos open to discussion",
        "location_type": "in_person",
        "activity_similarity_threshold": 0.70,
    }
    return mandate


def make_mock_thread():
    thread = MagicMock()
    thread.id = "thread-uuid-001"
    thread.state = "aligning"
    thread.awaiting_human_role = None
    thread.pending_question_text = None
    thread.paused_at = None
    thread.pause_expires_at = None
    return thread


def make_mock_db(mandate, messages=None, thread=None):
    """Return a mock db that serves mandate, messages, and thread from query chains."""
    if thread is None:
        thread = make_mock_thread()

    db = MagicMock()

    def _query_side_effect(model):
        mock_query = MagicMock()

        # Each model gets its own filter → first() chain
        if model.__name__ == "ManagerMandate":
            mock_filter = MagicMock()
            mock_filter.first.return_value = mandate
            mock_query.filter.return_value = mock_filter

        elif model.__name__ == "ConnectionMessage":
            mock_filter = MagicMock()
            mock_order = MagicMock()
            mock_limit = MagicMock()
            mock_limit.all.return_value = messages or []
            mock_order.limit.return_value = mock_limit
            mock_filter.order_by.return_value = mock_order
            mock_query.filter.return_value = mock_filter

        elif model.__name__ == "ConnectionThread":
            mock_filter = MagicMock()
            mock_filter.first.return_value = thread
            mock_query.filter.return_value = mock_filter

        return mock_query

    # MagicMock doesn't carry __name__ — attach it to the imported ORM classes
    from app.db.models import ConnectionMessage as CM
    from app.db.models import ConnectionThread as CT
    from app.db.models import ManagerMandate as MM

    def _router(model):
        if model is MM:
            return _query_side_effect(MM)
        if model is CM:
            return _query_side_effect(CM)
        if model is CT:
            return _query_side_effect(CT)
        return MagicMock()

    db.query.side_effect = _router
    return db, thread


def _make_anthropic_response(text: str):
    """Build a minimal mock Anthropic response object."""
    content_block = MagicMock()
    content_block.text = text
    response = MagicMock()
    response.content = [content_block]
    return response


# ---------------------------------------------------------------------------
# TEST 1: ask_jordan returns a non-empty string
# ---------------------------------------------------------------------------

def test_ask_jordan_returns_non_empty_string():
    mandate = make_mock_mandate()
    db, _ = make_mock_db(mandate)

    with patch("app.manager_agent.debruyne._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(
            "Is Ikeja okay for you?"
        )
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.debruyne.log_manager_event"):
            result = ask_jordan(
                gap_field="location",
                gap_context="Alex plays in Ikeja",
                mandate_id="mandate-uuid-001",
                thread_id="thread-uuid-001",
                owner_id="jordan-uuid-001",
                db=db,
            )

    assert isinstance(result, str)
    assert len(result) > 0


# ---------------------------------------------------------------------------
# TEST 2: ask_jordan writes ConnectionMessage with correct role and type
# ---------------------------------------------------------------------------

def test_ask_jordan_writes_connection_message():
    mandate = make_mock_mandate()
    db, _ = make_mock_db(mandate)

    with patch("app.manager_agent.debruyne._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(
            "Is Ikeja okay for you?"
        )
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.debruyne.log_manager_event"):
            ask_jordan(
                gap_field="location",
                gap_context="Alex plays in Ikeja",
                mandate_id="mandate-uuid-001",
                thread_id="thread-uuid-001",
                owner_id="jordan-uuid-001",
                db=db,
            )

    # Find the ConnectionMessage among all db.add calls
    from app.db.models import ConnectionMessage
    added_messages = [
        call[0][0] for call in db.add.call_args_list
        if isinstance(call[0][0], ConnectionMessage)
    ]
    assert len(added_messages) >= 1
    msg = added_messages[0]
    assert msg.role == "debruyne"
    assert msg.message_type == "translation_outbound"


# ---------------------------------------------------------------------------
# TEST 3: ask_jordan pauses the thread correctly
# ---------------------------------------------------------------------------

def test_ask_jordan_pauses_thread():
    mandate = make_mock_mandate()
    db, thread = make_mock_db(mandate)

    with patch("app.manager_agent.debruyne._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(
            "Is Ikeja okay for you?"
        )
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.debruyne.log_manager_event"):
            ask_jordan(
                gap_field="location",
                gap_context="Alex plays in Ikeja",
                mandate_id="mandate-uuid-001",
                thread_id="thread-uuid-001",
                owner_id="jordan-uuid-001",
                db=db,
            )

    assert thread.state == "awaiting_seeker_human_input"
    assert thread.awaiting_human_role == "seeker_human"
    assert thread.pending_question_text is not None
    assert thread.pause_expires_at is not None


# ---------------------------------------------------------------------------
# TEST 4: ask_jordan raises ValueError when mandate not found
# ---------------------------------------------------------------------------

def test_ask_jordan_raises_when_mandate_not_found():
    db, _ = make_mock_db(mandate=None)

    with pytest.raises(ValueError) as exc:
        ask_jordan(
            gap_field="location",
            gap_context="context",
            mandate_id="bad-id",
            thread_id="thread-id",
            owner_id="owner-id",
            db=db,
        )

    assert "not found" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# TEST 5: receive_jordan_answer returns dict with required fields
# ---------------------------------------------------------------------------

def test_receive_jordan_answer_returns_dict_with_required_fields():
    mandate = make_mock_mandate()
    db, _ = make_mock_db(mandate)

    llm_json = json.dumps({
        "gap_field": "location",
        "accepted": True,
        "condition": "if transport covered",
        "updated_value": "Ikeja accepted",
        "clone_instruction": "Ask Alex about transport",
    })

    with patch("app.manager_agent.debruyne._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(llm_json)
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.debruyne.log_manager_event"):
            result = receive_jordan_answer(
                answer_text="yeah Ikeja fine if transport",
                gap_field="location",
                mandate_id="mandate-uuid-001",
                thread_id="thread-uuid-001",
                owner_id="jordan-uuid-001",
                db=db,
            )

    assert isinstance(result, dict)
    assert result["gap_field"] == "location"
    assert result["accepted"] is True
    assert "clone_instruction" in result


# ---------------------------------------------------------------------------
# TEST 6: receive_jordan_answer writes ConnectionMessage correctly
# ---------------------------------------------------------------------------

def test_receive_jordan_answer_writes_connection_message():
    mandate = make_mock_mandate()
    db, _ = make_mock_db(mandate)

    llm_json = json.dumps({
        "gap_field": "location",
        "accepted": True,
        "condition": None,
        "updated_value": "Ikeja",
        "clone_instruction": "Proceed with Ikeja",
    })

    with patch("app.manager_agent.debruyne._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(llm_json)
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.debruyne.log_manager_event"):
            receive_jordan_answer(
                answer_text="yeah Ikeja fine if transport",
                gap_field="location",
                mandate_id="mandate-uuid-001",
                thread_id="thread-uuid-001",
                owner_id="jordan-uuid-001",
                db=db,
            )

    from app.db.models import ConnectionMessage
    added_messages = [
        call[0][0] for call in db.add.call_args_list
        if isinstance(call[0][0], ConnectionMessage)
    ]
    assert len(added_messages) >= 1
    msg = added_messages[0]
    assert msg.role == "debruyne"
    assert msg.message_type == "translation_inbound"
    assert msg.content == "yeah Ikeja fine if transport"


# ---------------------------------------------------------------------------
# TEST 7: receive_jordan_answer resumes the thread
# ---------------------------------------------------------------------------

def test_receive_jordan_answer_resumes_thread():
    mandate = make_mock_mandate()
    db, thread = make_mock_db(mandate)

    llm_json = json.dumps({
        "gap_field": "location",
        "accepted": True,
        "condition": None,
        "updated_value": "Ikeja",
        "clone_instruction": "Proceed",
    })

    with patch("app.manager_agent.debruyne._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(llm_json)
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.debruyne.log_manager_event"):
            receive_jordan_answer(
                answer_text="yeah Ikeja fine if transport",
                gap_field="location",
                mandate_id="mandate-uuid-001",
                thread_id="thread-uuid-001",
                owner_id="jordan-uuid-001",
                db=db,
            )

    assert thread.state == "aligning"
    assert thread.awaiting_human_role is None
    assert thread.pending_question_text is None
    assert thread.paused_at is None
    assert thread.pause_expires_at is None


# ---------------------------------------------------------------------------
# TEST 8: receive_jordan_answer handles invalid JSON from LLM gracefully
# ---------------------------------------------------------------------------

def test_receive_jordan_answer_handles_invalid_json():
    mandate = make_mock_mandate()
    db, _ = make_mock_db(mandate)

    with patch("app.manager_agent.debruyne._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(
            "not valid json at all"
        )
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.debruyne.log_manager_event"):
            result = receive_jordan_answer(
                answer_text="some answer",
                gap_field="location",
                mandate_id="mandate-uuid-001",
                thread_id="thread-uuid-001",
                owner_id="jordan-uuid-001",
                db=db,
            )

    assert isinstance(result, dict)
    assert "gap_field" in result
    assert "clone_instruction" in result
    assert result["accepted"] is False
