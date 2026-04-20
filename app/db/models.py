"""SQLAlchemy ORM models for the Tarpspace negotiation engine and manager-clone tables.

These models inherit from app.db.base.Base and mirror the live Supabase schema.
Do not add columns here that are not in the database — keep them in sync.

Column types use server-side defaults where possible so that reads reflect
DB-generated values without requiring an explicit flush.
"""

import uuid
from datetime import datetime
from typing import ClassVar

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.db.base import Base

# pgvector type — used for embedding columns
try:
    from pgvector.sqlalchemy import Vector
    _VECTOR_TYPE = Vector(1024)
except ImportError:
    # Fallback if pgvector not installed — column is declared as Text.
    # This should never happen in production; pgvector is a required dependency.
    from sqlalchemy import Text as _TextFallback
    _VECTOR_TYPE = _TextFallback()  # type: ignore[assignment]


class User(Base):
    """Minimal mapping for Supabase-backed public.users table.

    The users table is managed outside Alembic, but SQLAlchemy still needs it
    in metadata so foreign keys on local tables can be resolved during flush.
    """

    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(Text, nullable=True)
    display_name = Column(Text, nullable=True)
    # These transient compatibility attributes let older tests and call sites
    # construct in-memory User objects with split names even though the live
    # Supabase table only persists a single display_name field.
    first_name: ClassVar[str | None] = None
    last_name: ClassVar[str | None] = None

    @property
    def full_name(self) -> str | None:
        """Return the richest available display label for compatibility callers."""
        parts = [part.strip() for part in [self.first_name, self.last_name] if isinstance(part, str) and part.strip()]
        if parts:
            return " ".join(parts)
        return self.display_name

    def __repr__(self) -> str:
        return f"<User id={self.id}>"


class InterestProfile(Base):
    """Structured capture of who a user is looking for and what they want to do together."""

    __tablename__ = "interest_profiles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    activity = Column(Text, nullable=False)
    activity_category = Column(
        String(20),
        CheckConstraint(
            "activity_category IN ('sports','music','fitness','games','arts','education','food','tech','other')",
            name="ck_interest_profiles_activity_category",
        ),
        nullable=False,
    )
    intent = Column(
        String(30),
        CheckConstraint(
            "intent IN ('find_player','find_collaborator','find_mentor','find_student','find_friend','find_group')",
            name="ck_interest_profiles_intent",
        ),
        nullable=False,
    )
    skill_level_self = Column(
        String(20),
        CheckConstraint(
            "skill_level_self IN ('beginner','intermediate','advanced')",
            name="ck_interest_profiles_skill_level_self",
        ),
        nullable=True,
    )
    skill_level_wanted = Column(
        String(20),
        CheckConstraint(
            "skill_level_wanted IN ('beginner','intermediate','advanced','any')",
            name="ck_interest_profiles_skill_level_wanted",
        ),
        nullable=True,
    )
    group_size = Column(Integer, default=1)
    availability = Column(ARRAY(Text), nullable=False, default=list)
    location = Column(Text, nullable=True)
    location_type = Column(
        String(20),
        CheckConstraint(
            "location_type IN ('in_person','online','either')",
            name="ck_interest_profiles_location_type",
        ),
        default="in_person",
    )
    vibe = Column(
        String(20),
        CheckConstraint(
            "vibe IN ('casual','competitive','social','focused')",
            name="ck_interest_profiles_vibe",
        ),
        nullable=True,
    )
    notes = Column(Text, nullable=True)
    query_embedding = Column(_VECTOR_TYPE, nullable=True)
    query_activity_embedding = Column(_VECTOR_TYPE, nullable=True)
    autonomy_level = Column(
        String(20),
        CheckConstraint(
            "autonomy_level IN ('full','supervised','manual')",
            name="ck_interest_profiles_autonomy_level",
        ),
        nullable=False,
        default="supervised",
    )
    completeness_score = Column(Float, nullable=False, default=0.0)
    is_active = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    # Relationships
    threads = relationship("ConnectionThread", foreign_keys="ConnectionThread.interest_profile_id", back_populates="interest_profile")

    __table_args__ = (
        Index("idx_interest_profiles_owner", "owner_id"),
        Index("idx_interest_profiles_category", "activity_category"),
        Index("idx_interest_profiles_active", "is_active"),
    )

    def __repr__(self) -> str:
        return f"<InterestProfile id={self.id} activity={self.activity!r} score={self.completeness_score}>"


