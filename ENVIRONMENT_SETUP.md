# Twiggy Genie — Environment Setup & Configuration Guide

**Status:** Active developer setup guide matching the current repository layout (`backend/`, `frontend/`, `dataset/`).

---

## 1. Local Runtime Requirements

| Tool | Required Version | Notes |
|---|---|---|
| **Python** | `3.12.10` (verified) | Tested against the full backend dependency set in `backend/.venv`. Other Python versions are not verified in this environment. |
| **Node.js** | `v24.14.1` (tested) | Tested locally with `npm 11.11.0`. `frontend/package.json` omits an `engines` field; Node.js `20` has not been verified locally. |
| **Docker Desktop** | Optional (for PG `17` tests) | Used by `backend/docker-compose.test.yml` for isolated loopback PostgreSQL `17` integration and E2E tests. |
| **Git** | `>= 2.40` | Standard branching and commit workflow. |

---

## 2. Repository Structure

```text
twiggy-genie/
├── README.md                  # Public overview, quickstart, testing & status
├── ENVIRONMENT_SETUP.md       # This guide
├── .env.example               # Safe placeholder template (no secrets)
├── .gitignore                 # Excludes .env*, .venv, node_modules, .next, caches
├── dataset/
│   └── twiggy_genie_v1/       # Seed catalog JSON/CSV + 40 evaluation intents
├── backend/
│   ├── requirements.txt         # Declared Python dependencies (mcp 1.x)
│   ├── requirements.lock.txt    # Locked Python environment snapshot
│   ├── docker-compose.test.yml  # Disposable loopback PostgreSQL 17 test container
│   ├── alembic.ini
│   ├── alembic/               # Schema migrations (0001..0007; 0007 enables RLS)
│   ├── app/                   # FastAPI modular monolith, domain services, /mcp & run_eval.py
│   └── tests/                 # Unit, protocol, PG 17 integration & E2E backend harness
└── frontend/
    ├── .env.example           # Safe frontend public env template
    ├── package.json           # Scripts & dependencies (Next.js 15, React 19, Vitest, Playwright)
    ├── package-lock.json
    ├── next.config.ts
    ├── vitest.config.ts
    ├── playwright.config.ts
    ├── src/                   # App Router pages, components, contexts & typed API client
    └── tests/e2e/             # Desktop & mobile Playwright E2E specs
```

---

## 3. Core Dependencies

### 3.1 Backend (`backend/requirements.txt`)

- **Web & Validation:** `fastapi`, `uvicorn[standard]`, `pydantic`, `pydantic-settings`, `httpx`
- **Database & Migrations:** `sqlalchemy[asyncio]`, `psycopg[binary]`, `alembic`
- **MCP Server:** `mcp>=1.2.0,<2.0.0` (`FastMCP` with Streamable HTTP, `stateless_http=True`, `json_response=True`)
- **Authentication:** `PyJWT[crypto]` (Supabase JWKS / HS256 JWT verification)
- **AI Providers:** `google-genai` (Gemini primary), `groq` (Groq fallback)
- **Dev / Test:** `pytest`, `pytest-asyncio`, `ruff`

### 3.2 Frontend (`frontend/package.json`)

- **Framework:** `next` (`^15.1.3`), `react` / `react-dom` (`^19.0.0`), `tailwindcss` (`^4.0.0`), `lucide-react`
- **Auth:** `@supabase/supabase-js`, `@supabase/ssr`
- **Testing & Quality:** `typescript`, `eslint`, `eslint-config-next`, `vitest`, `@testing-library/react`, `@playwright/test`

---

## 4. Environment File Separation

