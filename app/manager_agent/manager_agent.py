"""Manager Agent — the central orchestrator for the manager-clone system.

Jordan never talks to clones directly. He only talks to the manager.
The manager runs guardrails, dispatches clones in parallel, aggregates
outcomes, and returns a result. It never negotiates itself.

Flow:
  1. Mark Jordan as busy
  2. Create ManagerRun row
  3. Run guardrails on each search result — skip failures
  4. Dispatch all passing candidates as parallel clones
  5. Collect all CloneOutcome results
  6. Aggregate via aggregate_outcomes
  7. Write recommendation to manager_runs
  8. Mark Jordan as cooldown
  9. Log manager_run_completed
  10. Return AggregatedResult
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.db.base import SessionLocal
from app.db.models import ManagerRun
from app.manager_agent.availability import mark_busy, mark_cooldown
from app.manager_agent.clone_runner import start_clone
from app.manager_agent.events import log_manager_event
from app.manager_agent.guardrails import candidate_passes_guardrails, check_candidate
from app.manager_agent.models import AggregatedResult, CloneOutcome, NegotiationMandate
from app.manager_agent.outcome_aggregator import aggregate_outcomes


def _dispatch_clone(
    mandate: NegotiationMandate,
    listing_id: str,
    manager_run_id: str,
    seeker_id: str,
    alignment_score: float,
) -> tuple[str, CloneOutcome | None, str | None]:
    """Run one clone in its own DB session. Returns (listing_id, outcome, error)."""
    db = SessionLocal()
    try:
        print(f"[CLONE START] listing={listing_id[:8]}  score={alignment_score:.2f}")
        outcome = start_clone(
            mandate=mandate,
            listing_id=listing_id,
            manager_run_id=manager_run_id,
            seeker_profile_id=str(mandate.interest_profile_id),
            seeker_id=str(seeker_id),
            db=db,
            candidate_search_score=alignment_score,
        )
        print(
            f"[CLONE DONE]  listing={listing_id[:8]}  "
            f"status={outcome.status}  score={outcome.score:.2f}"
        )
        return listing_id, outcome, None
    except Exception as exc:
        print(f"[CLONE ERROR] listing={listing_id[:8]}  error={exc}")
        return listing_id, None, str(exc)
    finally:
        db.close()


def run_manager(
    mandate: NegotiationMandate,
    search_results: list[dict],
    seeker_id: str,
    db: Session,
    manager_run_id: str | None = None,
) -> AggregatedResult:
    """Run the manager agent for one mandate against a list of search results.

    Guardrails run sequentially. Clones that pass are dispatched in parallel,
    each in its own DB session so they don't block each other.

    Args:
        mandate:        The active NegotiationMandate (built by build_mandate).
        search_results: Top-N results from the search, each containing
                        listing_id, score_breakdown, and listing dict.
        seeker_id:      UUID string of the seeker user (Jordan).
        db:             Active SQLAlchemy session.
        manager_run_id: Pre-created run ID from the brief endpoint (optional).

    Returns:
        AggregatedResult ready to show Jordan.
    """
    # STEP 1+2 — Use pre-created run_id if provided (non-blocking brief path),
    # otherwise create fresh (direct/test call path).
    if manager_run_id is None:
        manager_run_id = str(uuid.uuid4())
        mark_busy(seeker_id, manager_run_id, len(search_results), db)
        manager_run = ManagerRun(
            id=manager_run_id,
            owner_id=seeker_id,
            mandate_id=mandate.id,
            status="running",
            candidate_count=len(search_results),
            started_at=datetime.now(timezone.utc),
        )
        db.add(manager_run)
        db.commit()
    else:
        manager_run = db.query(ManagerRun).filter(
            ManagerRun.id == manager_run_id
        ).first()

    print(f"\n{'='*60}")
    print(f"[MANAGER] WAKING UP")
    print(f"  run_id      : {manager_run_id[:8]}")
    print(f"  mandate_id  : {str(mandate.id)[:8]}")
    print(f"  seeker      : {str(seeker_id)[:8]}")
    print(f"  goal        : {mandate.user_goal}")
    print(f"  candidates  : {len(search_results)} from search")
    print(f"  max_outreach: {mandate.max_outreach_count}")
    print(f"  autonomy    : {mandate.autonomy}")
    print(f"{'='*60}")

    log_manager_event(
        "manager_run_started",
        {
            "candidate_count": len(search_results),
            "mandate_id": str(mandate.id),
        },
        owner_id=str(seeker_id),
        manager_run_id=manager_run_id,
        mandate_id=mandate.id,
        db=db,
    )

    outcomes: list[CloneOutcome] = []
    skipped: list[dict] = []
    failed: list[dict] = []

    # STEP 3 — Guardrails (sequential — fast, no I/O)
    print(f"\n[MANAGER] STEP 1 — Running guardrails on {len(search_results)} candidate(s)")
    candidates_to_dispatch: list[dict] = []
    for result in search_results:
        listing_id = str(result.get("listing_id", ""))
        listing = result.get("listing", {})
        score = result.get("alignment_score", 0)
        verdicts = check_candidate(result, mandate)
        if not candidate_passes_guardrails(verdicts):
            failed_verdict = next(v for v in verdicts if not v.proceed)
            skipped.append({
                "listing_id": listing_id,
                "reason": failed_verdict.reason,
                "check": failed_verdict.check_name,
            })
            log_manager_event(
                "guardrail_blocked",
                {"listing_id": listing_id, "reason": failed_verdict.reason},
                owner_id=str(seeker_id),
                manager_run_id=manager_run_id,
                mandate_id=mandate.id,
                db=db,
            )
            print(
                f"  ✗ listing={listing_id[:8]}  score={score:.0%}  "
                f"location={listing.get('location','?')}  "
                f"BLOCKED by {failed_verdict.check_name}: {failed_verdict.reason}"
            )
        else:
            print(
                f"  ✓ listing={listing_id[:8]}  score={score:.0%}  "
                f"location={listing.get('location','?')}  passes guardrails"
            )
            candidates_to_dispatch.append(result)

    # STEP 4 — Respect max_outreach_count, then dispatch in parallel
    if len(candidates_to_dispatch) > mandate.max_outreach_count:
        print(
            f"\n[MANAGER] Capping dispatch: {len(candidates_to_dispatch)} passed guardrails "
            f"but max_outreach_count={mandate.max_outreach_count}"
        )
        candidates_to_dispatch = candidates_to_dispatch[:mandate.max_outreach_count]

    print(f"\n[MANAGER] STEP 2 — Checking availability for {len(candidates_to_dispatch)} candidate(s)")
    print(
        f"[MANAGER] STEP 3 — Dispatching {len(candidates_to_dispatch)} clone(s) in parallel "
        f"(run={manager_run_id[:8]})"
    )

    with ThreadPoolExecutor(max_workers=len(candidates_to_dispatch) or 1) as pool:
        futures = {
            pool.submit(
                _dispatch_clone,
                mandate,
                str(result.get("listing_id", "")),
                manager_run_id,
                str(seeker_id),
                float(result.get("alignment_score", 0.75)),
            ): result
            for result in candidates_to_dispatch
        }

        for future in as_completed(futures):
            listing_id_key, outcome, error = future.result()
            if error:
                failed.append({"listing_id": listing_id_key, "reason": error})
            elif outcome is None:
                failed.append({"listing_id": listing_id_key, "reason": "no outcome"})
            elif outcome.status == "SKIPPED":
                # match manager was busy — treat as skipped, not a negotiation outcome
                skipped.append({
                    "listing_id": listing_id_key,
                    "reason": outcome.deferred_reason or "match manager busy",
                })
            else:
                outcomes.append(outcome)

    # STEP 5 — Aggregate outcomes
    print(f"\n[MANAGER] STEP 4 — All clones returned. Aggregating outcomes:")
    for o in outcomes:
        print(f"  listing={str(o.candidate_listing_id)[:8]}  status={o.status}  score={o.score:.0%}")
    if skipped:
        for s in skipped:
            print(f"  listing={str(s.get('listing_id',''))[:8]}  SKIPPED  reason={s.get('reason','?')}")
    if failed:
        for f in failed:
            print(f"  listing={str(f.get('listing_id',''))[:8]}  FAILED  reason={f.get('reason','?')}")

    result_agg = aggregate_outcomes(
        outcomes,
        skipped_candidates=skipped,
        failed_candidates=failed,
    )

    # STEP 6 — Write recommendation to manager_runs
    manager_run.status = "completed"
    manager_run.completed_at = datetime.now(timezone.utc)
    manager_run.recommendation = {
        "recommendation_type": result_agg.recommendation_type.value,
        "shortlist": [
            {
                "candidate_listing_id": o.candidate_listing_id,
                "candidate_owner_id": o.candidate_owner_id,
                "status": o.status,
                "score": o.score,
                "proposed_terms": o.proposed_terms,
            }
            for o in result_agg.shortlist
        ],
        "explanation": result_agg.explanation,
        "skipped_count": len(skipped),
        "failed_count": len(failed),
    }
    db.add(manager_run)
    db.commit()

    # STEP 7 — Mark Jordan as cooldown
    print(f"\n[MANAGER] STEP 5 — Recommendation: {result_agg.recommendation_type.value}  shortlist={len(result_agg.shortlist)}")
    print(f"[MANAGER] Marking seeker={str(seeker_id)[:8]} as cooldown. Run complete.")
    print(f"{'='*60}\n")
    mark_cooldown(seeker_id, db)

    # STEP 8 — Log completion
    log_manager_event(
        "manager_run_completed",
        {
            "recommendation_type": result_agg.recommendation_type,
            "shortlist_count": len(result_agg.shortlist),
            "skipped_count": len(skipped),
            "failed_count": len(failed),
            "explanation": result_agg.explanation,
        },
        owner_id=str(seeker_id),
        manager_run_id=manager_run_id,
        mandate_id=mandate.id,
        db=db,
    )

    print(
        f"[MANAGER DONE] run={manager_run_id[:8]}  "
        f"rec={result_agg.recommendation_type}  "
        f"shortlist={len(result_agg.shortlist)}  "
        f"skipped={len(skipped)}  failed={len(failed)}"
    )

    return result_agg
