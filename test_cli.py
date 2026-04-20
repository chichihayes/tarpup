"""
Tarpspace negotiation CLI test harness.

Runs the full flow interactively in the terminal:
  sign-in → search → brief → watch negotiation → answer questions → done

Usage:
    python test_cli.py
"""

import os
import sys
import time
import textwrap
import requests
from dotenv import load_dotenv

# Ensure Unicode output works on Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

load_dotenv(override=True)

BASE_URL = "http://localhost:8000/api/v1"
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY")

USERS = {
    "1": ("Jordan", "jordan.okafor@tarpspace.dev", "TarpLagos2026!"),
    "2": ("Alex",   "alex.mensah@tarpspace.dev",   "TarpLagos2026!"),
    "3": ("Sam",    "sam.adeyemi@tarpspace.dev",    "TarpLagos2026!"),
}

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


def c(colour, text):
    return f"{colour}{text}{RESET}"


def divider(char="─", width=60):
    print(c(GRAY, char * width))


def header(title):
    divider("═")
    print(c(BOLD + TEAL, f"  {title}"))
    divider("═")


def section(title):
    print()
    print(c(BOLD + WHITE, f"▸ {title}"))
    divider()


def agent_bubble(role, text, timestamp=None):
    colours = {
        "seeker_agent":  (TEAL,   "Seeker Agent →  "),
        "match_agent":   (PURPLE, "Match Agent  ←  "),
        "debruyne":      (YELLOW, "De Bruyne 🔔    "),
        "ozil":          (YELLOW, "Özil 🔔         "),
        "seeker_human":  (GREEN,  "Jordan (you) →  "),
        "match_human":   (GREEN,  "Match user   ←  "),
        "system":        (GRAY,   "System          "),
    }
    colour, label = colours.get(role, (GRAY, (role or "?").ljust(16)))
    ts = f"  {c(GRAY, timestamp[:19] if timestamp else '')}"
    print(f"\n  {c(colour + BOLD, label)}{ts}")
    for line in textwrap.wrap(text or "", width=70):
        print(f"  {c(colour, line)}")


def sign_in(email, password):
    resp = requests.post(
        f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
        headers={
            "apikey": SUPABASE_ANON_KEY,
            "Content-Type": "application/json",
        },
        json={"email": email, "password": password},
        timeout=15,
    )
    if resp.status_code != 200:
        print(c(RED, f"  Sign-in failed: {resp.text}"))
        sys.exit(1)
    return resp.json()["access_token"]


def api(method, path, token, **kwargs):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    resp = getattr(requests, method)(
        f"{BASE_URL}{path}", headers=headers, timeout=300, **kwargs
    )
    return resp


def pick_user():
    header("TARPSPACE  —  BACKEND TEST HARNESS")
    print(c(YELLOW, "\n  Choose a user to sign in as:\n"))
    for k, (name, email, _) in USERS.items():
        print(f"  {c(BOLD, k)}.  {name}  {c(GRAY, email)}")
    print()
    choice = input(c(TEAL, "  → ")).strip()
    if choice not in USERS:
        print(c(RED, "  Invalid choice")); sys.exit(1)
    return USERS[choice]


def pick_profile(token):
    section("What are you searching for?")
    resp = api("get", "/negotiation/my-profiles", token)
    if resp.status_code != 200:
        print(c(RED, f"  Failed: {resp.text}")); sys.exit(1)
    profiles = resp.json()
    if not profiles:
        print(c(RED, "  No search profiles found.")); sys.exit(1)
    for i, p in enumerate(profiles):
        avail = ", ".join(p.get("availability") or [])
        print(f"  {c(BOLD, str(i+1))}.  {c(TEAL, p['activity'])}")
        print(f"      📍 {p.get('location') or '?'}  |  skill: {p.get('skill_level_self') or '?'}  |  {avail}")
        if p.get("notes"):
            print(f"      {c(GRAY, p['notes'])}")
    print()
    if len(profiles) == 1:
        print(c(GRAY, "  (only one profile — using it automatically)"))
        return profiles[0]
    idx = input(c(TEAL, "  Pick search → ")).strip()
    try:
        return profiles[int(idx) - 1]
    except (ValueError, IndexError):
        print(c(RED, "  Invalid")); sys.exit(1)


