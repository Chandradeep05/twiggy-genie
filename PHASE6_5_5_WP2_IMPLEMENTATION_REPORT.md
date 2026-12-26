# Twiggy Genie — Phase 6.5.5-B WP-2 Implementation Report (`PHASE6_5_5_WP2_IMPLEMENTATION_REPORT.md`)

**Date:** 2026-12-26  
**Branch:** `phase-0/foundation`  
**Baseline HEAD:** `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b`  
**Execution Mode:** Focused WP-2 implementation & regression verification (no WP-3/4/5, no commits, no pushes)

---

## 1. Findings Addressed

- **`HF-02` (`P1`) — Frontend API Environment-Variable Mismatch & Dev CORS Split:** **Fixed**
  - Updated `getApiBaseUrl()` in `frontend/src/lib/api/client.ts` to accept `NEXT_PUBLIC_API_BASE_URL` as primary, fall back to `NEXT_PUBLIC_API_URL` as a backward-compatible alias when primary is unset or whitespace-only, and preserve the safe localhost fallback (`http://127.0.0.1:8000`).
  - Updated backend default `Settings.cors_origins` in `backend/app/config.py` to `"http://localhost:3000,http://127.0.0.1:3000"` without altering `CORSMiddleware` matching or production behavior (explicit `CORS_ORIGINS` completely overrides the default).
  - Updated `.env.example` and `ENVIRONMENT_SETUP.md`, and created `frontend/.env.example` documenting the exact contract and precedence (strictly public browser variables only).

- **`HF-10` (`P3`) — Windows Vitest Worker Reliability & Next.js `outputFileTracingRoot` Warning:** **Fixed**
  - Configured `fileParallelism: false` and `maxWorkers: 1` in `frontend/vitest.config.ts` so `npm test` (`vitest run`) executes sequentially and deterministically on Windows with per-file `jsdom` isolation preserved and zero worker-startup timeouts.
  - Set `outputFileTracingRoot: path.join(__dirname)` in `frontend/next.config.ts` because `frontend/package-lock.json` is the true application lockfile root (there is no root `package-lock.json` at the repo root, and Next.js was previously selecting an unrelated lockfile at `C:\Users\a4ama\package-lock.json`).

---

## 2. Exact Files Modified & Added by WP-2

### Modified (`8` files)
- `frontend/src/lib/api/client.ts` — `getApiBaseUrl()` precedence (`NEXT_PUBLIC_API_BASE_URL` -> `NEXT_PUBLIC_API_URL` -> `http://127.0.0.1:8000`) and trailing-slash stripping.
- `frontend/src/lib/api/client.test.ts` — added `describe("getApiBaseUrl")` (`4` new tests).
- `frontend/vitest.config.ts` — added `fileParallelism: false` and `maxWorkers: 1`.
- `frontend/next.config.ts` — added `outputFileTracingRoot: path.join(__dirname)`.
- `backend/app/config.py` — updated default `cors_origins` to `"http://localhost:3000,http://127.0.0.1:3000"`.
- `backend/tests/test_phase6_1_config.py` — added `2` CORS tests (dev default preflight + production isolation).
- `.env.example` — updated `CORS_ORIGINS` default and documented `NEXT_PUBLIC_API_BASE_URL` (primary) + `NEXT_PUBLIC_API_URL` (commented alias).
- `ENVIRONMENT_SETUP.md` — aligned frontend env documentation and dev CORS default with actual runtime behavior.

### Added (`2` files)
- `frontend/.env.example` — safe public-only template documenting `NEXT_PUBLIC_API_BASE_URL` precedence.
- `PHASE6_5_5_WP2_IMPLEMENTATION_REPORT.md` — this report.

*(Zero WP-1 backend hardening files, zero database migrations, and zero frontend UI/accessibility files were modified.)*

---

## 3. Configuration Decisions & Precedence

1. **Frontend API Base URL (`getApiBaseUrl`):**
   - `1.` `NEXT_PUBLIC_API_BASE_URL` (trimmed, non-empty) — **primary; always wins when both are set**
   - `2.` `NEXT_PUBLIC_API_URL` (trimmed, non-empty) — backward-compatible alias
   - `3.` `"http://127.0.0.1:8000"` — safe localhost fallback when neither is set or both are blank
   - Trailing slashes (`/`) are stripped before appending request paths.
2. **Backend CORS Policy (`Settings.cors_origins`):**
   - Local default (when `CORS_ORIGINS` env var is unset): `["http://localhost:3000", "http://127.0.0.1:3000"]`.
   - Production (when `CORS_ORIGINS` is explicitly configured): exact configured origin list only; development localhost origins are **not** included and `allow_credentials=True` never uses wildcards.
