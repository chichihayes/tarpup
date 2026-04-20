"""Clone runner for the manager-clone system.

The clone runner dispatches one clone per candidate listing.
It checks match availability, creates the ConnectionThread and CloneRun rows,
runs the negotiation slot, and returns a CloneOutcome.

The NEGOTIATION ENGINE SLOT in _run_loop is currently a stub.
Replace it with run_negotiation_round(context) when Pipeline B is ready.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.db.models import (
    ActivityListing,
    CloneRun,
    ConnectionThread,
    InterestProfile,
)
from app.manager_agent.availability import mark_available
from app.manager_agent.events import log_manager_event
from app.manager_agent.models import (
    CloneLifecycleState,
    CloneOutcome,
    NegotiationMandate,
)
from app.negotiation_engine.models import ConnectionState


def _run_loop(
    mandate: NegotiationMandate,
    thread: ConnectionThread,
    listing: ActivityListing,
    profile: InterestProfile,
    clone_run: CloneRun,
    db: Session,
    candidate_search_score: float = 0.75,
) -> CloneOutcome:
    """Run the negotiation for one clone pair and return a CloneOutcome.

    The NEGOTIATION ENGINE SLOT below is currently a stub.
    Plug in run_negotiation_round(context) when Pipeline B is ready.
    """
    fake_score = candidate_search_score or 0.75

    # ══════════════════════════════════════════════════════════
    # NEGOTIATION ENGINE SLOT
    # Replace this stub with:
    #   result = run_negotiation_round(context)
    # when Pipeline B is ready to plug in
    # ══════════════════════════════════════════════════════════

    print(
        f"[STUB INPUT] listing={str(listing.id)[:8]} "
        f"activity={listing.activity} "
        f"location={listing.location} "
        f"score={fake_score:.2f}"
    )

    if fake_score >= 0.60:
        thread.state = "agreed"
        thread.alignment_score = fake_score
        thread.agreed_terms = {
            "activity": listing.activity,
            "location": listing.location,
            "availability": listing.availability,
            "note": "stub — negotiation pending",
        }
        outcome_status = "AGREED"
    else:
        thread.state = "incompatible"
        thread.alignment_score = fake_score
        outcome_status = "INCOMPATIBLE"

    print(
        f"[STUB OUTPUT] status={outcome_status} "
        f"score={fake_score:.2f} "
        f"thread={str(thread.id)[:8]}"
    )

    db.add(thread)

    clone_run.status = CloneLifecycleState.COMPLETED.value
    clone_run.outcome = {
        "status": outcome_status,
        "score": fake_score,
        "candidate_listing_id": str(listing.id),
        "rounds": 0,
    }
    clone_run.completed_at = datetime.now(timezone.utc)
    db.add(clone_run)
    db.commit()

    log_manager_event(
        "clone_completed",
        {
            "status": outcome_status,
            "score": fake_score,
            "rounds": 0,
            "listing_id": str(listing.id),
            "thread_id": str(thread.id),
        },
        owner_id=str(profile.owner_id),
        mandate_id=str(mandate.id),
        clone_id=clone_run.id,
        thread_id=str(thread.id),
        db=db,
    )

    # ══════════════════════════════════════════════════════════
    # END NEGOTIATION ENGINE SLOT
    # ══════════════════════════════════════════════════════════

    return CloneOutcome(
        candidate_listing_id=str(listing.id),
        candidate_owner_id=str(listing.owner_id),
        status=outcome_status,
        score=fake_score,
        proposed_terms=thread.agreed_terms or {},
        confidence_score=fake_score,
        open_questions=[],
        risk_flags=[],
        transcript_summary=f"Stub. Score={fake_score:.2f}. State={thread.state}.",
        rounds_completed=0,
        human_inputs_seeker=0,
        human_inputs_match=0,
        token_cost=0,
    )


def start_clone(
    mandate: NegotiationMandate,
    listing_id: str,
    manager_run_id: str,
    seeker_profile_id: str,
    seeker_id: str,
    db: Session,
    candidate_search_score: float = 0.75,
) -> CloneOutcome:
    """Dispatch a new clone to negotiate with a candidate listing.

    Creates a ConnectionThread and CloneRun, checks match availability,
    then enters the negotiation slot.

    Args:
        mandate:                The active NegotiationMandate.
        listing_id:             UUID string of the candidate's ActivityListing.
        manager_run_id:         UUID string of the parent ManagerRun.
        seeker_profile_id:      UUID string of the seeker's InterestProfile.
        seeker_id:              UUID string of the seeker user (Jordan).
        db:                     Active SQLAlchemy session.
        candidate_search_score: Alignment score from the search result.

    Returns:
        CloneOutcome describing the negotiation result.

    Raises:
        ValueError: If the listing or profile cannot be found.
    """
    # STEP 1 — Load listing
    listing = db.query(ActivityListing).filter(ActivityListing.id == listing_id).first()
    if listing is None:
        raise ValueError(f"Listing {listing_id} not found")

    # STEP 2 — Load seeker profile
    profile = db.query(InterestProfile).filter(
        InterestProfile.id == seeker_profile_id
    ).first()
    if profile is None:
        raise ValueError(f"Profile {seeker_profile_id} not found")

    # STEP 2b — Check match availability
    from app.manager_agent.availability import check_availability, mark_busy

    print(f"  [CLONE] checking availability for match owner={str(listing.owner_id)[:8]} (listing={listing_id[:8]})")
    match_avail = check_availability(str(listing.owner_id), db)
    if not match_avail.proceed:
        print(f"  [CLONE] ✗ match owner={str(listing.owner_id)[:8]} UNAVAILABLE — {match_avail.reason} → SKIPPED")
        log_manager_event(
            "clone_skipped",
            {
                "reason": "match_manager_busy",
                "listing_id": str(listing_id),
            },
            owner_id=str(seeker_id),
            manager_run_id=manager_run_id,
            db=db,
        )
        return CloneOutcome(
            candidate_listing_id=str(listing.id),
            candidate_owner_id=str(listing.owner_id),
            status="SKIPPED",
            score=0.0,
            proposed_terms={},
            confidence_score=0.0,
            open_questions=[],
            risk_flags=[],
            transcript_summary="Skipped: match manager busy",
            rounds_completed=0,
            human_inputs_seeker=0,
            human_inputs_match=0,
            token_cost=0,
            deferred_reason="match manager busy",
        )

    print(f"  [CLONE] ✓ match owner={str(listing.owner_id)[:8]} AVAILABLE — marking busy")
    mark_busy(
        owner_id=str(listing.owner_id),
        run_id=manager_run_id,
        clone_count=1,
        db=db,
    )

    # STEP 3 — Create connection thread
    # If a thread already exists for this profile+listing pair, handle it:
    #   - connected/agreed → skip, Jordan already has a relationship here
    #   - anything else → clear it (delete child clone_runs first, then thread)
    existing = db.query(ConnectionThread).filter(
        ConnectionThread.interest_profile_id == seeker_profile_id,
        ConnectionThread.listing_id == listing_id,
    ).first()
    if existing:
        if existing.state in ("connected", "agreed"):
            print(
                f"  [CLONE] listing={listing_id[:8]} already {existing.state} "
                f"with this candidate — skipping"
            )
            mark_available(str(listing.owner_id), db)
            return CloneOutcome(
                candidate_listing_id=str(listing.id),
                candidate_owner_id=str(listing.owner_id),
                status="SKIPPED",
                score=0.0,
                proposed_terms={},
                confidence_score=0.0,
                open_questions=[],
                risk_flags=[],
                transcript_summary=f"Skipped: already {existing.state} with this candidate",
                rounds_completed=0,
                human_inputs_seeker=0,
                human_inputs_match=0,
                token_cost=0,
                deferred_reason=f"already {existing.state}",
            )
        # Non-terminal thread — delete clone_runs child rows first, then thread
        db.query(CloneRun).filter(CloneRun.thread_id == existing.id).delete(
            synchronize_session=False
        )
        db.query(ConnectionThread).filter(
            ConnectionThread.id == existing.id
        ).delete(synchronize_session=False)
        db.commit()

    thread = ConnectionThread(
        seeker_id=seeker_id,
        match_id=listing.owner_id,
        interest_profile_id=seeker_profile_id,
        listing_id=listing_id,
        clone_id=None,
        mandate_id=mandate.id,
        manager_run_id=manager_run_id,
        state=ConnectionState.open.value,
        max_rounds=3,
        current_round=0,
        alignment_score=None,
    )
    db.add(thread)
    db.flush()

    # STEP 4 — Create clone_run row
    clone_run = CloneRun(
        manager_run_id=manager_run_id,
        mandate_id=mandate.id,
        candidate_listing_id=listing_id,
        thread_id=thread.id,
        clone_role="seeker",
        status=CloneLifecycleState.RUNNING.value,
        outcome=None,
        token_cost=0,
    )
    db.add(clone_run)
    db.commit()

    thread.clone_id = clone_run.id
    db.add(thread)
    db.commit()

    print(
        f"  [CLONE] thread created  thread={str(thread.id)[:8]}  "
        f"clone={str(clone_run.id)[:8]}  listing={listing_id[:8]}  "
        f"activity={listing.activity}  location={listing.location}"
    )

    # STEP 5 — Log clone dispatched
    log_manager_event(
        "clone_dispatched",
        {
            "listing_id": str(listing_id),
            "listing_activity": listing.activity,
            "listing_location": listing.location,
            "thread_id": str(thread.id),
        },
        owner_id=str(seeker_id),
        manager_run_id=manager_run_id,
        mandate_id=mandate.id,
        clone_id=clone_run.id,
        db=db,
    )

    # STEP 6 — Run negotiation slot
    # mark_available is guaranteed here regardless of how _run_loop exits,
    # so the negotiation engine never needs to manage candidate availability.
    try:
        return _run_loop(
            mandate=mandate,
            thread=thread,
            listing=listing,
            profile=profile,
            clone_run=clone_run,
            db=db,
            candidate_search_score=candidate_search_score,
        )
    finally:
        mark_available(str(listing.owner_id), db)


def resume_clone(
    thread_id: str,
    mandate: NegotiationMandate,
    db: Session,
) -> CloneOutcome:
    """Resume a paused clone after Jordan or the match user has answered.

    Args:
        thread_id: UUID string of the ConnectionThread to resume.
        mandate:   The active NegotiationMandate.
        db:        Active SQLAlchemy session.

    Returns:
        CloneOutcome describing the negotiation result.

    Raises:
        ValueError: If the thread cannot be found.
    """
    thread = db.query(ConnectionThread).filter(
        ConnectionThread.id == thread_id
    ).first()
    if thread is None:
        raise ValueError(f"Thread {thread_id} not found")

    listing = db.query(ActivityListing).filter(
        ActivityListing.id == thread.listing_id
    ).first()

    profile = db.query(InterestProfile).filter(
        InterestProfile.id == thread.interest_profile_id
    ).first()

    clone_run = db.query(CloneRun).filter(CloneRun.thread_id == thread_id).first()

    return _run_loop(
        mandate=mandate,
        thread=thread,
        listing=listing,
        profile=profile,
        clone_run=clone_run,
        db=db,
        candidate_search_score=float(thread.alignment_score or 0.75),
    )