def run_search(token, profile):
    section(f"Searching: \"{profile['activity']}\" in {profile.get('location') or 'Lagos'}")
    print(c(GRAY, "  Running AI search pipeline…"))
    resp = api("post", f"/negotiation/profiles/{profile['id']}/search", token, json={})
    if resp.status_code != 200:
        print(c(RED, f"  Search failed: {resp.text}")); sys.exit(1)
    results = resp.json()
    matches = results if isinstance(results, list) else results.get("results", [])
    print(c(GREEN, f"  Found {len(matches)} matches\n"))
    for i, m in enumerate(matches):
        score = m.get("alignment_score", 0)
        listing = m.get("listing", {})
        bar = "█" * int(score * 20)
        print(f"  {c(BOLD, str(i+1))}.  {listing.get('activity', '?')}  "
              f"{c(GRAY, listing.get('location', '?'))}")
        print(f"      Score: {c(GREEN, f'{score:.0%}')}  {c(TEAL, bar)}")
    return matches



def run_brief(token, profile, results):
    import threading

    section("Agents negotiating live")
    print(c(TEAL,   "  Seeker Agent  →  Jordan's outreach messages"))
    print(c(PURPLE, "  Match Agent   ←  match user responding (simulated)"))
    print(c(YELLOW, "  De Bruyne     →  asks YOU when a gap needs your answer"))
    print(c(YELLOW, "  Özil          ←  asks the match user when needed"))
    print(c(GRAY,   "\n  Agents starting…\n"))

    print(c(GRAY, "  Resetting Jordan availability..."))
    reset_resp = api("post", "/manager/availability/reset", token)
    if reset_resp.status_code == 200:
        print(c(GREEN, "  ✓ Availability reset"))
    else:
        print(c(YELLOW, f"  ⚠ Reset returned {reset_resp.status_code}: {reset_resp.text[:200]}"))

    brief_result = {}
    brief_error  = {}

    def _do_brief():
        try:
            resp = requests.post(
                f"{BASE_URL}/manager/brief",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={
                    "profile_id": profile["id"],
                    "search_results": results,
                    "autonomy": "supervised",
                    "max_outreach_count": 3,
                },
                timeout=600,  # 10 minutes
            )
            if resp.status_code != 200:
                brief_error["msg"] = f"Brief failed ({resp.status_code}): {resp.text}"
            else:
                brief_result.update(resp.json())
        except requests.exceptions.ReadTimeout:
            brief_error["timeout"] = True  # server still running — not fatal

    t = threading.Thread(target=_do_brief, daemon=True)
    t.start()

    seen_msgs   = set()   # message UUIDs already printed
    seen_states = {}      # tid → last printed state
    answered    = set()   # tids where we already sent human reply

    def print_thread_messages(threads):
        """Print any new messages from all threads. Returns count printed."""
        count = 0
        for thread in threads:
            tid = str(thread["id"])
            # Thread header first time
            if tid not in seen_states:
                print(f"\n{c(BOLD + WHITE, '  ┌── Thread ' + tid[:8] + ' ──')}")
            # Messages — thread already has them, no extra fetch needed
            for msg in thread.get("messages", []):
                mid = str(msg.get("id", ""))
                if not mid or mid in seen_msgs:
                    continue
                seen_msgs.add(mid)
                agent_bubble(
                    msg.get("role") or "system",
                    msg.get("content") or "",
                    str(msg.get("created_at", "")),
                )
                count += 1
            # State change
            state = thread.get("state", "")
            if seen_states.get(tid) != state:
                old = seen_states.get(tid, "—")
                seen_states[tid] = state
                col = {"awaiting_seeker_human_input": YELLOW,
                       "awaiting_match_human_input":  YELLOW,
                       "agreed": GREEN, "declined": RED, "open": TEAL}.get(state, GRAY)
                print(f"\n  {c(GRAY, '['+tid[:8]+']')}  {c(GRAY,old)} → {c(col+BOLD, state)}")
                count += 1
        return count

    dot = 0
    while True:
        if brief_error.get("msg"):
            print(c(RED, f"\n  {brief_error['msg']}")); sys.exit(1)

        threads = fetch_threads(token)
        new = print_thread_messages(threads)

        # Handle human input mid-run
        for thread in threads:
            tid = str(thread["id"])
            state = thread.get("state", "")
            if state not in ("awaiting_seeker_human_input", "awaiting_match_human_input"):
                continue
            if tid in answered:
                continue
            q = thread.get("pending_question_text") or ""
            if state == "awaiting_seeker_human_input":
                print(f"\n{c(YELLOW+BOLD, '  ⚡ De Bruyne needs your answer:')}")
            else:
                print(f"\n{c(PURPLE+BOLD, '  ⚡ Özil needs the match user answer:')}")
            if q:
                print(f"  {c(WHITE+BOLD, q)}")
            ans = input(c(TEAL, "\n  Your answer → ")).strip()
            if ans:
                r = api("post", "/manager/reply", token,
                        json={"thread_id": tid, "answer_text": ans})
                if r.status_code == 200:
                    answered.add(tid)
                    print(c(GREEN, "  ✓ Sent. Agents resuming…"))
                else:
                    print(c(RED, f"  Reply failed: {r.text}"))

        if not t.is_alive():
            break

        if new == 0:
            dot += 1
            print(c(GRAY, f"  · waiting for agents… ({dot})"), end="\r")
            sys.stdout.flush()
        time.sleep(1.5)

    # Final sweep after brief completes
    time.sleep(1)
    final = fetch_threads(token)
    print_thread_messages(final)

    t.join()
    print()

    if brief_error.get("msg"):
        print(c(RED, f"  {brief_error['msg']}")); sys.exit(1)

    if brief_error.get("timeout"):
        print(c(YELLOW, "  ⚠ Brief timed out client-side but server kept running. Showing threads found.\n"))
    else:
        print(c(GREEN, "\n  ✓ Brief complete.\n"))
    return brief_result


