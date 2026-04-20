# Tarpspace — Manager-Clone Orchestration Engine

## What This Is

When a user searches for an activity partner, instead of showing them a list and expecting them to message everyone manually, this system dispatches AI agents to negotiate on their behalf simultaneously — surfacing only the best outcome for the user to confirm.

This repository contains the **orchestration layer** — the manager agent, clone dispatch system, availability gating, mandate building, and outcome aggregation. The negotiation engine (the actual conversation between clones) is built separately and plugs into a clearly marked slot in `app/manager_agent/clone_runner.py`.

---

## What Is Running Today

```
User triggers search
        ↓
Search engine reads user profile, runs pgvector cosine similarity,
excludes user's own listings, returns top 3 candidates
        ↓
Manager Agent wakes up
  - reads user profile
  - builds and freezes a mandate
  - checks availability of all candidates simultaneously
  - marks self as BUSY
  - creates manager_runs record
        ↓
Clones dispatched in parallel (one per available candidate)
        ↓
Each clone independently:
  - checks candidate availability
  - marks candidate BUSY
  - creates ConnectionThread + CloneRun records
  - runs negotiation slot (stub until engine is plugged in)
  - writes result to thread and clone_run
  - releases candidate back to AVAILABLE
        ↓
Manager collects all outcomes
  - aggregates results
  - writes recommendation
  - marks user as COOLDOWN
        ↓
User sees shortlist → confirms → thread state = connected
```

---

## Agents

| Agent | Role | Reads | Writes |
|---|---|---|---|
| **Manager Agent** | Orchestrates. Never negotiates. | interest_profiles, manager_availability, search results | manager_mandates, manager_runs, clone_runs, manager_availability |
| **Clone (Seeker)** | Seeker's worker per candidate | interest_profiles, activity_listings, connection_threads, connection_messages, manager_mandates | connection_messages, connection_threads, clone_runs |
| **Clone (Match)** | Candidate's worker | activity_listings, connection_threads, connection_messages | connection_messages |
| **De Bruyne** | Seeker-side human translator | manager_mandates, connection_messages | activity_log, manager_mandates, connection_threads |
| **Ozil** | Match-side human translator | activity_listings, connection_messages | activity_log, activity_listings, connection_threads |

---

## The Plug-In Contract

The negotiation team has one function to implement:

**`app/manager_agent/clone_runner.py` — `_run_loop()`**

Between the two banner lines, replace the stub with the real negotiation call.

**Inputs received:**

| Parameter | Type | What it is |
|---|---|---|
| `thread` | `ConnectionThread` | Live DB row — write state changes here |
| `listing` | `ActivityListing` | Candidate's full listing |
| `profile` | `InterestProfile` | Seeker's full profile |
| `mandate` | `NegotiationMandate` | Frozen instruction set |
| `clone_run` | `CloneRun` | Live DB row — write outcome here |
| `db` | `Session` | DB session |

**Before returning, write thread state, alignment score, agreed terms, clone_run status, outcome, and commit.**

You do not need to handle availability, thread creation, completion logging, or De Bruyne / Ozil — all handled automatically.

---

## Database Tables

| Table | Written By | What It Records |
|---|---|---|
| `search_runs` | Search engine | Each search execution |
| `manager_mandates` | Manager Agent | Frozen instruction set per run |
| `manager_runs` | Manager Agent | Run lifecycle and recommendation |
| `manager_availability` | Manager + Clones | Availability state per user |
| `clone_runs` | Clone runner | One row per candidate per run |
| `connection_threads` | Clone runner | Thread between seeker and candidate |
| `connection_messages` | Negotiation engine | Message transcript |
| `activity_log` | All agents | Full structured audit trail |

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12, FastAPI |
| Auth | Supabase JWT |
| Database | PostgreSQL via Supabase, pgvector |
| LLM | Anthropic Claude (claude-sonnet-4-20250514) |
| Embeddings | Voyage AI (voyage-3-large, 1024-dim) |

---

## Running Locally

```bash
pip install -e ".[dev]"
cp .env.example .env
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

---

## Orchestration Test

```bash
python tests/integration/test_orchestration.py
```

Verifies: search → brief → parallel clone dispatch → availability gating → outcome aggregation → confirm → connected.

---

## Key API Endpoints

| Method | Route | Description |
|---|---|---|
| `POST` | `/api/v1/manager/brief` | Trigger manager after search |
| `GET` | `/api/v1/manager/runs/{run_id}` | Poll run status |
| `GET` | `/api/v1/manager/runs/{run_id}/clones` | Check clone statuses |
| `POST` | `/api/v1/manager/reply` | Submit human answer to De Bruyne / Ozil |
| `POST` | `/api/v1/manager/confirm` | Confirm connection |
| `POST` | `/api/v1/manager/availability/reset` | Reset state (dev/test) |
