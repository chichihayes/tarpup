"""Unit tests for app/manager_agent/ozil.py.

All tests mock the database and LLM.
No live Supabase or Anthropic calls.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from app.manager_agent.ozil import ask_match_user, receive_match_answer


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_mock_listing():
    listing = MagicMock()
    listing.id = "listing-uuid-001"
    listing.activity = "5-a-side football"
    listing.location = "Ikeja, Lagos"
    listing.availability = ["sunday_mornings"]
    listing.about = "Sunday morning footballer in Ikeja looking for regular partners."
    listing.location_type = "in_person"
    listing.skill_level = "intermediate"
    listing.vibe = "casual"
    return listing


def make_mock_thread():
    thread = MagicMock()
    thread.id = "thread-uuid-001"
    thread.state = "aligning"
    thread.awaiting_human_role = None
    thread.pending_question_text = None
    thread.paused_at = None
    thread.pause_expires_at = None
    return thread


def make_mock_db(listing, messages=None, thread=None):
    """Return a mock db that serves listing, messages, and thread from query chains."""
    if thread is None:
        thread = make_mock_thread()

    db = MagicMock()

    from app.db.models import ActivityListing as AL
    from app.db.models import ConnectionMessage as CM
    from app.db.models import ConnectionThread as CT

    def _router(model):
        mock_query = MagicMock()

        if model is AL:
            mock_filter = MagicMock()
            mock_filter.first.return_value = listing
            mock_query.filter.return_value = mock_filter

        elif model is CM:
            mock_filter = MagicMock()
            mock_order = MagicMock()
            mock_limit = MagicMock()
            mock_limit.all.return_value = messages or []
            mock_order.limit.return_value = mock_limit
            mock_filter.order_by.return_value = mock_order
            mock_query.filter.return_value = mock_filter

        elif model is CT:
            mock_filter = MagicMock()
            mock_filter.first.return_value = thread
            mock_query.filter.return_value = mock_filter

        return mock_query

    db.query.side_effect = _router
    return db, thread


def _make_anthropic_response(text: str):
    content_block = MagicMock()
    content_block.text = text
    response = MagicMock()
    response.content = [content_block]
    return response


# ---------------------------------------------------------------------------
# TEST 1: ask_match_user returns non-empty string
# ---------------------------------------------------------------------------

def test_ask_match_user_returns_non_empty_string():
    listing = make_mock_listing()
    db, _ = make_mock_db(listing)

    with patch("app.manager_agent.ozil._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(
            "Can you cover transport for Jordan?"
        )
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.ozil.log_manager_event"):
            result = ask_match_user(
                gap_field="transport",
                gap_context="Jordan asking if Alex covers transport fare to Ikeja",
                listing_id="listing-uuid-001",
                thread_id="thread-uuid-001",
                match_owner_id="alex-uuid-001",
                mandate_id="mandate-uuid-001",
                db=db,
            )

    assert isinstance(result, str)
    assert len(result) > 0


# ---------------------------------------------------------------------------
# TEST 2: ask_match_user writes ConnectionMessage with role ozil and correct type
# ---------------------------------------------------------------------------

def test_ask_match_user_writes_connection_message():
    listing = make_mock_listing()
    db, _ = make_mock_db(listing)

    with patch("app.manager_agent.ozil._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(
            "Can you cover transport for Jordan?"
        )
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.ozil.log_manager_event"):
            ask_match_user(
                gap_field="transport",
                gap_context="Jordan asking if Alex covers transport fare to Ikeja",
                listing_id="listing-uuid-001",
                thread_id="thread-uuid-001",
                match_owner_id="alex-uuid-001",
                mandate_id="mandate-uuid-001",
                db=db,
            )

    from app.db.models import ConnectionMessage
    added_messages = [
        call[0][0] for call in db.add.call_args_list
        if isinstance(call[0][0], ConnectionMessage)
    ]
    assert len(added_messages) >= 1
    msg = added_messages[0]
    assert msg.role == "ozil"
    assert msg.message_type == "translation_outbound"


# ---------------------------------------------------------------------------
# TEST 3: ask_match_user pauses thread correctly
# ---------------------------------------------------------------------------

def test_ask_match_user_pauses_thread():
    listing = make_mock_listing()
    db, thread = make_mock_db(listing)

    with patch("app.manager_agent.ozil._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(
            "Can you cover transport for Jordan?"
        )
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.ozil.log_manager_event"):
            ask_match_user(
                gap_field="transport",
                gap_context="Jordan asking if Alex covers transport fare to Ikeja",
                listing_id="listing-uuid-001",
                thread_id="thread-uuid-001",
                match_owner_id="alex-uuid-001",
                mandate_id="mandate-uuid-001",
                db=db,
            )

    assert thread.state == "awaiting_match_human_input"
    assert thread.awaiting_human_role == "match_human"
    assert thread.pending_question_text is not None
    assert thread.pause_expires_at is not None


# ---------------------------------------------------------------------------
# TEST 4: ask_match_user raises ValueError when listing not found
# ---------------------------------------------------------------------------

def test_ask_match_user_raises_when_listing_not_found():
    db, _ = make_mock_db(listing=None)

    with pytest.raises(ValueError) as exc:
        ask_match_user(
            gap_field="transport",
            gap_context="context",
            listing_id="bad-listing-id",
            thread_id="thread-id",
            match_owner_id="owner-id",
            mandate_id="mandate-id",
            db=db,
        )

    assert "not found" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# TEST 5: receive_match_answer returns dict with required fields
# ---------------------------------------------------------------------------

def test_receive_match_answer_returns_dict_with_required_fields():
    listing = make_mock_listing()
    db, _ = make_mock_db(listing)

    llm_json = json.dumps({
        "gap_field": "transport",
        "accepted": True,
        "condition": None,
        "updated_value": "Alex covers transport",
        "clone_instruction": "Confirm transport covered and continue negotiation",
    })

    with patch("app.manager_agent.ozil._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(llm_json)
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.ozil.log_manager_event"):
            result = receive_match_answer(
                answer_text="yeah sure no problem I can sort transport",
                gap_field="transport",
                listing_id="listing-uuid-001",
                thread_id="thread-uuid-001",
                match_owner_id="alex-uuid-001",
                mandate_id="mandate-uuid-001",
                db=db,
            )

    assert isinstance(result, dict)
    assert result["gap_field"] == "transport"
    assert result["accepted"] is True
    assert "clone_instruction" in result


# ---------------------------------------------------------------------------
# TEST 6: receive_match_answer writes ConnectionMessage correctly
# ---------------------------------------------------------------------------

def test_receive_match_answer_writes_connection_message():
    listing = make_mock_listing()
    db, _ = make_mock_db(listing)

    llm_json = json.dumps({
        "gap_field": "transport",
        "accepted": True,
        "condition": None,
        "updated_value": "Alex covers transport",
        "clone_instruction": "Proceed",
    })

    with patch("app.manager_agent.ozil._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(llm_json)
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.ozil.log_manager_event"):
            receive_match_answer(
                answer_text="yeah sure no problem I can sort transport",
                gap_field="transport",
                listing_id="listing-uuid-001",
                thread_id="thread-uuid-001",
                match_owner_id="alex-uuid-001",
                mandate_id="mandate-uuid-001",
                db=db,
            )

    from app.db.models import ConnectionMessage
    added_messages = [
        call[0][0] for call in db.add.call_args_list
        if isinstance(call[0][0], ConnectionMessage)
    ]
    assert len(added_messages) >= 1
    msg = added_messages[0]
    assert msg.role == "ozil"
    assert msg.message_type == "translation_inbound"
    assert msg.content == "yeah sure no problem I can sort transport"


# ---------------------------------------------------------------------------
# TEST 7: receive_match_answer resumes the thread
# ---------------------------------------------------------------------------

def test_receive_match_answer_resumes_thread():
    listing = make_mock_listing()
    db, thread = make_mock_db(listing)

    llm_json = json.dumps({
        "gap_field": "transport",
        "accepted": True,
        "condition": None,
        "updated_value": "Alex covers transport",
        "clone_instruction": "Proceed",
    })

    with patch("app.manager_agent.ozil._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(llm_json)
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.ozil.log_manager_event"):
            receive_match_answer(
                answer_text="yeah sure no problem I can sort transport",
                gap_field="transport",
                listing_id="listing-uuid-001",
                thread_id="thread-uuid-001",
                match_owner_id="alex-uuid-001",
                mandate_id="mandate-uuid-001",
                db=db,
            )

    assert thread.state == "aligning"
    assert thread.awaiting_human_role is None
    assert thread.pending_question_text is None
    assert thread.paused_at is None
    assert thread.pause_expires_at is None


# ---------------------------------------------------------------------------
# TEST 8: receive_match_answer handles invalid JSON from LLM gracefully
# ---------------------------------------------------------------------------

def test_receive_match_answer_handles_invalid_json():
    listing = make_mock_listing()
    db, _ = make_mock_db(listing)

    with patch("app.manager_agent.ozil._get_client") as mock_get_client:
        mock_client = MagicMock()
        mock_client.messages.create.return_value = _make_anthropic_response(
            "not valid json at all"
        )
        mock_get_client.return_value = mock_client
        with patch("app.manager_agent.ozil.log_manager_event"):
            result = receive_match_answer(
                answer_text="some answer",
                gap_field="transport",
                listing_id="listing-uuid-001",
                thread_id="thread-uuid-001",
                match_owner_id="alex-uuid-001",
                mandate_id="mandate-uuid-001",
                db=db,
            )

    assert isinstance(result, dict)
    assert "gap_field" in result
    assert "clone_instruction" in result
    assert result["accepted"] is False
