"""Negotiation API routes for profile elicitation and connection flow."""

from __future__ import annotations

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
import threading
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.base import SessionLocal
from app.db.models import ActivityListing, ActivityLog, ConnectionMessage, ConnectionThread, InterestProfile, SearchRun
from app.middleware.auth import get_owner_id
from app.negotiation_engine.constants import AWAITING_STATES, TERMINAL_STATES
from app.negotiation_engine.events import log_event
from app.negotiation_engine.embeddings import embed_text
from app.negotiation_engine.runtime_config import get_runtime_config_value
from app.negotiation_engine.models import (
    ActivityListingCreate,
    ActivityListingRead,
    ConnectionReplyRequest,
    ConfirmConnectionResponse,
    ConnectionCreateRequest,
    ConnectionMessageRead,
    ConnectionState,
    ConnectionThreadResponse,
    InterestProfileRead,
    ProfileMessageRequest,
    ProfileMessageResponse,
    ProfileThreadMessage,
    ProfileThreadResponse,
    SearchResponse,
    UnifiedWorkspaceResponse,
)
from app.negotiation_engine.pipelines.elicitation.pipeline import run_elicitation_pipeline
from app.negotiation_engine.pipelines.negotiation.pipeline import run_negotiation_round
from app.negotiation_engine.tools.executor import executor
from app.negotiation_engine.workspace_events import build_transcript_message_event

# Router is mounted under /api/v1/negotiation in app.main.
router = APIRouter(tags=["negotiation"])

_MESSAGE_ROLE_ORDER: dict[str, int] = {
    "system": 0,
    "seeker_agent": 1,
    "seeker_human": 2,
    "match_agent": 3,
    "match_human": 4,
}
_logger = logging.getLogger(__name__)
_round_executor: ThreadPoolExecutor | None = ThreadPoolExecutor(max_workers=10, thread_name_prefix="negotiation-round")
_round_executor_lock = threading.Lock()


def _require_admin(x_admin_key: str | None = Header(default=None)) -> str:
    """Validate admin key for maintenance endpoints shared by the admin toolset."""
    from app.api.admin_debug import require_admin  # Local import to avoid circular setup issues.

    return require_admin(x_admin_key=x_admin_key)


def _is_stale_thread(thread: ConnectionThread) -> bool:
    """Return whether a waiting thread has passed its pause expiry window."""
    if thread.state not in AWAITING_STATES:
        return False
    if thread.pause_expires_at is None:
        return False

    expires_at = thread.pause_expires_at
    if not isinstance(expires_at, datetime):
        return False

    now = datetime.utcnow()
    if expires_at.tzinfo is not None:
        expires_at = expires_at.astimezone(timezone.utc).replace(tzinfo=None)
    return expires_at < now


def _expire_stale_thread_if_needed(db: Session, thread: ConnectionThread) -> bool:
    """Expire an already-stalled waiting thread and persist the transition."""
    if not _is_stale_thread(thread):
        return False

    previous_state = str(thread.state)
    thread.state = ConnectionState.incompatible.value
    thread.termination_reason = "Connection expired: no response received within the allowed window."
    db.add(thread)
    log_event(
        "thread_incompatible",
        {
            "thread_id": str(thread.id),
            "reason": "expired",
            "previous_state": previous_state,
        },
        db=db,
    )
    db.commit()
    return True


def expire_stale_threads(db: Session) -> int:
    """Expire all waiting threads whose pause window has elapsed."""
    expired = (
        db.query(ConnectionThread)
        .filter(
            ConnectionThread.state.in_(AWAITING_STATES),
            ConnectionThread.pause_expires_at < datetime.utcnow(),
        )
        .all()
    )

    for thread in expired:
        thread.state = ConnectionState.incompatible.value
        thread.termination_reason = "Connection expired: no response received within the allowed window."
        log_event(
            "thread_incompatible",
            {
                "thread_id": str(thread.id),
                "reason": "expired",
            },
            db=db,
        )

    if expired:
        db.commit()
    return len(expired)


def _enum_value(value):
    return getattr(value, "value", value)


@router.get("/ping")
async def ping(owner_id: str = Depends(get_owner_id)):
    """Auth check endpoint that returns pong with caller owner_id."""
    return {"pong": True, "owner_id": owner_id}


def get_db() -> Generator[Session, None, None]:
    """Request-scoped DB session dependency."""
    if SessionLocal is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="DATABASE_URL not configured")

    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _build_profile_snapshot(profile: InterestProfile) -> dict:
    return {
        "activity": profile.activity,
        "activity_category": profile.activity_category,
        "intent": profile.intent,
        "skill_level_self": profile.skill_level_self,
        "skill_level_wanted": profile.skill_level_wanted,
        "group_size": profile.group_size,
        "availability": profile.availability,
        "location": profile.location,
        "location_type": profile.location_type,
        "vibe": profile.vibe,
        "notes": profile.notes,
        "query_embedding": profile.query_embedding,
        "query_activity_embedding": profile.query_activity_embedding,
        "autonomy_level": profile.autonomy_level,
        "completeness_score": profile.completeness_score,
        "is_active": profile.is_active,
    }


