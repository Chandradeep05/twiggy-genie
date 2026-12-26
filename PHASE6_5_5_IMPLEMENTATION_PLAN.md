# Twiggy Genie — Phase 6.5.5-A: Hardening & Live E2E Implementation Plan (`PHASE6_5_5_IMPLEMENTATION_PLAN.md`)

**Date:** 2026-12-26  
**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405` (+ uncommitted Phase 6.1–6.5.4 working tree)  
**Execution Principle:** Small, independently verifiable work packages (`WP-1` through `WP-5`), each gated by automated tests and an independent read-only audit before proceeding.

---

## 1. Execution Dependency Graph

```mermaid
flowchart LR
  Gate["Founder Approval of PHASE6_5_5_DECISIONS.md"]
  WP1["WP-1: Backend SSE Pool, Timeout & Security Hardening (HF-01, HF-05..07, HF-09, HF-11)"]
  WP2["WP-2: Frontend Env/CORS Contract & Build/Test Determinism (HF-02, HF-10)"]
  WP3["WP-3: Frontend Accessibility, Focus Trap & Mobile UX Hardening (HF-03, HF-04)"]
  WP4["WP-4: Isolated Full-Stack Playwright E2E Suite (HF-08)"]
  WP5["WP-5: Live AI / Supabase / MCP Runtime Smoke & Phase 6 Local Commit Gate (RV-01..06)"]

  Gate --> WP1
  Gate --> WP2
  WP2 --> WP3
  WP1 --> WP4
  WP3 --> WP4
  WP4 --> WP5
