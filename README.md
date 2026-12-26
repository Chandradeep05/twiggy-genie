# Twiggy Genie

**AI-Native Food Commerce Platform** — A transactional FastAPI and PostgreSQL commerce engine paired with a Next.js conversational web application and a Streamable HTTP MCP server.

> **Core Principle:** The commerce engine is the product. The AI is the interface.
>
> Prices, availability, dietary and allergen filtering, delivery estimates, cart totals, and order states come strictly from backend services and PostgreSQL—never invented by a language model.

---

## 1. Overview

Twiggy Genie lets users discover restaurants, browse menus, manage a persistent shopping cart, review itemized order previews with safety and budget checks, confirm orders explicitly, and track or cancel eligible orders—either through a streaming conversational web UI or via an authenticated Model Context Protocol (MCP) server.

---

## 2. Key Features

- **Conversational discovery & ordering:** Natural-language search across restaurants and dishes with live tool-activity visibility and SSE streaming.
- **Fail-closed safety filtering:** Dietary (`veg`, `egg`, `nonveg`, `jain`) and allergen constraints are enforced in backend services; unverified allergen metadata is excluded for allergen-restricted profiles.
- **Authoritative persistent cart:** Integer-paise pricing, restaurant open-hours validation, `SELECT ... FOR UPDATE` row locking, optimistic versioning, and idempotent `mutation_id` replays.
- **Explicit order confirmation:** 5-minute itemized order previews with independent budget-exceeded and high-value (`> ₹2,000`) acknowledgements before placement.
- **Order lifecycle & retention:** Status tracking (`PLACED` → `ACCEPTED` → `PREPARING` → `OUT_FOR_DELIVERY` → `DELIVERED` / `CANCELLED`), cancellation of eligible orders, and `ON DELETE RESTRICT` retention protection on placed orders.
- **Accessibility & responsive UX:** Keyboard focus trapping and focus restoration on drawers/dialogs, discreet screen-reader status announcements, and responsive desktop/mobile layouts.

---

## 3. Architecture

```text
twiggy-genie/
├── backend/              # FastAPI modular monolith, domain services, /mcp, Alembic, tests
├── frontend/             # Next.js 15 App Router UI, Vitest unit tests, Playwright E2E
├── dataset/              # Local seed dataset (excluded from public release pending terms review; see §9)
├── ENVIRONMENT_SETUP.md  # Environment files, dependencies, and database connection modes
└── .env.example          # Safe placeholder template (no secrets)
```

- **Backend:** Python `3.12` (`3.12.10` verified), FastAPI, SQLAlchemy, `psycopg` v3, Alembic (`0001_initial_phase1` through `0005_phase6_conversations`), structured JSON logging with secret redaction, and `mcp` (`FastMCP`, `1.x`) mounted at `/mcp`.
- **Frontend:** Next.js `15` (App Router), React `19`, TypeScript, Tailwind CSS `v4`, `@supabase/ssr`, Vitest, and Playwright (`Desktop Chrome` and `Pixel 5`).
- **Database & Auth:** PostgreSQL (Supabase for hosted environments; disposable Docker PostgreSQL `17` for local integration/concurrency tests). Web requests authenticate with Supabase JWTs (JWKS or HS256); MCP/eval requests authenticate with HMAC-SHA256-hashed opaque `tg_` bearer tokens.

---

## 4. AI and MCP Integration

- **Provider-neutral AI layer:** Supports **Google Gemini** (primary) and **Groq** (fallback) with automatic pre-output failover and bounded tool-call loops.
- **Two distinct tool boundaries:**

| Interface | Tool Count | Tools | Policy |
|---|---|---|---|
| **Web Genie Agent** | `7` | `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `track_order`, `cancel_order` | `place_order` is **excluded** from the web LLM. Order placement occurs exclusively through `POST /api/orders/confirm` after explicit human confirmation in the UI. |
| **MCP Server (`/mcp`)** | `8` | All 7 above **plus** `place_order` | Stateless Streamable HTTP (`stateless_http=True`, `json_response=True`) protected by opaque `tg_` Bearer tokens, per-request identity isolation, and `MCP_ALLOWED_HOSTS` DNS-rebinding protection. |

---

## 5. Safety and Commerce Guarantees

- Integer-paise monetary arithmetic across catalog, cart, preview, and order snapshots.
- Restaurant descriptions and menu text are treated strictly as untrusted data, never instructions.
- Cart and order mutations enforce single-user ownership, transactional locking, and idempotency keys.
- Order previews expire after 5 minutes and invalidate automatically if cart version or item safety changes.
- Placed orders are never silently deleted when a user record is removed (`orders.user_id ON DELETE RESTRICT`).
- Delivery fees (`₹30` simulated policy) and city/coordinate ETAs are **backend-calculated simulated estimates**—not real-world delivery time guarantees or live courier quotes.

---

## 6. Local Development

### Prerequisites
- Python `3.12.10` (verified against the repository's dependency set; other Python versions are not verified here)
- Node.js `v24.14.1` and `npm 11.11.0` (tested local runtime; `frontend/package.json` does not declare an `engines` field, so Node.js `20` has not been verified locally)
- Docker Desktop (for isolated local PostgreSQL `17` tests)

### Environment Files
Keep backend secrets and frontend public config strictly separated (see [`ENVIRONMENT_SETUP.md`](./ENVIRONMENT_SETUP.md)):
- Backend: create `backend/.env` using the backend variables from [`.env.example`](./.env.example).
- Frontend: copy [`frontend/.env.example`](./frontend/.env.example) to `frontend/.env.local`.

Never place database credentials, JWT secrets, `TOKEN_PEPPER`, or LLM API keys in any `NEXT_PUBLIC_` variable.

### Run Backend
**PowerShell (Windows):**
```powershell
Set-Location backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

