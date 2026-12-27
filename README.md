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
| [`AI_EVALUATION.md`](./AI_EVALUATION.md) | Reproducible 40-intent Groq evaluation results (`20261227T113703Z_fe51b211`), telemetry, historical fixes, and `NOT_VERIFIABLE` breakdown |
| [`TESTING.md`](./TESTING.md) | Full verified test matrix (`431` unit, `243` PG17 integration, `90` Vitest, Ruff, typecheck, lint, Next build) and exact commands |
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
- **Fail-closed safety filtering with separated restriction scopes (`veg`, `egg`, `nonveg`, `jain`, 7 canonical allergens):** Distinguishes one-off search/menu query filters (non-persistent), temporary conversation and active-cart preferences (isolated per conversation/cart and explicitly retractable via UI **Clear** controls or REST), and persistent account profile restrictions (modified only via explicit authenticated user action).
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
├── backend/                  # FastAPI modular monolith, domain services, /mcp, Alembic (0001..0007)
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

- **Backend:** Python `3.12.10` verified, FastAPI, SQLAlchemy, `psycopg` v3, Alembic (`0001_initial_phase1`–`0007_enable_rls`), `mcp` (`FastMCP` `1.x`), `google-genai`, `groq`, `PyJWT[crypto]`, `pytest`, `ruff`.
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

Verify backend readiness with `GET http://127.0.0.1:8000/health/ready` (`200 OK` when PostgreSQL is reachable, all `15` public tables exist, and `alembic_version` matches `0007_enable_rls`).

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

- **Backend:** `436 passed, 108 skipped` in the non-destructive suite (all `108` skipped are `TEST_DATABASE_URL`-gated PG integration tests), **`254 passed`** across all `11` PG17 integration modules (`0001`–`0007`, `15/15` public tables with RLS, plus `9/9` `test_wp_d2_r2_pg_timeout.py` re-verified after the final `run_eval.py` metric tweak), and Ruff isolated core `All checks passed!`. See [`TESTING.md`](./TESTING.md).
- **Frontend:** TypeScript `tsc --noEmit` (`exit 0`), ESLint (`exit 0`), Vitest (`16/16` files, `91/91` tests), and Next.js production build (`8/8` routes). Playwright E2E (`desktop-chromium` + `mobile-chromium`) passed in an earlier local pass (`WP-4`) and was not re-run in this pass.
- **Groq-Only 40-Intent Historical Live Evaluation (`20261227T113703Z_fe51b211`) & Post-Remediation Checks:**
  - Historical 40-intent baseline (`20261227T113703Z_fe51b211`, archived in internal evaluation records outside this public repository): `40/40` executed (`--provider groq --all`, `0` safety violations, `7 PASS / 0 FAIL / 12 ERROR / 21 NOT_VERIFIABLE`, `21/21` verified assertions).
  - Subsequent hardening switched `AsyncGroq(max_retries=0)` (eliminating 20s timeout misclassifications on rate-limited turns in a 3-intent smoke check `20261227T130730Z_00f45413`, also archived externally: `0/3` timeouts, `1.6s–5.9s` fast `PROVIDER_RATE_LIMITED` surfacing), added `safety_compliance_summary` vs `task_completion_summary` separation to `run_eval.py`, and verified full multi-step shopping journeys (`search_restaurants -> get_menu -> add_to_cart -> view_cart -> preview_order -> web_human confirm -> track_order`) against disposable PG17 (`test_post_claude_phase2_3_4_journeys_and_runtime.py`). Live re-execution of the expanded shopping benchmark (`run_pcr_shopping_8_live`) is blocked until the local developer account's `openai/gpt-oss-120b` daily `100` RPD quota resets. See [`AI_EVALUATION.md`](./AI_EVALUATION.md).

## 9. Deployment Status & Known Limitations

- **Deployment status:** Production deployment and hosted Supabase migration verification are **pending**. Local engineering verification is complete; Render (`backend/`, `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, `/health/ready`) and Vercel (`frontend/`) require setting env vars, verifying `DATABASE_URL` role ownership/`rolbypassrls` before `0007_enable_rls`, configuring Supabase `/auth/callback` redirects, and smoke-testing live `/mcp`.
- **Simulated fees & ETAs:** Delivery fee (`₹30`), GST (`₹0`), platform fee (`₹0`), distance/city travel times, and `DEC-04` order progress states are deterministic backend simulations, not live restaurant or courier integrations.
- **Dataset redistribution & completeness:** The seed dataset (`dataset/twiggy_genie_v1/`, originating from *India AI Open, Round 2, AI Engineer (Build)*) is **excluded** from the public repository pending explicit redistribution licensing clarification. All `3,000` dishes carry `allergens_verified_complete = false`, causing allergen-restricted queries to fail closed cleanly (`DEC-05`).
- **Provider timeouts & rate limits:** On Groq free `on_demand` tier, `openai/gpt-oss-120b` enforces a `100` Requests Per Day (RPD) limit and `8,000` TPM ceiling. Setting `AsyncGroq(max_retries=0)` prevents hidden retries from turning rate limits into 20s `PROVIDER_TIMEOUT` hangs; hosted deployments should provision paid/higher-quota keys and verify `AI_REQUEST_TIMEOUT_SECONDS` (e.g., `20–40`).
- **Budget threshold mode:** `profiles.default_budget_paise` operates as a **soft-warning confirmation gate** (`BUDGET_EXCEEDED` checkbox in preview acknowledgement), not an un-overridable hard spend cap.
- **License:** No open-source `LICENSE` file is currently present in this repository; all rights reserved unless a license is added.