```

---

## 2. Work Packages (`Phase 6.5.5-B`)

### `WP-1` — Backend Concurrency, SSE Connection Lifecycle, Recovery Idempotency & Secret Hygiene
1. **Scope:**
   - **Fix `HF-01` (`P1`):** Eliminate the transitive `Depends(get_db)` connection hold on `POST /api/conversations/{id}/messages` caused by `Depends(get_current_user)` by introducing a short-lived session authentication dependency (`get_current_user_short_lived`) that opens `with session_factory() as auth_db:` and closes the DB connection strictly before returning `StreamingResponse`.
   - **Fix `HF-06` (`P2`):**
     - Apply PgBouncer-safe per-transaction timeouts (`SET LOCAL statement_timeout = '10000'; SET LOCAL lock_timeout = '5000'`) inside `_run_tool_sync` DB sessions so a timed-out synchronous tool thread promptly releases its PostgreSQL connection.
     - Key `deterministic_mutation_id` in `backend/app/ai/tool_registry.py` on `(conversation_id, client_turn_id or str(turn_id), tool_call_index)` so abandoned-turn recovery after a crash between `mutate_cart` commit and `append_fenced_message(tool_result)` hits `cart_mutations` idempotency instead of double-adding.
   - **Fix `HF-05` (`P2`):** Implement the approved `P6_5_5-DEC-02` policy in `get_or_create_supabase_user` (`backend/app/auth/dependencies.py`) with explicit structured logging on `users.email` unique conflict.
   - **Fix `HF-07` (`P2`):** Add bare Google `AQ\.[0-9A-Za-z\-_]{20,}` redaction regex to `_BARE_KEY_PATTERNS` in `backend/app/logging.py`.
   - **Fix `HF-09` (`P3`):** Add bounded stale-IP key eviction in `SlidingWindowRateLimiter.allow` (`backend/app/auth/rate_limit.py`).
   - **Fix `HF-11` (`P3`):** Add explicit drawer-checkbox acknowledgement instructions to `build_system_prompt` (`conversation_service.py`) and `preview_order` tool schema description (`tool_registry.py`).
2. **Files / Components Affected:**
   - `backend/app/auth/dependencies.py`
   - `backend/app/api/routes_chat.py`
   - `backend/app/ai/tool_registry.py`
   - `backend/app/services/genie_orchestrator.py`
   - `backend/app/services/conversation_service.py`
   - `backend/app/logging.py`
   - `backend/app/auth/rate_limit.py`
   - `backend/tests/test_phase6_4_chat_api.py`, `backend/tests/test_phase6_3_pg_integration.py`, and targeted unit tests
3. **Dependencies:** Founder sign-off on `P6_5_5-DEC-02` (`PHASE6_5_5_DECISIONS.md`).
4. **Complexity:** **HIGH**
5. **Recommended Implementation Model:** `Gemini Helium (Medium)` (or `Gemini Carbon (Medium)`)
6. **Required Tests:**
   - Full ASGI HTTP streaming test (`httpx.AsyncClient(transport=ASGITransport(app=app))`) **without** overriding `get_current_user` (using a real signed JWT header) against a `pool_size=1, max_overflow=0` PostgreSQL 17 engine proving `checkedout() == 0` mid-stream.
   - PostgreSQL 17 test verifying `SET LOCAL statement_timeout` terminates a blocked tool query (`pg_sleep`) and frees the pool connection.
   - Crash-recovery idempotency test proving `deterministic_mutation_id` stays stable across `turn_id` rollover when `client_turn_id` is unchanged.
   - Unit tests for `AQ.` log redaction, `SlidingWindowRateLimiter` key eviction, and `users.email` conflict handling.
   - Full backend suite (`pytest` against disposable PG 17), `ruff check`, and `pip check`.
7. **Acceptance Criteria:**
   - Zero DB connections held while waiting on Gemini/Groq streams over real HTTP auth.
   - 100% of backend pytest tests pass (`0` failed, `0` skipped with PG 17 running).
   - Zero Ruff or secret-scan issues.
8. **Rollback Considerations:** Pure Python/service/route edits (no database schema or Alembic migration required); cleanly revertible per file via Git checkout of specific hunks if needed.
9. **Independent Review Requirements:** Mandatory read-only audit by an independent reviewer (`Gemini Neon` or `Gemini Hydrogen (Medium)`—distinct from implementer) verifying real HTTP auth pool checkout count and transaction safety.

---

### `WP-2` — Frontend/Backend Origin, Env-Var Contract & Build/Test Runner Hardening
1. **Scope:**
   - **Fix `HF-02` (`P1`):**
     - Update `getApiBaseUrl()` in `frontend/src/lib/api/client.ts` to accept `NEXT_PUBLIC_API_BASE_URL` first, fall back to `NEXT_PUBLIC_API_URL` (matching `.env.example`), and default to `"http://localhost:8000"`.
     - Align `.env.example` and `ENVIRONMENT_SETUP.md` documentation so both variable names and defaults are unambiguous, and add a safe `frontend/.env.example`.
     - Update `Settings.cors_origins` default in `backend/app/config.py` to `"http://localhost:3000,http://127.0.0.1:3000"`.
   - **Fix `HF-10` (`P3`):**
     - Bound Vitest concurrency (`maxWorkers: 2`) in `frontend/vitest.config.ts` so `npm test` runs deterministically without Windows worker pool timeouts.
     - Set `outputFileTracingRoot` in `frontend/next.config.ts` to eliminate ancestor lockfile build warnings.
2. **Files / Components Affected:**
   - `frontend/src/lib/api/client.ts`
   - `frontend/src/lib/api/client.test.ts`
   - `frontend/vitest.config.ts`
   - `frontend/next.config.ts`
   - `frontend/.env.example` (new safe template)
   - `.env.example`
   - `backend/app/config.py` and `backend/tests/test_phase6_1_config.py`
3. **Dependencies:** Founder sign-off on `P6_5_5-DEC-01` (canonical frontend API env-var contract).
4. **Complexity:** **LOW–MEDIUM**
5. **Recommended Implementation Model:** `Gemini Helium (Medium)`
6. **Required Tests:**
   - `client.test.ts` covering `NEXT_PUBLIC_API_BASE_URL`, `NEXT_PUBLIC_API_URL` alias, and default origin.
   - Backend CORS `OPTIONS` preflight tests for both `http://localhost:3000` and `http://127.0.0.1:3000`.
   - 3 consecutive runs of `npm test` (`vitest run`), `npm run typecheck`, `npm run lint`, and `npm run build`.
7. **Acceptance Criteria:**
   - Both `NEXT_PUBLIC_API_BASE_URL` and `NEXT_PUBLIC_API_URL` resolve identically without falling back to `127.0.0.1:8000` in production.
   - `npm test` passes 100% across repeated invocations without worker timeouts; `npm run build` emits zero tracing-root warnings.
8. **Rollback Considerations:** Isolated configuration and env-resolution changes; zero schema or persistence impact.
9. **Independent Review Requirements:** Independent read-only review (`Gemini Neon` / `Gemini Hydrogen (Medium)`).