**macOS / Linux:**
```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Health endpoints:
- `GET /health/live` — process liveness probe
- `GET /health/ready` — PostgreSQL `SELECT 1` readiness probe (`200` ready, `503` not ready)

### Run Frontend
```bash
cd frontend
npm ci
npm run dev
```

The frontend resolves its backend base URL in order: `NEXT_PUBLIC_API_BASE_URL` → `NEXT_PUBLIC_API_URL` (alias) → `http://127.0.0.1:8000`.

### Database Migrations
Alembic migrations do **not** run automatically on app startup. Always use a **direct** PostgreSQL connection (`MIGRATION_DATABASE_URL`), **not** a transaction-mode runtime pooler (`DATABASE_URL`).

> **Warning:** Before running `alembic upgrade head`, always verify which target database `MIGRATION_DATABASE_URL` points to and inspect its current revision with `alembic current`.

**PowerShell (Windows):**
```powershell
Set-Location backend
$env:MIGRATION_DATABASE_URL = "postgresql+psycopg://USER:CHANGE_ME@DIRECT_HOST:5432/postgres?sslmode=require"
.\.venv\Scripts\python.exe -m alembic current
# Proceed ONLY after confirming the target database and current revision:
.\.venv\Scripts\python.exe -m alembic upgrade head
```

**Bash (macOS / Linux):**
```bash
cd backend
export MIGRATION_DATABASE_URL="postgresql+psycopg://USER:CHANGE_ME@DIRECT_HOST:5432/postgres?sslmode=require"
./.venv/bin/python -m alembic current
# Proceed ONLY after confirming the target database and current revision:
./.venv/bin/python -m alembic upgrade head
```

---

## 7. Testing

### Backend (Unit & Real PostgreSQL 17 Integration)
Start the disposable loopback PostgreSQL `17` container (defined in `backend/docker-compose.test.yml`):

```powershell
docker compose -f backend/docker-compose.test.yml up -d --wait
Set-Location backend
$env:TEST_DATABASE_URL = "postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test"
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q
docker compose -f ../backend/docker-compose.test.yml down -v
```

*(On macOS/Linux, use `export TEST_DATABASE_URL=...` and `./.venv/bin/python -m pytest -p no:cacheprovider -q`.)*

### Frontend (Typecheck, Lint, Unit & Build)
```bash
cd frontend
npm run typecheck
npm run lint
npm test
npm run build
```

### Browser E2E (Playwright — Desktop & Mobile)
With the isolated PostgreSQL `17` container running, start `backend/tests/e2e_backend.py` (`127.0.0.1:8001`) and Next.js (`127.0.0.1:3001` with `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8001`), then run:

```bash
cd frontend
npm run test:e2e
```

---

## 8. Deployment Status

- **Source code:** Pushed to GitHub (`phase-0/foundation`).
- **Local verification:** Backend unit/PostgreSQL `17` integration tests, frontend unit/build checks, and local Playwright desktop/mobile E2E tests are implemented and pass locally.
- **Not yet completed:**
  - Production hosting deployment (Render backend and Vercel frontend are **not** yet deployed).
  - Hosted Supabase migrations (`0002`–`0005` are **not** yet applied to the live hosted database).
  - Live remote Streamable HTTP `/mcp` verification on a deployed host.
  - Live customer ordering (no live customer orders exist).

### Deployment Configuration Overview
- **Backend (Render Web Service):** Root directory `backend`, Python `3.12.10`, build command `pip install --upgrade pip && pip install -r requirements.txt`, start command `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, health check `/health/ready`. Render injects `PORT` automatically at runtime; local execution uses the application's configured default (`8000`). Set `CORS_ORIGINS` to the exact Vercel origin and `MCP_ALLOWED_HOSTS` to include the Render service hostname.
- **Frontend (Vercel Next.js):** Root directory `frontend`, build command `npm run build` (tested locally with Node.js `v24.14.1` / `npm 11.11.0`; confirm Vercel's selected Node.js runtime compatibility if using an older version). Set `NEXT_PUBLIC_API_BASE_URL`, `NEXT_PUBLIC_SUPABASE_URL`, and `NEXT_PUBLIC_SUPABASE_ANON_KEY`.

---

## 9. License and Acknowledgements

- **Repository License:** No `LICENSE` file is currently present in this repository. All rights reserved unless a license is explicitly added.
- **Dataset Note:** `dataset/twiggy_genie_v1/` originates from *India AI Open, Round 2, AI Engineer (Build)*. No separate open-source redistribution license is stated inside `dataset/twiggy_genie_v1/README.md`; verify competition terms before redistributing the dataset outside the challenge context.
