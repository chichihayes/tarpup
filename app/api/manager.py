"""Manager-clone API routes.

Exposes the manager agent system over HTTP.
Jordan's frontend calls these endpoints to brief the manager,
check run status, reply to translator questions, and confirm connections.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Generator
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.base import SessionLocal
from app.db.models import (
    CloneRun,
    ConnectionMessage,
    ConnectionThread,
    ManagerMandate,
    ManagerRun,
)
from app.manager_agent.clone_runner import resume_clone
from app.manager_agent.debruyne import receive_jordan_answer
from app.manager_agent.events import log_manager_event
from app.manager_agent.mandate_builder import build_mandate
from app.manager_agent.manager_agent import run_manager
from app.manager_agent.models import (
    AggregatedResult,
    DelegationLevel,
    NegotiationMandate,
)
from app.manager_agent.ozil import receive_match_answer
from app.middleware.auth import get_owner_id

router = APIRouter(tags=["manager"])


# ---------------------------------------------------------------------------
# DB dependency
# ---------------------------------------------------------------------------

def get_db() -> Generator[Session, None, None]:
    if SessionLocal is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="DATABASE_URL not configured",
        )
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------

class BriefRequest(BaseModel):
    profile_id: str
    search_results: list[dict]
    user_goal: str | None = None
    autonomy: str = "supervised"
    max_outreach_count: int = 3


class ReplyRequest(BaseModel):
    thread_id: str
    answer_text: str


class ConfirmRequest(BaseModel):
    thread_ids: list[str]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_gap_field(thread: ConnectionThread, db: Session) -> str:
    last = (
        db.query(ConnectionMessage)
        .filter(
            ConnectionMessage.thread_id == thread.id,
            ConnectionMessage.message_type == "translation_outbound",
        )
        .order_by(ConnectionMessage.created_at.desc())
        .first()
    )
    if last and last.structured_terms:
        return last.structured_terms.get("gap_field", "general")
    return "general"


def _build_mandate_from_row(mandate_row: ManagerMandate) -> NegotiationMandate:
    return NegotiationMandate(
        id=str(mandate_row.id),
        owner_id=str(mandate_row.owner_id),
        interest_profile_id=str(mandate_row.interest_profile_id),
        user_goal=mandate_row.user_goal,
        non_negotiables=mandate_row.non_negotiables or [],
        soft_preferences=mandate_row.soft_preferences or [],
        flexibility_ranges=mandate_row.flexibility_ranges or {},
        delegation_level=DelegationLevel.DELEGATED_NEGOTIATOR,
        max_outreach_count=mandate_row.max_outreach_count or 3,
        autonomy=mandate_row.autonomy or "supervised",
        stop_conditions=mandate_row.stop_conditions or [],
        privacy_rules=mandate_row.privacy_rules or {},
        created_at=mandate_row.created_at,
    )


# ---------------------------------------------------------------------------
# ENDPOINT 1 — POST /brief
# ---------------------------------------------------------------------------

@router.post("/brief")
def brief(
    body: BriefRequest,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Jordan triggers the manager after search."""
    try:
        mandate = build_mandate(
            owner_id=owner_id,
            profile_id=body.profile_id,
            db=db,
            autonomy=body.autonomy,
            max_outreach_count=body.max_outreach_count,
        )
    except ValueError as exc:
        msg = str(exc).lower()
        if "not found" in msg:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Pre-create the ManagerRun row synchronously so we can return run_id immediately.
    from app.manager_agent.availability import mark_busy as _mark_busy

    manager_run_id = str(uuid.uuid4())
    _mark_busy(owner_id, manager_run_id, len(body.search_results), db)
    manager_run = ManagerRun(
        id=manager_run_id,
        owner_id=owner_id,
        mandate_id=mandate.id,
        status="running",
        candidate_count=len(body.search_results),
        started_at=datetime.now(timezone.utc),
    )
    db.add(manager_run)
    db.commit()

    # Extract all primitive values before the thread starts.
    # The mandate ORM object is bound to this request's db session — once
    # the request returns FastAPI closes that session and the object becomes
    # detached. The background thread must reload it from its own session.
    mandate_id_str = str(mandate.id)
    owner_id_str = str(owner_id)
    search_results_copy = list(body.search_results)
    manager_run_id_str = str(manager_run_id)

    def _run_in_background() -> None:
        bg_db = SessionLocal()
        try:
            mandate_row = bg_db.query(ManagerMandate).filter(
                ManagerMandate.id == mandate_id_str
            ).first()
            if mandate_row is None:
                print(f"[BG] mandate not found: {mandate_id_str}")
                return
            fresh_mandate = _build_mandate_from_row(mandate_row)
            run_manager(
                mandate=fresh_mandate,
                search_results=search_results_copy,
                seeker_id=owner_id_str,
                db=bg_db,
                manager_run_id=manager_run_id_str,
            )
        except Exception as exc:
            import traceback
            print(f"[BG ERROR] {exc}")
            traceback.print_exc()
        finally:
            bg_db.close()

    bg_thread = threading.Thread(target=_run_in_background, daemon=True)
    bg_thread.start()

    return {
        "run_id": manager_run_id,
        "status": "running",
        "candidate_count": len(body.search_results),
        "mandate_id": str(mandate.id),
    }