---

### `WP-3` — Frontend Accessibility, Modal Focus Trap, Live-Region & Touch-Target Hardening
1. **Scope:**
   - **Fix `HF-03` (`P2`):**
     - Implement a lightweight, zero-dependency `useDialogFocusTrap` hook (`frontend/src/lib/useDialogFocusTrap.ts`) providing initial focus placement, `Tab`/`Shift+Tab` focus cycling, conditional `Escape` close, and trigger focus restoration on close.
     - Wire `useDialogFocusTrap` into `OrderPreviewDrawer.tsx`, `CartDrawer.tsx`, and the mobile sidebar drawer in `ConversationWorkspace.tsx` (adding `role="dialog"`, `aria-modal="true"`, and `aria-label="Conversations menu"` to the mobile drawer).
   - **Fix `HF-04` (`P2`) & Contrast Tuning (`PHASE6_5_5_ACCESSIBILITY_AUDIT.md` §2.3):**
     - Remove `aria-live="polite"` from `<main>` in `ConversationWorkspace.tsx`; add a dedicated `sr-only` `role="status" aria-live="polite" aria-atomic="true"` announcer for discrete turn milestones (`thinking`, tool execution, completion, error).
     - Narrow `aria-live="polite"` in `LiveCartPanel.tsx` strictly to the financial summary `<dl>` (excluding interactive buttons).
     - Enlarge `CartItemRow.tsx` `-`/`+` buttons to `h-9 w-9` (`36×36px`), `Remove` button to `min-h-9`, sidebar `Delete`/`Cancel` buttons to `min-h-7`, and make mobile conversation delete buttons visible without requiring mouse `:hover`.
     - Apply WCAG AA contrast token refinements in `frontend/src/app/globals.css` (`--color-brand`, `--color-ink-muted`, danger banner foreground).
2. **Files / Components Affected:**
   - `frontend/src/lib/useDialogFocusTrap.ts` + `useDialogFocusTrap.test.tsx`
   - `frontend/src/components/orders/OrderPreviewDrawer.tsx` + `OrderPreviewDrawer.test.tsx`
   - `frontend/src/components/cart/CartDrawer.tsx` + `LiveCartPanel.tsx` + `CartItemRow.tsx`
   - `frontend/src/components/chat/ConversationWorkspace.tsx` + `ConversationWorkspace.test.tsx`
   - `frontend/src/app/globals.css`
3. **Dependencies:** `WP-2` (for deterministic Vitest execution).
4. **Complexity:** **MEDIUM**
5. **Recommended Implementation Model:** `Gemini Helium (Medium)`
6. **Required Tests:**
   - Dedicated unit/component tests for focus trap (`Tab` wrap, `Shift+Tab` wrap, `Escape` blocked while `status === "confirming"`, focus restoration to trigger button).
   - Assertions verifying `<main>` has no `aria-live` attribute while the dedicated `sr-only` status region announces turn lifecycle updates.
   - Full `npm run typecheck`, `npm test`, `npm run lint`, `npm run build`.
7. **Acceptance Criteria:**
   - All three modal/drawer overlays trap keyboard focus and restore focus cleanly on close.
   - All token pairs in `globals.css` satisfy WCAG 2.2 AA (`>= 4.5:1` normal text).
   - Mobile touch controls meet WCAG 2.2 SC 2.5.8 target sizing and never depend solely on `:hover`.
8. **Rollback Considerations:** Pure UI/CSS/hook changes; zero backend or API contract changes.
9. **Independent Review Requirements:** Independent read-only UI/accessibility audit (`Gemini Neon` / `Gemini Hydrogen (Medium)`).

---

