# Tarpspace Negotiation Engine

A standalone FastAPI module that proves the **agent-to-agent social alignment hypothesis**.
Two personal AI agents conduct a structured alignment conversation on behalf of their users
to confirm mutual interest, availability, and logistics — then introduce the humans directly
when both agents agree.

This is a **Proof of Concept focused entirely on social connection**, not commercial
transactions. There is no buying, selling, or price negotiation anywhere in this codebase.

**Example use cases:**
- "I want to find someone to play 5-a-side football with on weekends in Houston."
- "Looking for a guitarist to jam with — I play rhythm, need a lead player."
- "Want a chess partner at similar level (intermediate) for weekly games."
- "Need someone to practice Spanish conversation over video call."

---

## Architecture Overview

```
User Message
    │
    ▼
Pipeline A — Elicitation (5 stages)
    Extract fields → Analyze gaps → Ask one question → Score → Confirm
    │
    ▼  completeness_score >= 0.70
Pipeline Matching — pgvector semantic search
    │
    ▼
Pipeline B — Negotiation (9 stages, max 3 rounds)
    Context assembly → Seeker agent → Term extract → Match agent →
    Term extract → Alignment score → State advance → Privacy filter → Log
    │
    ▼  alignment_score >= 0.65
Human Confirmation → Contact details exchanged
```

**Key constraints enforced throughout:**
- Privacy Gate: strips all contact info from every agent message before DB persistence
- Zero LLM calls in the matching/retrieval pipeline — pgvector only
- All LLM outputs validated against Pydantic schemas before persistence
- All 19 observability events logged to stdout + `activity_log` table

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend API | Python 3.12, FastAPI (async) |
| Auth | Supabase Auth (JWT middleware) |
| Database | PostgreSQL 16 via Supabase, pgvector for embeddings |
| LLM | Anthropic Claude (`claude-sonnet-4-20250514`) |
| Embeddings | Voyage AI (`voyage-3-large`, 1024-dim, pgvector) |
| Frontend | Next.js 14, TypeScript, Tailwind CSS |
| Migrations | Alembic |
| Testing | pytest, pytest-asyncio, httpx |

---

## Prerequisites

