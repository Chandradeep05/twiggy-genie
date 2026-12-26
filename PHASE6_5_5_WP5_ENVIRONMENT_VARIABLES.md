# Twiggy Genie — Phase 6.5.5-B WP-5 Environment Variables Reference

**Date:** 2026-12-26 (IST)  
**Source of Truth:** `backend/app/config.py`, `backend/alembic/env.py`, `frontend/src/lib/api/client.ts`, `frontend/src/lib/supabase.ts`  
**Security Note:** Contains **variable names and safe placeholders only**. Never commit real values.

---

## 1. Backend Environment Variables (Verified from `backend/app/config.py` & `alembic/env.py`)

| Variable Name | Req / Opt | Secret? | Default in Code | Purpose | Safe Placeholder | Source / Generation | Where Used |
|---|---|---|---|---|---|---|---|
| `APP_NAME` | Optional | No | `twiggy-genie-backend` | Service name in health responses | `twiggy-genie-backend` | Static | Render |
| `APP_ENV` | **Required (prod)** | No | `development` | Environment label (`production` on Render) | `production` | Static | Render |
| `LOG_LEVEL` | Optional | No | `INFO` | Python JSON log level | `INFO` | Static | Render |
| `PORT` | **Required (Render)** | No | `8000` | Listen port (injected by Render) | `8000` | Render auto-injects | Render |
| `CORS_ORIGINS` | **Required (prod)** | No | `http://localhost:3000,http://127.0.0.1:3000` | Exact allowed browser origins (comma-separated, no wildcard) | `https://<your-project>.vercel.app` | Copied from Vercel | Render |
| `DATABASE_URL` | **Required** | **Secret** | `None` | Runtime PostgreSQL DSN (`prepare_threshold=None` used for PgBouncer compatibility) | `postgresql+psycopg://USER:CHANGE_ME@POOLER_HOST:PORT/postgres?sslmode=require` | Supabase Dashboard -> Connect (Pooler) | Render |
| `MIGRATION_DATABASE_URL` | **Required (for Alembic only)** | **Secret** | `None` | Direct PostgreSQL DSN for Alembic DDL migrations (`alembic/env.py`) | `postgresql+psycopg://USER:CHANGE_ME@DIRECT_HOST:PORT/postgres?sslmode=require` | Supabase Dashboard -> Connect (Direct) | Local/CLI migration step (not needed at Render runtime) |
| `TEST_DATABASE_URL` | Test only | **Secret** | `None` | Isolated local loopback `*_test` DB for pytest concurrency tests | `postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test` | Local Docker PG 17 | Local tests only (do NOT set on Render) |
| `DB_HEALTH_TIMEOUT_SECONDS` | Optional | No | `3` (1..30) | Connect timeout for `/health/ready` `SELECT 1` probe | `3` | Static | Render |
| `DB_HEALTH_CACHE_TTL_SECONDS` | Optional | No | `5.0` (0..60) | Single-flight readiness cache TTL | `5.0` | Static | Render |
| `SUPABASE_URL` | **Required** | No | `None` | Supabase project URL for JWT `iss` verification | `https://<project-ref>.supabase.co` | Supabase Dashboard -> Settings -> API | Render (also Vercel as `NEXT_PUBLIC_SUPABASE_URL`) |
| `SUPABASE_JWKS_URL` | **Required** *(one of JWKS or JWT secret)* | No | `None` | Asymmetric JWT signing key endpoint (preferred for modern Supabase) | `https://<project-ref>.supabase.co/auth/v1/.well-known/jwks.json` | Derived from Supabase URL / API settings | Render |
| `SUPABASE_JWT_SECRET` | **Conditionally Required** *(if not using JWKS)* | **Secret** | `None` | Legacy HS256 JWT verification secret | `CHANGE_ME` | Supabase Dashboard -> Settings -> API | Render only (**never Vercel**) |
| `TOKEN_PEPPER` | **Required** | **Secret** | `None` | HMAC-SHA256 pepper for `api_tokens` (`tg_` MCP/eval tokens); rotating invalidates existing tokens | `CHANGE_ME_32_BYTE_HEX` | Generate: `py -3.12 -c "import secrets; print(secrets.token_hex(32))"` | Render only (**never Vercel**) |
| `EVAL_TOKEN_RATE_LIMIT_PER_MIN` | Optional | No | `10` (>=1) | Sliding-window rate limit for eval token auth | `10` | Static | Render |
| `TRUSTED_PROXY_HOPS` | **Recommended (prod)** | No | `0` (0..5) | Number of trusted reverse-proxy hops for `X-Forwarded-For` (`0` ignores header) | `1` *(verify Render proxy hop count before relying on client IP)* | Render network topology (**confirm hop count: UNKNOWN exact value**) | Render |
| `AI_PRIMARY_PROVIDER` | Optional | No | `gemini` | Primary LLM provider (`gemini` or `groq`) | `gemini` | Static | Render |
| `AI_FALLBACK_PROVIDER` | Optional | No | `groq` | Fallback LLM provider (must differ from primary, or empty to disable) | `groq` | Static | Render |
| `GEMINI_API_KEY` | **Required** *(when Gemini enabled)* | **Secret** | `None` | Google Gemini API key | `CHANGE_ME` | Google AI Studio | Render only (**never Vercel**) |
| `GEMINI_MODEL` | **Required** *(when Gemini enabled)* | No | `None` | Gemini model ID (currently `gemini-helium` **failed** live WP-5 smoke; must verify active ID) | `VERIFY_ACTIVE_GEMINI_MODEL_ID` | Google AI Studio | Render |
| `GROQ_API_KEY` | **Required** *(when Groq enabled)* | **Secret** | `None` | Groq Cloud API key | `CHANGE_ME` | Groq Cloud Console | Render only (**never Vercel**) |
| `GROQ_MODEL` | **Required** *(when Groq enabled)* | No | `None` | Groq model ID (`openai/gpt-oss-120b` **passed** live WP-5 smoke) | `openai/gpt-oss-120b` | Groq Cloud Console | Render |
| `AI_REQUEST_TIMEOUT_SECONDS` | Optional | No | `20` (1..120) | Per-provider LLM request timeout | `20` | Static | Render |
| `AI_MAX_TOOL_ITERATIONS` | Optional | No | `8` (1..20) | Max tool-calling loop iterations per Genie turn | `8` | Static | Render |
| `MCP_ALLOWED_HOSTS` | **Required (prod)** | No | `localhost:*,127.0.0.1:*,[::1]:*` | Comma-separated Host headers for `/mcp` DNS rebinding protection (no bare `*`, no scheme, no path) | `<render-service>.onrender.com,localhost:*,127.0.0.1:*` | Copied from Render hostname | Render |