class ActivityListing(Base):
    """What a user publishes when open to being found for a specific activity."""

    __tablename__ = "activity_listings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    activity = Column(Text, nullable=False)
    activity_category = Column(
        String(20),
        CheckConstraint(
            "activity_category IN ('sports','music','fitness','games','arts','education','food','tech','other')",
            name="ck_activity_listings_activity_category",
        ),
        nullable=False,
    )
    skill_level = Column(
        String(20),
        CheckConstraint(
            "skill_level IN ('beginner','intermediate','advanced')",
            name="ck_activity_listings_skill_level",
        ),
        nullable=True,
    )
    availability = Column(ARRAY(Text), nullable=False, default=list)
    location = Column(Text, nullable=True)
    location_type = Column(
        String(20),
        CheckConstraint(
            "location_type IN ('in_person','online','either')",
            name="ck_activity_listings_location_type",
        ),
        default="in_person",
    )
    vibe = Column(Text, nullable=True)
    about = Column(Text, nullable=False)
    # about_embedding and activity_embedding are vector(1024) — never returned to API clients
    about_embedding = Column(_VECTOR_TYPE, nullable=True)
    activity_embedding = Column(_VECTOR_TYPE, nullable=True)
    is_open = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    # Relationships
    threads = relationship("ConnectionThread", foreign_keys="ConnectionThread.listing_id", back_populates="listing")

    __table_args__ = (
        Index("idx_activity_listings_owner", "owner_id"),
        Index("idx_activity_listings_category", "activity_category"),
        Index("idx_activity_listings_open", "is_open"),
        # IVFFlat index is defined in the migration only — SQLAlchemy does not
        # support ivfflat natively; the index exists in the DB but is not
        # reflected here to avoid re-creation conflicts.
    )

    def __repr__(self) -> str:
        return f"<ActivityListing id={self.id} activity={self.activity!r} open={self.is_open}>"