def fetch_threads(token):
    """GET /connections returns list[ConnectionThreadResponse] — includes messages."""
    resp = api("get", "/negotiation/connections", token)
    if resp.status_code != 200:
        print(c(RED, f"  [fetch_threads] status={resp.status_code}  body={resp.text[:400]}"))
        return []
    data = resp.json()
    threads = data if isinstance(data, list) else data.get("threads", [])
    if not threads:
        print(c(YELLOW, f"  [fetch_threads] status={resp.status_code}  body={resp.text[:400]}"))
    return threads


def fetch_thread(token, thread_id):
    resp = api("get", f"/negotiation/connections/{thread_id}", token)
    if resp.status_code != 200:
        return None
    return resp.json()


def show_thread(thread):
    state = thread.get("state", "?")
    score = thread.get("alignment_score")
    tid   = str(thread.get("id", "?"))[:8]
    state_colour = {
        "awaiting_seeker_human_input": YELLOW,
        "awaiting_match_human_input":  PURPLE,
        "agreed":    GREEN,
        "connected": GREEN,
        "declined":  RED,
    }.get(state, TEAL)
    score_str = f"  score {score:.0%}" if score else ""
    print(f"\n  Thread {c(BOLD, tid)}  [{c(state_colour, state)}]{score_str}")
    msgs = thread.get("messages", [])
    for msg in msgs:
        role = msg.get("message_type", "system")
        text = msg.get("content") or msg.get("text") or "(no content)"
        ts   = msg.get("created_at", "")
        agent_bubble(role, text, ts)


def _msg_box(icon_label, content):
    """Print a box around a message."""
    width = 52
    top   = f"  ┌─ {icon_label} " + "─" * max(0, width - len(icon_label) - 4) + "┐"
    bot   = "  └" + "─" * (width - 1) + "┘"
    print(c(GRAY, top))
    for line in textwrap.wrap(content[:300], width=width - 4):
        print(f"  │ {line:<{width-4}} │")
    print(c(GRAY, bot))


def _print_thread_panel(thread):
    tid   = str(thread.get("id", ""))
    state = thread.get("state", "?")
    score = thread.get("alignment_score") or 0
    rnd   = thread.get("current_round", "?")
    state_col = {
        "awaiting_seeker_human_input": YELLOW,
        "awaiting_match_human_input":  PURPLE,
        "agreed":   GREEN,
        "declined": RED,
        "open":     TEAL,
    }.get(state, GRAY)
    print(c(BOLD + TEAL, "  ════════════════════════════════════════════"))
    print(c(BOLD + WHITE, f"  NEGOTIATION — Thread {tid[:8]}"))
    print(f"  State: {c(state_col + BOLD, state)}   Score: {c(TEAL, f'{score:.0%}')}   Round: {rnd}")
    print(c(BOLD + TEAL, "  ════════════════════════════════════════════"))
    for msg in thread.get("messages", []):
        role    = msg.get("role") or "system"
        content = msg.get("content") or ""
        print()
        if role == "seeker_agent":
            _msg_box(c(TEAL, "Jordan's Agent"), content)
        elif role == "match_agent":
            _msg_box(c(PURPLE, "Match Agent"), content)
        elif role == "debruyne":
            _msg_box(c(YELLOW, "De Bruyne -> Jordan"), content)
        elif role == "ozil":
            _msg_box(c(YELLOW, "Ozil -> Match User"), content)
        elif role in ("seeker_human", "match_human"):
            _msg_box(c(GREEN, "Human Answer"), content)
        else:
            _msg_box(role, content)
    print()


