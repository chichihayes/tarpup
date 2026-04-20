"""Manager-specific structured event logging.

Wraps the negotiation engine's log_event() with manager context fields
(manager_run_id, mandate_id, clone_id) so manager events are queryable
alongside negotiation events in the activity_log table.

Canonical manager event types
-------------------------------
manager_run_started        — A new ManagerRun has been created and is starting.
availability_checked       — check_availability() was called for a candidate.
clone_dispatched           — A CloneRun has been created and sent to negotiate.
clone_completed            — A CloneRun reached a terminal state with an outcome.
clone_failed               — A CloneRun failed unexpectedly (error, timeout, etc.).
debruyne_called            — The De Bruyne translation agent was invoked.
debruyne_answered          — The De Bruyne agent returned its structured output.
ozil_called                — The Ozil translation agent was invoked.
ozil_answered              — The Ozil agent returned its structured output.
aggregation_complete       — All clone outcomes have been aggregated into a result.
manager_run_completed      — The ManagerRun has reached a terminal state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.negotiation_engine.events import log_event

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def log_manager_event(
    event_type: str,
    payload: dict[str, Any],
    *,
    owner_id: str = "system",
    manager_run_id: Any = None,
    mandate_id: Any = None,
    clone_id: Any = None,
    thread_id: Any = None,
    db: "Session | None" = None,
    level: str = "info",
) -> None:
    """Log a manager-scoped structured event to stdout and optionally to activity_log.

    Enriches the payload with manager-specific context fields before forwarding
    to the shared log_event() function. All ID fields are coerced to strings so
    UUID objects from ORM rows do not break JSON serialisation.

    Args:
        event_type:     One of the canonical manager event types above.
        payload:        Caller-supplied event data dict.
        owner_id:       UUID string of the user who owns this manager run.
        manager_run_id: UUID of the active ManagerRun, if applicable.
        mandate_id:     UUID of the ManagerMandate driving this run.
        clone_id:       UUID of the CloneRun, if this event is clone-scoped.
        thread_id:      UUID of the ConnectionThread, if applicable.
        db:             SQLAlchemy session — event is persisted when provided.
        level:          Log level string (info / debug / warning / error).
    """
    payload_with_context: dict[str, Any] = {
        **payload,
        "owner_id": str(owner_id),
        "manager_run_id": str(manager_run_id) if manager_run_id is not None else None,
        "mandate_id": str(mandate_id) if mandate_id is not None else None,
        "clone_id": str(clone_id) if clone_id is not None else None,
    }

    log_event(
        event_type,
        payload_with_context,
        db=db,
        level=level,
    )