class ConnectionThread(Base):
    """The agent-to-agent alignment conversation between a seeker and a match."""

    __tablename__ = "connection_threads"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    seeker_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    match_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    interest_profile_id = Column(UUID(as_uuid=True), ForeignKey("interest_profiles.id"), nullable=False)
    listing_id = Column(UUID(as_uuid=True), ForeignKey("activity_listings.id"), nullable=False)
    state = Column(
        String(40),
        CheckConstraint(
            "state IN ('open','seeker_introducing','match_responding','aligning',"
            "'awaiting_seeker_human_input','awaiting_match_human_input',"
            "'agreed','awaiting_human_confirmation','connected','declined','incompatible','closed')",
            name="ck_connection_threads_state",
        ),
        nullable=False,
        default="open",
    )
    max_rounds = Column(Integer, nullable=False, default=3)
    current_round = Column(Integer, nullable=False, default=0)
    alignment_score = Column(Float, nullable=True)
    agreed_terms = Column(JSONB, nullable=True)
    declined_reason = Column(Text, nullable=True)
    awaiting_human_role = Column(
        String(20),
        CheckConstraint(
            "awaiting_human_role IS NULL OR awaiting_human_role IN ('seeker_human','match_human')",
            name="ck_connection_threads_awaiting_human_role",
        ),
        nullable=True,
    )
    pending_question_message_id = Column(UUID(as_uuid=True), ForeignKey("connection_messages.id"), nullable=True)
    pending_question_text = Column(Text, nullable=True)
    # Store the last round-level idempotency token so duplicate advance retries
    # can return the existing thread snapshot without re-running the pipeline.
    last_round_idempotency_key = Column(String(200), nullable=True)
    paused_at = Column(DateTime(timezone=True), nullable=True)
    pause_expires_at = Column(DateTime(timezone=True), nullable=True)
    termination_reason = Column(Text, nullable=True)
    # Manager-clone linkage — nullable so organic (non-manager) threads are unaffected
    clone_id = Column(UUID(as_uuid=True), nullable=True)
    mandate_id = Column(UUID(as_uuid=True), ForeignKey("manager_mandates.id"), nullable=True)
    manager_run_id = Column(UUID(as_uuid=True), ForeignKey("manager_runs.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    # Relationships
    interest_profile = relationship("InterestProfile", foreign_keys=[interest_profile_id], back_populates="threads")
    listing = relationship("ActivityListing", foreign_keys=[listing_id], back_populates="threads")
    messages = relationship(
        "ConnectionMessage",
        back_populates="thread",
        order_by="ConnectionMessage.created_at",
        foreign_keys="ConnectionMessage.thread_id",
    )

    __table_args__ = (
        UniqueConstraint("interest_profile_id", "listing_id", name="uq_connection_threads_profile_listing"),
        Index("idx_connection_threads_seeker", "seeker_id"),
        Index("idx_connection_threads_match", "match_id"),
        Index("idx_connection_threads_state", "state"),
    )

    def __repr__(self) -> str:
        return f"<ConnectionThread id={self.id} state={self.state!r} round={self.current_round}>"


class ConnectionMessage(Base):
    """Individual message in a connection thread — always privacy-gate filtered before persistence."""

    __tablename__ = "connection_messages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    thread_id = Column(UUID(as_uuid=True), ForeignKey("connection_threads.id", ondelete="CASCADE"), nullable=False)
    role = Column(
        String(20),
        CheckConstraint(
            "role IN ('seeker_agent','match_agent','seeker_human','match_human','system','debruyne','ozil')",
            name="ck_connection_messages_role",
        ),
        nullable=False,
    )
    message_type = Column(
        String(20),
        CheckConstraint(
            "message_type IN ('introduction','response','availability','question','agreement','declination','system','translation_outbound','translation_inbound')",
            name="ck_connection_messages_message_type",
        ),
        nullable=False,
    )
    content = Column(Text, nullable=False)
    # Persist the round that produced each message so the prompt context can
    # reconstruct conversation history with explicit round labels.
    round_number = Column(Integer, nullable=True)
    structured_terms = Column(JSONB, nullable=True)
    alignment_score = Column(Float, nullable=True)
    is_draft = Column(Boolean, nullable=False, default=False)
    requires_approval = Column(Boolean, nullable=False, default=False)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    # Relationships
    thread = relationship("ConnectionThread", back_populates="messages", foreign_keys=[thread_id])

    __table_args__ = (
        Index("idx_connection_messages_thread", "thread_id"),
        Index("ix_connection_messages_round_number", "round_number"),
    )

    def __repr__(self) -> str:
        return f"<ConnectionMessage id={self.id} role={self.role!r} type={self.message_type!r}>"


class SearchRun(Base):
    """Metadata for one listing-search execution against a confirmed profile."""

    __tablename__ = "search_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_id = Column(UUID(as_uuid=True), ForeignKey("interest_profiles.id", ondelete="CASCADE"), nullable=False)
    owner_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    result_count = Column(Integer, nullable=False, default=0)
    top_score = Column(Float, nullable=True)
    latency_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_search_runs_profile", "profile_id"),
        Index("idx_search_runs_owner", "owner_id"),
        Index("idx_search_runs_created_at", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<SearchRun id={self.id} profile_id={self.profile_id} result_count={self.result_count}>"


class ActivityLog(Base):
    """Structured observability events persisted alongside stdout emission.

    Every call to log_event() that receives a db session also inserts a row
    here, making events queryable by thread_id and owner_id for the EventLog
    frontend component. The payload column stores the full event dict so
    callers never need to anticipate which fields need separate columns.
    """

    __tablename__ = "activity_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type = Column(String(60), nullable=False)
    # owner_id is stored as Text (not FK) so system events ("system") are allowed
    owner_id = Column(Text, nullable=False, default="system")
    trace_id = Column(Text, nullable=True)
    profile_id = Column(UUID(as_uuid=True), nullable=True)
    search_id = Column(UUID(as_uuid=True), nullable=True)
    listing_id = Column(UUID(as_uuid=True), nullable=True)
    # thread_id is nullable — many events (profile, tool) are not thread-scoped
    thread_id = Column(UUID(as_uuid=True), nullable=True)
    latency_ms = Column(Integer, nullable=True)
    level = Column(String(16), nullable=False, default="info")
    payload = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_activity_log_event_type", "event_type"),
        Index("idx_activity_log_owner", "owner_id"),
        Index("idx_activity_log_thread", "thread_id"),
        Index("idx_activity_log_trace_created_at", "trace_id", "created_at"),
        Index("idx_activity_log_profile_created_at", "profile_id", "created_at"),
        Index("idx_activity_log_search_created_at", "search_id", "created_at"),
        Index("idx_activity_log_thread_created_at", "thread_id", "created_at"),
        Index("idx_activity_log_event_type_created_at", "event_type", "created_at"),
        Index("idx_activity_log_created_at", "created_at"),
    )

    def __repr__(self) -> str:
        return f"<ActivityLog id={self.id} event_type={self.event_type!r} thread_id={self.thread_id}>"


# ---------------------------------------------------------------------------
# Manager-clone tables
# ---------------------------------------------------------------------------

class ManagerAvailability(Base):
    """One row per user tracking whether their manager agent is available to run.

    status transitions: available → busy (run starts) → cooldown → available.
    The offline status is set manually to pause all manager activity for a user.
    """

    __tablename__ = "manager_availability"

    owner_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id"),
        primary_key=True,
    )
    status = Column(
        String(20),
        CheckConstraint(
            "status IN ('available','busy','cooldown','offline')",
            name="ck_manager_availability_status",
        ),
        nullable=False,
        default="available",
    )
    # UUID of the currently active ManagerRun, if any
    current_run_id = Column(UUID(as_uuid=True), nullable=True)
    active_clone_count = Column(Integer, nullable=False, default=0)
    cooldown_until = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())

    def __repr__(self) -> str:
        return f"<ManagerAvailability owner_id={self.owner_id} status={self.status!r}>"


