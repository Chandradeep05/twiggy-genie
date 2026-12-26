# Twiggy Genie — Phase 6.5.5-A: Founder Decisions Required (`PHASE6_5_5_DECISIONS.md`)

**Date:** 2026-12-26  
**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`  
**Status:** `AWAITING FOUNDER APPROVAL` before starting **Phase 6.5.5-B** implementation.

Per `AGENTS.md`, product, security, and infrastructure trade-offs are never silently decided by engineering agents. Please confirm or adjust the four targeted decisions below before `WP-1`..`WP-5` begin.

---

## Decisions Requiring Explicit Founder Approval

### `P6_5_5-DEC-01` — Canonical Frontend API Base URL Environment Variable (`HF-02`)
- **Context:** `.env.example:55` and `ENVIRONMENT_SETUP.md:117` specify `NEXT_PUBLIC_API_URL`, whereas `frontend/src/lib/api/client.ts:46` reads `NEXT_PUBLIC_API_BASE_URL` (and defaults to `http://127.0.0.1:8000` while backend `CORS_ORIGINS` defaults to `http://localhost:3000`).
- **Options:**
  - **Option A (Recommended — Backward-Compatible Dual Support):** Standardize on `NEXT_PUBLIC_API_BASE_URL` as primary while accepting `NEXT_PUBLIC_API_URL` as a supported fallback alias in `getApiBaseUrl()`, default local fallback to `http://localhost:8000`, and include both `http://localhost:3000` and `http://127.0.0.1:3000` in development `CORS_ORIGINS`.
  - **Option B (Strict Single Name):** Support only `NEXT_PUBLIC_API_URL` everywhere and update `client.ts` + existing frontend unit tests.
- **Recommendation:** **Option A** (prevents configuration footguns across both local `.env.local` files and Vercel deployment guides without breaking existing Phase 6.5 tests).

---

### `P6_5_5-DEC-02` — Handling Recreated Supabase Accounts Sharing an Existing Email (`HF-05`)
- **Context:** `users.id` stores the Supabase JWT `sub` UUID and `users.email` has a `UNIQUE` constraint (`backend/app/db/models.py:74`). Because `orders.user_id` uses `ON DELETE RESTRICT` (`DEC-14`), if a Supabase Auth user is deleted and recreated with the same email (new `sub` UUID), `get_or_create_supabase_user` (`backend/app/auth/dependencies.py:62`) currently hits `IntegrityError` on `users.email` and returns `401 UNAUTHENTICATED`.
- **Options:**
  - **Option A (Recommended — Fail-Closed Security, Clear `409 ACCOUNT_IDENTITY_CONFLICT` + Distinct E2E Emails):** Never auto-merge a new JWT `sub` into an existing `users.id` (protects historical orders/carts against account takeover if email confirmation is ever misconfigured), return a clear `409` / `401` structured code with sanitized server-side warning log, and use unique emails (`e2e-user-a@...`, `e2e-user-b@...`) for test accounts.
  - **Option B (Archive Stale Email on Conflict):** Only when Supabase JWT carries `email_verified = true`, detach/archive the old `users.email` (`archived+<old_uuid>@...`) so the new `sub` starts as a clean empty user while preserving old `orders` under the old `users.id`.
- **Recommendation:** **Option A** (simplest, zero schema/migration risk, strict user-isolation guarantee).

---

### `P6_5_5-DEC-03` — Playwright E2E Authentication Mode (`PHASE6_5_5_E2E_TEST_ARCHITECTURE.md` §2)
- **Context:** Automated Playwright E2E tests (`WP-4`) need two isolated users (`User A` and `User B`) to verify login, profile, live cart, explicit order confirmation, cancellation, and cross-user isolation against FastAPI + disposable Docker PostgreSQL 17 (`127.0.0.1:5439/twiggy_genie_test`).
- **Options:**
  - **Option A (Recommended — Two Tiered Modes: Deterministic Local HS256 Auth Gate + Live Supabase Auth Smoke):**
    1. Default `npm run test:e2e` runs 100% self-contained against real Next.js + real FastAPI + real disposable PostgreSQL 17 using a local E2E test-only Supabase Auth HTTP stub + matching test `SUPABASE_JWT_SECRET` (runs fast, deterministic, offline-capable, zero Supabase Auth rate-limit flakiness, and never touches any Supabase project).
    2. Live smoke spec (`npm run test:e2e:live`) authenticates against the real Supabase Auth project using two founder-approved pre-confirmed test accounts (`E2E_USER_A_EMAIL` / `E2E_USER_B_EMAIL`) and runs live Gemini/Groq SSE turns.
  - **Option B (Live Supabase Auth Only for All Playwright Runs):** Require live network access and pre-provisioned Supabase Auth test accounts for every `npm run test:e2e` run.
- **Recommendation:** **Option A** (guarantees deterministic local CI regression runs while still proving real Supabase Auth + live Gemini/Groq integration in `WP-5`).

---

### `P6_5_5-DEC-04` — Applying Alembic `0005_phase6_conversations` to Live Supabase & Local Git Commit Sequence
- **Context:** Phases 1–5 are committed locally (`HEAD = 620d8956000f62effb8f1f3efbcf43330008d405`), while Phases 6.1–6.5.4 reside uncommitted in the working tree and `0005_phase6_conversations` has only been executed against disposable Docker PostgreSQL 17 (`twiggy_genie_test`).
- **Options:**
  - **Option A (Recommended):**
    1. Complete `WP-1`..`WP-4` hardening and independent audits first against disposable Docker PostgreSQL 17.
    2. Run live LLM smoke (`WP-5`), pass final independent audit, and create clean local commit(s) for Phase 6 (backend AI runtime) and Phase 6.5 (Next.js frontend + hardening + E2E) **without pushing**.
    3. Apply `alembic upgrade head` (`0005_phase6_conversations`) to live Supabase `MIGRATION_DATABASE_URL` only after independent `PASS` and explicit founder go-ahead during Phase 7/8 deployment preparation.
  - **Option B:** Commit existing Phase 6.1–6.5.4 working tree immediately *before* starting `Phase 6.5.5-B` (`WP-1`..`WP-4`), then commit `Phase 6.5.5-B` separately.
- **Recommendation:** **Option B or Option A** — *Note: Committing the already-audited Phase 6.1–6.5.4 baseline locally before `WP-1` begins (**Option B**) provides an instant Git rollback checkpoint for every `Phase 6.5.5-B` work package while keeping `alembic upgrade head` on live Supabase gated until after `WP-5` `PASS`!*
