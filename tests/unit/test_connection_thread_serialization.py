from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.api.negotiation import _serialize_thread
from app.negotiation_engine.models import ConnectionMessageType, ConnectionState, MessageRole


def test_serialize_thread_orders_same_timestamp_messages_by_role_turn_order():
    thread_id = uuid.uuid4()
    created_at = datetime(2026, 4, 2, 12, 0, tzinfo=timezone.utc)
    thread = SimpleNamespace(
        id=thread_id,
        seeker_id="seeker-user-123",
        match_id="match-user-123",
        state=ConnectionState.aligning.value,
        current_round=1,
        alignment_score=0.5,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
    )
    match_message = SimpleNamespace(
        id=uuid.uuid4(),
        thread_id=thread_id,
        role="match_agent",
        message_type="response",
        content="I'm focused on table tennis only.",
        structured_terms=None,
        alignment_score=0.5,
        is_draft=False,
        requires_approval=False,
        approved_at=None,
        approved_by=None,
        created_at=created_at,
    )
    seeker_message = SimpleNamespace(
        id=uuid.uuid4(),
        thread_id=thread_id,
        role="seeker_agent",
        message_type="question",
        content="Would you switch to basketball?",
        structured_terms=None,
        alignment_score=None,
        is_draft=False,
        requires_approval=False,
        approved_at=None,
        approved_by=None,
        created_at=created_at,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [match_message, seeker_message]

    response = _serialize_thread(db, thread, viewer_owner_id="seeker-user-123")

    assert [message.role.value for message in response.messages] == ["seeker_agent", "match_agent"]


def test_serialize_thread_normalizes_enum_roles_and_message_types_for_clients():
    thread_id = uuid.uuid4()
    created_at = datetime(2026, 4, 2, 12, 0, tzinfo=timezone.utc)
    thread = SimpleNamespace(
        id=thread_id,
        seeker_id="seeker-user-123",
        match_id="match-user-123",
        state=ConnectionState.aligning.value,
        current_round=1,
        alignment_score=0.5,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
    )
    enum_backed_message = SimpleNamespace(
        id=uuid.uuid4(),
        thread_id=thread_id,
        role=MessageRole.match_agent,
        message_type=ConnectionMessageType.response,
        content="Saturday morning works well.",
        structured_terms=None,
        alignment_score=0.5,
        is_draft=False,
        requires_approval=False,
        approved_at=None,
        approved_by=None,
        created_at=created_at,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [enum_backed_message]

    response = _serialize_thread(db, thread, viewer_owner_id="seeker-user-123")

    assert response.messages[0].role.value == "match_agent"
    assert response.messages[0].message_type.value == "response"


def test_serialize_thread_includes_score_confidence_when_provided():
    thread_id = uuid.uuid4()
    created_at = datetime(2026, 4, 2, 12, 0, tzinfo=timezone.utc)
    thread = SimpleNamespace(
        id=thread_id,
        seeker_id="seeker-user-123",
        match_id="match-user-123",
        state=ConnectionState.aligning.value,
        current_round=1,
        alignment_score=0.5,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
    )
    message = SimpleNamespace(
        id=uuid.uuid4(),
        thread_id=thread_id,
        role="match_agent",
        message_type="response",
        content="Saturday morning works well.",
        structured_terms=None,
        alignment_score=0.5,
        is_draft=False,
        requires_approval=False,
        approved_at=None,
        approved_by=None,
        created_at=created_at,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [message]

    response = _serialize_thread(
        db,
        thread,
        score_breakdown={"activity_similarity": 0.8},
        score_confidence=0.5,
        viewer_owner_id="seeker-user-123",
    )

    assert response.score_confidence == 0.5


def test_serialize_thread_includes_termination_reason_summary():
    thread_id = uuid.uuid4()
    created_at = datetime(2026, 4, 2, 12, 0, tzinfo=timezone.utc)
    thread = SimpleNamespace(
        id=thread_id,
        seeker_id="seeker-user-123",
        match_id="match-user-123",
        state=ConnectionState.incompatible.value,
        current_round=3,
        alignment_score=0.32,
        awaiting_human_role=None,
        pending_question_message_id=None,
        pending_question_text=None,
        termination_reason="Your scheduling and location didn't align after three rounds.",
    )
    message = SimpleNamespace(
        id=uuid.uuid4(),
        thread_id=thread_id,
        role="match_agent",
        message_type="response",
        content="Weekday evenings are my only option.",
        structured_terms=None,
        alignment_score=0.32,
        is_draft=False,
        requires_approval=False,
        approved_at=None,
        approved_by=None,
        created_at=created_at,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [message]

    response = _serialize_thread(db, thread, viewer_owner_id="seeker-user-123")

    assert response.termination_reason_summary == "Your scheduling and location didn't align after three rounds."
