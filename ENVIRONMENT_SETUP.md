# Twiggy Genie — Environment Setup & Dependency Proposal (`ENVIRONMENT_SETUP.md`)

**Date:** 2026-12-24  
**Status:** `[PROPOSED]` — Aligned with [`DECISIONS.md`](./DECISIONS.md). No packages installed; no lockfiles generated until Phase 0 approval (`OPS-03`).

---

## 1. Local Runtime Verification & Python Environment (`DEC-01`)

| Tool | Verified Local State | Approved Target | Action Policy |
|---|---|---|---|
| Python | `3.9.7` on default `PATH`; `py -0p` shows **`3.12.10`** (`py -3.12`) and **`3.13`** also installed (`[VERIFIED]`) | **Python 3.11 or 3.12** (`DEC-01`: prefer `3.12` if supported, else `3.11`) | **Do NOT upgrade/modify system Python.** Create isolated project venv via `py -3.12 -m venv backend/.venv`. Pin `PYTHON_VERSION` (`3.12.10` or `3.11.*`) on Render consistently. |
| Node.js | `v24.14.1` (`[VERIFIED]`) | Node.js `>= 20 LTS` | Ready |
| npm | `11.11.0` (`[VERIFIED]`) | npm `>= 10` | Ready |
| Git | `2.50.1.windows.1` (`[VERIFIED]`) | Git `>= 2.40` | Initialize in Phase 0 |

---

## 2. Proposed Repository Directory Structure

```text
twiggy-genie/
├── AGENTS.md                        # Mandatory engineering constitution (verbatim)
├── DECISIONS.md                     # Canonical founder-approved decisions log
├── README.md                        # Project overview & setup instructions
├── ARCHITECTURE.md                  # Finalized architecture doc (Stage 7 / Phase 8)
├── .gitignore                       # Excludes .env*, .venv/, node_modules/, caches
├── .env.example                     # Safe placeholder template (backend/.env + frontend/.env.local)
├── PROJECT_AUDIT.md
├── REQUIREMENTS_ANALYSIS.md
├── DATASET_AUDIT.md
├── PROPOSED_ARCHITECTURE.md
├── ENVIRONMENT_SETUP.md
├── IMPLEMENTATION_PLAN.md
├── TEST_STRATEGY.md
├── RISK_REGISTER.md
│
├── data/
│   └── seed/                        # Dataset JSONs copied/validated in Stage 1 (no secrets)
│
├── backend/
│   ├── requirements.proposed.txt    # PROVISIONAL Python deps (rename & lock in Phase 0)
│   ├── alembic.ini
│   ├── alembic/
│   ├── app/
│   │   ├── main.py                  # FastAPI + /health/live, /health/ready, /health + /mcp
│   │   ├── config.py
│   │   ├── logging.py               # Structured JSON logs + redaction + request_id
│   │   ├── db/                      # Async pool, Alembic models, PG repositories
│   │   ├── auth/                    # Deterministic JWT vs HMAC-SHA256 opaque classifier
│   │   ├── services/                # Safety, ETA, catalog, race-safe cart, atomic orders
│   │   ├── mcp/                     # Streamable HTTP /mcp + exact 8 tools
│   │   ├── ai/                      # Provider-neutral gateway (7 Genie tools; no place_order)
│   │   ├── api/                     # REST, /api/chat SSE, POST /api/orders/confirm
│   │   └── scripts/                 # Dataset ingestion & seed validation CLI
│   └── tests/                       # Isolated real-PostgreSQL deterministic pytest suite
│
├── eval/
│   ├── run_eval.py                  # Resumable, rate-limited 25–40 intent runner
│   └── results/
│
└── frontend/
    ├── package.proposed.json        # PROVISIONAL JS manifest (rename & lock in Phase 0)
    ├── tsconfig.proposed.json       # Strict TypeScript config (@/* -> ./src/*)
    ├── eslint.proposed.config.mjs   # ESLint 9 flat config using @eslint/eslintrc FlatCompat
    ├── playwright.proposed.config.ts# Playwright E2E configuration
    └── src/
        ├── app/                     # Next.js App Router pages
        ├── components/              # ChatStream, ToolTrace, CartPanel, OrderPreviewCard, OrderTracker
        └── lib/                     # Supabase browser client, typed API client
```

---

## 3. Proposed Dependencies & Compatibility Verification (`OPS-03`)

