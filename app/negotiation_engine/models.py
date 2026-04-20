"""Pydantic models and enums for the negotiation engine social matching domain."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ActivityCategory(str, Enum):
    """Top-level social activity buckets used across profile and listing records."""

    sports = "sports"
    music = "music"
    fitness = "fitness"
    games = "games"
    arts = "arts"
    education = "education"
    food = "food"
    tech = "tech"
    other = "other"


class Intent(str, Enum):
    """What type of social counterpart the owner is hoping to connect with."""

    find_player = "find_player"
    find_collaborator = "find_collaborator"
    find_mentor = "find_mentor"
    find_student = "find_student"
    find_friend = "find_friend"
    find_group = "find_group"


class SkillLevel(str, Enum):
    """Simple three-tier skill taxonomy plus 'any' (only where allowed)."""

    beginner = "beginner"
    intermediate = "intermediate"
    advanced = "advanced"
    any = "any"


class LocationType(str, Enum):
    """Whether interaction is in-person, online, or either."""

    in_person = "in_person"
    online = "online"
    either = "either"


class Vibe(str, Enum):
    """Conversation-friendly shorthand for desired interaction style."""

    casual = "casual"
    competitive = "competitive"
    social = "social"
    focused = "focused"


class AutononomyLevel(str, Enum):
    """How much agent autonomy is allowed before requiring human confirmation."""

    full = "full"
    supervised = "supervised"
    manual = "manual"


class ConnectionState(str, Enum):
    """Lifecycle states for an agent-to-agent connection thread."""

    open = "open"
    seeker_introducing = "seeker_introducing"
    match_responding = "match_responding"
    aligning = "aligning"
    awaiting_seeker_human_input = "awaiting_seeker_human_input"
    awaiting_match_human_input = "awaiting_match_human_input"
    agreed = "agreed"
    awaiting_human_confirmation = "awaiting_human_confirmation"
    connected = "connected"
    declined = "declined"
    incompatible = "incompatible"
    closed = "closed"


class MessageRole(str, Enum):
    """Who authored a message in a connection thread."""

    seeker_agent = "seeker_agent"
    match_agent = "match_agent"
    seeker_human = "seeker_human"
    match_human = "match_human"
    system = "system"
    debruyne = "debruyne"
    ozil = "ozil"


class ConnectionMessageType(str, Enum):
    """Structured message intent for filtering, rendering, and state updates."""

    introduction = "introduction"
    response = "response"
    availability = "availability"
    question = "question"
    agreement = "agreement"
    declination = "declination"
    system = "system"
    translation_outbound = "translation_outbound"
    translation_inbound = "translation_inbound"


class InterestProfileCreate(BaseModel):
    """Payload used to create a new Interest Profile."""

    activity: str = Field(min_length=1)
    activity_category: ActivityCategory
    intent: Intent
    skill_level_self: SkillLevel | None = None
    skill_level_wanted: SkillLevel | None = None
    group_size: int | None = Field(default=None, ge=1)
    availability: list[str] = Field(default_factory=list)
    location: str | None = None
    location_type: LocationType = LocationType.in_person
    vibe: Vibe | None = None
    notes: str | None = None
    autonomy_level: AutononomyLevel = AutononomyLevel.supervised


class InterestProfileUpdate(BaseModel):
    """Partial update payload for Interest Profile edits."""

    activity: str | None = None
    activity_category: ActivityCategory | None = None
    intent: Intent | None = None
    skill_level_self: SkillLevel | None = None
    skill_level_wanted: SkillLevel | None = None
    group_size: int | None = Field(default=None, ge=1)
    availability: list[str] | None = None
    location: str | None = None
    location_type: LocationType | None = None
    vibe: Vibe | None = None
    notes: str | None = None
    autonomy_level: AutononomyLevel | None = None
    completeness_score: float | None = Field(default=None, ge=0.0, le=1.0)
    is_active: bool | None = None


class InterestProfileRead(BaseModel):
    """Read model returned to clients for Interest Profile records."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_id: UUID
    activity: str
    activity_category: ActivityCategory
    intent: Intent
    skill_level_self: SkillLevel | None
    skill_level_wanted: SkillLevel | None
    group_size: int | None
    availability: list[str]
    location: str | None
    location_type: LocationType
    vibe: Vibe | None
    notes: str | None
    autonomy_level: AutononomyLevel
    completeness_score: float
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ActivityListingCreate(BaseModel):
    """Payload used when a user publishes a new Activity Listing."""

    activity: str = Field(min_length=1)
    activity_category: ActivityCategory
    skill_level: SkillLevel | None = None
    availability: list[str] = Field(default_factory=list)
    location: str | None = None
    location_type: LocationType = LocationType.in_person
    vibe: str | None = None
    about: str = Field(min_length=1)


