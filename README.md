# Twiggy Genie

**AI-Native Food Commerce Platform** — A transactional FastAPI and PostgreSQL commerce engine paired with a Next.js conversational web application and a stateless Streamable HTTP MCP server.

> **Core Principle:** **The commerce engine is the product. The AI is the interface.**
>
> Prices, availability, dietary and allergen filtering, delivery estimates, cart totals, and order states come strictly from deterministic backend services and PostgreSQL—never invented or authorized by a language model.

---

## Documentation Index

| Document | Purpose |
|---|---|
| [`ARCHITECTURE.md`](./ARCHITECTURE.md) | System architecture, Mermaid sequence/flow diagrams, REST routes, 7 vs. 8 tool boundaries, and deployment topology |
| [`AI_USAGE_LOG.md`](./AI_USAGE_LOG.md) | Runtime Gemini/Groq configuration, prompt vs. backend responsibilities, tool schemas, and AI disclosure |
| [`AI_EVALUATION.md`](./AI_EVALUATION.md) | Reproducible 40-intent dual-provider evaluation results (Gemini `20261227T192335Z_007f19dd`, Groq runs, telemetry, and `NOT_VERIFIABLE` breakdown) |
| [`TESTING.md`](./TESTING.md) | Full verified test matrix (`536` non-destructive, `528` Linux/clean-clone CI, `422` PG17 integration + `40` seeded discovery, `100` Vitest, Ruff, typecheck, lint, Next build) and exact commands |
| [`SECURITY.md`](./SECURITY.md) | Supabase JWT/PKCE auth, RLS migration `0007`, `tg_` token hashing, prompt-injection isolation, `DEC-05`, and secrets hygiene |
| [`docs/DEMO_GUIDE.md`](./docs/DEMO_GUIDE.md) | Step-by-step judge walkthrough covering search, cart, preview, confirmation, tracking, cancellation, prompt injection, and allergens |
| [`ENVIRONMENT_SETUP.md`](./ENVIRONMENT_SETUP.md) | Runtime versions, `.env` separation, Supabase pooler vs. direct connection modes, and `TOKEN_PEPPER` setup |

---

## 1. Product Overview

Twiggy Genie is an AI-native food ordering platform designed around deterministic commerce guarantees. Users interact through a conversational Next.js web interface or connect external AI clients to a Streamable HTTP Model Context Protocol (MCP) server at `/mcp`. Both interfaces share a single modular-monolith commerce engine backed by PostgreSQL.

## 2. Problem and Solution

| Problem in Typical LLM Food Demos | Twiggy Genie Solution |
|---|---|
| LLMs hallucinate dish prices, menu items, or restaurant open status | Parameterized PostgreSQL queries validate every restaurant, open-hours window (including overnight `18:00-02:00` IST schedules), dish availability, and integer-paise price |
| Allergen restrictions are ignored or treated as "safe" when metadata is missing | Canonical fail-closed `DEC-05` safety engine excludes dishes with unverified or empty allergen lists across discovery, menu, cart, preview, and order placement |
| Conversational "yes" or untrusted menu text triggers accidental purchases | `place_order` is excluded from Web Genie (`7` tools only); web orders require an authenticated `POST /api/orders/confirm` call tied to a versioned 5-minute confirmation record |
| Retried AI tool calls duplicate cart items or create duplicate orders | Retry-safe `mutation_id` idempotency, monotonic `carts.version`, `SELECT ... FOR UPDATE` row locking, and `UNIQUE(orders.confirmation_id)` prevent duplicate writes |

## 3. Key Features

