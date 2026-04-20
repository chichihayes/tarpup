"""Pre-dispatch guardrails for the manager-clone system.

Runs two pure-logic checks on each search result candidate BEFORE any
availability check, clone creation, or LLM call. Candidates that fail
either check are skipped entirely — no clone is ever created for them.

Checks:
  1. activity_similarity  — score from search must meet mandate threshold
  2. location_type        — seeker and listing must be format-compatible

No database reads, no database writes, no LLM calls.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.manager_agent.models import NegotiationMandate


@dataclass
class GuardrailVerdict:
    proceed: bool
    reason: str
    check_name: str
    candidate_listing_id: str


def check_activity_similarity(
    search_result: dict,
    mandate: NegotiationMandate,
) -> GuardrailVerdict:
    """Check whether the candidate's activity similarity meets the mandate threshold.

    Reads the pre-computed activity_similarity score from score_breakdown —
    no new vector math required.

    Args:
        search_result: A single result dict from the search, containing
                       score_breakdown and listing_id.
        mandate:       The active NegotiationMandate with flexibility_ranges.

    Returns:
        GuardrailVerdict with proceed=True if score >= threshold.
    """
    threshold = mandate.flexibility_ranges.get("activity_similarity_threshold", 0.70)

    score_breakdown = search_result.get("score_breakdown", {})
    activity_score = float(score_breakdown.get("activity_similarity", 0.0))
    listing_id = str(search_result.get("listing_id", "unknown"))

    if activity_score >= threshold:
        return GuardrailVerdict(
            proceed=True,
            reason=(
                f"activity similarity {activity_score:.2f} "
                f"meets threshold {threshold:.2f}"
            ),
            check_name="activity_similarity",
            candidate_listing_id=listing_id,
        )
    else:
        return GuardrailVerdict(
            proceed=False,
            reason=(
                f"activity similarity {activity_score:.2f} "
                f"below threshold {threshold:.2f} "
                f"— activity too different to negotiate"
            ),
            check_name="activity_similarity",
            candidate_listing_id=listing_id,
        )


def check_location_type(
    search_result: dict,
    mandate: NegotiationMandate,
) -> GuardrailVerdict:
    """Check whether the seeker's and candidate's location types are compatible.

    Compatible pairs (order-insensitive):
      in_person <-> in_person   ✓
      in_person <-> either      ✓
      online    <-> online      ✓
      online    <-> either      ✓
      either    <-> anything    ✓

    Incompatible:
      in_person <-> online      ✗
      online    <-> in_person   ✗

    Args:
        search_result: A single result dict from the search, containing
                       listing.location_type and listing_id.
        mandate:       The active NegotiationMandate with flexibility_ranges.

    Returns:
        GuardrailVerdict with proceed=True if types are compatible.
    """
    mandate_location_type = (
        str(mandate.flexibility_ranges.get("location_type", "either"))
        .strip()
        .lower()
    )

    listing = search_result.get("listing", {})
    listing_location_type = str(listing.get("location_type", "either")).strip().lower()
    listing_id = str(search_result.get("listing_id", "unknown"))

    # Either side is "either" → always compatible
    if mandate_location_type == "either" or listing_location_type == "either":
        return GuardrailVerdict(
            proceed=True,
            reason=(
                f"location type compatible: "
                f"'{mandate_location_type}' vs '{listing_location_type}'"
            ),
            check_name="location_type",
            candidate_listing_id=listing_id,
        )

    # Both sides are the same non-either value → compatible
    if mandate_location_type == listing_location_type:
        return GuardrailVerdict(
            proceed=True,
            reason=(
                f"location type compatible: "
                f"both '{mandate_location_type}'"
            ),
            check_name="location_type",
            candidate_listing_id=listing_id,
        )

    # in_person vs online or online vs in_person → incompatible
    return GuardrailVerdict(
        proceed=False,
        reason=(
            f"location type incompatible: "
            f"seeker needs '{mandate_location_type}' "
            f"but listing is '{listing_location_type}' "
            f"— no negotiation can bridge this gap"
        ),
        check_name="location_type",
        candidate_listing_id=listing_id,
    )


def check_candidate(
    search_result: dict,
    mandate: NegotiationMandate,
) -> list[GuardrailVerdict]:
    """Run all guardrail checks on a single search result candidate.

    This is the main function the manager calls. If ANY verdict has
    proceed=False the candidate should be skipped entirely.

    Args:
        search_result: A single result dict from the search.
        mandate:       The active NegotiationMandate.

    Returns:
        List of GuardrailVerdict — one per check. All must be True to proceed.
    """
    return [
        check_activity_similarity(search_result, mandate),
        check_location_type(search_result, mandate),
    ]


def candidate_passes_guardrails(verdicts: list[GuardrailVerdict]) -> bool:
    """Return True only if every guardrail verdict has proceed=True.

    Args:
        verdicts: List returned by check_candidate().

    Returns:
        True if all checks passed, False if any check failed.
    """
    return all(v.proceed for v in verdicts)