def _build_profile_thread_messages(db: Session, profile: InterestProfile) -> list[ProfileThreadMessage]:
    greeting = "Hi! Tell me what activity you want to do and who you'd like to connect with."
    messages: list[ProfileThreadMessage] = [ProfileThreadMessage(role="agent", content=greeting)]

    events = (
        db.query(ActivityLog)
        .filter(ActivityLog.profile_id == profile.id)
        .order_by(ActivityLog.created_at.asc())
        .all()
    )

    for event in events:
        payload = event.payload or {}
        if event.event_type == "profile_extraction_result":
            candidate = str(payload.get("message_text") or "").strip()
            if candidate:
                messages.append(ProfileThreadMessage(role="user", content=candidate))
        elif event.event_type == "profile_gap_question_generated":
            candidate = str(payload.get("question_preview") or "").strip()
            if candidate:
                messages.append(ProfileThreadMessage(role="agent", content=candidate))

    if float(profile.completeness_score or 0.0) >= 0.70 and messages[-1].role != "agent":
        messages.append(
            ProfileThreadMessage(
                role="agent",
                content="Your profile looks ready. Review the promising fits below when you're ready.",
            )
        )

    return messages


def _serialize_message(message: ConnectionMessage) -> ConnectionMessageRead:
    return ConnectionMessageRead.model_validate(message)


def _serialize_thread(
    db: Session,
    thread: ConnectionThread,
    score_breakdown: dict | None = None,
    score_confidence: float | None = None,
    viewer_owner_id: str | None = None,
) -> ConnectionThreadResponse:
    messages = db.query(ConnectionMessage).filter(ConnectionMessage.thread_id == thread.id).order_by(ConnectionMessage.created_at.asc()).all()
    messages = sorted(
        messages,
        key=lambda message: (
            message.created_at,
            _MESSAGE_ROLE_ORDER.get(str(_enum_value(message.role)), 99),
            str(message.id),
        ),
    )
    viewer_role = None
    if viewer_owner_id is not None:
        if str(thread.seeker_id) == str(viewer_owner_id):
            viewer_role = "seeker_human"
        elif str(thread.match_id) == str(viewer_owner_id):
            viewer_role = "match_human"
    return ConnectionThreadResponse(
        id=thread.id,
        state=ConnectionState(thread.state),
        current_round=int(thread.current_round),
        alignment_score=float(thread.alignment_score) if thread.alignment_score is not None else None,
        score_breakdown=score_breakdown,
        score_confidence=score_confidence,
        pause_expires_at=getattr(thread, "pause_expires_at", None),
        termination_reason=getattr(thread, "termination_reason", None),
        termination_reason_summary=getattr(thread, "termination_reason", None),
        viewer_role=viewer_role,
        awaiting_human_role=thread.awaiting_human_role,
        pending_question_text=thread.pending_question_text,
        messages=[_serialize_message(m) for m in messages],
    )


def _build_workspace_shortlist_entry(profile: InterestProfile, search_event: ActivityLog | None) -> dict | None:
    if search_event is None:
        return None

    payload = search_event.payload or {}
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        return None

    return {
        "id": f"shortlist:{search_event.id}",
        "kind": "shortlist",
        "profileId": str(profile.id),
        "searchId": str(payload.get("search_id") or search_event.id),
        "results": results,
        "createdAt": search_event.created_at.isoformat(),
        "threadId": None,
    }


def _build_workspace_transcript(
    db: Session,
    profile: InterestProfile,
    thread: ConnectionThread | None,
) -> list[dict]:
    transcript: list[dict] = []

    for index, message in enumerate(_build_profile_thread_messages(db, profile)):
        transcript.append(
            {
                # Zero-pad the synthetic index so the client's shared id tie-breaker
                # preserves profile transcript order even for 10+ messages.
                "id": f"profile:{profile.id}:{index:04d}",
                "kind": "profile_message",
                "role": str(message.role),
                "content": str(message.content),
                "createdAt": (profile.created_at if index == 0 else profile.updated_at).isoformat(),
                "threadId": None,
            }
        )

    latest_search_event = (
        db.query(ActivityLog)
        .filter(
            ActivityLog.profile_id == profile.id,
            ActivityLog.owner_id == str(profile.owner_id),
            ActivityLog.event_type == "search_run",
        )
        .order_by(ActivityLog.created_at.desc())
        .first()
    )
    shortlist_entry = _build_workspace_shortlist_entry(profile, latest_search_event)
    if shortlist_entry is not None:
        transcript.append(shortlist_entry)

    if thread is not None:
        listing = db.query(ActivityListing).filter(ActivityListing.id == thread.listing_id).first()
        if listing is not None:
            transcript.append(
                {
                    "id": f"selected-match:{thread.id}",
                    "kind": "selected_match",
                    "threadId": str(thread.id),
                    "listingId": str(listing.id),
                    "title": str(listing.activity),
                    "about": str(listing.about),
                    "alignmentScore": float(thread.alignment_score) if thread.alignment_score is not None else None,
                    "createdAt": thread.created_at.isoformat(),
                }
            )
            transcript.append(
                {
                    "id": f"milestone:{thread.id}:match-selected",
                    "kind": "milestone",
                    "milestone": "match_selected",
                    "title": "Match selected",
                    "description": "Your agent is reaching out now.",
                    "createdAt": thread.created_at.isoformat(),
                    "threadId": str(thread.id),
                }
            )

        for message in _serialize_thread(db, thread, viewer_owner_id=str(profile.owner_id)).messages:
            transcript.append(
                {
                    "id": str(message.id),
                    "kind": "negotiation_message",
                    "role": str(_enum_value(message.role)),
                    "content": str(message.content),
                    "createdAt": message.created_at.isoformat(),
                    "threadId": str(thread.id),
                    "messageType": str(_enum_value(message.message_type)),
                }
            )

    return sorted(
        transcript,
        key=lambda entry: (
            entry.get("createdAt") or "",
            str(entry.get("id") or ""),
        ),
    )