> **Important:** Registry metadata was inspected read-only (PyPI & npm). Versions remain **provisional** until Phase 0 installs dependencies, runs compatibility checks, and commits lockfiles (`package-lock.json`, pinned `requirements.txt`).

### 3.1 Backend Python Dependencies (`backend/requirements.proposed.txt`)

| Package | PyPI Latest & `requires_python` (`[VERIFIED]`) | Why Needed | Component | Mandatory / Optional | Alternative |
|---|---|---|---|---|---|
| `fastapi` | `0.168.4` (`>=3.11`) | Async HTTP API, validation, dependency injection | `api`, `main` | **Mandatory** | Litestar / Starlette |
| `uvicorn[standard]` | — (ASGI server) | ASGI runtime locally & on Render | Runtime | **Mandatory** | Hypercorn / Granian |
| `pydantic` & `pydantic-settings` | `2.14.4` (`>=3.10`) | Input/output validation, tool schemas, settings | All backend | **Mandatory** | dataclasses + marshmallow |
| `sqlalchemy[asyncio]` | `2.1.10` (`>=3.11`) | Transactional SQL + `SELECT ... FOR UPDATE` | `db`, `services` | **Mandatory** | Raw `psycopg` SQL |
| `psycopg[binary]` | `3.3.11` (`>=3.10`) | PostgreSQL v3 driver compatible with PgBouncer when prepared statements configured | `db` | **Mandatory** | `asyncpg` |
| `alembic` | `1.20.1` (`>=3.10`) | Versioned PostgreSQL migrations | `alembic` | **Mandatory** | Raw SQL scripts |
| `mcp` | `2.4.1` (`>=3.11`) | Official MCP SDK with Streamable HTTP transport | `mcp` | **Mandatory** | Custom JSON-RPC HTTP |
| `PyJWT[crypto]` | `2.15.1` (`>=3.9`) | Supabase JWT verification (HS256 / JWKS) | `auth` | **Mandatory** | `python-jose` |
| `httpx` | `0.29.0` (`>=3.10`) | Async HTTP client for JWKS, tests, eval | `ai`, `auth`, `eval` | **Mandatory** | `aiohttp` |
| `google-genai` | `3.12.0` (`>=3.11`) | Official Gemini runtime SDK (primary provider) | `ai` | **Mandatory** | Raw REST via `httpx` |
| `groq` | `1.7.0` (`>=3.10`) | Official Groq runtime SDK (fallback provider) | `ai` | **Mandatory** | OpenAI-compat via `httpx` |
| `pytest` | `9.2.0` (`>=3.10`) | Deterministic test runner | `tests` | **Mandatory (dev)** | `unittest` |
| `pytest-asyncio` | `1.5.0` (`>=3.10`) | Async PostgreSQL & concurrency barrier tests | `tests` | **Mandatory (dev)** | `anyio` |
| `ruff` | `0.17.8` (`>=3.7`) | Fast linter & formatter | Dev | **Optional** | `flake8` + `black` |

### 3.2 Frontend Node Dependencies (`frontend/package.proposed.json`)

Registry peer checks (`npm view`) confirmed: `next@15.1.3` accepts `react@^19.0.0`, `react-dom@^19.0.0`, `@playwright/test@^1.41.2`; `eslint-config-next@15.1.3` accepts `eslint@^9.0.0` & `typescript>=3.3.1`; `@tailwindcss/postcss@4.0.0` bundles `postcss@^8.4.41` & `tailwindcss@4.0.0`; `@eslint/eslintrc@3.3.7` provides `FlatCompat` for ESLint 9.

| Package | Why Needed | Component | Mandatory / Optional | Alternative |
|---|---|---|---|---|
| `next` (`^15.1.3`) | Next.js App Router framework (PRD §4.1) | `frontend` | **Mandatory** | None (PRD fixed) |
| `react`, `react-dom` (`^19.0.0`) | React runtime | `frontend` | **Mandatory** | None |
| `@supabase/supabase-js`, `@supabase/ssr` | Supabase Auth UI & session handling | `auth`, `lib` | **Mandatory** | Supabase REST |
| `lucide-react` | Lightweight UI icons | `components` | **Optional** | Inline SVGs |
| `typescript`, `@types/node`, `@types/react`, `@types/react-dom` | Strict TypeScript (`tsconfig.proposed.json`: `strict: true`, `@/* -> ./src/*`) | Dev | **Mandatory** | None |
| `tailwindcss`, `@tailwindcss/postcss` (`^4.0.0`) | Tailwind v4 utility CSS | Styling | **Mandatory** | CSS Modules |
| `eslint` (`^9.17.0`), `eslint-config-next` (`^15.1.3`), `@eslint/eslintrc` (`^3.3.7`) | ESLint 9 flat-config compatibility with `FlatCompat` | Dev | **Mandatory (lint)** | Native flat config without `FlatCompat` |
| `@playwright/test` (`^1.49.1`) | E2E desktop & mobile browser tests (`test:e2e`, `test:e2e:ui`) | `tests/e2e` | **Optional (recommended)** | Manual browser testing |

