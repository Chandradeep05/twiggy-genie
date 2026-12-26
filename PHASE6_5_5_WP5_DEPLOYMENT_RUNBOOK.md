# Twiggy Genie — Phase 6.5.5-B WP-5 Deployment Runbook

**Date:** 2026-12-26 (IST)  
**Scope:** Read-only pre-deployment audit & controlled first-deployment guide (NO actions executed)  
**Branch:** `phase-0/foundation`  
**Local HEAD:** `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b` (`feat(phase-6): complete AI runtime and conversational commerce frontend`)  
**Remote:** `origin -> https://github.com/Chandradeep05/twiggy-genie.git` (**confirmed empty** via `git ls-remote --heads origin`, exit `0`)  
**Companion Docs:**
- `PHASE6_5_5_WP5_ENVIRONMENT_VARIABLES.md`
- `PHASE6_5_5_WP5_SUPABASE_MIGRATION_REVIEW.md`
- `PHASE6_5_5_WP5_REMAINING_VERIFICATION.md`

---

## 1. GitHub Pre-Push Audit

### 1.1 Branch, History & Remote State
- **Current branch:** `phase-0/foundation`
- **Local commit history (6 commits, oldest -> newest):**
  - `6a3cef8` `feat(phase-1): establish database, dataset, authentication and safety foundation`
  - `ab5340e` `feat(phase-2): implement restaurant and dish discovery`
  - `9497fe0` `feat(phase-3): implement cart engine, REST routes and PostgreSQL concurrency tests`
  - `21b592e` `feat(phase-4): implement transactional order engine and retention safeguards`
  - `620d895` `feat(phase-5): implement remote Streamable HTTP MCP server with 8 mandatory tools`
  - `2c8d8c6` `feat(phase-6): complete AI runtime and conversational commerce frontend` (**Phase 6 checkpoint**)
- **Remote status:** `git ls-remote --heads origin` returned empty (`LS_REMOTE_EXIT=0`). Safe for first push with no remote conflict.
- **Uncommitted local changes (all WP-1 through WP-5 work):**
  - **27 modified tracked files:** `.env.example`, `ENVIRONMENT_SETUP.md`, WP-1 backend hardening (`backend/app/{ai/tool_registry.py,api/routes_chat.py,auth/dependencies.py,auth/rate_limit.py,config.py,db/session.py,logging.py,services/conversation_service.py,services/genie_orchestrator.py}`, `backend/tests/test_phase6_1_config.py`, `backend/tests/test_phase6_4_chat_api.py`), WP-2 config/env (`frontend/next.config.ts`, `frontend/vitest.config.ts`, `frontend/src/lib/api/client.ts`, `frontend/src/lib/api/client.test.ts`), WP-3 accessibility (`frontend/src/app/globals.css`, `CartDrawer.tsx`, `CartItemRow.tsx`, `LiveCartPanel.tsx`, `LiveCartPanel.test.tsx`, `ConversationWorkspace.tsx`, `ConversationWorkspace.test.tsx`, `OrderPreviewDrawer.tsx`, `OrderPreviewDrawer.test.tsx`), and WP-4 (`frontend/playwright.config.ts`).
  - **27 untracked files:** 17 `PHASE6_5_5_*.md` docs/reports, `backend/tests/e2e_backend.py`, `backend/tests/test_phase6_5_5_wp1_hardening.py`, `frontend/.env.example`, `frontend/src/lib/useDialogFocusTrap{,.test}.ts{,x}`, and 5 `frontend/tests/e2e/*` files.
  - **Staged files:** `0`.

