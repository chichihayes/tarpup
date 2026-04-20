"""Özil — match-side translator for the manager-clone system.

Serves Alex, Sam, Chidi — the match users. Called by the clone runner when
Pipeline B returns requires_human_input=True and awaiting_human_role="match_human".

Mirror of De Bruyne, but reads context from activity_listings (Alex's listing)
instead of manager_mandates (Jordan's contract).

Two responsibilities:
  ask_match_user     — OUTBOUND: translates negotiation gap into a friendly
                       question for the match user, pauses the thread.
  receive_match_answer — INBOUND: structures the match user's casual reply into
                         something Clone B1 can use, resumes the thread.

Clean boundary:
  De Bruyne = mandate world (seeker side)
  Özil      = listing world (match side)
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from anthropic import Anthropic
from sqlalchemy.orm import Session

from app.db.models import ActivityListing, ConnectionMessage, ConnectionThread
from app.manager_agent.events import log_manager_event
from app.negotiation_engine.models import ConnectionState

_anthropic_client: Anthropic | None = None


def _get_client() -> Anthropic:
    global _anthropic_client
    if _anthropic_client is None:
        _anthropic_client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    return _anthropic_client


def ask_match_user(
    gap_field: str,
    gap_context: str,
    listing_id: str,
    thread_id: str,
    match_owner_id: str,
    mandate_id: str,
    db: Session,
) -> str:
    """Translate a negotiation gap into a friendly question for the match user.

    Writes a ConnectionMessage, pauses the thread, and logs the event.

    Args:
        gap_field:      The field the gap relates to (e.g. "transport", "availability").
        gap_context:    The raw context text describing the gap.
        listing_id:     UUID string of the match user's ActivityListing.
        thread_id:      UUID string of the active ConnectionThread.
        match_owner_id: UUID string of the match user (Alex).
        mandate_id:     UUID string of the active ManagerMandate (for event logging).
        db:             Active SQLAlchemy session.

    Returns:
        The question text the match user will see in their chat.

    Raises:
        ValueError: If the listing is not found.
    """
    # STEP 1 — Load listing
    listing = db.query(ActivityListing).filter(ActivityListing.id == listing_id).first()
    if listing is None:
        raise ValueError(f"Listing {listing_id} not found")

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
            "You are a personal agent assistant helping a user who published an activity "
            "listing find a suitable partner. "
            "Ask one simple friendly question about a gap that came up in a potential match.\n"
            "Rules:\n"
            "- Ask exactly ONE question\n"
            "- Keep it under 40 words\n"
            "- Use natural friendly language\n"
            "- Never mention negotiation or agents\n"
            "- Never use technical terms\n"
            "- Sound like a helpful assistant checking in with the user"
        ),
        messages=[
            {
                "role": "user",
                "content": (
                    f"User's listing activity: {listing.activity}\n"
                    f"Listing location: {listing.location}\n"
                    f"Listing availability: {listing.availability}\n"
                    f"Listing about: {listing.about[:300]}\n\n"
                    f"Gap field: {gap_field}\n"
                    f"Gap context: {gap_context}\n\n"
                    f"Recent conversation:\n{history_text}\n\n"
                    "Write one short friendly question to ask this user about this gap."
                ),
            }
        ],
    )
    question_text = response.content[0].text.strip()

    # STEP 4 — Write to connection_messages
    msg = ConnectionMessage(
        thread_id=thread_id,
        role="ozil",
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
    thread.state = ConnectionState.awaiting_match_human_input.value
    thread.awaiting_human_role = "match_human"
    thread.pending_question_text = question_text
    thread.paused_at = now
    thread.pause_expires_at = now + timedelta(hours=48)
    db.add(thread)
    db.commit()

    # STEP 6 — Log event
    log_manager_event(
        "ozil_called",
        {
            "gap_field": gap_field,
            "gap_context": gap_context,
            "question_sent": question_text,
            "listing_id": str(listing_id),
            "thread_id": str(thread_id),
        },
        owner_id=str(match_owner_id),
        mandate_id=mandate_id,
        thread_id=thread_id,
        db=db,
    )

    # STEP 7 — Return question text
    return question_text


def receive_match_answer(
    answer_text: str,
    gap_field: str,
    listing_id: str,
    thread_id: str,
    match_owner_id: str,
    mandate_id: str,
    db: Session,
) -> dict:
    """Structure the match user's casual reply for Clone B1 to use when resuming.

    Writes a ConnectionMessage, resumes the thread, and logs the event.

    Args:
        answer_text:    The match user's raw casual reply.
        gap_field:      The field the gap relates to.
        listing_id:     UUID string of the match user's ActivityListing.
        thread_id:      UUID string of the active ConnectionThread.
        match_owner_id: UUID string of the match user (Alex).
        mandate_id:     UUID string of the active ManagerMandate (for event logging).
        db:             Active SQLAlchemy session.

    Returns:
        Structured dict Clone B1 uses to continue negotiating.

    Raises:
        ValueError: If the listing is not found.
    """
    # STEP 1 — Load listing
    listing = db.query(ActivityListing).filter(ActivityListing.id == listing_id).first()
    if listing is None:
        raise ValueError(f"Listing {listing_id} not found")

    # STEP 2 — Call LLM to structure the answer
    client = _get_client()
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=200,
        system=(
            "You are extracting structured information from a casual human response "
            "about an activity listing gap. "
            "Return a JSON object only. No explanation. No markdown. Just JSON."
        ),
        messages=[
            {
                "role": "user",
                "content": (
                    f"Gap field: {gap_field}\n"
                    f"Listing activity: {listing.activity}\n"
                    f"Listing details: {listing.about[:200]}\n\n"
                    f"User's casual answer: '{answer_text}'\n\n"
                    "Return JSON:\n"
                    "{\n"
                    f'  "gap_field": "{gap_field}",\n'
                    '  "accepted": true or false,\n'
                    '  "condition": "any condition mentioned or null if none",\n'
                    '  "updated_value": "what they agreed to or null if declined",\n'
                    '  "clone_instruction": "one sentence for Clone B1 on what to do next"\n'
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
                "Continue with original listing values."
            ),
        }

    # STEP 3 — Write to connection_messages
    msg = ConnectionMessage(
        thread_id=thread_id,
        role="ozil",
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
        "ozil_answered",
        {
            "gap_field": gap_field,
            "match_user_said": answer_text,
            "structured": structured,
            "listing_id": str(listing_id),
            "thread_id": str(thread_id),
        },
        owner_id=str(match_owner_id),
        mandate_id=mandate_id,
        thread_id=thread_id,
        db=db,
    )

    # STEP 6 — Return structured dict
    return structured