---

## 4. Environment File Separation & Database Connection Modes

### 4.1 Strict File Separation
- **Root `.env.example`:** Variable names, safe placeholders, and comments only (committed to Git).
- **`backend/.env` (gitignored):** `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `TEST_DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_JWT_SECRET`/`SUPABASE_JWKS_URL`, `TOKEN_PEPPER`, `GEMINI_API_KEY`, `GROQ_API_KEY`, backend runtime settings.
- **`frontend/.env.local` (gitignored):** `NEXT_PUBLIC_API_BASE_URL` (primary; `NEXT_PUBLIC_API_URL` supported as a backward-compatible alias when primary is unset), `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`. **No secret may ever use a `NEXT_PUBLIC_` prefix.** Local development backend `CORS_ORIGINS` defaults to `http://localhost:3000,http://127.0.0.1:3000`.

### 4.2 Supabase Connection Modes & Verification Requirement (`OPS-01`)
Copy exact connection strings from **Supabase Dashboard → Connect** (never invent pooler hostnames or ports):
1. **Migration Database Connection (`MIGRATION_DATABASE_URL`):** Direct PostgreSQL connection used by Alembic migrations (`alembic upgrade head`). Supports full DDL and advisory locks.
2. **Runtime Database Connection (`DATABASE_URL` — Session Pooler vs Transaction Pooler):**
   - **Session Pooler:** PgBouncer session mode; supports persistent session state and prepared statements.
   - **Transaction Pooler:** PgBouncer transaction mode; supports high connection multiplexing but **does not support** session-level prepared statements or certain Alembic DDL locks—requires disabling `psycopg` prepared statements (`prepare_threshold=None`) in SQLAlchemy/psycopg and keeping `MIGRATION_DATABASE_URL` on Direct connection.
3. **Isolated Test Database Connection (`TEST_DATABASE_URL`):** Dedicated isolated PostgreSQL instance (`DEC-07`) strictly separated from development/production data.

**Pending Live Connection Verification:** Actual `psycopg` + SQLAlchemy async pool behavior against the chosen Supabase pooler mode, Alembic execution against `MIGRATION_DATABASE_URL`, and PostgreSQL row-lock/concurrency execution against `TEST_DATABASE_URL` remain **unverified (`NOT TESTED`)** until a real PostgreSQL connection test runs in Phase 0/1.

### 4.3 `TOKEN_PEPPER` Generation & Rotation (`DEC-06`)
- Generate with `py -3.12 -c "import secrets; print(secrets.token_hex(32))"` (minimum 32 random bytes).
- **Rotation Impact:** Stored `api_tokens` digests use `HMAC-SHA256(TOKEN_PEPPER, raw_token)`. Changing `TOKEN_PEPPER` immediately invalidates all previously issued MCP and evaluation tokens unless a temporary `TOKEN_PEPPER_PREVIOUS` verification fallback is added during rotation. Never log `TOKEN_PEPPER` or raw tokens.

---

## 5. External Accounts & Credentials Required (`OPS-01`)

1. **GitHub** (public repository + verifiable commit history).
2. **Supabase** (PostgreSQL Direct + Pooler URIs + Auth URL/JWT secret or JWKS).
3. **Google AI Studio** (`GEMINI_API_KEY` + verified model ID & rate limits).
4. **Groq Cloud** (`GROQ_API_KEY` + verified model ID & rate limits).
5. **Render** (always-on backend tier for live evaluation window; `DEC-08`).
6. **Vercel** (frontend hosting).
7. **Local PostgreSQL** (for isolated `TEST_DATABASE_URL` concurrency tests; `DEC-07`).
