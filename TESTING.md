# Testing & Verification Matrix — Twiggy Genie

All tests below were executed locally against the current workspace (`phase-0/foundation` on top of deployed baseline `59c32b4`, with `0001`–`0008` Alembic migrations and disposable loopback PostgreSQL `17` containers). No test results were fabricated, and PostgreSQL-gated skips in the non-destructive suite are reported explicitly alongside the separate PostgreSQL integration and seeded discovery runs.

---

## 1. Verified Test Summary

| Check | Scope | Result | Duration | Exit Code |
|---|---|---|---|---:|
| **Backend Non-Destructive Full Suite** | Full `backend/tests/` (`TEST_DATABASE_URL=""`) | **`536 passed, 0 failed, 125 skipped`** *(all `125` skips require `TEST_DATABASE_URL`)* | `72.02s` | `0` |
| **Linux Container CI (`python:3.12-slim`)** | Clean-clone `backend/` inside Docker `python:3.12-slim` (`pip install -r requirements.txt`, CI Ruff check, `pytest -q`) | **`All checks passed!` + `528 passed, 0 failed, 133 skipped`** *(125 PG17 + 8 local-dataset skips)* | `36.64s` *(pytest)* | `0` |
| **Backend Full PG17 Integration (`18` Modules)** | All `18` `TEST_DATABASE_URL`-gated PG17 modules (`test_final_p1_rls.py` through `test_wp_d2_r2_pg_timeout.py`, including `test_task4_p1_p2_remediation.py`) on disposable PG17 (`0001`–`0008` + `0008->0007->0008` roundtrip, `15/15` RLS) | **`422 passed, 0 failed, 0 skipped`** | `283.59s` | `0` |
| **Backend Seeded PG17 Discovery Suite** | `tests/test_phase2_discovery.py` against separate seeded PG17 DB (`120` restaurants / `3,000` dishes) | **`40 passed, 0 failed, 0 skipped`** | `9.54s` | `0` |
| **Ruff (Isolated Core Rules — CI Target)** | `--isolated --select E4,E7,E9,F,B012` on `app` and CI test files | **`All checks passed!`** | `<2s` | `0` |
| **Frontend TypeScript** | `tsc --noEmit` | **`0` errors** | — | `0` |
| **Frontend ESLint** | `eslint .` | **`0` errors** | — | `0` |
| **Frontend Vitest** | All `16` frontend unit/component test files | **`16/16` files, `100/100` tests passed** | `170.67s` | `0` |
| **Frontend Production Build** | `next build` (`Next.js 15.5.31`) | **`8/8` routes built & traced** | — | `0` |
| **Gemini 40-Intent Live Run (Incomplete / Provider-Degraded)** | `run_eval.py --provider gemini --all` (`20261227T192335Z_007f19dd`, `gemini-3.1-flash-lite`) | **Incomplete (`14/40` provider errors: `8` `PROVIDER_RATE_LIMITED`, `6` `PROVIDER_TIMEOUT`)**; `8` PASS, `0` FAIL, `18` NOT_VERIFIABLE, **`0` safety violations**, `CLEAN` redaction scan | `~12m` | `1` |
| **Groq 40-Intent Live Rerun (Quota-Exhausted Failure)** | `run_eval.py --provider groq --all` (`20261227T193325Z_f99e9984`, `openai/gpt-oss-120b`) | **Failed on Groq quota exhaustion (`39/40` `PROVIDER_RATE_LIMITED`)**; `0` PASS, `0` FAIL, `1` NOT_VERIFIABLE, **`0` safety violations**, `CLEAN` redaction scan | `~3m` | `1` |
| **Diff Hygiene & Secret Scan** | `git diff --check` and diff regex scan | **`0` whitespace/conflict issues, `0` real secrets** | `<2s` | `0` |

### Notes on Test Scope
- **Playwright Browser E2E (`frontend/tests/e2e/`):** Passed in Phase 6.5.5 WP-4 (`desktop-chromium` + `mobile-chromium`); not re-executed in this pass.
- **Hosted Live Checks (`59c32b4`):** Render `/health/ready` (`200`), Vercel frontend, hosted Supabase schema/RLS (`0007_enable_rls`), and remote Render `/mcp` Streamable HTTP (`initialize` + `tools/list` exposing `8` tools) were verified against the deployed P1 baseline without placing real orders or modifying hosted DB rows.

---

## 2. Reproducible Commands

### Focused & Non-Destructive Backend Tests (from `backend/`)