# ---------------------------------------------------------------------------
# ENDPOINT 2 — GET /runs/{run_id}
# ---------------------------------------------------------------------------

@router.get("/runs/{run_id}")
def get_run(
    run_id: str,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Check status of one manager run."""
    run = (
        db.query(ManagerRun)
        .filter(ManagerRun.id == run_id, ManagerRun.owner_id == owner_id)
        .first()
    )
    if not run:
        raise HTTPException(status_code=404, detail="Manager run not found")

    rec = run.recommendation or {}
    return {
        "run_id": str(run.id),
        "owner_id": str(run.owner_id),
        "mandate_id": str(run.mandate_id),
        "status": run.status,
        "candidate_count": run.candidate_count,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "recommendation": {
            "recommendation_type": rec.get("recommendation_type"),
            "explanation": rec.get("explanation"),
            "winner": rec.get("winner"),
            "shortlist": rec.get("shortlist", []),
            "shortlist_count": len(rec.get("shortlist", [])),
            "skipped_count": rec.get("skipped_count", 0),
        },
    }


# ---------------------------------------------------------------------------
# ENDPOINT 3 — GET /runs/{run_id}/clones
# ---------------------------------------------------------------------------

@router.get("/runs/{run_id}/clones")
def get_run_clones(
    run_id: str,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Check status of all clones in a run."""
    run = (
        db.query(ManagerRun)
        .filter(ManagerRun.id == run_id, ManagerRun.owner_id == owner_id)
        .first()
    )
    if not run:
        raise HTTPException(status_code=404, detail="Manager run not found")

    clones = (
        db.query(CloneRun)
        .filter(CloneRun.manager_run_id == run_id)
        .all()
    )

    result = []
    for c in clones:
        outcome = c.outcome or {}
        result.append({
            "clone_id": str(c.id),
            "candidate_listing_id": str(c.candidate_listing_id),
            "thread_id": str(c.thread_id) if c.thread_id else None,
            "clone_role": c.clone_role,
            "status": c.status,
            "outcome": {
                "status": outcome.get("status"),
                "score": outcome.get("score"),
            },
            "token_cost": outcome.get("token_cost"),
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "completed_at": c.completed_at.isoformat() if c.completed_at else None,
        })
    return result


# ---------------------------------------------------------------------------
# ENDPOINT 4 — POST /reply
# ---------------------------------------------------------------------------

@router.post("/reply")
def reply(
    body: ReplyRequest,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Jordan or match user answers a De Bruyne / Özil question."""

    # STEP 1 — Load thread
    thread = (
        db.query(ConnectionThread)
        .filter(ConnectionThread.id == body.thread_id)
        .first()
    )
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found")

    # STEP 2 — Verify thread is paused
    awaiting_states = {"awaiting_seeker_human_input", "awaiting_match_human_input"}
    if thread.state not in awaiting_states:
        raise HTTPException(
            status_code=422,
            detail=f"Thread is not awaiting human input. Current state: {thread.state}",
        )

    # STEP 3 — Verify caller owns this thread side
    if thread.state == "awaiting_seeker_human_input":
        expected_owner = thread.seeker_id
    else:
        expected_owner = thread.match_id

    if str(expected_owner) != str(owner_id):
        raise HTTPException(
            status_code=403,
            detail="You are not the expected respondent for this thread",
        )

    # STEP 4 — Load mandate via clone_run
    clone_run = (
        db.query(CloneRun)
        .filter(CloneRun.thread_id == body.thread_id)
        .first()
    )
    if not clone_run:
        raise HTTPException(status_code=404, detail="Clone run not found for thread")

    mandate_row = (
        db.query(ManagerMandate)
        .filter(ManagerMandate.id == clone_run.mandate_id)
        .first()
    )
    if not mandate_row:
        raise HTTPException(status_code=404, detail="Mandate not found")

    gap_field = _get_gap_field(thread, db)

    # STEP 5 — Route to correct translator
    if thread.state == "awaiting_seeker_human_input":
        structured = receive_jordan_answer(
            answer_text=body.answer_text,
            gap_field=gap_field,
            mandate_id=str(clone_run.mandate_id),
            thread_id=str(body.thread_id),
            owner_id=str(owner_id),
            db=db,
        )
    else:
        structured = receive_match_answer(
            answer_text=body.answer_text,
            gap_field=gap_field,
            listing_id=str(thread.listing_id),
            thread_id=str(body.thread_id),
            match_owner_id=str(owner_id),
            mandate_id=str(clone_run.mandate_id),
            db=db,
        )

    # STEP 6 — Resume clone in background
    mandate_obj = _build_mandate_from_row(mandate_row)

    def _resume_in_background() -> None:
        bg_db = SessionLocal()
        try:
            resume_clone(
                thread_id=str(body.thread_id),
                mandate=mandate_obj,
                db=bg_db,
            )
        finally:
            bg_db.close()

    bg_thread = threading.Thread(target=_resume_in_background, daemon=True)
    bg_thread.start()

    return {
        "thread_id": str(body.thread_id),
        "answer_received": True,
        "structured": structured,
        "resuming": True,
        "message": "Answer received. Negotiation resuming.",
    }


# ---------------------------------------------------------------------------
# ENDPOINT 5 — POST /availability/reset
# ---------------------------------------------------------------------------

@router.post("/availability/reset")
def reset_availability(
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
):
    from app.manager_agent.availability import mark_available
    from app.db.models import CloneRun, ConnectionThread, InterestProfile, ManagerAvailability

    db.rollback()

    # Reset ALL users who are busy or in cooldown — not just thread-linked ones.
    # Zombie runs from crashed sessions leave candidates locked indefinitely;
    # this ensures every test run starts from a fully clean availability state.
    locked_rows = db.query(ManagerAvailability).filter(
        ManagerAvailability.status.in_(["busy", "cooldown"])
    ).all()
    freed_count = 0
    for row in locked_rows:
        mark_available(str(row.owner_id), db)
        freed_count += 1

    profile = db.query(InterestProfile).filter(
        InterestProfile.owner_id == owner_id,
        InterestProfile.is_active == True,
    ).first()

    try:
        if profile:
            all_threads = db.query(ConnectionThread).filter(
                ConnectionThread.interest_profile_id == profile.id,
            ).all()
            thread_ids = [t.id for t in all_threads]

            if thread_ids:
                db.query(CloneRun).filter(
                    CloneRun.thread_id.in_(thread_ids)
                ).delete(synchronize_session=False)

                db.query(ConnectionThread).filter(
                    ConnectionThread.id.in_(thread_ids)
                ).delete(synchronize_session=False)

                db.commit()
    except Exception:
        db.rollback()

    return {"reset": True, "owner_id": str(owner_id), "freed_count": freed_count}


# ---------------------------------------------------------------------------
# ENDPOINT 6 — POST /confirm
# ---------------------------------------------------------------------------

@router.post("/confirm")
def confirm(
    body: ConfirmRequest,
    owner_id: str = Depends(get_owner_id),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Jordan confirms which connections he wants."""
    confirmed: list[str] = []
    failed: list[dict[str, str]] = []

    for thread_id in body.thread_ids:
        thread = (
            db.query(ConnectionThread)
            .filter(
                ConnectionThread.id == thread_id,
                ConnectionThread.seeker_id == owner_id,
            )
            .first()
        )
        if not thread:
            failed.append({"thread_id": thread_id, "reason": "Thread not found or wrong owner"})
            continue

        if thread.state != "agreed":
            failed.append({
                "thread_id": thread_id,
                "reason": f"Thread is not in agreed state. Current state: {thread.state}",
            })
            continue

        thread.state = "connected"
        thread.connected_at = datetime.now(timezone.utc)
        db.add(thread)

        log_manager_event(
            "thread_connected",
            {
                "thread_id": thread_id,
                "match_id": str(thread.match_id),
            },
            owner_id=str(owner_id),
            thread_id=thread_id,
            db=db,
        )
        confirmed.append(thread_id)

    db.commit()

    count = len(confirmed)
    return {
        "confirmed": confirmed,
        "failed": failed,
        "message": f"{count} connection(s) confirmed.",
    }
