"""Outcome aggregator for the manager-clone system.

Takes all CloneOutcome results after negotiation and produces a single
AggregatedResult for Jordan. Deterministic, LLM-free, DB-free.

Design principle:
  Jordan picks from all viable options himself.
  The aggregator never auto-selects a winner.
  winner is always None.

Viable statuses (shown to Jordan):
  AGREED, AWAITING_MANAGER_REVIEW

Non-viable statuses (hidden from Jordan):
  INCOMPATIBLE, DECLINED, CANCELLED, FAILED

Recommendation types:
  SHORTLIST   — one or more AGREED outcomes exist
  ESCALATION  — no AGREED, but AWAITING_MANAGER_REVIEW exists
  NO_MATCH    — nothing viable at all
"""

from __future__ import annotations

from app.manager_agent.models import (
    AggregatedResult,
    CloneOutcome,
    RecommendationType,
)

_VIABLE_STATUSES = {"AGREED", "AWAITING_MANAGER_REVIEW"}


def _is_viable(outcome: CloneOutcome) -> bool:
    """Return True if the outcome is worth showing to Jordan."""
    return outcome.status in _VIABLE_STATUSES


def _deduplicate(outcomes: list[CloneOutcome]) -> list[CloneOutcome]:
    """Remove near-duplicates, keeping the highest-score outcome per owner.

    Two outcomes are near-duplicates when they share the same
    candidate_owner_id. Only the one with the higher score is kept.
    """
    seen: dict[str, CloneOutcome] = {}
    for outcome in outcomes:
        key = outcome.candidate_owner_id
        if key not in seen:
            seen[key] = outcome
        else:
            if outcome.score > seen[key].score:
                seen[key] = outcome
    return list(seen.values())


def _build_explanation(
    recommendation_type: RecommendationType,
    agreed: list[CloneOutcome],
    awaiting: list[CloneOutcome],
    all_outcomes: list[CloneOutcome],
) -> str:
    """Build a plain-English explanation string for Jordan."""

    if recommendation_type == RecommendationType.SHORTLIST:
        if len(agreed) == 1:
            return (
                "I found one strong match. "
                "Review and confirm if you want to connect."
            )
        return (
            f"I found {len(agreed)} strong matches. "
            "Review them and connect with whoever works best "
            "— you can pick one or more."
        )

    if recommendation_type == RecommendationType.ESCALATION:
        n = len(awaiting)
        return (
            f"Still working on details with {n} candidate(s). "
            "Will update you when ready."
        )

    # NO_MATCH
    reasons = []
    for o in all_outcomes:
        if o.status == "INCOMPATIBLE":
            reasons.append("scheduling or location conflict")
        elif o.status == "DECLINED":
            reasons.append("candidate not interested")
        elif o.status == "FAILED":
            reasons.append("negotiation error")
    unique_reasons = list(dict.fromkeys(reasons))
    n = len(all_outcomes)
    return (
        f"None of the {n} candidate(s) aligned with your preferences. "
        f"Main issues: {', '.join(unique_reasons) or 'unknown'}."
    )


def aggregate_outcomes(
    outcomes: list[CloneOutcome],
    skipped_candidates: list[dict] | None = None,
    failed_candidates: list[dict] | None = None,
) -> AggregatedResult:
    """Aggregate all clone outcomes into a single result for Jordan.

    Jordan picks freely from all viable options — no winner is auto-selected.

    Args:
        outcomes:           List of CloneOutcome objects from all clones.
        skipped_candidates: Candidates skipped by guardrails (passed through).
        failed_candidates:  Candidates that failed before clone dispatch (passed through).

    Returns:
        AggregatedResult with recommendation_type, shortlist, and explanation.
        winner is always None.
    """
    # STEP 1 — Handle empty input
    if not outcomes:
        return AggregatedResult(
            recommendation_type=RecommendationType.NO_MATCH,
            winner=None,
            shortlist=[],
            skipped_candidates=skipped_candidates or [],
            failed_candidates=failed_candidates or [],
            explanation="No candidates were available to negotiate with.",
        )

    # STEP 2 — Filter to AGREED outcomes meeting minimum score threshold
    MIN_SCORE = 0.60
    viable = [
        o for o in outcomes
        if o.status == "AGREED" and o.score >= MIN_SCORE
    ]

    if not viable:
        return AggregatedResult(
            recommendation_type=RecommendationType.NO_MATCH,
            winner=None,
            shortlist=[],
            skipped_candidates=skipped_candidates or [],
            failed_candidates=failed_candidates or [],
            explanation=f"No candidates met the minimum score threshold of {MIN_SCORE}",
        )

    # STEP 3 — Sort viable by score descending, then deduplicate by owner
    viable_sorted = sorted(viable, key=lambda o: o.score, reverse=True)
    viable_deduped = _deduplicate(viable_sorted)
    # Re-sort after dedup (dict ordering may not preserve sort)
    viable_deduped = sorted(viable_deduped, key=lambda o: o.score, reverse=True)

    # STEP 4 — All viable are AGREED (awaiting path removed)
    agreed = viable_deduped
    awaiting: list[CloneOutcome] = []

    # STEP 5 — Determine recommendation type
    if len(agreed) >= 1:
        rec_type = RecommendationType.SHORTLIST
    elif len(awaiting) >= 1:
        rec_type = RecommendationType.ESCALATION
    else:
        rec_type = RecommendationType.NO_MATCH

    # STEP 6 — Build shortlist (winner always None)
    if rec_type == RecommendationType.SHORTLIST:
        shortlist = agreed
    elif rec_type == RecommendationType.ESCALATION:
        shortlist = awaiting
    else:
        shortlist = []

    # STEP 7 — Build explanation
    explanation = _build_explanation(rec_type, agreed, awaiting, outcomes)

    # STEP 8 — Return
    return AggregatedResult(
        recommendation_type=rec_type,
        winner=None,
        shortlist=shortlist,
        skipped_candidates=skipped_candidates or [],
        failed_candidates=failed_candidates or [],
        explanation=explanation,
    )