def _api_as(method, path, token, **kwargs):
    """Call API with a specific JWT token."""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    resp = getattr(requests, method)(
        f"{BASE_URL}{path}", headers=headers, timeout=60, **kwargs
    )
    return resp


def _get_token_for_user(email):
    """Sign in as any known user and return their JWT."""
    for _, (_, e, pw) in USERS.items():
        if e == email:
            return sign_in(e, pw)
    return None


# Match user IDs → emails (from seed data)
_MATCH_USER_EMAILS = {
    "028036bb-af8b-46fb-89bb-9c43b1fae5d3": "alex.mensah@tarpspace.dev",
    "5c814e36-eb01-4549-8a05-dace105cbb8c": "sam.adeyemi@tarpspace.dev",
    "11441df5-9191-4c66-911e-9840fd4842ef": "jordan.okafor@tarpspace.dev",
}
_match_token_cache = {}


def _get_match_token(match_id):
    """Get a JWT for the match user.

    Looks up the user's email from the DB first; falls back to the
    hardcoded seed-data map if the DB query fails.
    """
    mid = str(match_id)
    if mid in _match_token_cache:
        return _match_token_cache[mid]

    # Try DB lookup first
    email = None
    try:
        from app.db.base import SessionLocal
        from app.db.models import User
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.id == mid).first()
            if user and user.email:
                email = user.email
        finally:
            db.close()
    except Exception:
        pass

    # Fall back to hardcoded seed map
    if not email:
        email = _MATCH_USER_EMAILS.get(mid)

    if not email:
        return None

    tok = sign_in(email, "TarpLagos2026!")
    _match_token_cache[mid] = tok
    return tok