3. **Vitest Execution (`frontend/vitest.config.ts`):**
   - Sequential single-worker execution (`fileParallelism: false`, `maxWorkers: 1`) applied in config so `npm test`, `npx vitest run`, and CI all share deterministic Windows behavior.
4. **Next.js Workspace Root (`frontend/next.config.ts`):**
   - `outputFileTracingRoot: path.join(__dirname)` anchors tracing strictly to `frontend/`.

---

## 4. Tests Added

- **Frontend (`frontend/src/lib/api/client.test.ts`):**
  1. `uses NEXT_PUBLIC_API_BASE_URL when set and strips trailing slashes`
  2. `falls back to NEXT_PUBLIC_API_URL alias when primary is unset or blank`
  3. `prefers NEXT_PUBLIC_API_BASE_URL when both variables are set`
  4. `falls back to safe localhost URL when neither variable is set`
- **Backend (`backend/tests/test_phase6_1_config.py`):**
  1. `test_default_cors_origins_support_localhost_and_127_0_0_1` — verifies default list and real `OPTIONS /api/cart` preflight headers for both local origins while rejecting `https://untrusted.example`.
  2. `test_production_cors_origins_do_not_include_dev_localhost` — verifies explicit production `CORS_ORIGINS` allows `https://twiggy-genie.vercel.app` and denies `http://localhost:3000` and `http://127.0.0.1:3000`.

---

## 5. Exact Verification Results

### Frontend (`C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie\frontend`)
| Command | Exit Code | Result | Warnings |
|---|---:|---|---|
| `npm run typecheck` (`tsc --noEmit`) | `0` | **PASS** (`0` errors) | None |
| `npm run lint` (`eslint .`) | `0` | **PASS** (`0` errors) | None |
| `npm test` (`vitest run`, sequential `maxWorkers: 1`) | `0` | **PASS** (`13/13` test files, **`69/69` tests**, `0` skipped, `154.46s`) | Vite 8 future advisory: `vitest.config.ts` uses ESM syntax loaded as CJS (`configLoader: 'native'` planned in a future major version). Not suppressed; `package.json` kept CJS for Next.js compatibility. |
| `npm run build` (`next build`, Next.js `15.5.31`) | `0` | **PASS** (`7/7` routes compiled & traced) | **None** (`outputFileTracingRoot` lockfile warning completely resolved) |

### Backend & Secret Scan (`C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie\backend`)
| Command | Exit Code | Result | Notes |
|---|---:|---|---|
| `pytest -p no:cacheprovider tests/test_phase6_1_config.py tests/test_phase0_foundation.py tests/test_phase6_3_orchestration.py tests/test_phase1_foundation.py -v` | `0` | **PASS** (`53 passed, 1 skipped in 17.71s`) | `1` skipped: `test_real_postgresql_integration_placeholder` (non-PG unit run). All `8/8` config/CORS tests passed. |
| `ruff check --isolated --select E4,E7,E9,F,B --ignore B008 app/config.py tests/test_phase6_1_config.py` | `0` | **PASS** (`All checks passed!`) | Clean |
| Secret scan across all `9` WP-2 modified/added code & template files | `0` | **PASS** (`SECRET_SCAN_HITS=0`) | Zero secrets detected |

---

## 6. Remaining Limitations

- **Vitest Future Vite 8 Advisory:** `vitest.config.ts` emits a non-fatal future-major notice because it uses ESM `import`/`export` syntax without `"type": "module"` in `frontend/package.json`. Changing `"type": "module"` is intentionally avoided in WP-2 to prevent breaking Next.js/ESLint/PostCSS tooling.
- **Sequential Vitest Duration:** Running 13 isolated `jsdom` environments sequentially takes ~154s on this Windows host, trading speed for deterministic zero-timeout execution.
- **Deployment Env Checklist (`RV-02`/`RV-03`):** Vercel must explicitly configure `NEXT_PUBLIC_API_BASE_URL` (or `NEXT_PUBLIC_API_URL`) to the Render URL, and Render must configure `CORS_ORIGINS` to the exact canonical Vercel origin; live verification remains in WP-5.

---

## 7. Git Status Confirmation

- **Branch:** `phase-0/foundation`
- **HEAD:** `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b` (Phase 6 checkpoint preserved untouched)
- **WP-2 changes:** `8` modified tracked files + `frontend/.env.example` + `PHASE6_5_5_WP2_IMPLEMENTATION_REPORT.md` (alongside existing uncommitted WP-1 changes and the 7 untracked `PHASE6_5_5_*.md` planning documents).
- **Confirmed:** Zero commits, amends, staging, resets, rebases, or pushes occurred. Stopped cleanly before **WP-3**.
