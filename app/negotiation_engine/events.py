"""Structured observability events for the negotiation engine.

Every call to log_event() emits a JSON line to stdout via structlog.
When a SQLAlchemy Session is supplied via the `db` keyword argument,
the event is also persisted to the `activity_log` table so it is
queryable by the frontend EventLog component.

Callers that have a DB session (API routes, stage_log_event) should pass
`db=db`. Callers deep inside tools or privacy-gate logic (no DB access)
emit to stdout only — this is acceptable and documented in ISSUES.md.
"""

from __future__ import annotations

import logging
import sys
import uuid
from datetime import date, datetime, time, timezone
from enum import Enum
from typing import TYPE_CHECKING, Any

import structlog
from structlog.contextvars import get_contextvars

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logging.basicConfig(format="%(message)s", stream=sys.stdout, level=logging.DEBUG)
structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.add_log_level,
        structlog.processors.JSONRenderer(),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(logging.DEBUG),
    logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
    cache_logger_on_first_use=True,
)

# Shared structured logger used by tool/pipeline/event code paths.
_logger = structlog.get_logger("negotiation_engine")

# Canonical event catalogue for the required observability events.
REQUIRED_EVENT_TYPES: tuple[str, ...] = (
    "profile_created",
    "profile_updated",
    "extraction_completed",
    "profile_confirmed",
    "listing_created",
    "search_run",
    "thread_created",
    "negotiation_round_started",
    "tool_called",
    "seeker_message_generated",
    "match_message_generated",
    "terms_extracted",
    "alignment_scored",
    "state_transitioned",
    "privacy_gate_event",
    "negotiation_round_completed",
    "thread_connected",
    "thread_declined",
    "thread_incompatible",
    "thread_advance_failed",
    "match_generate_retry_exhausted",
    "contact_revealed",
    "term_extraction_failed",
    "round_adjudicated",
)


def _make_json_safe(value: Any) -> Any:
    """Recursively normalize event payload values into JSON-safe primitives.

    Search results and pipeline metadata can contain UUIDs, datetimes, enums,
    and array-like objects pulled from ORM rows or tool outputs. The same
    payload is written into JSONB and broadcast over WebSockets, so we coerce
    it once at the logging boundary before any persistence or fan-out happens.
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value

    if isinstance(value, uuid.UUID):
        return str(value)

    if isinstance(value, (datetime, date, time)):
        return value.isoformat()

    if isinstance(value, Enum):
        return value.value

    if isinstance(value, dict):
        return {str(key): _make_json_safe(nested_value) for key, nested_value in value.items()}

    if isinstance(value, (list, tuple, set)):
        return [_make_json_safe(item) for item in value]

    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        return _make_json_safe(tolist())

    item = getattr(value, "item", None)
    if callable(item):
        try:
            return _make_json_safe(item())
        except Exception:  # noqa: BLE001
            pass

    return str(value)


def log_event(
    event_type: str,
    payload: dict[str, Any],
    *,
    db: "Session | None" = None,
    level: str = "info",
) -> None:
    """Log a single structured event to stdout as JSON.

    Every event is normalized to include:
      - event_type
      - created_at (UTC ISO-8601 timestamp)
      - owner_id (or "system" fallback when user ownership is not available)

    When `db` is provided the event is also persisted to `activity_log`.
    DB failures are swallowed after logging to avoid breaking the calling
    operation — observability must never crash the main flow.
    """
    context_payload = get_contextvars()
    normalized = {**context_payload, **dict(payload)}
    normalized.setdefault("created_at", datetime.now(timezone.utc).isoformat())
    normalized.setdefault("owner_id", "system")
    normalized.setdefault("event_type", event_type)
    normalized.setdefault("level", level)
    normalized = _make_json_safe(normalized)

    log_method = getattr(_logger, str(level).lower(), _logger.info)
    log_method(event_type, **normalized)

    if db is not None:
        _persist_to_db(db, event_type, normalized, level=level)

    # Forward to WebSocket subscribers after DB persistence so the client
    # never sees an event before it is committed. Debug and system events
    # are suppressed at the websocket boundary.
    #
    # The event is wrapped to match the REST GET /negotiation/events shape:
    #   { id, event_type, owner_id, thread_id, created_at, payload: {...} }
    # Publishing the flat `normalized` dict directly caused the frontend to
    # misread payload fields (e.g. payload.role, payload.to_state,
    # payload.listing_id) as undefined, breaking tracker context updates.
    _owner = str(normalized.get("owner_id", "system"))
    _level = str(normalized.get("level", "info")).lower()
    if _owner != "system" and _level not in {"debug"}:
        try:
            from app.ws.event_bus import publish_sync  # noqa: PLC0415
            ws_event = {
                "id": str(uuid.uuid4()),
                "event_type": event_type,
                "owner_id": _owner,
                "thread_id": normalized.get("thread_id"),
                "created_at": normalized.get("created_at"),
                "payload": normalized,
            }
            publish_sync(_owner, ws_event)
        except Exception:  # noqa: BLE001
            # Observability must never crash the main operation.
            pass


def _coerce_uuid(raw_value: Any) -> uuid.UUID | None:
    if raw_value in {None, ""}:
        return None
    try:
        return uuid.UUID(str(raw_value))
    except (ValueError, TypeError, AttributeError):
        return None


def _persist_to_db(db: "Session", event_type: str, payload: dict[str, Any], *, level: str = "info") -> None:
    """Insert one row into activity_log.  Never raises — failures are swallowed."""
    try:
        # Import here to avoid circular imports at module load time.
        from app.db.models import ActivityLog  # noqa: PLC0415

        thread_id = _coerce_uuid(payload.get("thread_id"))
        profile_id = _coerce_uuid(payload.get("profile_id"))
        search_id = _coerce_uuid(payload.get("search_id"))
        listing_id = _coerce_uuid(payload.get("listing_id"))

        row = ActivityLog(
            id=uuid.uuid4(),
            event_type=event_type,
            owner_id=str(payload.get("owner_id", "system")),
            trace_id=str(payload.get("trace_id")) if payload.get("trace_id") else None,
            profile_id=profile_id,
            search_id=search_id,
            listing_id=listing_id,
            thread_id=thread_id,
            latency_ms=payload.get("latency_ms"),
            level=str(payload.get("level") or level or "info"),
            payload=payload,
        )
        # Keep observability writes isolated so schema drift or insert failures
        # cannot poison the caller's main request transaction.
        with db.begin_nested():
            db.add(row)
            db.flush()
    except Exception as exc:  # noqa: BLE001
        # Observability must never crash the main operation.
        _logger.warning(
            "activity_log_persist_failed",
            event_type=event_type,
            error=str(exc),
        )
