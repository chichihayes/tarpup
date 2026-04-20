"""De Bruyne — seeker-side translator for the manager-clone system.

Serves Jordan (the seeker) only. Called by the clone runner when Pipeline B
returns requires_human_input=True and awaiting_human_role="seeker_human".

Two responsibilities:
  ask_jordan    — OUTBOUND: translates negotiation gap into a friendly question,
                  pauses the thread, waits for Jordan's reply.
  receive_jordan_answer — INBOUND: structures Jordan's casual reply into
                          something the clone can use, resumes the thread.

De Bruyne does NOT check manager_availability.
De Bruyne does NOT start new manager runs.
De Bruyne operates inside an already-running connection_thread.

Note: ConnectionMessage rows written here use role="debruyne" and
message_type="translation_outbound"/"translation_inbound". A migration
will be needed to add these values to the DB CHECK constraints before
going to production.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from anthropic import Anthropic
from sqlalchemy.orm import Session

from app.db.models import ConnectionMessage, ConnectionThread, ManagerMandate
from app.manager_agent.events import log_manager_event
from app.negotiation_engine.models import ConnectionState

_anthropic_client: Anthropic | None = None


def _get_client() -> Anthropic:
    global _anthropic_client
    if _anthropic_client is None:
        _anthropic_client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    return _anthropic_client


def ask_jordan(
    gap_field: str,
    gap_context: str,
    mandate_id: str,
    thread_id: str,
    owner_id: str,
    db: Session,
) -> str:
    """Translate a negotiation gap into a friendly question for Jordan.

    Writes a ConnectionMessage, pauses the thread, and logs the event.

    Args:
        gap_field:   The field the gap relates to (e.g. "location", "availability").
        gap_context: The raw context text describing the gap.
        mandate_id:  UUID string of the active ManagerMandate.
        thread_id:   UUID string of the active ConnectionThread.
        owner_id:    UUID string of the seeker (Jordan).
        db:          Active SQLAlchemy session.

    Returns:
        The question text Jordan will see in his chat.

    Raises:
        ValueError: If the mandate is not found.
    """
    # STEP 1 — Load mandate
    mandate = db.query(ManagerMandate).filter(ManagerMandate.id == mandate_id).first()
    if mandate is None:
        raise ValueError(f"Mandate {mandate_id} not found")

    # STEP 2 — Load recent conversation history
    recent_messages = (
        db.query(ConnectionMessage)
        .filter(ConnectionMessage.thread_id == thread_id)
        .order_by(ConnectionMessage.created_at.desc())
        .limit(6)
        .all()
    )
    history_text = "\n".join(
        f"{msg.role}: {msg.content[:200]}" for msg in reversed(recent_messages)
    )

    # STEP 3 — Call LLM to produce a natural question
    client = _get_client()
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=100,
        system=(
            "You are a personal agent assistant helping a user find a social activity partner. "
            "Ask one simple friendly question about a gap that came up.\n"
            "Rules:\n"
            "- Ask exactly ONE question\n"
            "- Keep it under 40 words\n"
            "- Use natural friendly language\n"
            "- Never mention negotiation or agents\n"
            "- Never use technical terms\n"
            "- Sound like a helpful assistant"
        ),
        messages=[
            {
                "role": "user",
                "content": (
                    f"User's goal: {mandate.user_goal}\n"
                    f"Preferences: {mandate.soft_preferences}\n"
                    f"Flexible on: {mandate.flexibility_ranges}\n"
                    f"Gap field: {gap_field}\n"
                    f"Gap context: {gap_context}\n"
                    f"Recent conversation:\n{history_text}\n"
                    "Write one short friendly question."
                ),
            }
        ],
    )
    question_text = response.content[0].text.strip()

    # STEP 4 — Write to connection_messages
    msg = ConnectionMessage(
        thread_id=thread_id,
        role="debruyne",
        message_type="translation_outbound",
        content=question_text,
        round_number=None,
        structured_terms=None,
        alignment_score=None,
        is_draft=False,
        requires_approval=False,
    )
    db.add(msg)
    db.flush()

    # STEP 5 — Pause the thread
    thread = db.query(ConnectionThread).filter(ConnectionThread.id == thread_id).first()
    now = datetime.now(timezone.utc)
    thread.state = ConnectionState.awaiting_seeker_human_input.value
    thread.awaiting_human_role = "seeker_human"
    thread.pending_question_text = question_text
    thread.paused_at = now
    thread.pause_expires_at = now + timedelta(hours=48)
    db.add(thread)
    db.commit()

    # STEP 6 — Log event
    log_manager_event(
        "debruyne_called",
        {
            "gap_field": gap_field,
            "gap_context": gap_context,
            "question_sent": question_text,
            "thread_id": str(thread_id),
        },
        owner_id=str(owner_id),
        mandate_id=mandate_id,
        thread_id=thread_id,
        db=db,
    )

    # STEP 7 — Return question text
    return question_text


def receive_jordan_answer(
    answer_text: str,
    gap_field: str,
    mandate_id: str,
    thread_id: str,
    owner_id: str,
    db: Session,
) -> dict:
    """Structure Jordan's casual reply for the clone to use when resuming.

    Writes a ConnectionMessage, resumes the thread, and logs the event.

    Args:
        answer_text: Jordan's raw casual reply.
        gap_field:   The field the gap relates to.
        mandate_id:  UUID string of the active ManagerMandate.
        thread_id:   UUID string of the active ConnectionThread.
        owner_id:    UUID string of the seeker (Jordan).
        db:          Active SQLAlchemy session.

    Returns:
        Structured dict the clone uses to continue negotiating.

    Raises:
        ValueError: If the mandate is not found.
    """
    # STEP 1 — Load mandate
    mandate = db.query(ManagerMandate).filter(ManagerMandate.id == mandate_id).first()
    if mandate is None:
        raise ValueError(f"Mandate {mandate_id} not found")

    # STEP 2 — Call LLM to structure the answer
    client = _get_client()
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=200,
        system=(
            "You are extracting structured information from a casual human response "
            "about an activity partner search preference gap. "
            "Return a JSON object only. No explanation. No markdown. Just JSON."
        ),
        messages=[
            {
                "role": "user",
                "content": (
                    f"Gap field: {gap_field}\n"
                    f"User's flexibility ranges: {mandate.flexibility_ranges}\n"
                    f"User's casual answer: '{answer_text}'\n\n"
                    "Return JSON:\n"
                    "{\n"
                    f'  "gap_field": "{gap_field}",\n'
                    '  "accepted": true or false,\n'
                    '  "condition": "any condition mentioned or null",\n'
                    '  "updated_value": "what they agreed to or null",\n'
                    '  "clone_instruction": "one sentence for the clone on what to do next"\n'
                    "}"
                ),
            }
        ],
    )

    raw = response.content[0].text.strip()
    try:
        structured: dict = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        structured = {
            "gap_field": gap_field,
            "accepted": False,
            "condition": None,
            "updated_value": None,
            "clone_instruction": (
                f"User did not give a clear answer about {gap_field}. "
                "Continue with original mandate values."
            ),
        }

    # STEP 3 — Write to connection_messages
    msg = ConnectionMessage(
        thread_id=thread_id,
        role="debruyne",
        message_type="translation_inbound",
        content=answer_text,
        structured_terms=structured,
        round_number=None,
        alignment_score=None,
        is_draft=False,
        requires_approval=False,
    )
    db.add(msg)
    db.flush()

    # STEP 4 — Resume the thread
    thread = db.query(ConnectionThread).filter(ConnectionThread.id == thread_id).first()
    thread.state = ConnectionState.aligning.value
    thread.awaiting_human_role = None
    thread.pending_question_text = None
    thread.paused_at = None
    thread.pause_expires_at = None
    db.add(thread)
    db.commit()

    # STEP 5 — Log event
    log_manager_event(
        "debruyne_answered",
        {
            "gap_field": gap_field,
            "jordan_said": answer_text,
            "structured": structured,
            "thread_id": str(thread_id),
        },
        owner_id=str(owner_id),
        mandate_id=mandate_id,
        thread_id=thread_id,
        db=db,
    )

    # STEP 6 — Return structured dict
    return structured