- **Root `.env.example`:** Committed template containing variable names, comments, and safe placeholders only.
- **`backend/.env` (gitignored):** `APP_ENV`, `LOG_LEVEL`, `PORT`, `CORS_ORIGINS`, `MCP_ALLOWED_HOSTS`, `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `TEST_DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_JWKS_URL` (or `SUPABASE_JWT_SECRET`), `TOKEN_PEPPER`, `EVAL_TOKEN_RATE_LIMIT_PER_MIN`, `TRUSTED_PROXY_HOPS`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GROQ_API_KEY`, `GROQ_MODEL`, `AI_REQUEST_TIMEOUT_SECONDS`, `AI_MAX_TOOL_ITERATIONS`.
- **`frontend/.env.local` (gitignored):** Copy from `frontend/.env.example`:
  - `NEXT_PUBLIC_API_BASE_URL` (primary; `NEXT_PUBLIC_API_URL` is accepted as a backward-compatible alias when the primary variable is unset/blank; falls back to `http://127.0.0.1:8000`)
  - `NEXT_PUBLIC_SUPABASE_URL`
  - `NEXT_PUBLIC_SUPABASE_ANON_KEY`
  - **No secret may ever use a `NEXT_PUBLIC_` prefix.**
- **Port configuration:** Local execution uses the configured `PORT` default (`8000` in `backend/app/config.py`). On Render, `PORT` is injected automatically at runtime and should not be hardcoded.
- **Local CORS default:** Backend `CORS_ORIGINS` defaults to `http://localhost:3000,http://127.0.0.1:3000`.
- **MCP host allowlist default:** Backend `MCP_ALLOWED_HOSTS` defaults to `localhost:*,127.0.0.1:*,[::1]:*`. In hosted deployments, add the deployed backend hostname (bare hostname only—no scheme, path, or bare `*`).

---

## 5. Database Connection Modes & Migrations

Copy exact connection strings from **Supabase Dashboard → Connect**:

1. **`MIGRATION_DATABASE_URL` (Direct Connection):** Used exclusively by Alembic (`backend/alembic/env.py`) with `NullPool` for DDL migrations (`0001_initial_phase1` through `0007_enable_rls`, ending with fail-closed PostgreSQL RLS on all `15` `public` tables via `alembic upgrade head`). Alembic refuses to run if this variable is unset.
2. **`DATABASE_URL` (Runtime Pooler Connection):** Used by FastAPI (`backend/app/db/session.py`) with `prepare_threshold=None`, `pool_pre_ping=True`, `pool_size=5`, and `max_overflow=5`:
   - **Transaction Pooling (PgBouncer transaction mode):** Configured for compatibility by disabling `psycopg` prepared statements (`prepare_threshold=None`) and using transaction-scoped `SET LOCAL` timeouts inside tool execution sessions.
   - **Session Pooling (PgBouncer session mode):** The configured driver settings are compatible in principle with session-mode connections. However, this mode has not been independently verified in the current deployment.
   - *Verification note:* Connectivity (`SELECT 1` and read-only queries) has been verified only against the single configured `DATABASE_URL` environment, not separately benchmarked against both pooler modes under production load.
3. **`TEST_DATABASE_URL` (Isolated Loopback Test DB):** Strictly separated from development/hosted databases. Backend integration tests and `python -m app.scripts.run_eval` enforce isolation checks (loopback host + `test` (or `eval` for `run_eval`) in database name + non-Supabase + must not match `DATABASE_URL` or `MIGRATION_DATABASE_URL`).

**Migrations do not run automatically on application startup.** Before running `alembic upgrade head`, always verify which target database `MIGRATION_DATABASE_URL` points to and inspect its current revision with `alembic current` from `backend/`.

---

## 6. `TOKEN_PEPPER` Generation & Rotation

- Generate at least 32 random bytes:
  - Python: `py -3.12 -c "import secrets; print(secrets.token_hex(32))"` (or `python3 -c ...`)
- Stored `api_tokens` digests use `HMAC-SHA256(TOKEN_PEPPER, raw_token)`.
- Rotating `TOKEN_PEPPER` immediately invalidates all previously issued `tg_` MCP/eval tokens. Never log `TOKEN_PEPPER` or raw tokens.

---

## 7. External Services Needed for Full Hosted Operation

1. **GitHub** (source repository)
2. **Supabase** (PostgreSQL Direct + Pooler URIs, Auth URL, JWKS URL or JWT secret, public anon key)
3. **Google AI Studio** (`GEMINI_API_KEY` and verified accessible `GEMINI_MODEL`)
4. **Groq Cloud** (`GROQ_API_KEY` and `GROQ_MODEL`)
5. **Render** (backend Web Service hosting `/api/*` and `/mcp`)
6. **Vercel** (frontend Next.js hosting)