class ActivityListingRead(BaseModel):
    """Read model returned to clients for Activity Listing records."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_id: UUID
    activity: str
    activity_category: ActivityCategory
    skill_level: SkillLevel | None
    availability: list[str]
    location: str | None
    location_type: LocationType
    vibe: str | None
    about: str
    is_open: bool
    created_at: datetime
    updated_at: datetime


class ConnectionThreadRead(BaseModel):
    """Read model for thread metadata and current alignment status."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    seeker_id: UUID
    match_id: UUID
    interest_profile_id: UUID
    listing_id: UUID
    state: ConnectionState
    max_rounds: int
    current_round: int
    alignment_score: float | None
    agreed_terms: dict | None
    declined_reason: str | None
    awaiting_human_role: MessageRole | None = None
    pending_question_message_id: UUID | None = None
    pending_question_text: str | None = None
    created_at: datetime
    updated_at: datetime


class ConnectionMessageRead(BaseModel):
    """Read model for persisted messages in a connection thread."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    thread_id: UUID
    role: MessageRole
    message_type: ConnectionMessageType
    content: str
    structured_terms: dict | None
    alignment_score: float | None
    is_draft: bool
    requires_approval: bool
    approved_at: datetime | None
    approved_by: UUID | None
    created_at: datetime


@dataclass
class ConnectionTerms:
    """Structured signals extracted from one agent message."""

    message_type: str
    interest_confirmed: bool | None = None
    availability_shared: list[str] = field(default_factory=list)
    location_shared: str | None = None
    skill_level_shared: str | None = None
    questions_asked: list[str] = field(default_factory=list)
    declined: bool = False
    term_extraction_failed: bool = False


@dataclass
class ToolResult:
    """Standardized tool execution envelope returned by ToolExecutor."""

    success: bool
    tool_name: str
    data: dict | None
    error_code: str | None
    error_message: str | None
    trace_id: str
    latency_ms: int


class ProfileMessageRequest(BaseModel):
    """Request payload for profile elicitation chat messages."""

    content: str = Field(min_length=1)


class ProfileMessageResponse(BaseModel):
    """Response payload returned after one elicitation turn."""

    agent_message: str
    profile_delta: dict
    completeness_score: float
    gaps_remaining: list[str]
    ready_to_match: bool


class ProfileThreadMessage(BaseModel):
    """One rendered message in the profile elicitation transcript."""

    role: str
    content: str


class ProfileThreadResponse(BaseModel):
    """Hydrated elicitation transcript shown when reopening a profile request page."""

    id: UUID
    activity_category: ActivityCategory
    messages: list[ProfileThreadMessage]
    completeness_score: float


class SearchResult(BaseModel):
    """One matching listing result plus alignment metadata."""

    listing_id: UUID
    alignment_score: float
    matched_dimensions: list[str]
    score_breakdown: dict | None = None
    listing: ActivityListingRead


class SearchResponse(BaseModel):
    """Search response containing ranked listing candidates."""

    results: list[SearchResult]
    search_id: str
    profile_version: int


class UnifiedWorkspaceResponse(BaseModel):
    """Owner-facing workspace snapshot for the unified profile and negotiation page."""

    profile_id: UUID
    thread_id: UUID | None
    profile_confirmed: bool
    selected_listing_id: UUID | None
    transcript: list[dict]


class ConnectionCreateRequest(BaseModel):
    """Request payload to start a new connection thread."""

    interest_profile_id: UUID
    listing_id: UUID


class ConnectionThreadResponse(BaseModel):
    """Thread detail response including persisted messages and score breakdown."""

    id: UUID
    state: ConnectionState
    current_round: int
    alignment_score: float | None
    score_breakdown: dict | None = None
    score_confidence: float | None = None
    pause_expires_at: datetime | None = None
    termination_reason: str | None = None
    termination_reason_summary: str | None = None
    viewer_role: MessageRole | None = None
    awaiting_human_role: MessageRole | None = None
    pending_question_text: str | None = None
    messages: list[ConnectionMessageRead]


class ApproveMessageRequest(BaseModel):
    """Approve a supervised draft message."""

    message_id: UUID


class ConnectionReplyRequest(BaseModel):
    """Submit a human reply while a connection thread is paused for input."""

    content: str = Field(min_length=1)


class ConfirmConnectionResponse(BaseModel):
    """Returned when human confirmation reveals contact details."""

    thread_id: UUID
    state: ConnectionState
    username: str | None = None
    email: str | None = None


class AdjudicationResult(BaseModel):
    """Minimal adjudicator contract used by Pipeline B to decide whether a round should pause.

    The implementation spec intentionally keeps this model lean for the first version of the
    adjudicator. It carries only the workflow-critical fields needed by the pause stage and
    observability: whether to pause, who should answer, the rewritten blocking question, a short
    reason string, and a confidence score. The optional ``fallback`` marker lets stages distinguish
    conservative system-generated results from primary LLM adjudications without widening the
    persistence surface area.
    """

    should_pause: bool
    pause_role: Literal["seeker_human", "match_human"] | None = None
    user_question_rewrite: str | None = None
    adjudication_reason: str
    confidence: float = 1.0
    gap_field: str | None = None
    fallback: bool = False