def _parse_thread_id(thread_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(thread_id))
    except (ValueError, TypeError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found") from None


def _get_round_executor() -> ThreadPoolExecutor:
    """Return the shared round executor, recreating it after prior lifespan shutdowns.

    TestClient startup/shutdown cycles and development reloads can close the
    executor multiple times within one Python process. Recreating the executor
    lazily keeps async round queuing available after those clean shutdowns.
    """

    global _round_executor
    if _round_executor is None:
        with _round_executor_lock:
            if _round_executor is None:
                _round_executor = ThreadPoolExecutor(max_workers=10, thread_name_prefix="negotiation-round")
    return _round_executor


def _validate_thread_is_advanceable(db: Session, thread: ConnectionThread) -> None:
    """Raise the appropriate HTTP error when a round cannot be advanced.

    This keeps the route-level guard logic in one place so both synchronous and
    asynchronous execution paths enforce the same thread-state checks before a
    round runs.
    """

    if _expire_stale_thread_if_needed(db, thread):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Thread has expired due to inactivity.")

    if thread.state in TERMINAL_STATES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Thread is already in a terminal state.")
    if thread.state in AWAITING_STATES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Thread is awaiting a human response.")


def _load_round_dependencies(db: Session, thread: ConnectionThread) -> tuple[InterestProfile, ActivityListing]:
    """Load the profile and listing rows required to execute one negotiation round."""

    profile = db.query(InterestProfile).filter(InterestProfile.id == thread.interest_profile_id).first()
    listing = db.query(ActivityListing).filter(ActivityListing.id == thread.listing_id).first()
    if not profile or not listing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread dependencies not found")
    return profile, listing


def _build_round_context(
    db: Session,
    thread: ConnectionThread,
    profile: InterestProfile,
    listing: ActivityListing,
) -> dict:
    """Build the shared pipeline context for the next round on a thread."""

    next_round = int(thread.current_round) + 1
    return {
        "db": db,
        "thread_row": thread,
        "profile_row": profile,
        "listing_row": listing,
        "current_round": next_round,
        "max_rounds": thread.max_rounds,
        "match_user": {},
    }


def _execute_round_and_persist(db: Session, thread: ConnectionThread) -> dict:
    """Run one negotiation round inside the caller's transaction and return the pipeline result."""

    profile, listing = _load_round_dependencies(db, thread)
    context = _build_round_context(db, thread, profile, listing)
    return run_negotiation_round(context)


def _clear_last_round_idempotency_key(db: Session, thread_id: str) -> None:
    """Clear the persisted round idempotency key so a failed async job can be retried safely."""

    thread = (
        db.query(ConnectionThread)
        .filter(ConnectionThread.id == thread_id)
        .with_for_update()
        .first()
    )
    if thread is None:
        return
    thread.last_round_idempotency_key = None
    db.add(thread)


def _run_round_sync(thread_id: str, owner_id: str) -> None:
    """Execute one queued round in a background worker using its own DB session.

    The request-scoped session cannot be reused inside the thread pool. This
    helper therefore creates a fresh session, re-loads the thread under lock,
    runs the pipeline, and publishes any committed transcript messages after the
    transaction succeeds.
    """

    if SessionLocal is None:
        return

    db = SessionLocal()
    try:
        thread = (
            db.query(ConnectionThread)
            .filter(
                ConnectionThread.id == thread_id,
                (ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id),
            )
            .with_for_update()
            .first()
        )
        if thread is None:
            return

        if _is_stale_thread(thread) or thread.state in TERMINAL_STATES or thread.state in AWAITING_STATES:
            return

        result = _execute_round_and_persist(db, thread)
        if result.get("error"):
            db.rollback()
            _clear_last_round_idempotency_key(db, thread_id)
            log_event(
                "thread_advance_failed",
                {
                    "thread_id": str(thread_id),
                    "owner_id": str(owner_id),
                    "error_code": result.get("error_code"),
                    "error": result.get("error"),
                    "async_execution": True,
                },
                db=db,
                level="warning",
            )
            db.commit()
            return

        db.commit()
        db.refresh(thread)
        _publish_committed_transcript_messages(db, thread, result.get("persisted_message_ids") or [])
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        try:
            _clear_last_round_idempotency_key(db, thread_id)
            log_event(
                "thread_advance_failed",
                {
                    "thread_id": str(thread_id),
                    "owner_id": str(owner_id),
                    "error": str(exc),
                    "async_execution": True,
                },
                db=db,
                level="warning",
            )
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        _logger.warning(
            "async_round_execution_failed thread_id=%s owner_id=%s error=%s",
            str(thread_id),
            str(owner_id),
            str(exc),
        )
    finally:
        db.close()


def shutdown_round_executor() -> None:
    """Shut down the shared round executor during FastAPI lifespan teardown."""

    global _round_executor
    executor = _round_executor
    if executor is None:
        return
    executor.shutdown(wait=True)
    _round_executor = None


def _run_round_one_for_thread(thread_id: str, owner_id: str) -> None:
    """Bootstrap round one in a fresh DB session after thread creation."""
    if SessionLocal is None:
        return

    db = SessionLocal()
    try:
        thread = (
            db.query(ConnectionThread)
            .filter(
                ConnectionThread.id == thread_id,
                (ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id),
            )
            .first()
        )
        if not thread:
            return

        profile = db.query(InterestProfile).filter(InterestProfile.id == thread.interest_profile_id).first()
        listing = db.query(ActivityListing).filter(ActivityListing.id == thread.listing_id).first()
        if not profile or not listing:
            db.rollback()
            return

        context = {
            "db": db,
            "thread_row": thread,
            "profile_row": profile,
            "listing_row": listing,
            "current_round": 1,
            "max_rounds": thread.max_rounds,
            "match_user": {},
        }
        result = run_negotiation_round(context)
        if result.get("error"):
            db.rollback()
            return

        db.commit()
        db.refresh(thread)
        _publish_committed_transcript_messages(db, thread, result.get("persisted_message_ids") or [])
    except Exception:
        db.rollback()
    finally:
        db.close()


def _start_round_one_async(thread_id: str, owner_id: str) -> None:
    threading.Thread(
        target=_run_round_one_for_thread,
        args=(thread_id, owner_id),
        daemon=True,
    ).start()


@router.post("/profiles", status_code=status.HTTP_201_CREATED)
def create_profile(owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Create a new Interest Profile session with safe bootstrap defaults."""
    profile = InterestProfile(
        owner_id=owner_id,
        activity="",
        activity_category="other",
        intent="find_friend",
        availability=[],
        location_type="in_person",
        autonomy_level="supervised",
        completeness_score=0.0,
        is_active=False,
    )
    db.add(profile)
    db.flush()

    log_event(
        "profile_created",
        {
            "owner_id": owner_id,
            "profile_id": str(profile.id),
            "activity_category": profile.activity_category,
            "completeness_score": profile.completeness_score,
            "autonomy_level": profile.autonomy_level,
        },
        db=db,
    )
    db.commit()
    db.refresh(profile)

    return {
        "id": str(profile.id),
        "agent_message": "Hi! Tell me what activity you want to do and who you'd like to connect with.",
    }


@router.post("/profiles/{profile_id}/message", response_model=ProfileMessageResponse)
def send_profile_message(
    profile_id: str,
    payload: ProfileMessageRequest,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
):
    """Run one elicitation turn through Pipeline A."""
    profile = db.query(InterestProfile).filter(InterestProfile.id == profile_id, InterestProfile.owner_id == owner_id).first()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")

    context = {
        "owner_id": owner_id,
        "user_message": payload.content,
        "profile": _build_profile_snapshot(profile),
        "profile_row": profile,
        "db": db,
        "message_id": f"profile-{profile_id}",
        "profile_delta": {},
        "gaps_remaining": [],
        "completeness_before": float(profile.completeness_score or 0.0),
        "completeness_score": float(profile.completeness_score or 0.0),
        "ready_to_match": False,
    }

    result = run_elicitation_pipeline(context)
    if result.get("error"):
        db.rollback()
        return ProfileMessageResponse(
            agent_message="I hit a temporary issue while updating your Interest Profile. Please try that again.",
            profile_delta={},
            completeness_score=float(profile.completeness_score or 0.0),
            gaps_remaining=context.get("gaps_remaining", []),
            ready_to_match=False,
        )

    db.commit()
    db.refresh(profile)

    return ProfileMessageResponse(
        agent_message=result.get("agent_response")
        or "Thanks — share one more detail and I can refine your Interest Profile.",
        profile_delta=result.get("profile_delta", {}),
        completeness_score=float(profile.completeness_score or 0.0),
        gaps_remaining=result.get("gaps_remaining", []),
        ready_to_match=bool(result.get("ready_to_match", False)),
    )


@router.get("/my-profiles", response_model=list[InterestProfileRead])
def list_my_profiles(owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Return all Interest Profiles owned by the caller."""
    profiles = db.query(InterestProfile).filter(InterestProfile.owner_id == owner_id).all()
    return [InterestProfileRead.model_validate(p) for p in profiles]


@router.get("/profiles/{profile_id}", response_model=InterestProfileRead)
def get_profile(profile_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Return one owner-scoped Interest Profile."""
    profile = db.query(InterestProfile).filter(InterestProfile.id == profile_id, InterestProfile.owner_id == owner_id).first()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")
    return InterestProfileRead.model_validate(profile)


@router.get("/profiles/{profile_id}/thread", response_model=ProfileThreadResponse)
def get_profile_thread(profile_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Hydrate the profile request transcript for the request page."""
    profile = db.query(InterestProfile).filter(InterestProfile.id == profile_id, InterestProfile.owner_id == owner_id).first()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")

    return ProfileThreadResponse(
        id=profile.id,
        activity_category=profile.activity_category,
        messages=_build_profile_thread_messages(db, profile),
        completeness_score=float(profile.completeness_score or 0.0),
    )


@router.get("/profiles/{profile_id}/workspace", response_model=UnifiedWorkspaceResponse)
def get_unified_workspace(profile_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Hydrate the unified owner-facing workspace snapshot for one profile."""
    profile = db.query(InterestProfile).filter(InterestProfile.id == profile_id, InterestProfile.owner_id == owner_id).first()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")

    thread = (
        db.query(ConnectionThread)
        .filter(ConnectionThread.interest_profile_id == profile.id, ConnectionThread.seeker_id == owner_id)
        .order_by(ConnectionThread.updated_at.desc())
        .first()
    )

    return UnifiedWorkspaceResponse(
        profile_id=profile.id,
        thread_id=thread.id if thread else None,
        profile_confirmed=bool(profile.is_active),
        selected_listing_id=thread.listing_id if thread else None,
        transcript=_build_workspace_transcript(db, profile, thread),
    )


@router.post("/profiles/{profile_id}/confirm")
def confirm_profile(profile_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Activate a profile once completeness threshold is met."""
    profile = db.query(InterestProfile).filter(InterestProfile.id == profile_id, InterestProfile.owner_id == owner_id).first()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")

    if float(profile.completeness_score or 0.0) < 0.70:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Profile completeness must be at least 0.70 before confirmation",
        )

    query_text = f"{profile.activity} {(profile.notes or '').strip()}".strip()
    profile.query_embedding = embed_text(query_text)
    profile.query_activity_embedding = embed_text(profile.activity)
    profile.is_active = True
    db.add(profile)
    db.flush()

    log_event(
        "profile_confirmed",
        {
            "owner_id": str(owner_id),
            "profile_id": str(profile.id),
            "completeness_score": profile.completeness_score,
            "activity": profile.activity,
            "activity_category": profile.activity_category,
        },
        db=db,
    )
    db.commit()
    db.refresh(profile)

    return {"id": str(profile.id), "is_active": profile.is_active, "completeness_score": profile.completeness_score}


@router.get("/listings", response_model=list[ActivityListingRead])
def list_my_listings(owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    listings = (
        db.query(ActivityListing)
        .filter(ActivityListing.owner_id == owner_id)
        .order_by(ActivityListing.updated_at.desc())
        .all()
    )
    return [ActivityListingRead.model_validate(row) for row in listings]


@router.post("/listings", response_model=ActivityListingRead, status_code=status.HTTP_201_CREATED)
def create_listing(payload: ActivityListingCreate, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    listing = ActivityListing(
        owner_id=owner_id,
        activity=payload.activity,
        activity_category=payload.activity_category.value if hasattr(payload.activity_category, "value") else payload.activity_category,
        skill_level=payload.skill_level.value if payload.skill_level else None,
        availability=payload.availability,
        location=payload.location,
        location_type=payload.location_type.value if hasattr(payload.location_type, "value") else payload.location_type,
        vibe=payload.vibe,
        about=payload.about,
        is_open=False,
    )
    db.add(listing)
    db.commit()
    db.refresh(listing)
    return ActivityListingRead.model_validate(listing)


@router.post("/listings/{listing_id}/confirm", response_model=ActivityListingRead)
def confirm_listing(listing_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    listing = db.query(ActivityListing).filter(ActivityListing.id == listing_id, ActivityListing.owner_id == owner_id).first()
    if not listing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity listing not found")

    listing.about_embedding = embed_text(listing.about)
    listing.activity_embedding = embed_text(listing.activity)
    listing.is_open = True
    db.add(listing)
    db.flush()

    log_event(
        "listing_created",
        {
            "owner_id": owner_id,
            "listing_id": str(listing.id),
            "activity_category": listing.activity_category,
            "has_embedding": bool(listing.about_embedding) and bool(getattr(listing, "activity_embedding", None)),
        },
        db=db,
    )
    db.commit()
    db.refresh(listing)

    return ActivityListingRead.model_validate(listing)


@router.post("/profiles/{profile_id}/search", response_model=SearchResponse)
def search_listings(profile_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Search compatible listings for a confirmed Interest Profile."""
    profile = db.query(InterestProfile).filter(InterestProfile.id == profile_id, InterestProfile.owner_id == owner_id).first()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")

    if not profile.is_active:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Profile must be confirmed before searching",
        )

    search_input = _build_profile_snapshot(profile)

    # EMERGENCY FIX: Ensure listing_search is registered
    from app.negotiation_engine.tools.registry import registry
    if "listing_search" not in registry._tools:
        from app.negotiation_engine.tools.builtin.search_tools import register_tools
        register_tools()

    top_n = int(get_runtime_config_value("search_top_n", 3, db=db))
    run = SearchRun(
        profile_id=profile.id,
        owner_id=profile.owner_id,
        result_count=0,
        top_score=None,
        latency_ms=0,
    )
    db.add(run)
    db.flush()

    tool_result = executor.execute(
        "listing_search",
        interest_profile=search_input,
        top_n=top_n,
        owner_id=str(owner_id),
        profile_id=str(profile.id),
        search_id=str(run.id),
        db=db,
    )
    if not tool_result.success:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=tool_result.error_message or "Search failed")

    results = tool_result.data or []
    top_score = max((item.get("alignment_score", 0.0) for item in results), default=0.0)

    run.result_count = len(results)
    run.top_score = top_score
    run.latency_ms = tool_result.latency_ms
    db.add(run)

    log_event(
        "search_run",
        {
            "owner_id": str(owner_id),
            "profile_id": str(profile.id),
            "search_id": str(run.id),
            "result_count": len(results),
            "top_score": top_score,
            "latency_ms": tool_result.latency_ms,
            "results": results,
        },
        db=db,
    )
    log_event(
        "search_run_persisted",
        {
            "owner_id": str(owner_id),
            "profile_id": str(profile.id),
            "search_id": str(run.id),
            "result_count": len(results),
            "top_score": top_score,
            "latency_ms": tool_result.latency_ms,
        },
        db=db,
        level="debug",
    )
    db.commit()
    db.refresh(run)

    profile_version = int(profile.updated_at.timestamp()) if profile.updated_at else 1
    return SearchResponse(results=results, search_id=str(run.id), profile_version=profile_version)


@router.post("/connections", response_model=ConnectionThreadResponse, status_code=status.HTTP_201_CREATED)
def create_connection(
    payload: ConnectionCreateRequest,
    response: Response,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
):
    """Create a thread and run round 1 of Pipeline B."""

    profile = (
        db.query(InterestProfile)
        .filter(InterestProfile.id == payload.interest_profile_id, InterestProfile.owner_id == owner_id)
        .first()
    )
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Interest profile not found")
    if not profile.is_active:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Interest profile must be confirmed")

    listing = db.query(ActivityListing).filter(ActivityListing.id == payload.listing_id).first()
    if not listing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Activity listing not found")
    if not listing.is_open:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Activity listing is not open")

    # Reuse an active thread for the same seeker and listing instead of
    # creating parallel negotiations that could reveal the same contact twice.
    existing = (
        db.query(ConnectionThread)
        .filter(
            ConnectionThread.seeker_id == owner_id,
            ConnectionThread.listing_id == payload.listing_id,
            ConnectionThread.state.notin_(list(TERMINAL_STATES)),
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active connection thread already exists for this listing.",
            headers={"X-Existing-Thread-Id": str(existing.id)},
        )

    thread = ConnectionThread(
        seeker_id=profile.owner_id,
        match_id=listing.owner_id,
        interest_profile_id=profile.id,
        listing_id=listing.id,
        state=ConnectionState.open.value,
        max_rounds=int(get_runtime_config_value("negotiation_max_rounds", 3, db=db)),
        current_round=0,
    )
    db.add(thread)
    db.flush()

    log_event(
        "thread_created",
        {
            "owner_id": str(owner_id),
            "thread_id": str(thread.id),
            "seeker_id": str(thread.seeker_id),
            "match_id": str(thread.match_id),
            "listing_id": str(thread.listing_id),
            "profile_id": str(thread.interest_profile_id),
        },
        db=db,
    )

    db.commit()
    db.refresh(thread)
    response_snapshot = _serialize_thread(db, thread, viewer_owner_id=owner_id)
    _start_round_one_async(str(thread.id), str(owner_id))
    return response_snapshot


@router.get("/connections/{thread_id}", response_model=ConnectionThreadResponse)
def get_connection(thread_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Return full thread with messages for a participant."""
    thread_uuid = _parse_thread_id(thread_id)

    thread = (
        db.query(ConnectionThread)
        .filter(
            ConnectionThread.id == thread_uuid,
            (ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id),
        )
        .first()
    )
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")

    return _serialize_thread(db, thread, viewer_owner_id=owner_id)


@router.post("/connections/expire-threads")
def expire_connections(
    db: Session = Depends(get_db),
    _admin_key: str = Depends(_require_admin),  # noqa: ARG001
):
    """Run the stale-thread expiry sweep immediately."""
    # `_admin_key` is intentionally retained to keep endpoint-level admin
    # scope explicit in introspection tools.
    _ = _admin_key
    expired_count = expire_stale_threads(db)
    return {"expired_threads": expired_count}


@router.get("/connections", response_model=list[ConnectionThreadResponse])
def list_connections(owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """List all connection threads where caller is seeker or match user."""

    threads = (
        db.query(ConnectionThread)
        .filter((ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id))
        .order_by(ConnectionThread.updated_at.desc())
        .all()
    )
    return [_serialize_thread(db, thread, viewer_owner_id=owner_id) for thread in threads]


@router.post("/connections/{thread_id}/advance", response_model=ConnectionThreadResponse)
def advance_connection(
    thread_id: str,
    response: Response,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
):
    """Run the next negotiation round for a participant thread."""

    thread = (
        db.query(ConnectionThread)
        .filter(
            ConnectionThread.id == thread_id,
            (ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id),
        )
        .with_for_update()
        .first()
    )
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")

    _validate_thread_is_advanceable(db, thread)

    # Return the already-persisted thread snapshot when the caller retries the
    # same round after a transport failure. This prevents duplicate pipeline
    # execution from creating extra messages for an already completed round.
    idempotency_key = f"{thread.id}:round:{int(thread.current_round)}"
    if getattr(thread, "last_round_idempotency_key", None) == idempotency_key:
        return _serialize_thread(db, thread, viewer_owner_id=owner_id)

    # Persist the current round key inside the same locked transaction before
    # the pipeline runs so any transport retry can safely short-circuit.
    thread.last_round_idempotency_key = idempotency_key
    db.add(thread)
    db.flush()

    async_round_execution_enabled = bool(get_runtime_config_value("async_round_execution_enabled", True, db=db))
    if async_round_execution_enabled:
        try:
            _get_round_executor().submit(_run_round_sync, str(thread.id), str(owner_id))
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            _logger.warning(
                "async_round_queue_submit_failed thread_id=%s owner_id=%s error=%s",
                str(thread.id),
                str(owner_id),
                str(exc),
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Round queue is temporarily unavailable. Please retry shortly.",
            ) from exc
        db.commit()
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={
                "status": "round_queued",
                "thread_id": str(thread.id),
                "current_state": str(thread.state),
            },
        )

    result = _execute_round_and_persist(db, thread)
    if result.get("error"):
        if result.get("error_code") == "SEEKER_GENERATE_RETRY_EXHAUSTED":
            db.rollback()
            response.headers["Retry-After"] = "2"
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Round generation is temporarily unavailable. Please retry shortly.",
            )
        if result.get("error_code") == "MATCH_GENERATE_RETRY_EXHAUSTED":
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Match agent unavailable.",
                headers={"Retry-After": "5"},
            )
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=result["error"])
    next_round = int(thread.current_round) + 1
    expected_round_after_pipeline = next_round
    if result.get("new_state") not in TERMINAL_STATES:
        expected_round_after_pipeline = next_round + 1
    db.refresh(thread)
    if int(thread.current_round) != expected_round_after_pipeline:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Round was already advanced by another request.",
        )
    db.commit()
    _publish_committed_transcript_messages(db, thread, result.get("persisted_message_ids") or [])

    return _serialize_thread(
        db,
        thread,
        score_breakdown=result.get("score_breakdown"),
        score_confidence=result.get("score_confidence"),
        viewer_owner_id=owner_id,
    )


@router.post("/connections/{thread_id}/reply", response_model=ConnectionThreadResponse)
def reply_to_connection(
    thread_id: str,
    payload: ConnectionReplyRequest,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
):
    """Persist a human reply while the thread is paused for participant input."""

    thread = (
        db.query(ConnectionThread)
        .filter(
            ConnectionThread.id == thread_id,
            (ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id),
        )
        .first()
    )
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")

    if _expire_stale_thread_if_needed(db, thread):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Thread has expired due to inactivity.")

    if thread.state not in {
        ConnectionState.awaiting_seeker_human_input.value,
        ConnectionState.awaiting_match_human_input.value,
    }:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Thread is not waiting for human input")

    expected_role = thread.awaiting_human_role
    caller_role = "seeker_human" if str(thread.seeker_id) == str(owner_id) else "match_human"
    if caller_role != expected_role:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the addressed participant can reply")

    message = ConnectionMessage(
        thread_id=thread.id,
        role=caller_role,
        message_type="response",
        content=payload.content.strip(),
        structured_terms=None,
        alignment_score=None,
    )
    db.add(message)

    thread.awaiting_human_role = None
    thread.pending_question_message_id = None
    thread.pending_question_text = None
    if thread.state not in {ConnectionState.connected.value, ConnectionState.declined.value, ConnectionState.incompatible.value}:
        thread.state = ConnectionState.aligning.value
    db.add(thread)

    log_event(
        "thread_human_input_received",
        {
            "owner_id": str(owner_id),
            "thread_id": str(thread.id),
            "human_role": caller_role,
            "current_round": int(thread.current_round),
        },
        db=db,
    )

    db.commit()
    db.refresh(thread)
    return _serialize_thread(db, thread, viewer_owner_id=owner_id)


@router.post("/connections/{thread_id}/resume", response_model=ConnectionThreadResponse)
def resume_connection(
    thread_id: str,
    response: Response,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
):
    """Resume a paused thread after a human reply has been submitted."""

    thread = (
        db.query(ConnectionThread)
        .filter(
            ConnectionThread.id == thread_id,
            (ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id),
        )
        .first()
    )
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")

    if thread.state in {
        ConnectionState.awaiting_seeker_human_input.value,
        ConnectionState.awaiting_match_human_input.value,
    }:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Thread is still waiting for human input")

    if thread.state in {ConnectionState.connected.value, ConnectionState.declined.value, ConnectionState.incompatible.value}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Thread is in a terminal state")

    log_event(
        "thread_resumed_after_human_input",
        {
            "owner_id": str(owner_id),
            "thread_id": str(thread.id),
            "current_round": int(thread.current_round),
        },
        db=db,
    )

    profile = db.query(InterestProfile).filter(InterestProfile.id == thread.interest_profile_id).first()
    listing = db.query(ActivityListing).filter(ActivityListing.id == thread.listing_id).first()
    if not profile or not listing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread dependencies not found")

    next_round = int(thread.current_round) + 1
    context = {
        "db": db,
        "thread_row": thread,
        "profile_row": profile,
        "listing_row": listing,
        "current_round": next_round,
        "max_rounds": thread.max_rounds,
        "match_user": {},
    }
    result = run_negotiation_round(context)
    if result.get("error"):
        if result.get("error_code") == "SEEKER_GENERATE_RETRY_EXHAUSTED":
            db.rollback()
            response.headers["Retry-After"] = "2"
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Round generation is temporarily unavailable. Please retry shortly.",
            )
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=result["error"])

    db.commit()
    db.refresh(thread)
    _publish_committed_transcript_messages(db, thread, result.get("persisted_message_ids") or [])
    return _serialize_thread(
        db,
        thread,
        score_breakdown=result.get("score_breakdown"),
        score_confidence=result.get("score_confidence"),
        viewer_owner_id=owner_id,
    )


def _publish_committed_transcript_messages(
    db: Session,
    thread: ConnectionThread,
    persisted_message_ids: list[str],
) -> None:
    """Publish committed transcript rows to the seeker owner's websocket stream."""
    if not persisted_message_ids:
        return

    try:
        message_ids = [uuid.UUID(str(message_id)) for message_id in persisted_message_ids]
        committed_rows = (
            db.query(ConnectionMessage)
            .filter(ConnectionMessage.thread_id == thread.id, ConnectionMessage.id.in_(message_ids))
            .all()
        )
        row_by_id = {str(row.id): row for row in committed_rows}
        owner_id = str(thread.seeker_id)

        from app.ws.event_bus import publish_sync  # noqa: PLC0415

        for message_id in persisted_message_ids:
            row = row_by_id.get(str(message_id))
            if row is None:
                continue
            publish_sync(
                owner_id,
                build_transcript_message_event(
                    owner_id=owner_id,
                    thread_id=str(thread.id),
                    message_id=str(row.id),
                    role=str(row.role),
                    content=str(row.content),
                    message_type=str(row.message_type),
                    created_at=row.created_at.isoformat() if row.created_at else datetime.now(timezone.utc).isoformat(),
                ),
            )
    except Exception as exc:  # noqa: BLE001
        _logger.warning(
            "transcript_publish_failed thread_id=%s error=%s",
            str(getattr(thread, "id", "")),
            str(exc),
        )


@router.post("/connections/{thread_id}/approve")
def approve_connection_message(thread_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Approve latest pending draft in supervised mode and release it."""

    thread = (
        db.query(ConnectionThread)
        .filter(
            ConnectionThread.id == thread_id,
            (ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id),
        )
        .first()
    )
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")

    message = (
        db.query(ConnectionMessage)
        .filter(ConnectionMessage.thread_id == thread.id, ConnectionMessage.requires_approval.is_(True))
        .order_by(ConnectionMessage.created_at.desc())
        .first()
    )
    if not message:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No pending approval message found")

    message.requires_approval = False
    message.is_draft = False
    message.approved_by = owner_id
    db.add(message)
    db.commit()

    return {"thread_id": thread_id, "message_id": str(message.id), "approved": True}


@router.post("/connections/{thread_id}/confirm", response_model=ConfirmConnectionResponse)
def confirm_connection(thread_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Human confirmation transitions to CONNECTED and reveals match contact details."""

    thread = db.query(ConnectionThread).filter(ConnectionThread.id == thread_id).first()
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")

    if str(thread.seeker_id) != str(owner_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only seeker can confirm")

    if thread.state != ConnectionState.awaiting_human_confirmation.value:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Thread must be awaiting human confirmation",
        )

    # Enforce a tunable owner-scoped reveal limit so one caller cannot
    # enumerate contact details across many threads in a short time window.
    reveal_check_time = datetime.now(timezone.utc)
    reveal_window_start = reveal_check_time - timedelta(hours=1)
    recent_reveals = (
        db.query(ActivityLog)
        .filter(
            ActivityLog.owner_id == str(owner_id),
            ActivityLog.event_type == "contact_revealed",
            ActivityLog.created_at > reveal_window_start,
        )
        .count()
    )
    contact_reveal_limit = int(get_runtime_config_value("contact_reveal_hourly_limit", 10, db=db))
    if recent_reveals >= contact_reveal_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many contact reveals. Please try again later.",
            headers={"Retry-After": "3600"},
        )

    thread.state = ConnectionState.connected.value
    db.add(thread)

    contact_row = db.execute(
        text("SELECT username, email FROM users WHERE id = :user_id"),
        {"user_id": str(thread.match_id)},
    ).first()

    username = contact_row.username if contact_row else None
    email = contact_row.email if contact_row else None

    log_event(
        "thread_connected",
        {
            "owner_id": str(owner_id),
            "thread_id": str(thread.id),
            "seeker_id": str(thread.seeker_id),
            "match_id": str(thread.match_id),
            "final_score": thread.alignment_score,
            "total_rounds": thread.current_round,
        },
        db=db,
    )
    log_event(
        "contact_revealed",
        {
            "thread_id": str(thread.id),
            "owner_id": str(owner_id),
            "revealed_at": reveal_check_time.isoformat(),
        },
        db=db,
    )

    db.commit()
    db.refresh(thread)

    return ConfirmConnectionResponse(
        thread_id=thread.id,
        state=ConnectionState.connected,
        username=username,
        email=email,
    )


@router.post("/connections/{thread_id}/decline")
def decline_connection(thread_id: str, owner_id: str = Depends(get_owner_id), db: Session = Depends(get_db)):
    """Participant-driven decline path to terminal DECLINED state."""

    thread = (
        db.query(ConnectionThread)
        .filter(
            ConnectionThread.id == thread_id,
            (ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id),
        )
        .first()
    )
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")

    thread.state = ConnectionState.declined.value
    thread.declined_reason = "Declined by participant"
    db.add(thread)

    log_event(
        "thread_declined",
        {
            "owner_id": str(owner_id),
            "thread_id": str(thread.id),
            "declined_by": "seeker" if str(thread.seeker_id) == str(owner_id) else "match",
            "reason": thread.declined_reason,
            "round": thread.current_round,
        },
        db=db,
    )

    db.commit()
    return {"thread_id": str(thread.id), "state": thread.state}


@router.get("/events")
def get_events(
    thread_id: str | None = None,
    limit: int = 50,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
):
    """Return activity_log events, optionally filtered by thread_id.

    Scoped to owner_id — only returns events the caller owns.  When
    thread_id is supplied, events are filtered by that thread (the caller
    must be a participant in the thread).  Results are newest-first.

    Query params:
      thread_id  — optional UUID string, filters to one thread's events
      limit      — max rows returned (default 50, capped at 200)
    """
    limit = min(max(1, limit), 200)

    query = db.query(ActivityLog).filter(ActivityLog.owner_id == owner_id)

    if thread_id:
        # Verify caller is a participant before returning thread events
        thread = (
            db.query(ConnectionThread)
            .filter(
                ConnectionThread.id == thread_id,
                (ConnectionThread.seeker_id == owner_id) | (ConnectionThread.match_id == owner_id),
            )
            .first()
        )
        if not thread:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found or access denied")

        # Return all events scoped to this thread regardless of owner_id
        # (match-side events are owned by the match user; both parties need to
        # see them in the EventLog).  We already verified participation above.
        from sqlalchemy import or_  # noqa: PLC0415

        query = db.query(ActivityLog).filter(
            or_(
                ActivityLog.thread_id == thread_id,
                ActivityLog.owner_id == owner_id,
            )
        )

    rows = query.order_by(ActivityLog.created_at.desc()).limit(limit).all()

    return [
        {
            "id": str(row.id),
            "event_type": row.event_type,
            "owner_id": row.owner_id,
            "thread_id": str(row.thread_id) if row.thread_id else None,
            "payload": row.payload,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