- Python 3.12+
- Node.js 18+ (for frontend)
- A [Supabase](https://supabase.com) project with:
  - `pgvector` extension enabled (`CREATE EXTENSION IF NOT EXISTS vector`)
  - The `handle_new_user` trigger set up (see Deployment section)
- An [Anthropic API key](https://console.anthropic.com/settings/keys)

---

## Setup

### 1. Clone and install

```bash
git clone <repo-url>
cd Tarpspace_Negotiation_Engine

# Backend dependencies
python3.12 -m pip install -e ".[dev]"

# Frontend dependencies
cd frontend && npm install && cd ..
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env — fill in all values (see .env.example for descriptions)
```

Required variables:

| Variable | Where to find it |
|----------|-----------------|
| `SUPABASE_URL` | Supabase Dashboard → Project Settings → API |
| `SUPABASE_ANON_KEY` | Supabase Dashboard → Project Settings → API |
| `SUPABASE_SERVICE_ROLE_KEY` | Supabase Dashboard → Project Settings → API |
| `DATABASE_URL` | Supabase Dashboard → Database → Connection string (pooler, port 6543) |
| `DATABASE_URL_DIRECT` | Supabase Dashboard → Database → Connection string (direct, port 5432) |
| `ANTHROPIC_API_KEY` | console.anthropic.com |
| `VOYAGE_API_KEY` | dash.voyageai.com |
| `POC_USER_A_PASSWORD` | Local `.env` value for the seeded POC seeker account |
| `POC_USER_B_PASSWORD` | Local `.env` value for the seeded POC match account |

### 3. Apply database migration

```bash
# Use DATABASE_URL_DIRECT (direct connection, port 5432) for migrations only
export DATABASE_URL_DIRECT="postgres://..."
alembic upgrade head
```

> **Note:** If the migration has already been applied via Supabase MCP, stamp Alembic to
> avoid re-running: `alembic stamp a1b2c3d4e5f6`

### 4. Set up Supabase Auth trigger

In the Supabase SQL editor, run this once to auto-create `public.users` rows:

```sql
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger AS $$
BEGIN
  INSERT INTO public.users (
    id,
    email,
    display_name,
    supabase_user_id,
    autonomy_default
  )
  VALUES (
    NEW.id,
    NEW.email,
    NEW.raw_user_meta_data->>'full_name',
    NEW.id::text,
    'supervised'
  );
  RETURN NEW;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

CREATE OR REPLACE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE PROCEDURE public.handle_new_user();
```

### 5. Enable RLS policies

In the Supabase SQL editor, apply RLS policies for all four tables.
See `docs/summaries/Phase2_Summary.md` for the exact policy SQL.

### 6. Load seed data

```bash
# Creates 20 synthetic Houston users + 60 activity listings
python -m app.db.seeds.seed_negotiation_engine

# Generates pgvector embeddings for all listings (requires ANTHROPIC_API_KEY)
python -m app.db.seeds.generate_embeddings
```

### 7. Create POC test accounts

Two dedicated accounts are used for the three-column POC UI:

```bash
# Create via Supabase auth admin (seed script handles this)
# poc-user-a@tarpspace.dev  — the seeker account
# poc-user-b@tarpspace.dev  — the match account (has open activity listings)
# Passwords come from POC_USER_A_PASSWORD / POC_USER_B_PASSWORD in .env
```

---

## Running Locally

### Backend

```bash
# From repo root, with .env loaded
uvicorn app.main:app --reload --port 8000
```

Health check: `GET http://localhost:8000/api/v1/negotiation/health`

### Frontend

```bash
cd frontend
npm run dev
# Opens at http://localhost:3000
```

### Full stack (Docker)

```bash
docker compose up --build
# Backend: http://localhost:8000
# Frontend: http://localhost:3000
```

---

## Running the POC

Open two browser tabs at `http://localhost:3000/poc`.

**Tab 1 — sign in as `poc-user-a@tarpspace.dev`:**

1. Type a natural language request in Column 1's chat — e.g.
   *"I want to find someone to play 5-a-side football with on weekends in Houston"*
2. Answer any follow-up questions until the completeness bar reaches 70%+
3. Click **Confirm Profile** — match results appear below
4. Click **Connect** on any result — Column 2 activates

**Watch Column 2** — the agent conversation runs automatically (up to 3 rounds).
When the state badge reaches `AWAITING_HUMAN_CONFIRMATION`, click **Confirm Connection**.
Contact details for the matched user appear.

**Watch Column 3** — live event log with colour-coded events, alignment score breakdown,
and privacy gate counter.

**Tab 2 — sign in as `poc-user-b@tarpspace.dev`** to observe the match-side perspective.

---

## API Reference

All routes: `POST/GET /api/v1/negotiation/*`. All require Supabase JWT unless noted.

| Method | Route | Description |
|--------|-------|-------------|
| `GET` | `/health` | Health check (public) |
| `GET` | `/ping` | Auth check — returns `owner_id` |
| `POST` | `/profiles` | Create Interest Profile + opening greeting |
| `POST` | `/profiles/{id}/message` | Send elicitation message, get agent response |
| `GET` | `/profiles/{id}` | Get profile with completeness score |
| `POST` | `/profiles/{id}/confirm` | Confirm profile (requires score ≥ 0.70) |
| `POST` | `/profiles/{id}/search` | Search compatible Activity Listings |
| `GET` | `/listings` | Get my Activity Listings |
| `POST` | `/listings` | Create Activity Listing |
| `POST` | `/listings/{id}/toggle` | Toggle `is_open` status |
| `POST` | `/connections` | Create thread + run round 1 |
| `GET` | `/connections/{id}` | Get thread with messages + score |
| `GET` | `/connections` | List all my threads |
| `POST` | `/connections/{id}/advance` | Run next negotiation round |
| `POST` | `/connections/{id}/approve` | Approve draft (supervised mode) |
| `POST` | `/connections/{id}/confirm` | Human confirms → CONNECTED |
| `POST` | `/connections/{id}/decline` | Human declines → DECLINED |
| `GET` | `/events` | Get `activity_log` events |

---

## Running Tests

```bash
# Unit tests only (no credentials required — fast, always runnable)
python3.12 -m pytest tests/unit/ -v

# Integration tests (require DATABASE_URL)
DATABASE_URL=<pooler_url> python3.12 -m pytest tests/integration/ -v

# E2E exit criteria tests (require DATABASE_URL + completed e2e flows)
DATABASE_URL=<pooler_url> python3.12 -m pytest tests/e2e/ -v

# Full suite
python3.12 -m pytest tests/ -v --tb=short
```

**Expected results without credentials:** 97 passed, 33 skipped

The skipped tests require `DATABASE_URL` (integration) or a live stack (e2e).
Unit tests always run and always pass with no external dependencies.

---

## Project Structure

```
negotiation-engine/
├── app/
│   ├── main.py                          # FastAPI entry point
│   ├── middleware/auth.py               # Supabase JWT verification
│   ├── negotiation_engine/
│   │   ├── models.py                    # Pydantic models + enums
│   │   ├── state_machine.py             # Connection state machine
│   │   ├── alignment_scorer.py          # 4-dimension weighted scorer
│   │   ├── term_extractor.py            # ConnectionTerms extraction
│   │   ├── privacy_gate.py              # Contact info stripping
│   │   ├── events.py                    # log_event() — structured events
│   │   ├── tools/                       # ToolRegistry + ToolExecutor
│   │   ├── pipelines/
│   │   │   ├── elicitation/             # Pipeline A — 5 stages
│   │   │   └── negotiation/             # Pipeline B — 9 stages
│   │   └── agents/                      # Seeker + Match agents
│   ├── api/negotiation.py               # All API routes
│   └── db/                              # SQLAlchemy, Alembic, seeds
├── frontend/
│   ├── pages/poc.tsx                    # Three-column POC layout
│   ├── components/
│   │   ├── ElicitationChat.tsx          # Column 1 — profile building
│   │   ├── ConnectionThread.tsx         # Column 2 — agent conversation
│   │   └── EventLog.tsx                 # Column 3 — live event log
│   └── lib/api.ts                       # Typed API client
├── tests/
│   ├── unit/                            # 97 tests, no external deps
│   ├── integration/                     # Require live Supabase DB
│   └── e2e/                             # POC exit criteria checks
└── docs/summaries/                      # PhaseN_Summary.md per phase
```

---

## POC Exit Criteria

| # | Criterion | Target |
|---|-----------|--------|
| 1 | Interest Profile completeness ≥ 0.70 for 80% of completed elicitations | > 80% |
| 2 | Average exchanges to reach confirmed profile | ≤ 4 turns |
| 3 | Top-5 search results returned for every confirmed profile | 100% |
| 4 | Connection threads reach AGREED or DECLINED (not stuck) | > 80% |
| 5 | Zero contact info in `connection_messages` | 0 violations |
| 6 | All 19 observability events fire in full e2e test | 19/19 |
| 7 | Profile message → agent response latency p95 | < 5s |
| 8 | POST /connections → round 1 complete latency p95 | < 10s |

Criteria 5–8 are verified automatically by `tests/e2e/test_poc_exit_criteria.py`
when run against a live database with completed flows.

---

## Known Limitations

- **Frontend npm install blocked in credential-light CI** — install requires access to
  `@supabase/auth-helpers-nextjs`. Run `npm install` in a development environment with
  normal npm registry access.
- **Retrieval embedding call at search time** — `listing_search` generates a fresh query
  embedding per request (ISSUE-11). Low volume in POC keeps this manageable.
- **Sparse result fallback** — no broadening fallback when category/location filters return
  fewer than 5 candidates (ISSUE-15).

---

## Phase History

All 14 build phases are documented in `docs/summaries/`. Each `PhaseN_Summary.md` contains
what was built, tests written, deployment steps, and issues encountered.

| Phase | Scope |
|-------|-------|
| 1 | Repo scaffold + Supabase foundation |
| 2 | DB migration + RLS policies |
| 3 | Pydantic models + auth middleware |
| 4 | Tool registry + executor + Pipeline A tools |
| 5 | Pipeline A filters + full elicitation flow |
| 6 | Seed data + embeddings + listing search |
| 7 | State machine + alignment scorer + term extractor |
| 8 | Seeker + match agents + Pipeline B tools |
| 9 | Pipeline B full flow + human confirmation |
| 10 | Observability + privacy gate hardening |
| 11 | Frontend Column 1 — elicitation chat |
| 12 | Frontend Column 2 — connection thread |
| 13 | Frontend Column 3 — event log |
| 14 | End-to-end POC validation |