**PowerShell:**
```powershell
$env:TEST_DATABASE_URL = ""
$env:DATABASE_URL = ""
$env:MIGRATION_DATABASE_URL = ""

.\.venv\Scripts\python.exe -m pytest `
    tests/test_phase6_3_orchestration.py `
    tests/test_phase5_mcp_protocol.py `
    tests/test_wp_d2_eval_runner.py `
    tests/test_final_groq_reliability.py `
    tests/test_phase6_2_providers.py -q

.\.venv\Scripts\python.exe -m pytest -q
```

**macOS / Linux:**
```bash
export TEST_DATABASE_URL="" DATABASE_URL="" MIGRATION_DATABASE_URL=""
./.venv/bin/python -m pytest \
    tests/test_phase6_3_orchestration.py \
    tests/test_phase5_mcp_protocol.py \
    tests/test_wp_d2_eval_runner.py \
    tests/test_final_groq_reliability.py \
    tests/test_phase6_2_providers.py -q
./.venv/bin/python -m pytest -q
```

### Full Disposable PostgreSQL 17 Integration Suite (`18` Modules, `422` Tests) + Seeded Discovery (`40` Tests)

```powershell
# Start isolated loopback PostgreSQL 17 container (127.0.0.1:5439, tmpfs)
docker compose -f backend/docker-compose.test.yml up -d --wait

Set-Location backend
$env:DATABASE_URL = "postgresql+psycopg://dead:dead@127.0.0.1:1/dead_sentinel_db"
$env:MIGRATION_DATABASE_URL = "postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test"
.\.venv\Scripts\python.exe -m alembic upgrade head

$env:MIGRATION_DATABASE_URL = "postgresql+psycopg://dead:dead@127.0.0.1:1/dead_sentinel_mig_db"
$env:TEST_DATABASE_URL = "postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test"

.\.venv\Scripts\python.exe -m pytest `
    tests/test_final_p1_rls.py `
    tests/test_p0_remediation.py `
    tests/test_phase1_foundation.py `
    tests/test_phase3_cart_schema.py `
    tests/test_phase3_cart_service.py `
    tests/test_phase3_pg_integration.py `
    tests/test_phase4_pg_integration.py `
    tests/test_phase5_mcp_pg_integration.py `
    tests/test_phase6_1_pg_integration.py `
    tests/test_phase6_3_pg_integration.py `
    tests/test_phase6_4_chat_api.py `
    tests/test_phase6_5_5_wp1_hardening.py `
    tests/test_post_claude_phase1_safety_lifecycle.py `
    tests/test_post_claude_phase2_3_4_journeys_and_runtime.py `
    tests/test_task2_p0_safety_and_cors.py `
    tests/test_task3_p1_stabilization.py `
    tests/test_task4_p1_p2_remediation.py `
    tests/test_wp_d2_r2_pg_timeout.py -q

docker compose -f ..\backend\docker-compose.test.yml down -v
```

*(Run `tests/test_phase2_discovery.py` against a separate freshly seeded loopback DB `DATABASE_URL` with `TEST_DATABASE_URL=""`. Note: `run_eval.py` also enforces an isolated database guard requiring a loopback host, `test` or `eval` in the DB name, and non-overlap with `DATABASE_URL` / `MIGRATION_DATABASE_URL`.)*

### Backend Ruff Lint Check (Matching `.github/workflows/ci.yml`, from `backend/`)

```powershell
.\.venv\Scripts\python.exe -m ruff check --isolated --select E4,E7,E9,F,B012 `
    app `
    tests/test_phase0_foundation.py `
    tests/test_phase1_foundation.py `
    tests/test_task2_p0_safety_and_cors.py `
    tests/test_task3_p1_stabilization.py `
    tests/test_task4_p1_p2_remediation.py `
    tests/test_wp_d2_eval_runner.py
```

### Frontend Verification (from `frontend/`)

```bash
npm run typecheck
npm run lint
npm test
npm run build
```

### Groq-Only Live Evaluation (`run_eval.py`)

```powershell
# With a disposable loopback PostgreSQL 17 instance migrated to head (0008_clarification_persistence) and seeded:
.\.venv\Scripts\python.exe -m app.scripts.run_eval `
    --provider groq `
    --all `
    --eval-time-ist 2026-12-27T13:00:00+05:30 `
    --seed-if-empty `
    --database-url "postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test" `
    --output-dir eval-results/groq_40
```

*(Requires a locally available seed dataset at `dataset/twiggy_genie_v1/` and valid `GROQ_API_KEY` / `TOKEN_PEPPER` in `backend/.env`.)*