### `WP-4` — Isolated Full-Stack Playwright E2E Suite (Desktop & Mobile)
1. **Scope:**
   - **Fix `HF-08` (`P3` / Release-Gate Requirement):**
     - Implement `frontend/tests/e2e/` following `PHASE6_5_5_E2E_TEST_ARCHITECTURE.md`:
       - Global setup (`global-setup.ts`) with strict `_assert_isolated_test_database` guard (`127.0.0.1`/`localhost` + `*_test` DB name + non-Supabase check), Alembic `upgrade head`, `seed_dataset` ingestion, and 24/7 IST open-schedule test-restaurant verification.
       - Telemetry fixture failing on uncaught `pageerror`, unexpected `console.error`, or unexpected backend `5xx` responses, recording `X-Request-ID` without logging tokens.
       - All 6 spec suites (`01-auth-and-profile`, `02-conversation-and-sse`, `03-cart-and-safety`, `04-order-preview-confirm-track-cancel`, `05-multi-user-isolation-and-mobile`, `06-mcp-and-api-parity`).
     - Update `frontend/playwright.config.ts` with `trace: "retain-on-failure"`, `screenshot: "only-on-failure"`, `webServer` startup orchestration for FastAPI (`127.0.0.1:8000` on `twiggy_genie_test`) and Next.js (`localhost:3000`).
2. **Files / Components Affected:**
   - `frontend/playwright.config.ts`
   - `frontend/tests/e2e/global-setup.ts`
   - `frontend/tests/e2e/fixtures.ts`
   - `frontend/tests/e2e/01-auth-and-profile.spec.ts` .. `06-mcp-and-api-parity.spec.ts`
   - `backend/app/scripts/` (optional E2E test-DB bootstrap helper invoked ONLY when `_assert_isolated_test_database` passes)
3. **Dependencies:** `WP-1`, `WP-2`, `WP-3`, and Founder decision `P6_5_5-DEC-03` (E2E auth mode).
4. **Complexity:** **HIGH**
5. **Recommended Implementation Model:** `Gemini Helium (Medium)` (or `Gemini Carbon (Medium)`)
6. **Required Tests:**
   - `npm run test:e2e` across both `desktop-chromium` and `mobile-chromium` (`Pixel 5`) projects against live FastAPI + disposable Docker PostgreSQL 17.
7. **Acceptance Criteria:**
   - 100% of desktop and mobile Playwright E2E specs pass with zero retries needed, zero uncaught console/page errors, zero 5xx responses, and verified multi-user isolation.
   - Global setup refuses to run if pointed at any non-loopback or non-`_test` database.
8. **Rollback Considerations:** Contained under `frontend/tests/e2e/` and `frontend/playwright.config.ts`; zero production runtime impact.
9. **Independent Review Requirements:** Independent read-only audit (`Gemini Neon` / `Gemini Hydrogen (Medium)`) executing `npm run test:e2e` directly and inspecting DB isolation guards.

---

### `WP-5` — Live External Provider / Supabase Runtime Verification & Phase 6 Local Commit Gate
1. **Scope:**
   - Execute non-destructive runtime verification checks for `RV-01`..`RV-06`:
     1. Live Gemini (`GEMINI_MODEL`) & Groq (`GROQ_MODEL`) tool-calling + pre-output fallback smoke test via real SSE stream (`RV-01`, `RV-04`).
     2. Verify Supabase migration plan (`0005_phase6_conversations`) and pooler readiness (`RV-02`, gated by founder approval before touching Supabase).
     3. Verify `/mcp` `MCP_ALLOWED_HOSTS` configuration checklist for Render deployment (`RV-03`).
     4. Run full regression gate: backend pytest (PG 17), Ruff, `pip check`, frontend `typecheck`, `lint`, `vitest`, `next build`, Playwright `test:e2e`, and full repository secret scan (`0` hits).
     5. Prepare clean local commit(s) for Phase 6 + Phase 6.5 (no push unless explicitly authorized by founder).
2. **Files / Components Affected:** Verification report + local Git commit (after independent `PASS`).
3. **Dependencies:** `WP-1` through `WP-4` independently audited with `PASS`.
4. **Complexity:** **HIGH**
5. **Recommended Model:** `Gemini Helium (Medium)` for execution; **`Gemini Neon`** (or `Gemini Hydrogen (Medium)`) for final independent pre-commit audit.
6. **Required Tests:** Complete backend + frontend + Playwright E2E + live LLM smoke suite.
7. **Acceptance Criteria:** Zero open `P0`/`P1`/`P2` findings; 100% automated suites green; independent final audit returns `PASS`.
8. **Rollback Considerations:** No Git commit is created until independent audit returns `PASS`; no `git push` is performed without explicit founder instruction.
9. **Independent Review Requirements:** Mandatory final independent audit (`PASS`) before committing Phase 6 / 6.5 locally.
