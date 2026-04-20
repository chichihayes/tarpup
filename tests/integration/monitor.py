"""
Live negotiation monitor.

Run in a separate terminal while test_cli.py is running:
    python tests/integration/monitor.py

Polls the database every 3 seconds and displays live state.
No API calls — reads directly from the database.
"""

import os
import sys
import time
from datetime import datetime, timezone

# Ensure project root is on the path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from dotenv import load_dotenv
load_dotenv(override=True)

from app.db.base import SessionLocal
from app.db.models import (
    ActivityListing,
    CloneRun,
    ConnectionMessage,
    ConnectionThread,
    ManagerMandate,
    ManagerRun,
    User,
)

JORDAN_EMAIL = "jordan.okafor@tarpspace.dev"

# ANSI colours
RESET  = "\033[0m"
BOLD   = "\033[1m"
TEAL   = "\033[96m"
PURPLE = "\033[95m"
YELLOW = "\033[93m"
GREEN  = "\033[92m"
RED    = "\033[91m"
GRAY   = "\033[90m"
WHITE  = "\033[97m"
ORANGE = "\033[33m"

def c(colour, text):
    return f"{colour}{text}{RESET}"

def divider(char="─", width=64):
    print(c(GRAY, char * width))

def header(title):
    divider("═")
    print(c(BOLD + TEAL, f"  {title}"))
    divider("═")

def section(title):
    print()
    print(c(BOLD + WHITE, f"  ▸ {title}"))
    divider()

STATE_EMOJI = {
    "open":                        "⬜ open",
    "aligning":                    "🔵 aligning",
    "seeker_introducing":          "🔵 seeker_introducing",
    "match_responding":            "🔵 match_responding",
    "awaiting_seeker_human_input": "🟡 DE BRUYNE WAITING",
    "awaiting_match_human_input":  "🟠 ÖZIL WAITING",
    "agreed":                      "🟢 AGREED",
    "incompatible":                "🔴 incompatible",
    "declined":                    "🔴 declined",
    "connected":                   "✅ CONNECTED",
}

ROLE_COLOUR = {
    "seeker_agent": TEAL,
    "match_agent":  PURPLE,
    "debruyne":     YELLOW,
    "ozil":         ORANGE,
    "seeker_human": GREEN,
    "match_human":  GREEN,
    "system":       GRAY,
}


def get_jordan_id(db):
    user = db.query(User).filter(User.email == JORDAN_EMAIL).first()
    if not user:
        print(c(RED, f"  User {JORDAN_EMAIL} not found in database."))
        return None
    return user.id


