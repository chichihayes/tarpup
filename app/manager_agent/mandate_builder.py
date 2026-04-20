"""Mandate builder for the manager-clone system.

Constructs the frozen mandate dict that every clone reads during negotiation.
The mandate is built once from a confirmed InterestProfile and never changes
during a run.

This module is split into parts:
  Part 1 (this file) — _build_mandate_fields: constructs the field dict
  Part 2             — build_mandate: persists to DB and returns Pydantic model
  Part 3             — integration into the manager run flow
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from app.manager_agent.models import DelegationLevel, NegotiationMandate
from app.manager_agent.events import log_manager_event

if TYPE_CHECKING:
    from app.db.models import InterestProfile, ManagerMandate


def _build_mandate_fields(profile: "InterestProfile", autonomy: str) -> dict[str, Any]:
    """Construct all mandate fields from a confirmed InterestProfile.

    No database reads or writes. The profile is passed in as a parameter.
    Returns a plain dict — persistence and Pydantic wrapping happen in Part 2.

    Args:
        profile:  A confirmed InterestProfile ORM object with embeddings set.
        autonomy: Autonomy level string for this mandate ("full" / "supervised" / "manual").

    Returns:
        Dict with keys: user_goal, non_negotiables, soft_preferences,
        flexibility_ranges, delegation_level, max_outreach_count,
        autonomy, stop_conditions, privacy_rules.
    """

    # ------------------------------------------------------------------
    # FIELD 1 — user_goal
    # Readable sentence describing what the seeker wants to find.
    # ------------------------------------------------------------------
    goal_parts = [f"find {profile.activity} partner"]

    if profile.location:
        goal_parts.append(f" in {profile.location}")

    if profile.availability:
        goal_parts.append(f", {', '.join(profile.availability)}")

    if profile.skill_level_self:
        goal_parts.append(f", {profile.skill_level_self} level")

    if profile.vibe:
        goal_parts.append(f", {profile.vibe}")

    user_goal = "".join(goal_parts)

    # ------------------------------------------------------------------
    # FIELD 2 — non_negotiables
    # Always empty — hard filters are expressed in flexibility_ranges
    # (activity_similarity_threshold and location_type) not as string rules.
    # ------------------------------------------------------------------
    non_negotiables: list[str] = []

    # ------------------------------------------------------------------
    # FIELD 3 — soft_preferences
    # Human-readable preference statements used by clone prompts.
    # ------------------------------------------------------------------
    soft_preferences: list[str] = [
        f"activity preference: {profile.activity}",
    ]

    if profile.availability:
        soft_preferences.append(
            f"availability: {', '.join(profile.availability)}"
        )

    if profile.location:
        soft_preferences.append(f"location preference: {profile.location}")

    if profile.skill_level_self:
        soft_preferences.append(f"skill level: {profile.skill_level_self}")

    if profile.vibe:
        soft_preferences.append(f"vibe: {profile.vibe}")

    if profile.intent:
        soft_preferences.append(f"intent: {profile.intent}")

    # ------------------------------------------------------------------
    # FIELD 4 — flexibility_ranges
    # Structured thresholds and ranges used by the availability checker
    # and clone dispatcher before launching a negotiation.
    #
    # activity_similarity_threshold:
    #   Minimum cosine similarity between profile.query_activity_embedding
    #   and listing.activity_embedding (from score_breakdown).
    #   < 0.70 → skip candidate entirely (wrong activity)
    #   ≥ 0.70 → worth dispatching a clone
    #
    # location_type:
    #   Compatibility check before clone dispatch:
    #   in_person vs in_person → proceed
    #   in_person vs either    → proceed
    #   in_person vs online    → skip
    #   online vs online       → proceed
    #   online vs either       → proceed
    # ------------------------------------------------------------------
    flexibility_ranges: dict[str, Any] = {
        "activity_similarity_threshold": 0.70,
        "location_type": profile.location_type or "in_person",
        "location": (
            f"{profile.location or 'flexible'}"
            " — open to discussion on specific area"
        ),
        "availability": (
            f"{', '.join(profile.availability or [])}"
            " — preferred, open to similar slots"
        ),
        "skill_level": (
            f"{profile.skill_level_wanted or profile.skill_level_self or 'any'}"
            " — open to similar levels"
        ),
        "vibe": f"{profile.vibe or 'casual'} — preferred",
    }

    # ------------------------------------------------------------------
    # FIELD 5 — delegation_level
    # Always delegated_negotiator: the manager has full authority to
    # dispatch clones and make recommendations without asking the user
    # at each step.
    # ------------------------------------------------------------------
    delegation_level = "delegated_negotiator"

    # ------------------------------------------------------------------
    # FIELD 6 — max_outreach_count
    # Maximum number of clone negotiations to run in parallel per mandate.
    # Matches the search_top_n of 3.
    # ------------------------------------------------------------------
    max_outreach_count = 3

    # ------------------------------------------------------------------
    # FIELD 7 — autonomy
    # Passed in from the caller — controls whether each clone negotiation
    # requires human confirmation before advancing rounds.
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # FIELD 8 — stop_conditions
    # The manager stops dispatching further clones once this condition
    # is met — prevents unnecessary negotiations after a strong match.
    # ------------------------------------------------------------------
    stop_conditions = ["one AGREED result with score above 0.75"]

    # ------------------------------------------------------------------
    # FIELD 9 — privacy_rules
    # Contact details are never shared until the CONNECTED state is
    # reached and the human explicitly confirms.
    # ------------------------------------------------------------------
    privacy_rules = {
        "share_contact": "only after CONNECTED",
        "share_full_name": "only after CONNECTED",
        "share_exact_address": "never",
    }

    return {
        "user_goal": user_goal,
        "non_negotiables": non_negotiables,
        "soft_preferences": soft_preferences,
        "flexibility_ranges": flexibility_ranges,
        "delegation_level": delegation_level,
        "max_outreach_count": max_outreach_count,
        "autonomy": autonomy,
        "stop_conditions": stop_conditions,
        "privacy_rules": privacy_rules,
    }


def _load_and_validate_profile(
    owner_id: str,
    profile_id: str,
    db: "Session",
) -> "InterestProfile":
    """Load a confirmed InterestProfile from the database and validate it.

    Raises ValueError if the profile does not exist, does not belong to
    owner_id, or has not yet been confirmed (is_active = False).

    Args:
        owner_id:   UUID string of the requesting user.
        profile_id: UUID string of the interest profile to load.
        db:         Active SQLAlchemy session.

    Returns:
        The InterestProfile ORM object, ready for mandate construction.
    """
    from app.db.models import InterestProfile  # noqa: PLC0415 — avoids circular import

    profile = (
        db.query(InterestProfile)
        .filter(
            InterestProfile.id == profile_id,
            InterestProfile.owner_id == owner_id,
        )
        .first()
    )

    if profile is None:
        raise ValueError(
            f"Interest profile {profile_id} not found "
            "or does not belong to this user"
        )

    if not profile.is_active:
        raise ValueError(
            "Interest profile must be confirmed and active before building a mandate. "
            "Call POST /profiles/{id}/confirm first."
        )

    return profile


def _write_mandate_to_db(
    owner_id: str,
    profile_id: str,
    fields: dict[str, Any],
    db: "Session",
) -> "ManagerMandate":
    """Persist a mandate fields dict to the manager_mandates table.

    The mandate row is frozen the moment it is written — nothing updates it
    after this point. completed_at is set by the manager run on finish, not here.

    Args:
        owner_id:   UUID string of the user who owns this mandate.
        profile_id: UUID string of the source InterestProfile.
        fields:     Dict produced by _build_mandate_fields().
        db:         Active SQLAlchemy session.

    Returns:
        The persisted ManagerMandate ORM row after commit and refresh.
    """
    from app.db.models import ManagerMandate  # noqa: PLC0415 — avoids circular import

    mandate_row = ManagerMandate(
        id=uuid.uuid4(),
        owner_id=owner_id,
        interest_profile_id=profile_id,
        user_goal=fields["user_goal"],
        non_negotiables=fields["non_negotiables"],
        soft_preferences=fields["soft_preferences"],
        flexibility_ranges=fields["flexibility_ranges"],
        delegation_level=fields["delegation_level"],
        max_outreach_count=fields["max_outreach_count"],
        autonomy=fields["autonomy"],
        stop_conditions=fields["stop_conditions"],
        privacy_rules=fields["privacy_rules"],
        created_at=datetime.now(timezone.utc),
        completed_at=None,
    )

    db.add(mandate_row)
    db.commit()
    db.refresh(mandate_row)

    return mandate_row


def build_mandate(
    owner_id: str,
    profile_id: str,
    db: Session,
    autonomy: str = "supervised",
    max_outreach_count: int = 3,
) -> NegotiationMandate:
    """Build, persist, and return a NegotiationMandate for the given profile.

    This is the only function the manager agent calls from this module.
    All other functions are internal helpers.

    Args:
        owner_id:           UUID string of the requesting user.
        profile_id:         UUID string of the interest profile to build from.
        db:                 Active SQLAlchemy session.
        autonomy:           Autonomy level ("supervised" / "full" / "manual").
        max_outreach_count: Max clone negotiations to run in parallel.

    Returns:
        A NegotiationMandate Pydantic model ready for the manager run.

    Raises:
        ValueError: If the profile is not found, does not belong to owner_id,
                    or has not been confirmed (is_active = False).
    """
    # STEP 1 — Load and validate profile
    profile = _load_and_validate_profile(owner_id, profile_id, db)

    # STEP 2 — Build mandate fields, override max_outreach_count
    fields = _build_mandate_fields(profile, autonomy)
    fields["max_outreach_count"] = max_outreach_count

    # STEP 3 — Write to database
    mandate_row = _write_mandate_to_db(owner_id, profile_id, fields, db)

    # STEP 4 — Log the event
    log_manager_event(
        "mandate_created",
        {
            "profile_id": str(profile_id),
            "activity": profile.activity,
            "location": profile.location,
            "location_type": profile.location_type,
            "availability": profile.availability,
            "autonomy": autonomy,
            "max_outreach_count": max_outreach_count,
            "activity_similarity_threshold": 0.70,
            "soft_preferences_count": len(fields["soft_preferences"]),
        },
        owner_id=str(owner_id),
        mandate_id=mandate_row.id,
        db=db,
    )

    # STEP 5 — Build and return NegotiationMandate
    return NegotiationMandate(
        id=str(mandate_row.id),
        owner_id=str(owner_id),
        interest_profile_id=str(profile_id),
        user_goal=fields["user_goal"],
        non_negotiables=fields["non_negotiables"],
        soft_preferences=fields["soft_preferences"],
        flexibility_ranges=fields["flexibility_ranges"],
        delegation_level=DelegationLevel.DELEGATED_NEGOTIATOR,
        max_outreach_count=max_outreach_count,
        autonomy=autonomy,
        stop_conditions=fields["stop_conditions"],
        privacy_rules=fields["privacy_rules"],
        created_at=mandate_row.created_at,
    )