---

## 2. Frontend Environment Variables (Verified from `frontend/src/lib/`)

| Variable Name | Req / Opt | Secret? | Prefix | Default | Purpose | Safe Placeholder | Source | Dashboard |
|---|---|---|---|---|---|---|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | **Required (prod)** | No (public) | `NEXT_PUBLIC_` | `http://127.0.0.1:8000` | Primary backend FastAPI base URL | `https://<render-service>.onrender.com` | Copied from Render | Vercel (Prod/Preview) |
| `NEXT_PUBLIC_API_URL` | Optional alias | No (public) | `NEXT_PUBLIC_` | Fallback only if primary blank | Backward-compatible alias (`client.ts:55-64`) | Omit when primary is set | Copied from Render | Vercel (optional) |
| `NEXT_PUBLIC_SUPABASE_URL` | **Required** | No (public) | `NEXT_PUBLIC_` | Throws if unset | Supabase project URL for browser client | `https://<project-ref>.supabase.co` | Supabase Dashboard -> Settings -> API | Vercel (Prod/Preview/Dev) |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | **Required** | No (public anon) | `NEXT_PUBLIC_` | Throws if unset | Supabase public anon/publishable key (**never service-role key**) | `CHANGE_ME_SUPABASE_ANON_KEY` | Supabase Dashboard -> Settings -> API | Vercel (Prod/Preview/Dev) |

---

## 3. Supabase Dashboard Settings (Non-Env Configuration)

| Setting | Value to Configure |
|---|---|
| Authentication -> URL Configuration -> **Site URL** | `https://<your-project>.vercel.app` |
| Authentication -> URL Configuration -> **Redirect URLs** | `https://<your-project>.vercel.app/**` (plus `http://localhost:3000/**` for local dev) |
| Auth Key Mode | Match backend (`SUPABASE_JWKS_URL` for asymmetric signing keys, or `SUPABASE_JWT_SECRET` for legacy HS256). Current `backend/.env` has `HAS_SUPABASE_JWKS_URL=True` and `HAS_SUPABASE_JWT_SECRET=False`. |

---

## 4. Secret Boundary Checklist

- **Never put in Vercel (`NEXT_PUBLIC_*`):** `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `SUPABASE_JWT_SECRET`, `SUPABASE_SERVICE_ROLE_KEY`, `TOKEN_PEPPER`, `GEMINI_API_KEY`, `GROQ_API_KEY`.
- **Render `SUPABASE_SERVICE_ROLE_KEY`:** **Not used** anywhere in `backend/app/` (do not add unless a future feature explicitly requires it).
- **`TRUSTED_PROXY_HOPS` on Render:** Exact proxy hop count behind Render edge is **UNKNOWN** from the repository alone; verify from a test request's `X-Forwarded-For` header in Render logs before relying on per-IP rate limiting.