### 1.2 Tracked Files & Secret Scan
- **`.gitignore` coverage verified:** excludes `.env`, `.env.*`, `.env.local`, `.env.production`, `backend/.env*`, `frontend/.env*`, `*.pem`, `*.key`, `__pycache__/`, `.venv/`, `node_modules/`, `frontend/.next/`, `frontend/playwright-report/`, `frontend/test-results/`, `frontend/next-env.d.ts`, `*.tsbuildinfo`.
- **Tracked env-named files:** ONLY `.env.example` (safe placeholders). `backend/.env` is NOT tracked; `frontend/.env.local` does not exist.
- **Tracked secret scan results (`6` regex matches — ALL verified false positives / test fixtures):**
  - `.env.example` (`pg_dsn_creds`): placeholder `USER:CHANGE_ME@POOLER_HOST_FROM_SUPABASE_DASHBOARD`.
  - `backend/docker-compose.test.yml` (`pg_dsn_creds`): disposable loopback Docker PG 17 password `twiggy_test:twiggy_test_local`.
  - `backend/tests/test_phase0_foundation.py` (4 matches: `pg_dsn_creds`, `google_ai_key`, `supabase_sec`, `groq_key`): deliberate fake redaction test strings (`user:secret@...`, synthetic keys).
  - **Zero real API keys, service-role keys, JWT secrets, or production DSNs are tracked.**

### 1.3 Safe-to-Push vs Must-Never-Push
| Category | Files |
|---|---|
| **Safe to push** | All committed history (`6a3cef8..2c8d8c6`), all WP-1–WP-4 code/tests, `.env.example`, `frontend/.env.example`, `PHASE6_5_5_*.md` docs/reports, `dataset/twiggy_genie_v1/*`, `backend/alembic/versions/0001..0005`. |
| **Must NEVER push** | `backend/.env`, `frontend/.env.local`, `frontend/.env*.local`, any `*.pem`/`*.key`, real `DATABASE_URL`/`MIGRATION_DATABASE_URL`, `SUPABASE_JWT_SECRET`, `TOKEN_PEPPER`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `.venv/`, `node_modules/`, `.next/`, `test-results/`. |