def negotiate_loop(token, jordan_id, brief_result):

    # Pull match_id / agreed_terms / listing directly from the DB because
    # ConnectionThreadResponse intentionally omits these fields.
    def _db_meta(thread_id):
        try:
            from app.db.base import SessionLocal
            from app.db.models import ActivityListing, ConnectionThread
            db = SessionLocal()
            try:
                t = db.query(ConnectionThread).filter(ConnectionThread.id == thread_id).first()
                if not t:
                    return {}
                listing = db.query(ActivityListing).filter(ActivityListing.id == t.listing_id).first()
                return {
                    "match_id":     str(t.match_id),
                    "seeker_id":    str(t.seeker_id),
                    "agreed_terms": t.agreed_terms or {},
                    "activity":     listing.activity if listing else "?",
                    "location":     listing.location if listing else "?",
                }
            finally:
                db.close()
        except Exception as exc:
            print(c(GRAY, f"  (DB meta unavailable: {exc})"))
            return {}

    # Show brief result summary for debugging
    if brief_result:
        shortlist = brief_result.get("shortlist", [])
        failed    = brief_result.get("failed_candidates", [])
        skipped   = brief_result.get("skipped_candidates", [])
        print(c(GRAY, f"  Brief result: shortlist={len(shortlist)}  failed={len(failed)}  skipped={len(skipped)}"))
        for item in shortlist[:5]:
            print(c(GRAY, f"    {item.get('status','?')}  score={item.get('score')}  listing={str(item.get('candidate_listing_id',''))[:8]}"))

    # ── PHASE 1: Show all conversations ──────────────────────────────
    section("Phase 1 — All agent conversations")

    threads = fetch_threads(token)
    print(c(GRAY, f"  fetch_threads returned {len(threads)} thread(s)"))
    if not threads:
        print(c(YELLOW, "  No threads yet. Waiting 5s for server…"))
        time.sleep(5)
        threads = fetch_threads(token)
        print(c(GRAY, f"  fetch_threads (retry) returned {len(threads)} thread(s)"))
    if not threads:
        print(c(RED, "  No threads found. The brief may not have run yet."))
        return

    for t in threads:
        _print_thread_panel(t)

    print(c(GREEN, f"  Showed {len(threads)} active negotiation(s)"))

    # ── PHASE 2: Jordan answers De Bruyne ────────────────────────────
    jordan_pending = [t for t in threads if t.get("state") == "awaiting_seeker_human_input"]

    if jordan_pending:
        section("Phase 2 — Jordan answers De Bruyne")
        for t in jordan_pending:
            tid = str(t.get("id", ""))
            q   = t.get("pending_question_text") or ""
            print(c(BOLD + TEAL, "  ════════════════════════════════════════════"))
            print(c(BOLD + YELLOW, "  💬 YOUR AGENT NEEDS YOUR INPUT"))
            print(c(GRAY,          f"  Thread: {tid[:8]}"))
            print(c(BOLD + TEAL, "  ════════════════════════════════════════════"))
            print(f"\n  {c(YELLOW, 'De Bruyne asks:')}")
            print(f"  {c(WHITE + BOLD, chr(34) + q + chr(34))}\n")
            answer = input(c(TEAL, "  Your answer → ")).strip()
            if not answer:
                print(c(GRAY, "  (skipped)"))
                continue
            resp = api("post", "/manager/reply", token,
                       json={"thread_id": tid, "answer_text": answer})
            if resp.status_code == 200:
                print(c(GREEN, "  ✓ Answer sent. Agent resuming…"))
            else:
                print(c(RED, f"  Reply failed: {resp.status_code} {resp.text}"))
            time.sleep(3)
    else:
        print(c(GRAY, "\n  No De Bruyne questions pending for Jordan."))

    # ── PHASE 3: Auto-answer Özil questions ──────────────────────────
    ozil_pending = [t for t in threads if t.get("state") == "awaiting_match_human_input"]

    if ozil_pending:
        section("Phase 3 — Auto-answering Özil questions as match users")
        auto_answer = "Yes that works perfectly for me, happy to be flexible"
        for t in ozil_pending:
            tid  = str(t.get("id", ""))
            q    = t.get("pending_question_text") or ""
            meta = _db_meta(tid)
            match_id = meta.get("match_id", "")
            print(c(BOLD + TEAL, "  ════════════════════════════════════════════"))
            print(c(BOLD + PURPLE, "  💬 ÖZIL ASKING MATCH USER"))
            print(c(GRAY,          f"  Thread: {tid[:8]}"))
            print(c(BOLD + TEAL, "  ════════════════════════════════════════════"))
            print(f"\n  {c(PURPLE, 'Özil asks match user:')}")
            print(f"  {c(WHITE + BOLD, chr(34) + q + chr(34))}")
            print(f"\n  {c(GRAY, 'Signing in as match user and answering…')}")
            print(f"  {c(GREEN, 'Answer: ' + chr(34) + auto_answer + chr(34))}\n")
            match_tok = _get_match_token(match_id)
            if not match_tok:
                print(c(RED, f"  Could not get token for match_id {match_id[:8]} — skipping"))
                continue
            resp = _api_as("post", "/manager/reply", match_tok,
                           json={"thread_id": tid, "answer_text": auto_answer})
            if resp.status_code == 200:
                print(c(GREEN, "  ✓ Match user answered. Agent resuming…"))
            else:
                print(c(RED, f"  Reply failed: {resp.status_code} {resp.text}"))
            time.sleep(3)
    else:
        print(c(GRAY, "\n  No Özil questions pending."))

    # ── PHASE 4: Countdown 45 seconds ────────────────────────────────
    section("Phase 4 — Waiting for agents to resume")
    print(c(TEAL, "  Waiting 45 seconds for agents to resume negotiation…\n"))
    for remaining in range(45, 0, -5):
        print(c(GRAY, f"  · {remaining}s remaining…"))
        time.sleep(5)

    # ── PHASE 5: Show updated conversations ──────────────────────────
    section("Phase 5 — Updated conversations")
    threads = fetch_threads(token)
    for t in threads:
        _print_thread_panel(t)

    # ── PHASE 6: Final outcomes summary ──────────────────────────────
    section("Phase 6 — Final outcomes")
    print(c(BOLD + TEAL, "  ════════════════════════════════════════════"))
    print(c(BOLD + WHITE, "  FINAL OUTCOMES"))
    print(c(BOLD + TEAL, "  ════════════════════════════════════════════"))

    by_state = {}
    for t in threads:
        by_state.setdefault(t.get("state", "?"), []).append(t)

    agreed_threads = by_state.get("agreed", [])
    if agreed_threads:
        print(c(GREEN + BOLD, f"\n  ✓ AGREED ({len(agreed_threads)}):"))
        for t in agreed_threads:
            tid   = str(t.get("id", ""))
            score = t.get("alignment_score") or 0
            meta  = _db_meta(tid)
            terms = meta.get("agreed_terms") or {}
            print(f"    Thread {tid[:8]} — score {score:.0%}")
            if terms:
                print(f"    Terms: {c(GRAY, str(terms)[:200])}")

    negotiating = (by_state.get("aligning", []) + by_state.get("open", [])
                   + by_state.get("negotiating", []) + by_state.get("seeker_introducing", [])
                   + by_state.get("match_responding", []))
    if negotiating:
        print(c(YELLOW, f"\n  ⏳ STILL NEGOTIATING ({len(negotiating)}):"))
        for t in negotiating:
            print(f"    Thread {str(t.get('id',''))[:8]} — round {t.get('current_round', '?')}")

    still_pending = (by_state.get("awaiting_seeker_human_input", [])
                     + by_state.get("awaiting_match_human_input", []))
    if still_pending:
        print(c(YELLOW, f"\n  ⏳ AWAITING INPUT ({len(still_pending)}):"))
        for t in still_pending:
            q = t.get("pending_question_text", "")
            print(f"    Thread {str(t.get('id',''))[:8]}")
            if q:
                print(f"    {c(GRAY, chr(34) + q[:100] + chr(34))}")

    incompatible = (by_state.get("incompatible", []) + by_state.get("declined", [])
                    + by_state.get("failed", []))
    if incompatible:
        print(c(RED, f"\n  ✗ INCOMPATIBLE ({len(incompatible)}):"))
        for t in incompatible:
            print(f"    Thread {str(t.get('id',''))[:8]} — {t.get('state', '?')}")

    connected = by_state.get("connected", [])
    if connected:
        print(c(GREEN + BOLD, f"\n  🎉 CONNECTED ({len(connected)}):"))
        for t in connected:
            print(f"    Thread {str(t.get('id',''))[:8]}")

    # ── PHASE 7: Jordan confirms agreed threads ───────────────────────
    if agreed_threads:
        section("Phase 7 — Jordan confirms")
        for t in agreed_threads:
            tid   = str(t.get("id", ""))
            score = t.get("alignment_score") or 0
            meta  = _db_meta(tid)
            print(f"  ✓ {meta.get('activity', '?')} in {meta.get('location', '?')}")
            print(f"     Score: {score:.0%}")

        confirm = input(c(TEAL, "\n  Confirm these connections? (y/n) → ")).strip().lower()
        if confirm == "y":
            ids  = [str(t["id"]) for t in agreed_threads]
            resp = api("post", "/manager/confirm", token, json={"thread_ids": ids})
            if resp.status_code == 200:
                print(c(GREEN + BOLD, "\n  Connected! Your details have been shared."))
                print(c(GRAY, f"  {resp.json().get('message', '')}"))
            else:
                print(c(RED, f"  Confirm failed: {resp.status_code} {resp.text}"))
        else:
            print(c(GRAY, "  Skipped confirmation."))


def main():
    name, email, password = pick_user()
    print(c(GRAY, f"\n  Signing in as {name} ({email})…"))
    token = sign_in(email, password)
    print(c(GREEN, f"  ✓ Signed in as {name}\n"))

    profile = pick_profile(token)
    results = run_search(token, profile)

    if not results:
        print(c(RED, "  No results to negotiate.")); return

    print()
    print(c(YELLOW, "\n  Type  y  then Enter to let De Bruyne + Özil negotiate all matches for you."))
    print(c(GRAY,   "  This will take 1–3 minutes. The agents will talk to each match on your behalf.\n"))
    go = input(c(TEAL, "  Launch agents? (y/n) → ")).strip().lower()
    if go != "y":
        print("  Aborted."); return

    jordan_id = str(profile.get("owner_id") or "")
    brief_result = run_brief(token, profile, results)
    negotiate_loop(token, jordan_id, brief_result)

    divider("═")
    print(c(BOLD + GREEN, "  Done. "))
    divider("═")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(c(GRAY, "\n\n  Interrupted."))