- **Natural-language discovery & multi-turn chat:** Streaming Server-Sent Events (SSE) workspace with live tool-activity visibility, fenced conversation leases, and turn-boundary context trimming.
- **INR budget & category understanding:** Explicit `1 INR = 100 paise` guidance, shared filter normalization across Genie and MCP (`normalize_search_filters`), and single-restaurant cart guardrails (`DIFFERENT_RESTAURANT`).
- **Fail-closed safety filtering with separated restriction scopes (`veg`, `egg`, `nonveg`, `jain`, 7 canonical allergens):** Distinguishes one-off search/menu query filters (non-persistent), active-cart / user-scoped temporary preferences across conversations (surviving conversation switches and deletion until explicitly retracted via UI **Clear** controls or REST, cart clear, or completed order placement), and persistent account profile restrictions (modified only via explicit authenticated user action), plus Hinglish/Hindi lethality and ambiguous-symptom clarification guards.
- **Full paginated menu browsing:** `get_menu` supports `page`, `page_size` (default `12`), `veg_type`, and `dish_query` so large menus (25+ dishes) can be browsed completely without silent truncation; `search_restaurants` supports `restaurant_query`.
- **Non-blocking MCP & SSE runtime:** `/mcp` auth middleware, FastMCP tool DB handlers, and SSE prechecks offload synchronous PostgreSQL/JWKS operations via `anyio.to_thread.run_sync` so slow DB queries do not stall `/health/live`.
- **Itemized previews & dual acknowledgements:** 5-minute snapshots showing subtotal, simulated delivery fee (`3000` paise / `₹30`), final payable total, ETA, budget-exceeded check, and independent `> ₹2,000` high-value acknowledgement.
- **Deterministic order lifecycle:** Time-derived status simulation (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` / `CANCELLED`), cancellation in `PLACED`/`ACCEPTED`, and `ON DELETE RESTRICT` order retention.
- **Accessible web interface:** Desktop persistent cart + mobile cart drawer, keyboard focus trapping and Escape restoration, discreet screen-reader status announcements, and Supabase PKCE `/auth/callback` confirmation flow.

## 4. Architecture & Tool Boundaries

```text
twiggy-genie/
├── README.md                 # Judge-facing overview & quickstart (this file)
├── ARCHITECTURE.md           # Full component design & 5 Mermaid diagrams
├── AI_USAGE_LOG.md           # Provider setup, prompt scope, & AI usage transparency
├── AI_EVALUATION.md          # Complete 40-intent Groq live evaluation report
├── TESTING.md                # Verified test matrix & reproducible commands
├── SECURITY.md               # Security model, RLS, auth boundaries, & food safety
├── ENVIRONMENT_SETUP.md      # Runtime dependencies & DB connection modes
├── docs/
│   └── DEMO_GUIDE.md         # Judge walkthrough (web flow, MCP, safety, injection)
├── backend/                  # FastAPI modular monolith, domain services, /mcp, Alembic (0001..0008)
├── frontend/                 # Next.js 15 App Router UI, Vitest unit tests, Playwright E2E
├── .env.example              # Safe root env template (zero secrets)
└── frontend/.env.example     # Safe public frontend env template
```

| Interface | Tool Count | Available Tools | Human Approval Gate |
|---|---:|---|---|
| **Web Genie (`GenieOrchestrator`)** | `7` | `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `track_order`, `cancel_order` | `place_order` is **never exposed** to Web Genie. Placement happens solely via `POST /api/orders/confirm` after explicit UI confirmation. |
| **MCP Server (`/mcp`)** | `8` | Same `7` tools **plus** `place_order` | Stateless Streamable HTTP accepting Supabase JWTs or opaque `tg_` tokens (`HMAC-SHA256` with `TOKEN_PEPPER`). Non-eval MCP `place_order` is fail-closed blocked (`403 HUMAN_APPROVAL_REQUIRED`); only `is_eval=true` tokens (`eval_mcp`) can place orders via MCP `place_order`. |

See [`ARCHITECTURE.md`](./ARCHITECTURE.md) for REST endpoints, database tables, and sequence diagrams.

## 5. Technology Stack

- **Backend:** Python `3.12.10` verified, FastAPI, SQLAlchemy, `psycopg` v3, Alembic (`0001_initial_phase1`–`0008_clarification_persistence`), `mcp` (`FastMCP` `1.x`), `google-genai`, `groq`, `PyJWT[crypto]`, `pytest`, `ruff`.
- **Frontend:** Next.js `15` (App Router), React `19`, TypeScript, Tailwind CSS `v4`, `@supabase/ssr`, Vitest, Playwright.
- **Database & Auth:** PostgreSQL (`17` locally via Docker for testing; Supabase PostgreSQL for hosted targets) with Row-Level Security enabled on all `15` public tables (`0007_enable_rls`), Supabase Auth JWTs (web), and opaque `tg_` bearer tokens (MCP/eval).
- **AI Providers:** Google Gemini (`gemini-3.1-flash-lite` primary) and Groq (`openai/gpt-oss-120b` fallback) with pre-output failover, per-provider cooldown circuit breaker, and `--provider groq` isolated evaluation mode.

## 6. Local Development Quickstart

### Prerequisites
- **Python:** `3.12.10` (verified against `backend/requirements.txt`)
- **Node.js / npm:** `v24.14.1` / `11.11.0` tested (`frontend/package.json` does not set `engines`)
- **Docker Desktop:** Required for disposable local PostgreSQL `17` integration and evaluation runs

### Environment Files
1. Copy backend variables from [`.env.example`](./.env.example) into `backend/.env` (gitignored).
2. Copy [`frontend/.env.example`](./frontend/.env.example) into `frontend/.env.local` (gitignored).
3. Never put `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `SUPABASE_JWT_SECRET`, `TOKEN_PEPPER`, or LLM keys into any `NEXT_PUBLIC_` variable. See [`ENVIRONMENT_SETUP.md`](./ENVIRONMENT_SETUP.md).

### Database Migrations & Seeding
Alembic does **not** run on server startup. Always point `MIGRATION_DATABASE_URL` to your target database (direct Postgres connection, not a transaction pooler), inspect `alembic current`, then migrate and seed:

```powershell
# Example using the local disposable test container (backend/docker-compose.test.yml)
docker compose -f backend/docker-compose.test.yml up -d --wait
Set-Location backend
$env:MIGRATION_DATABASE_URL = "postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test"
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m alembic upgrade head

# Optional: seed when the competition dataset is present locally (see Known Limitations §9)
$env:DATABASE_URL = "postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test"
.\.venv\Scripts\python.exe -m app.scripts.seed_dataset --dataset-dir ..\dataset\twiggy_genie_v1
```

### Run Backend & Frontend

```powershell
# Terminal 1 — Backend (from repo root)
Set-Location backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

```bash
# Terminal 2 — Frontend (from repo root)
cd frontend
npm ci
npm run dev
```

Verify backend readiness with `GET http://127.0.0.1:8000/health/ready` (`200 OK` when PostgreSQL is reachable, all `15` public tables exist, and `alembic_version` matches `0008_clarification_persistence`).

## 7. Testing the MCP Server

1. Generate an isolated evaluation user + opaque `tg_` bearer token via `POST /api/eval/token`:
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/eval/token \
     -H "Content-Type: application/json" \
     -d '{"diet":"veg","allergens":[],"city":"Bengaluru","budget":500}'
   ```
2. Connect MCP Inspector, Cursor, or another Streamable HTTP client to `http://127.0.0.1:8000/mcp` with `Authorization: Bearer <returned_tg_token>` and `Accept: application/json, text/event-stream`. Note that `MCP_ALLOWED_HOSTS` validates the HTTP `Host` header against DNS rebinding.
3. Call `tools/list` to inspect the 8 mandatory tools and invoke `search_restaurants`, `add_to_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`. See [`docs/DEMO_GUIDE.md`](./docs/DEMO_GUIDE.md).

## 8. Verified Tests & AI Evaluation Summary

- **Backend:** `536 passed, 125 skipped` in the non-destructive suite (all `125` skips are `TEST_DATABASE_URL`-gated PostgreSQL integration tests), `528 passed, 133 skipped` in a clean `python:3.12-slim` Linux CI container (without `.env` or `dataset/`), **`422 passed, 0 failed, 0 skipped`** across all `18` `TEST_DATABASE_URL`-gated PG17 integration modules (`0001`–`0008`, `15/15` public tables with RLS) **plus `40 passed`** in `test_phase2_discovery.py` against a separate seeded PG17 database (`120` restaurants / `3,000` dishes), and Ruff isolated core (`--select E4,E7,E9,F,B012`) `All checks passed!`. See [`TESTING.md`](./TESTING.md).
- **Frontend:** TypeScript `tsc --noEmit` (`0` errors), ESLint (`0` errors), Vitest (`16/16` files, **`100/100`** tests), and Next.js production build (`8/8` routes). Automated GitHub Actions CI is defined in [`.github/workflows/ci.yml`](./.github/workflows/ci.yml). Playwright E2E (`desktop-chromium` + `mobile-chromium`) passed in an earlier local pass (`WP-4`) and was not re-run in this pass.
- **Dual-Provider 40-Intent Live Evaluations (Incomplete / Quota-Degraded Runs — NOT Successful Full Evaluations; Disposable Loopback PG17, `2026-12-27T13:00:00+05:30`):**
  - **Latest Gemini (`gemini-3.1-flash-lite`, `20261227T192335Z_007f19dd`):** **Incomplete due to `14/40` provider errors** (`8` `PROVIDER_RATE_LIMITED`, `6` `PROVIDER_TIMEOUT`; `70/84 = 83.33%` attempts succeeded). Result: `8 PASS / 0 FAIL / 14 ERROR / 18 NOT_VERIFIABLE` (`0` safety violations across `search_restaurants: 39`, `get_menu: 2`, `view_cart: 3`). Because of those `14` provider errors and `18` `NOT_VERIFIABLE` fail-closed outcomes, this is **not** a successful full 40-intent evaluation.
  - **Latest Groq Rerun (`openai/gpt-oss-120b`, `20261227T193325Z_f99e9984`):** **Quota-exhausted / aborted by provider rate limits (`39/40` intents failed with `PROVIDER_RATE_LIMITED`, HTTP `429`)** after succeeding only on Intent #1 and Intent #2 turn 1 (`3/42 = 7.14%` requests succeeded; `0 PASS / 0 FAIL / 39 ERROR / 1 NOT_VERIFIABLE`, `0` safety violations). This rerun failed immediately at Groq's quota ceiling and is **not** a successful evaluation.
  - **Earlier Full-Quota Groq Baseline (`20261227T113703Z_fe51b211`):** Also degraded by **`12/40` provider errors** (`7` `PROVIDER_RATE_LIMITED`, `5` `PROVIDER_TIMEOUT`; `57/69 = 82.61%` attempts succeeded), yielding `7 PASS / 0 FAIL / 12 ERROR / 21 NOT_VERIFIABLE` with `0` safety violations. See [`AI_EVALUATION.md`](./AI_EVALUATION.md) for the complete breakdown and `CLEAN` redaction scans.

## 9. Deployment Status & Known Limitations

- **Deployment status (clearly scoped):**
  - **Live P1 Deployment (`59c32b4`):** Deployed across Vercel (`https://twiggy-genie-frontend-psi.vercel.app`), Render (`https://twiggy-genie-c7ys.onrender.com`, `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, `/health/ready` `200`, remote `/mcp` Streamable HTTP `initialize` + `tools/list` exposing `8` tools verified), and hosted Supabase (`0007_enable_rls` on `15/15` public tables).
  - **Uncommitted Local Hardening:** Post-P1/post-baseline remediations (including authoritative cart-scoped safety across conversations and checkout, persistent multi-turn/cross-route safety clarifications via migration `0008_clarification_persistence` and `POST /api/restrictions/clarify`, REST/Genie/MCP search+add enforcement parity, Hindi/Hinglish lethality and ambiguous-symptom clarification guards, `PUT /api/profile` conversation mirror reconciliation, `P2-1`–`P2-5` pagination/compaction/docs, and Linux CI dataset-path portability) remain local and uncommitted pending review before release authorization. Note that deploying `0008_clarification_persistence` requires running `alembic upgrade head` against hosted PostgreSQL.
- **Simulated fees & ETAs:** Delivery fee (`₹30`), GST (`₹0`), platform fee (`₹0`), distance/city travel times, and `DEC-04` order progress states are deterministic backend simulations, not live restaurant or courier integrations.
- **Dataset redistribution & completeness:** The seed dataset (`dataset/twiggy_genie_v1/`, originating from *India AI Open, Round 2, AI Engineer (Build)*) is **excluded** from Git history pending explicit redistribution licensing clarification. All `3,000` dishes carry `allergens_verified_complete = false`, causing allergen-restricted queries to fail closed cleanly (`DEC-05`).
- **Provider timeouts & rate limits:** Free-tier / on-demand API keys (`gemini-3.1-flash-lite` RPM/timeouts and `openai/gpt-oss-120b` `100` RPD / `8,000` TPM) experience HTTP `429` limits and occasional `>20s` responses under sequential evaluation bursts. Setting `HttpRetryOptions(attempts=1)` / `AsyncGroq(max_retries=0)` keeps timeout and rate-limit ownership explicit; hosted production deployments should provision higher-quota keys and size `AI_REQUEST_TIMEOUT_SECONDS` (e.g., `20–40`).
- **Budget threshold mode:** `profiles.default_budget_paise` operates as a **soft-warning confirmation gate** (`BUDGET_EXCEEDED` checkbox in preview acknowledgement), not an un-overridable hard spend cap.
- **License:** No open-source `LICENSE` file is currently present in this repository; all rights reserved unless a license is added.
