"""Pure Pydantic data contracts for the manager-clone system.

No database interaction. No LLM calls.
These models define the data shapes that flow between the manager agent,
availability checker, clone dispatcher, and aggregator.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class AvailabilityStatus(str, Enum):
    """Lifecycle states for a user's manager agent availability."""
    AVAILABLE = "available"
    BUSY = "busy"
    COOLDOWN = "cooldown"
    OFFLINE = "offline"


class CloneLifecycleState(str, Enum):
    """Lifecycle states for a single clone negotiation run."""
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_ON_AVAILABILITY = "waiting_on_availability"
    AWAITING_MANAGER_REVIEW = "awaiting_manager_review"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class CloneRole(str, Enum):
    """Which side of the negotiation this clone is playing."""
    SEEKER = "seeker"
    MATCH = "match"


class DelegationLevel(str, Enum):
    """How much autonomy the manager has to act without human confirmation."""
    DELEGATED_NEGOTIATOR = "delegated_negotiator"
    SUPERVISED = "supervised"
    MANUAL = "manual"


class RecommendationType(str, Enum):
    """The type of recommendation the manager produces after all clones complete."""
    BEST_OPTION = "best_option"    # One clear winner
    SHORTLIST = "shortlist"        # Multiple viable options, user chooses
    NO_MATCH = "no_match"          # No candidates passed threshold
    ESCALATION = "escalation"      # Manager cannot decide — needs human input


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class NegotiationMandate(BaseModel):
    """The user's standing instruction to their manager agent for one activity goal.

    Captures what the user wants, their non-negotiables, soft preferences,
    and how much autonomy the manager has to act on their behalf.
    """
    id: str
    owner_id: str
    interest_profile_id: str
    user_goal: str
    non_negotiables: list[str]
    soft_preferences: list[str]
    flexibility_ranges: dict
    delegation_level: DelegationLevel
    max_outreach_count: int
    autonomy: str
    stop_conditions: list[str]
    privacy_rules: dict
    created_at: datetime


class AvailabilityDecision(BaseModel):
    """The result of checking whether a candidate's manager is available to negotiate.

    proceed=True means a clone can be dispatched immediately.
    proceed=False means the candidate should be skipped or retried later.
    retry_after is set when status is COOLDOWN so the caller knows when to check again.
    """
    candidate_id: str
    proceed: bool
    reason: str
    retry_after: Optional[datetime] = None


class CloneOutcome(BaseModel):
    """The structured result produced by one clone after its negotiation thread completes.

    Holds enough information for the manager to rank candidates and produce
    a final recommendation without needing to re-read the thread messages.
    """
    candidate_listing_id: str
    candidate_owner_id: str
    status: str
    score: float
    proposed_terms: dict
    confidence_score: float
    open_questions: list[str]
    risk_flags: list[str]
    transcript_summary: str
    rounds_completed: int
    human_inputs_seeker: int
    human_inputs_match: int
    token_cost: int
    deferred_reason: Optional[str] = None


class AggregatedResult(BaseModel):
    """The manager's final output after all clones have completed.

    Contains a recommendation type, an optional winner, a ranked shortlist,
    and lists of candidates that were skipped or failed.
    """
    recommendation_type: RecommendationType
    winner: Optional[CloneOutcome] = None
    shortlist: list[CloneOutcome]
    skipped_candidates: list[dict]
    failed_candidates: list[dict]
    explanation: str


class ManagerRunSummary(BaseModel):
    """Top-level summary of one manager run, returned to the API caller.

    Includes the final recommendation once the run is complete.
    """
    run_id: str
    owner_id: str
    mandate_id: str
    status: str
    candidate_count: int
    started_at: datetime
    completed_at: Optional[datetime] = None
    recommendation: Optional[AggregatedResult] = None
