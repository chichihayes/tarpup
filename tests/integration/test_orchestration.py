"""
Orchestration end-to-end test.

Tests ONLY the manager-clone dispatch flow:
  brief → background clone dispatch → poll until complete → confirm

No negotiation rounds. No De Bruyne. No Özil.
Negotiation is stubbed in _run_loop.
"""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from dotenv import load_dotenv
load_dotenv(override=True)

import requests
from app.db.base import SessionLocal
from app.db.models import (
    CloneRun,
    ConnectionThread,
    ManagerAvailability,
    ManagerRun,
    User,
)

# ── Config ──────────────────────────────────────────────────────────────────
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY")
BASE_URL = "http://localhost:8000/api/v1"
JORDAN_EMAIL = "jordan.okafor@tarpspace.dev"

SEP = "=" * 56


def sep(title):
    print(f"\n{SEP}")
    print(f"  {title}")
    print(SEP)


def get_token(email, password):
    resp = requests.post(
        f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
        headers={
            "apikey": SUPABASE_ANON_KEY,
            "Content-Type": "application/json",
        },
        json={"email": email, "password": password},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    return data["access_token"], data["user"]["id"]


def api(method, path, token, **kwargs):
    hdrs = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    resp = getattr(requests, method)(
        f"{BASE_URL}{path}",
        headers=hdrs,
        timeout=120,
        **kwargs,
    )
    return resp


# ── Auth ────────────────────────────────────────────────────────────────────
print("Authenticating Jordan...")
jordan_token, jordan_id = get_token(
    "jordan.okafor@tarpspace.dev",
    "TarpLagos2026!",
)
print(f"  token acquired for {jordan_id[:8]}")


# ── STEP 0 — Clear state ────────────────────────────────────────────────────
sep("STEP 0 — Clear state")
resp = api("post", "/manager/availability/reset", jordan_token)
resp.raise_for_status()
print("  State cleared:", resp.json())


# ── STEP 1 — Load Jordan ────────────────────────────────────────────────────
sep("STEP 1 — Load Jordan")
db = SessionLocal()
try:
    jordan = db.query(User).filter(User.email == JORDAN_EMAIL).first()
    if not jordan:
        print(f"  ERROR: {JORDAN_EMAIL} not found in database.")
        sys.exit(1)

    from app.db.models import InterestProfile
    profile = db.query(InterestProfile).filter(
        InterestProfile.owner_id == jordan.id,
        InterestProfile.is_active == True,
    ).first()
    if not profile:
        print("  ERROR: No active interest profile found for Jordan.")
        sys.exit(1)

    profile_id = str(profile.id)
    print(f"  jordan_id  : {jordan_id}")
    print(f"  profile_id : {profile_id}")
finally:
    db.close()


# ── STEP 2 — Run search ─────────────────────────────────────────────────────
sep("STEP 2 — Run search")
resp = api("post", f"/negotiation/profiles/{profile_id}/search", jordan_token)
resp.raise_for_status()
search_data = resp.json()
search_results = search_data.get("results", [])
print(f"  {len(search_results)} result(s) found")
for r in search_results:
    listing = r.get("listing", {})
    print(
        f"  listing_id={str(r['listing_id'])[:8]}  "
        f"score={r['alignment_score']:.0%}  "
        f"location={listing.get('location', '—')}"
    )


# ── STEP 3 — Brief (non-blocking) ───────────────────────────────────────────
sep("STEP 3 — Brief")
resp = api(
    "post",
    "/manager/brief",
    jordan_token,
    json={
        "profile_id": profile_id,
        "search_results": search_results,
        "autonomy": "supervised",
        "max_outreach_count": 3,
    },
)
resp.raise_for_status()
brief_data = resp.json()
run_id = brief_data["run_id"]
print(f"  Manager started")
print(f"  run_id      : {run_id[:8]}")
print(f"  mandate_id  : {brief_data['mandate_id'][:8]}")
print(f"  candidates  : {brief_data['candidate_count']}")


# ── STEP 3B — Poll until complete ───────────────────────────────────────────
sep("STEP 3B — Poll until complete")
deadline = time.time() + 60
run_data = {}
while time.time() < deadline:
    resp = api("get", f"/manager/runs/{run_id}", jordan_token)
    resp.raise_for_status()
    run_data = resp.json()
    status = run_data.get("status")
    print(f"  · {status}")
    if status in ("completed", "failed"):
        break
    time.sleep(5)
else:
    print("  TIMEOUT — run did not complete in 60s")
    sys.exit(1)

rec = run_data.get("recommendation", {})
print(f"\n  Final status       : {run_data['status']}")
print(f"  recommendation     : {rec.get('recommendation_type', '—')}")
print(f"  shortlist count    : {rec.get('shortlist_count', 0)}")
print(f"  explanation        : {rec.get('explanation', '')}")

shortlist = rec.get("shortlist", [])


# ── STEP 4 — Verify DB state ────────────────────────────────────────────────
sep("STEP 4 — Verify DB state")
db = SessionLocal()
try:
    runs = (
        db.query(ManagerRun)
        .filter(ManagerRun.owner_id == jordan_id)
        .order_by(ManagerRun.started_at.desc())
        .all()
    )
    print(f"\n  manager_runs ({len(runs)}):")
    for r in runs:
        print(f"    status={r.status}  candidate_count={r.candidate_count}")

    if runs:
        latest_run = runs[0]
        clones = (
            db.query(CloneRun)
            .filter(CloneRun.manager_run_id == latest_run.id)
            .all()
        )
        print(f"\n  clone_runs for this run ({len(clones)}):")
        for c in clones:
            outcome = c.outcome or {}
            terms = outcome.get("proposed_terms", {})
            print(f"    clone={str(c.id)[:8]}")
            print(f"      listing={str(c.candidate_listing_id)[:8]}")
            print(f"      status={outcome.get('status', '?')}")
            score_val = outcome.get('score', 0)
            print(f"      score={score_val:.0%}" if isinstance(score_val, float) else f"      score={score_val}")
            print(f"      activity={terms.get('activity', '?')}")
            print(f"      location={terms.get('location', '?')}")
            print(f"      note={terms.get('note', '?')}")

    jordan_avail = (
        db.query(ManagerAvailability)
        .filter(ManagerAvailability.owner_id == jordan_id)
        .first()
    )
    print(f"\n  Jordan availability  : {jordan_avail.status if jordan_avail else '—'}")

    match_owner_ids = list({
        str(item["candidate_owner_id"])
        for item in shortlist
        if item.get("candidate_owner_id")
    })
    if match_owner_ids:
        print(f"\n  match availability ({len(match_owner_ids)} match user(s)):")
        for oid in match_owner_ids:
            avail = (
                db.query(ManagerAvailability)
                .filter(ManagerAvailability.owner_id == oid)
                .first()
            )
            print(f"    owner={oid[:8]}  status={avail.status if avail else '—'}")

    if runs:
        threads = (
            db.query(ConnectionThread)
            .filter(
                ConnectionThread.seeker_id == jordan_id,
                ConnectionThread.manager_run_id == latest_run.id,
            )
            .order_by(ConnectionThread.created_at.asc())
            .all()
        )
        print(f"\n  connection_threads for this run ({len(threads)}):")
        for t in threads:
            score = f"{t.alignment_score:.0%}" if t.alignment_score is not None else "—"
            print(f"    thread_id={str(t.id)[:8]}  state={t.state}  score={score}")

finally:
    db.close()


# ── STEP 5 — Jordan picks from shortlist ────────────────────────────────────
sep("STEP 5 — Jordan picks from shortlist")
confirmed_thread_ids = []

if not shortlist:
    print("  No shortlist items — nothing to confirm.")
else:
    print("  Jordan can pick from:")
    for i, item in enumerate(shortlist, 1):
        score = item.get("score")
        score_str = f"{score:.0%}" if score is not None else "—"
        terms = item.get("proposed_terms", {})
        activity = terms.get("activity", "—")
        location = terms.get("location", "—")
        print(
            f"    {i}. score={score_str}  "
            f"location={location}  "
            f"activity={activity}  "
            f"status={item.get('status')}"
        )

    # Resolve thread_ids from DB for shortlisted listings
    db = SessionLocal()
    try:
        shortlist_listing_ids = [
            item["candidate_listing_id"] for item in shortlist
            if item.get("candidate_listing_id")
        ]
        threads = (
            db.query(ConnectionThread)
            .filter(
                ConnectionThread.seeker_id == jordan_id,
                ConnectionThread.listing_id.in_(shortlist_listing_ids),
            )
            .all()
        )
        agreed_threads = [t for t in threads if t.state == "agreed"]
        confirmed_thread_ids = [str(t.id) for t in agreed_threads]
    finally:
        db.close()

    if not confirmed_thread_ids:
        print("  No agreed threads found to confirm.")
    else:
        print(f"\n  Confirming {len(confirmed_thread_ids)} thread(s)…")
        resp = api(
            "post",
            "/manager/confirm",
            jordan_token,
            json={"thread_ids": confirmed_thread_ids},
        )
        resp.raise_for_status()
        confirm_data = resp.json()
        print(f"  confirmed count : {len(confirm_data.get('confirmed', []))}")
        print(f"  failed count    : {len(confirm_data.get('failed', []))}")
        if confirm_data.get("failed"):
            for f in confirm_data["failed"]:
                print(f"    FAILED thread={str(f.get('thread_id',''))[:8]}  reason={f.get('reason')}")


# ── STEP 6 — Final verification ─────────────────────────────────────────────
sep("STEP 6 — Final verification")
db = SessionLocal()
try:
    threads = (
        db.query(ConnectionThread)
        .filter(ConnectionThread.seeker_id == jordan_id)
        .order_by(ConnectionThread.created_at.desc())
        .all()
    )
    print(f"  connection_threads ({len(threads)}):")
    all_connected = True
    for t in threads:
        score = f"{t.alignment_score:.0%}" if t.alignment_score is not None else "—"
        print(f"    thread_id={str(t.id)[:8]}  state={t.state}  score={score}")
        if str(t.id) in confirmed_thread_ids and t.state != "connected":
            all_connected = False
finally:
    db.close()

print()
if not confirmed_thread_ids:
    print("  RESULT: No threads confirmed (shortlist empty or no agreed threads).")
elif all_connected:
    print("  RESULT: PASS — all confirmed threads are in connected state.")
else:
    print("  RESULT: FAIL — one or more confirmed threads are not connected.")