### 1.4 Consolidated Commit Recommendation & Safe Push Commands
- **Should you create a consolidated Phase 6.5.5 commit first?** **YES (recommended)** — Render and Vercel deploy from pushed Git commits. Without committing WP-1–WP-4, the deployed build would miss `HF-01` (SSE DB connection lifecycle), `HF-02` (`NEXT_PUBLIC_API_BASE_URL` + CORS), `HF-03`/`HF-04` (focus trap + discreet `aria-live`), and the Turn 1 `window.history.replaceState` streaming fix.
- **Any blockers before first push?** None for GitHub push itself (zero tracked secrets, clean `.gitignore`). **Do NOT push until you review and approve the commit locally.**
- **Exact commands for you to run (when ready — NOT executed by agent):**
```powershell
# 1) Confirm no secret files are staged
git status --short -uall

# 2) Stage intended WP-1 through WP-5 files (review diff before committing)
git add .env.example ENVIRONMENT_SETUP.md backend/app backend/tests frontend/.env.example frontend/next.config.ts frontend/playwright.config.ts frontend/vitest.config.ts frontend/src frontend/tests PHASE6_5_5_*.md
git diff --cached --stat

# 3) Create single coherent local commit (on phase-0/foundation)
git commit -m "feat(phase-6.5.5): harden SSE/auth, env contract, accessibility, and E2E suite"

# 4) Push branch to empty origin (NO force-push)
git push -u origin phase-0/foundation
```
*(Optional: if you want GitHub's default branch to be `main`, set `main` as default or push `git push origin phase-0/foundation:main` only after deciding your branch convention.)*

---

## 2. Render Backend Deployment Guide

Verified from `backend/app/main.py`, `backend/requirements.txt`, `backend/alembic/env.py`, and `backend/app/api/health.py`:

| Setting | Verified Value |
|---|---|
| **Service Type** | **Render Web Service** (always-on tier recommended per `DEC-08` so MCP/SSE calls do not cold-start timeout) |
| **Repository** | `https://github.com/Chandradeep05/twiggy-genie.git` |
| **Branch** | `phase-0/foundation` (or `main` if promoted) |
| **Root Directory** | `backend` |
| **Python Version** | `3.12.10` (`PYTHON_VERSION=3.12.10`; fallback `3.11.*` per `DEC-01`) |
| **Build Command** | `pip install --upgrade pip && pip install -r requirements.txt` |
| **Start Command** | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| **Health Check Path** | `/health/ready` (runs `SELECT 1` with bounded timeout & single-flight cache; returns `200` when DB ready, `503` when not) — or `/health/live` for process-only liveness |
| **Port Binding** | Must bind `0.0.0.0:$PORT` (Render injects `PORT`) |
| **Auto-Migrations** | **NO.** `backend/app/main.py` does NOT run Alembic on startup. Run `alembic upgrade head` separately using `MIGRATION_DATABASE_URL` |
| **Background Workers** | **None required.** Modular monolith runs FastAPI + stateless JSON-response FastMCP `/mcp` in one process |
| **MCP Mount Note** | `app.mount("/", mcp_protected)` exposes `/mcp` directly (`POST /mcp`, `stateless_http=True`, `json_response=True`) without `307` redirect |
| **Render `render.yaml`** | None exists in repo (configure via Render Dashboard or add separately if desired) |

---

## 3. Vercel Frontend Deployment Guide

Verified from `frontend/package.json`, `frontend/next.config.ts`, `frontend/src/lib/api/client.ts`, and `frontend/src/lib/supabase.ts`:

| Setting | Verified Value |
|---|---|
| **Framework Preset** | **Next.js** (`next` `15.5.31`) |
| **Root Directory** | `frontend` |
| **Install Command** | `npm ci` (or Vercel default `npm install`) |
| **Build Command** | `npm run build` (`next build`) |
| **Output Directory** | `.next` (Vercel default for Next.js; do not override) |
| **Node.js Version** | `>= 20 LTS` (`package.json` has no `engines` field; local verified `v24.14.1`; select `20.x` or `22.x` in Vercel Project Settings -> General -> Node.js Version) |
| **`vercel.json`** | None exists in repo (not required for standard Next.js deployment) |
| **API URL Contract** | `getApiBaseUrl()` checks `NEXT_PUBLIC_API_BASE_URL` first, then `NEXT_PUBLIC_API_URL` (compatibility alias), then `http://127.0.0.1:8000`. Trailing slashes are stripped. Format: `https://<your-render-service>.onrender.com` (NO trailing `/api`, NO trailing slash). |

### Vercel Environment Variable Matrix

| Variable Name | Prefix Safety | Production | Preview | Development |
|---|---|---|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | Public (browser) | **Required** (`https://<render-service>.onrender.com`) | **Required** (same or staging Render URL) | Optional (local default `http://127.0.0.1:8000`) |
| `NEXT_PUBLIC_API_URL` | Public (alias only) | Omit (unless legacy tooling needs it) | Omit | Omit |
| `NEXT_PUBLIC_SUPABASE_URL` | Public (browser) | **Required** (`https://<project-ref>.supabase.co`) | **Required** | **Required** |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Public (anon/publishable only) | **Required** | **Required** | **Required** |

**Never add to Vercel:** `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `SUPABASE_JWT_SECRET`, `SUPABASE_SERVICE_ROLE_KEY`, `TOKEN_PEPPER`, `GEMINI_API_KEY`, `GROQ_API_KEY`.

---

## 4. Ordered Deployment Runbook (10 Steps)

1. **Review & push to GitHub** — Verify `git status`, create consolidated WP-1–WP-5 commit locally, and push `phase-0/foundation` to empty `origin`.
2. **Create Render Web Service** — Point to `Chandradeep05/twiggy-genie`, branch `phase-0/foundation`, root `backend`, build/start commands from §2, health check `/health/ready`.
3. **Configure Render env vars** — Set all required backend vars from `PHASE6_5_5_WP5_ENVIRONMENT_VARIABLES.md` (`APP_ENV=production`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_JWKS_URL` or `SUPABASE_JWT_SECRET`, `TOKEN_PEPPER`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GROQ_API_KEY`, `GROQ_MODEL`, `TRUSTED_PROXY_HOPS=1`). Initially set `MCP_ALLOWED_HOSTS` after Render assigns `<service>.onrender.com` (or update in step 8).
4. **Supabase migration approval & execution** — **Requires your separate explicit approval.** Follow `PHASE6_5_5_WP5_SUPABASE_MIGRATION_REVIEW.md` to back up/verify and run `alembic upgrade head` (`0001_initial_phase1` -> `0005_phase6_conversations`).
5. **Deploy Render & verify health** — Trigger deploy; copy the assigned canonical Render URL (`https://<render-service>.onrender.com`). Confirm:
   - `GET https://<render-service>.onrender.com/health/live` -> `200 {"status":"alive",...}`
   - `GET https://<render-service>.onrender.com/health/ready` -> `200 {"status":"ready","database":"ok",...}`
6. **Create Vercel project** — Import `Chandradeep05/twiggy-genie`, branch `phase-0/foundation`, framework Next.js, root `frontend`.
7. **Configure Vercel env vars** — Paste `NEXT_PUBLIC_API_BASE_URL=https://<render-service>.onrender.com` (copied from Render step 5), `NEXT_PUBLIC_SUPABASE_URL`, and `NEXT_PUBLIC_SUPABASE_ANON_KEY` (copied from Supabase Dashboard -> Settings -> API).
8. **Update Render `CORS_ORIGINS` & `MCP_ALLOWED_HOSTS`** — Copy exact canonical Vercel origin (`https://<your-project>.vercel.app`, no trailing slash) into Render `CORS_ORIGINS`. Set Render `MCP_ALLOWED_HOSTS=<render-service>.onrender.com,localhost:*,127.0.0.1:*`. Redeploy Render (env changes require restart/redeploy).
9. **Deploy Vercel frontend** — Trigger Production deploy so `NEXT_PUBLIC_*` variables are baked into the client bundle. Confirm `/` redirects unauthenticated browsers to `/auth`.
10. **Verify live auth, AI, MCP & full commerce journey** — Configure Supabase Dashboard -> Authentication -> URL Configuration (`Site URL` = `https://<your-project>.vercel.app`, `Redirect URLs` include `https://<your-project>.vercel.app/**`), then execute `PHASE6_5_5_WP5_REMAINING_VERIFICATION.md`.

---

## 5. Manual Actions & Approval Gate

- **Manual actions you perform:**
  1. GitHub: review/commit WP-1–WP-5 locally and push to `origin`.
  2. Supabase: approve migration `0001 -> 0005`, copy `DATABASE_URL`/`MIGRATION_DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_JWKS_URL` (or `SUPABASE_JWT_SECRET`), `NEXT_PUBLIC_SUPABASE_ANON_KEY`, and add Vercel URL to Auth Redirect URLs.
  3. Render: create Web Service, paste backend env vars, copy `<render-service>.onrender.com`, update `CORS_ORIGINS` + `MCP_ALLOWED_HOSTS` once Vercel URL is known.
  4. Vercel: import repo (`frontend`), paste `NEXT_PUBLIC_*` vars, deploy, copy `<your-project>.vercel.app`.
- **Values copied between dashboards (placeholders only):**
  - Render URL `https://<render-service>.onrender.com` -> Vercel `NEXT_PUBLIC_API_BASE_URL`.
  - Vercel URL `https://<your-project>.vercel.app` -> Render `CORS_ORIGINS` + Supabase Auth `Site URL`/`Redirect URLs`.
  - Render hostname `<render-service>.onrender.com` -> Render `MCP_ALLOWED_HOSTS`.
- **Exact approval point:** Confirming (a) the local consolidated WP-1–WP-5 Git commit/push, and (b) running `alembic upgrade head` on Supabase via `MIGRATION_DATABASE_URL`.