class ManagerMandate(Base):
    """The user's standing instruction to their manager agent for a specific activity goal.

    A mandate captures what the user wants, their non-negotiables, soft preferences,
    and how much autonomy the manager has to act on their behalf.
    """

    __tablename__ = "manager_mandates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    interest_profile_id = Column(UUID(as_uuid=True), ForeignKey("interest_profiles.id"), nullable=False)
    user_goal = Column(Text, nullable=False)
    non_negotiables = Column(JSONB, nullable=False, default=list)
    soft_preferences = Column(JSONB, nullable=False, default=list)
    flexibility_ranges = Column(JSONB, nullable=False, default=dict)
    delegation_level = Column(
        String(30),
        CheckConstraint(
            "delegation_level IN ('delegated_negotiator','supervised','manual')",
            name="ck_manager_mandates_delegation_level",
        ),
        nullable=False,
        default="delegated_negotiator",
    )
    max_outreach_count = Column(Integer, nullable=False, default=3)
    autonomy = Column(
        String(20),
        CheckConstraint(
            "autonomy IN ('full','supervised','manual')",
            name="ck_manager_mandates_autonomy",
        ),
        nullable=False,
        default="supervised",
    )
    stop_conditions = Column(JSONB, nullable=False, default=list)
    privacy_rules = Column(JSONB, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    runs = relationship("ManagerRun", back_populates="mandate")
    clone_runs = relationship("CloneRun", back_populates="mandate")

    def __repr__(self) -> str:
        return f"<ManagerMandate id={self.id} owner_id={self.owner_id}>"


class ManagerRun(Base):
    """One execution of the manager agent against a mandate.

    A run searches for candidates and spawns CloneRuns for each one.
    The recommendation field holds the manager's final ranked output.
    """

    __tablename__ = "manager_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    mandate_id = Column(UUID(as_uuid=True), ForeignKey("manager_mandates.id"), nullable=False)
    status = Column(
        String(20),
        CheckConstraint(
            "status IN ('running','completed','failed','cancelled')",
            name="ck_manager_runs_status",
        ),
        nullable=False,
        default="running",
    )
    candidate_count = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)
    recommendation = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    # Relationships
    mandate = relationship("ManagerMandate", back_populates="runs")
    clone_runs = relationship("CloneRun", back_populates="manager_run")

    def __repr__(self) -> str:
        return f"<ManagerRun id={self.id} status={self.status!r} candidates={self.candidate_count}>"


class CloneRun(Base):
    """One clone agent negotiation attempt for a single candidate listing within a ManagerRun.

    Each CloneRun maps to exactly one ConnectionThread. The outcome field holds
    the clone's structured summary after the thread reaches a terminal state.
    """

    __tablename__ = "clone_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    manager_run_id = Column(
        UUID(as_uuid=True),
        ForeignKey("manager_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    mandate_id = Column(UUID(as_uuid=True), ForeignKey("manager_mandates.id"), nullable=False)
    candidate_listing_id = Column(UUID(as_uuid=True), ForeignKey("activity_listings.id"), nullable=False)
    thread_id = Column(UUID(as_uuid=True), ForeignKey("connection_threads.id"), nullable=True)
    clone_role = Column(
        String(10),
        CheckConstraint(
            "clone_role IN ('seeker','match')",
            name="ck_clone_runs_clone_role",
        ),
        nullable=False,
        default="seeker",
    )
    status = Column(
        String(30),
        CheckConstraint(
            "status IN ('queued','running','waiting_on_availability',"
            "'awaiting_manager_review','completed','cancelled','failed')",
            name="ck_clone_runs_status",
        ),
        nullable=False,
        default="running",
    )
    outcome = Column(JSONB, nullable=True)
    retry_count = Column(Integer, nullable=False, default=0)
    retry_after = Column(DateTime(timezone=True), nullable=True)
    token_cost = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    # Relationships
    manager_run = relationship("ManagerRun", back_populates="clone_runs")
    mandate = relationship("ManagerMandate", back_populates="clone_runs")

    def __repr__(self) -> str:
        return f"<CloneRun id={self.id} status={self.status!r} role={self.clone_role!r}>"
