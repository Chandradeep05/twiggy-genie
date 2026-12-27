# Testing & Verification Matrix — Twiggy Genie

All tests below were executed locally against the exact verified repository state (`phase-0/foundation`, with `0001`–`0007` Alembic migrations and disposable PostgreSQL `17`). No test results were fabricated, and skipped PostgreSQL-gated tests are reported explicitly alongside the separate full PostgreSQL integration run.

---

## 1. Verified Test Summary

| Check | Scope | Result | Duration | Exit Code |
|---|---|---|---|---:|
| **Backend Focused Regression** | `test_phase6_3_orchestration.py`, `test_phase5_mcp_protocol.py`, `test_wp_d2_eval_runner.py`, `test_final_groq_reliability.py`, `test_phase6_2_providers.py` | **`103 passed, 0 failed, 0 skipped`** | `22.33s` | `0` |
| **Backend Non-Destructive Full Suite** | Full `backend/tests/` (`TEST_DATABASE_URL=""`) | **`431 passed, 0 failed, 101 skipped`** *(all `101` skips require `TEST_DATABASE_URL`)* | `64.64s` | `0` |
| **Backend Full PG17 Integration (`9` Modules)** | `test_final_p1_rls.py`, `test_p0_remediation.py`, `test_phase3_pg_integration.py`, `test_phase4_pg_integration.py`, `test_phase5_mcp_pg_integration.py`, `test_phase6_1_pg_integration.py`, `test_phase6_3_pg_integration.py`, `test_phase6_5_5_wp1_hardening.py`, `test_wp_d2_r2_pg_timeout.py` against disposable loopback PG17 (`0001`–`0007`, `15/15` public tables with RLS) | **`243 passed, 0 failed, 0 skipped`** | `216.09s` | `0` |
| **Ruff (Isolated Core Rules)** | `E4,E7,E9,F,B --ignore B008` on `conversation_service.py`, `tool_registry.py`, `server.py`, `run_eval.py`, and the 4 updated/new test files | **`All checks passed!`** | `<2s` | `0` |
| **Frontend TypeScript** | `tsc --noEmit` | **`0` errors** | `<15s` | `0` |
| **Frontend ESLint** | `eslint .` | **`0` errors** | `<30s` | `0` |
| **Frontend Vitest** | All frontend unit/component specs (`fileParallelism: false, maxWorkers: 1`) | **`16/16` files, `90/90` tests passed** | `157.35s` | `0` |
| **Frontend Production Build** | `next build` (Next.js `15.5.31`) | **`8/8` routes built & traced** | `~35s` | `0` |
| **Evaluation Runner Dry-Run (`--all`)** | `run_eval.py --dry-run-validate --all` | **`40` discovered / `40` selected, `0` uncovered categories** | `<5s` | `0` |
| **Groq-Only 40-Intent Live Evaluation** | `run_eval.py --provider groq --all --eval-time-ist 2026-12-27T13:00:00+05:30 --seed-if-empty` | `40` executed (`7` PASS, `0` FAIL, `12` ERROR, `21` NOT_VERIFIABLE, **`0` safety violations**) | `13m28s` | `1` |
| **Diff Hygiene** | `git diff --check` | **`0` whitespace/conflict issues** | `<2s` | `0` |

### Not Re-Run in Final Audit Gate
- **Playwright Browser E2E (`frontend/tests/e2e/`):** Passed in Phase 6.5.5 WP-4 (`desktop-chromium` + `mobile-chromium`); not re-executed in the final audit pass (no frontend code changed since the master audit).
- **Hosted Supabase / Render / Vercel Live Probes:** Prohibited prior to authorized deployment.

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

### Full Disposable PostgreSQL 17 Integration Suite (`243` Tests)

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
    tests/test_phase3_pg_integration.py `
    tests/test_phase4_pg_integration.py `
    tests/test_phase5_mcp_pg_integration.py `
    tests/test_phase6_1_pg_integration.py `
    tests/test_phase6_3_pg_integration.py `
    tests/test_phase6_5_5_wp1_hardening.py `
    tests/test_wp_d2_r2_pg_timeout.py -q

docker compose -f ..\backend\docker-compose.test.yml down -v
```

*(Note: `run_eval.py` also enforces an isolated database guard requiring a loopback host, `test` or `eval` in the DB name, and non-overlap with `DATABASE_URL` / `MIGRATION_DATABASE_URL`.)*

### Backend Ruff Lint Check (from `backend/`)

```powershell
.\.venv\Scripts\python.exe -m ruff check --isolated --select E4,E7,E9,F,B --ignore B008 `
    app/services/conversation_service.py `
    app/ai/tool_registry.py `
    app/mcp/server.py `
    app/scripts/run_eval.py `
    tests/test_phase6_3_orchestration.py `
    tests/test_phase5_mcp_protocol.py `
    tests/test_wp_d2_eval_runner.py `
    tests/test_final_groq_reliability.py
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
# With a disposable loopback PostgreSQL 17 instance migrated to 0007_enable_rls and seeded:
.\.venv\Scripts\python.exe -m app.scripts.run_eval `
    --provider groq `
    --all `
    --eval-time-ist 2026-12-27T13:00:00+05:30 `
    --seed-if-empty `
    --database-url "postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test" `
    --output-dir eval-results/groq_40
```

*(Requires a locally available seed dataset at `dataset/twiggy_genie_v1/` and valid `GROQ_API_KEY` / `TOKEN_PEPPER` in `backend/.env`.)*
