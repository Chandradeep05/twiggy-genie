# Twiggy Genie — Phase 6.5.5-B WP-5 Deployment Report

**Date:** 2026-12-26 (IST)  
**Branch:** `phase-0/foundation`  
**Base Checkpoint HEAD:** `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b`  
**Staged Files:** `0`  
**Overall Deployment Verdict:** **NOT VERIFIED / BLOCKED ON DEPLOYMENT & LIVE MIGRATION APPROVAL**

---

## 1. Check Summary

| # | Check | Environment / Endpoint Category | Status | Evidence / Observation |
|---|---|---|---|---|
| 1 | Vercel frontend deployment & canonical URL | Production frontend (`*.vercel.app`) | **NOT VERIFIED** | No `vercel.json`, no deployed Vercel URL in repository, and no `frontend/.env.local` exists locally. |
| 2 | Render backend health & API availability | Production backend (`*.onrender.com`) | **NOT VERIFIED** | No `render.yaml` and no deployed Render URL exists in repository. |
| 3 | `NEXT_PUBLIC_API_BASE_URL` pointing to Render API | Frontend build/runtime env | **NOT VERIFIED** | `frontend/.env.local` does not exist; only safe template `frontend/.env.example` is present. |
| 4 | `CORS_ORIGINS` includes deployed frontend origin | Backend env (`backend/.env` local) | **FAIL (for production)** | `CORS_ORIGINS_COUNT=1`, `CORS_HAS_VERCEL=False` — local dev origin only. Must be updated to exact canonical Vercel URL when deployed. |
| 5 | Supabase Auth config presence | Backend env (key-presence only; no values logged) | **PASS (presence)** / **NOT VERIFIED (live hosted flow)** | `HAS_SUPABASE_URL=True`, `HAS_SUPABASE_JWKS_URL=True`, `HAS_SUPABASE_JWT_SECRET=False`, `HAS_TOKEN_PEPPER=True`. Live hosted Supabase email/JWT browser login was not run against a deployed frontend. |
| 6 | Live Supabase DB connectivity | Supabase PostgreSQL (`DATABASE_URL`, read-only) | **PASS** | `DB_CONNECT=OK` (`SELECT 1` succeeded, `prepare_threshold=None`, `connect_timeout=8`), `RESTAURANTS_COUNT=120`, `DISHES_COUNT=3000`. |
| 7 | Live Supabase Alembic migration state | Supabase PostgreSQL (`alembic_version`, read-only) | **FAIL (behind head)** | **`ALEMBIC_HEAD_IN_DB=0001_initial_phase1`** — **4 migrations behind** repository head `0005_phase6_conversations`. Only `alembic_version,api_tokens,dishes,profiles,restaurants,users` exist in `public`. **No live migration was executed** (strictly prohibited without explicit founder approval). |
| 8 | Render `MCP_ALLOWED_HOSTS` configuration | Backend env | **FAIL (for production)** | `MCP_ALLOWED_HOSTS_DEFAULT_ONLY=True` (`localhost:*,127.0.0.1:*,[::1]:*`), `MCP_HAS_RENDER_HOST=False`. Must include `<service>.onrender.com` on Render to avoid `421`/`403` DNS-rebinding rejection. |
| 9 | Production SSE buffering, cold starts & stability | Deployed Render <-> Vercel | **NOT VERIFIED** | No deployed Render/Vercel endpoints exist to probe. Local SSE streaming stability was verified in WP-4 Playwright E2E. |

---

## 2. Exact Read-Only Actions Performed

- Inspected repository root for `vercel.json`, `render.yaml`, and `.md` references to `vercel.app` / `onrender.com` / `supabase.co`.
- Checked key **presence only** (never values) in `backend/.env` and `frontend/.env.local`.
- Executed read-only SQLAlchemy inspection against configured `DATABASE_URL` (`SELECT 1`, `SELECT version_num FROM alembic_version`, `SELECT count(*) FROM restaurants`, `SELECT count(*) FROM dishes`, `SELECT tablename FROM pg_tables WHERE schemaname='public'`).
- **No secrets, tokens, API keys, hostnames, or connection strings were logged or exposed.**
- **No live migrations or writes were executed.**

---

## 3. Required Pre-Launch Actions (Founder Approval Required)

1. Provision Render backend (always-on tier recommended) and set:
   - `APP_ENV=production`
   - `CORS_ORIGINS=https://<exact-vercel-domain>`
   - `MCP_ALLOWED_HOSTS=<service>.onrender.com,localhost:*,127.0.0.1:*`
   - Verified `GEMINI_MODEL` (see `PHASE6_5_5_WP5_AI_PROVIDER_REPORT.md`)
2. Provision Vercel frontend with `NEXT_PUBLIC_API_BASE_URL=https://<service>.onrender.com`, `NEXT_PUBLIC_SUPABASE_URL`, and `NEXT_PUBLIC_SUPABASE_ANON_KEY`.
3. With explicit founder approval, run `alembic upgrade head` (`0001_initial_phase1` -> `0005_phase6_conversations`) using `MIGRATION_DATABASE_URL` against Supabase so `carts`, `order_preview_sessions`, `confirmations`, `orders`, `conversations`, and related tables exist before going live.