def render(db):
    jordan_id = get_jordan_id(db)
    if not jordan_id:
        return

    # ── SECTION 1: MANDATE ───────────────────────────────────────────
    section("MANDATE")
    mandate = (
        db.query(ManagerMandate)
        .filter(ManagerMandate.owner_id == jordan_id)
        .order_by(ManagerMandate.created_at.desc())
        .first()
    )
    if not mandate:
        print(c(GRAY, "  No mandate found."))
    else:
        print(f"  {c(BOLD, 'Goal:')}  {mandate.user_goal}")
        fr = mandate.flexibility_ranges or {}
        print(f"  {c(GRAY, 'activity_similarity_threshold:')} {fr.get('activity_similarity_threshold', '—')}")
        print(f"  {c(GRAY, 'location_type:')}                {fr.get('location_type', '—')}")
        prefs = mandate.soft_preferences or []
        for p in prefs[:3]:
            print(f"  {c(GRAY, '·')} {p}")

    # ── SECTION 2: MANAGER RUN ───────────────────────────────────────
    section("MANAGER RUN")
    run = (
        db.query(ManagerRun)
        .filter(ManagerRun.owner_id == jordan_id)
        .order_by(ManagerRun.started_at.desc())
        .first()
    )
    if not run:
        print(c(GRAY, "  No manager run found."))
    else:
        status_col = GREEN if run.status == "completed" else (YELLOW if run.status == "running" else RED)
        started = run.started_at.strftime("%H:%M:%S") if run.started_at else "—"
        print(f"  {c(BOLD, 'Status:')}    {c(status_col + BOLD, run.status)}")
        print(f"  {c(GRAY, 'Candidates:')} {run.candidate_count}")
        print(f"  {c(GRAY, 'Started:')}    {started}")

    # ── SECTION 3: CLONE RUNS ────────────────────────────────────────
    section("CLONE RUNS")
    if not run:
        print(c(GRAY, "  No run to show clones for."))
    else:
        clones = (
            db.query(CloneRun)
            .filter(CloneRun.manager_run_id == run.id)
            .order_by(CloneRun.created_at.asc())
            .all()
        )
        if not clones:
            print(c(GRAY, "  No clone runs yet."))
        for clone in clones:
            listing_id = str(clone.candidate_listing_id)[:8]
            status_col = GREEN if clone.status == "completed" else (YELLOW if clone.status == "running" else GRAY)
            outcome = clone.outcome or {}
            score = outcome.get("score") or outcome.get("alignment_score")
            score_str = f"  score={score:.0%}" if score else ""
            outcome_status = outcome.get("status", "")
            print(
                f"  listing={c(TEAL, listing_id)}  "
                f"role={clone.clone_role}  "
                f"status={c(status_col, clone.status)}"
                f"{c(GRAY, '  ' + outcome_status + score_str) if outcome_status else ''}"
            )

    # ── SECTION 4: CONNECTION THREADS ────────────────────────────────
    section("CONNECTION THREADS")
    threads = (
        db.query(ConnectionThread)
        .filter(ConnectionThread.seeker_id == jordan_id)
        .order_by(ConnectionThread.created_at.asc())
        .all()
    )
    if not threads:
        print(c(GRAY, "  No connection threads found."))
    for thread in threads:
        tid   = str(thread.id)[:8]
        state = thread.state or "unknown"
        label = STATE_EMOJI.get(state, state)
        score = thread.alignment_score
        score_str = f"  {score:.0%}" if score is not None else ""
        rnd   = thread.current_round

        state_col = {
            "agreed":                      GREEN,
            "connected":                   GREEN,
            "awaiting_seeker_human_input": YELLOW,
            "awaiting_match_human_input":  ORANGE,
            "incompatible":                RED,
            "declined":                    RED,
        }.get(state, TEAL)

        print(f"\n  {c(BOLD, tid)}  {c(state_col + BOLD, label)}{score_str}  round={rnd}")

        if thread.pending_question_text:
            q = thread.pending_question_text[:80]
            print(f"  {c(YELLOW, '  Q: ' + chr(34) + q + chr(34))}")

    # ── SECTION 5: LATEST MESSAGES PER THREAD ────────────────────────
    section("LATEST MESSAGES PER THREAD")
    if not threads:
        print(c(GRAY, "  No threads."))
    for thread in threads:
        tid = str(thread.id)[:8]
        msgs = (
            db.query(ConnectionMessage)
            .filter(ConnectionMessage.thread_id == thread.id)
            .order_by(ConnectionMessage.created_at.desc())
            .limit(2)
            .all()
        )
        if not msgs:
            continue
        print(f"\n  {c(BOLD + WHITE, 'Thread ' + tid)}")
        for msg in reversed(msgs):
            role    = str(msg.role.value if hasattr(msg.role, 'value') else msg.role)
            mtype   = str(msg.message_type.value if hasattr(msg.message_type, 'value') else msg.message_type)
            content = (msg.content or "")[:100]
            col     = ROLE_COLOUR.get(role, GRAY)
            print(f"  {c(col, f'[{role}]')} {c(GRAY, mtype)}: {content}")

    # ── SECTION 6: GUARDRAIL STATUS ──────────────────────────────────
    section("GUARDRAIL / RUN OUTCOMES")
    if run and run.recommendation:
        rec = run.recommendation
        shortlist = rec.get("shortlist", [])
        skipped   = rec.get("skipped_count", 0)
        failed    = rec.get("failed_count", 0)
        print(f"  {c(GRAY, 'skipped=')} {skipped}   {c(GRAY, 'failed=')} {failed}")
        if shortlist:
            print(f"  {c(BOLD, 'Shortlist:')}")
            for item in shortlist:
                listing_id = str(item.get("candidate_listing_id", ""))[:8]
                status     = item.get("status", "?")
                score      = item.get("score")
                score_str  = f"  {score:.0%}" if score else ""
                col        = GREEN if status == "agreed" else (RED if status == "incompatible" else TEAL)
                print(f"    {c(TEAL, listing_id)}  {c(col, status)}{score_str}")
        else:
            print(c(GRAY, "  No shortlist yet."))
    elif run:
        print(c(GRAY, "  Run still in progress — no recommendation yet."))
    else:
        print(c(GRAY, "  No run data."))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    print(c(TEAL, "  Starting monitor… Ctrl+C to stop."))
    time.sleep(1)

    while True:
        try:
            db = SessionLocal()
            try:
                os.system("cls")
                now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
                header(f"TARPSPACE LIVE MONITOR  —  {now}")
                render(db)
                print()
                print(c(GRAY, "  Refreshing every 3s  —  Ctrl+C to stop"))
            finally:
                db.close()
        except KeyboardInterrupt:
            print(c(GRAY, "\n  Monitor stopped."))
            break
        except Exception as exc:
            print(c(RED, f"\n  Error: {exc}"))

        time.sleep(3)


if __name__ == "__main__":
    main()
