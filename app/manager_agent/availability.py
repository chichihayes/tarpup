"""Manager availability — reads and writes the manager_availability table.

Provides four functions that control whether a user's manager agent can
accept a new run. All database interaction is isolated here; no other
manager-agent module touches manager_availability directly.

State transitions:
    available  -> busy      (mark_busy — run starts)
    busy       -> cooldown  (mark_cooldown — run ends)
    cooldown   -> available (mark_available — cooldown expires or force-reset)
    any        -> offline   (set manually to pause all activity for a user)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.db.models import ManagerAvailability
from app.manager_agent.models import AvailabilityDecision, AvailabilityStatus


def check_availability(owner_id: str, db: Session) -> AvailabilityDecision:
    """Return whether the manager for owner_id can accept a new run right now.

    Creates the availability row with status=available if it does not exist yet.
    Automatically clears expired cooldowns before returning.
    """
    row = db.query(ManagerAvailability).filter(
        ManagerAvailability.owner_id == owner_id
    ).first()

    # First time this user's manager is checked — bootstrap an available row.
    if row is None:
        row = ManagerAvailability(
            owner_id=owner_id,
            status=AvailabilityStatus.AVAILABLE,
            active_clone_count=0,
        )
        db.add(row)
        db.commit()
        db.refresh(row)

    status = AvailabilityStatus(row.status)

    if status == AvailabilityStatus.AVAILABLE:
        return AvailabilityDecision(
            candidate_id=str(owner_id),
            proceed=True,
            reason="available",
        )

    if status == AvailabilityStatus.BUSY:
        # Auto-clear if busy for more than 30 minutes — guards against crashed runs
        # that never called mark_available / mark_cooldown.
        updated_at = row.updated_at
        if updated_at is not None:
            if updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) >= updated_at + timedelta(minutes=30):
                mark_available(str(owner_id), db)
                return AvailabilityDecision(
                    candidate_id=str(owner_id),
                    proceed=True,
                    reason="busy timeout expired",
                )
        return AvailabilityDecision(
            candidate_id=str(owner_id),
            proceed=False,
            reason="manager currently busy with another run",
        )

    if status == AvailabilityStatus.COOLDOWN:
        now = datetime.now(timezone.utc)
        cooldown_until = row.cooldown_until

        # Normalise naive datetimes from the DB to UTC-aware for comparison.
        if cooldown_until is not None and cooldown_until.tzinfo is None:
            cooldown_until = cooldown_until.replace(tzinfo=timezone.utc)

        if cooldown_until is None or now >= cooldown_until:
            # Cooldown has passed — reset to available and allow the run.
            mark_available(str(owner_id), db)
            return AvailabilityDecision(
                candidate_id=str(owner_id),
                proceed=True,
                reason="cooldown expired",
            )
        return AvailabilityDecision(
            candidate_id=str(owner_id),
            proceed=False,
            reason="manager in cooldown",
            retry_after=cooldown_until,
        )

    if status == AvailabilityStatus.OFFLINE:
        return AvailabilityDecision(
            candidate_id=str(owner_id),
            proceed=False,
            reason="manager offline",
        )

    # Unknown status — treat as unavailable to be safe.
    return AvailabilityDecision(
        candidate_id=str(owner_id),
        proceed=False,
        reason=f"unknown availability status: {row.status}",
    )


def mark_busy(owner_id: str, run_id: str, clone_count: int, db: Session) -> None:
    """Transition the manager to BUSY, recording the active run and clone count.

    Creates the row if it does not yet exist.
    """
    row = db.query(ManagerAvailability).filter(
        ManagerAvailability.owner_id == owner_id
    ).first()

    if row is None:
        row = ManagerAvailability(owner_id=owner_id)
        db.add(row)

    row.status = AvailabilityStatus.BUSY
    row.current_run_id = run_id
    row.active_clone_count = clone_count
    row.updated_at = datetime.now(timezone.utc)
    db.commit()


def mark_cooldown(owner_id: str, db: Session, cooldown_minutes: int = 30) -> None:
    """Transition the manager to COOLDOWN for cooldown_minutes after a run ends.

    Creates the row if it does not yet exist.
    """
    row = db.query(ManagerAvailability).filter(
        ManagerAvailability.owner_id == owner_id
    ).first()

    if row is None:
        row = ManagerAvailability(owner_id=owner_id)
        db.add(row)

    now = datetime.now(timezone.utc)
    row.status = AvailabilityStatus.COOLDOWN
    row.current_run_id = None
    row.active_clone_count = 0
    row.cooldown_until = now + timedelta(minutes=cooldown_minutes)
    row.updated_at = now
    db.commit()


def mark_available(owner_id: str, db: Session) -> None:
    """Reset the manager to AVAILABLE, clearing all run and cooldown state.

    Creates the row if it does not yet exist.
    """
    row = db.query(ManagerAvailability).filter(
        ManagerAvailability.owner_id == owner_id
    ).first()

    if row is None:
        row = ManagerAvailability(owner_id=owner_id)
        db.add(row)

    row.status = AvailabilityStatus.AVAILABLE
    row.current_run_id = None
    row.active_clone_count = 0
    row.cooldown_until = None
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
