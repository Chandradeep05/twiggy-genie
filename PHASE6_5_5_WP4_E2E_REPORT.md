# Twiggy Genie — Phase 6.5.5-B WP-4 E2E Report

**Package:** WP-4 — Reproducible Desktop & Mobile Playwright E2E Suite  
**Branch:** `phase-0/foundation`  
**Base Checkpoint HEAD:** `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b`  
**Git State:** Uncommitted working tree (no commits, staging, resets, or pushes)  
**Status:** Implemented and verified against disposable PostgreSQL 17 (`5 passed, 1 skipped, 0 failed`)

---

## 1. Architecture & Isolation Design

The E2E suite exercises the real browser UI, real Next.js app (`127.0.0.1:3001`), unmodified FastAPI `create_app()` (`127.0.0.1:8001`), real HS256 JWT authentication (not overridden), real `GenieOrchestrator` and 7-tool allowlist, and a disposable Docker PostgreSQL 17 database (`127.0.0.1:5439/twiggy_genie_test`).

- **Only external boundaries stubbed:**
  - External LLM provider HTTP calls: replaced in `backend/tests/e2e_backend.py` by `_DeterministicE2EProvider` (still routed through the real `GenieOrchestrator`, PostgreSQL leases, tool validation, and 7-tool security boundary).
  - External Supabase Auth origin: intercepted in `frontend/tests/e2e/auth-helper.ts` strictly for `http://127.0.0.1:54321/auth/v1/**`, signing local HS256 JWTs verified by the real FastAPI JWT dependency.
- **Database safety guard:** `e2e_backend.py` invokes `tests.test_phase3_pg_integration._assert_isolated_test_database(E2E_DB_URL)` **before** running Alembic (`0005_phase6_conversations`) or connecting/truncating.
  - Independently verified: rejected `3/3` unsafe URLs (`supabase.com`, remote host `10.0.0.5`, non-`_test` DB `production`) with `RuntimeError`, and accepted `postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test`.
- **Console/5xx fixture:** `frontend/tests/e2e/fixtures.ts` attaches automatic listeners failing tests on uncaught `pageerror` or unexpected FastAPI `5xx` responses (logging `x-request-id`).
- **Artifacts:** `frontend/playwright.config.ts` uses `workers: 1`, `retries: 0`, `timeout: 90_000`, `trace: "retain-on-failure"`, `screenshot: "only-on-failure"`, covering `desktop-chromium` (`Desktop Chrome`) and `mobile-chromium` (`Pixel 5`).

---

## 2. Seeded Test Data (Isolated DB Only)

`backend/tests/e2e_backend.py` truncates and seeds strictly on `127.0.0.1:5439/twiggy_genie_test`:
- `R_E2E` (`E2E Spice Kitchen`, Bengaluru, `00:00-23:59`, `is_open=True`):
  - `D_E2E_VEG`: `Paneer Tikka Roll` — `veg`, ₹250 (`25000` paise), available
  - `D_E2E_FEAST`: `Royal Family Thali` — `veg`, ₹2,200 (`220000` paise), available
  - `D_E2E_NONVEG`: `Chicken Biryani` — `nonveg`, ₹320 (`32000` paise), available
- `R_CLOSED` (`Closed Midnight Cafe`, `is_open=False`)

---

## 3. Defects Found & Resolved During E2E Execution

### 3.1 Real Application Bug — First-Turn SSE Unmount Race (Fixed)
- **File:** `frontend/src/components/chat/ConversationWorkspace.tsx`
- **Symptom exposed by live Playwright E2E:** Sending Turn 1 from `/` created the conversation and called `router.replace(\`/c/${created.id}\`)`. Next.js App Router unmounted `HomePage`'s `ConversationWorkspace` and mounted `ConversationPage`'s instance, firing the unmount cleanup (`abortRef.current?.abort()`), aborting the active Turn 1 SSE stream mid-flight, and causing follow-up Turn 2 messages to hit `409 CONVERSATION_BUSY` against the still-running backend turn lease.
- **Root-cause fix:** Replaced `router.replace(\`/c/${created.id}\`)` with `window.history.replaceState(null, "", \`/c/${created.id}\`)` (guarded with `typeof window !== "undefined"`), keeping the address bar bookmarkable/refreshable without unmounting or aborting the active Turn 1 SSE stream.
- **Regression test added:** `frontend/src/components/chat/ConversationWorkspace.test.tsx` now asserts `expect(replaceMock).not.toHaveBeenCalled()` and `expect(window.location.pathname).toBe("/c/conv-1")` on Turn 1 creation.

### 3.2 E2E Spec Selector Refinements (Fixed)
- `frontend/tests/e2e/02-acknowledgements-and-security.spec.ts`:
  - Scoped `"Review & Confirm Order"` button clicks inside the cart drawer on mobile and cart panel on desktop after `order_preview_ready` renders a second button in the chat timeline.
  - Tightened User B's order isolation assertion from `/Order not found|Could not load order/i` (strict-mode matched both title and body) to exact `"Order not found."`.
- `frontend/playwright.config.ts`:
  - Raised per-test `timeout` from `60_000` to `90_000` to tolerate Windows Next.js dev server timing reliably.

---

## 4. Final E2E Execution Results

**Command:** `npm run test:e2e` (against `e2e_backend.py` on `127.0.0.1:8001` + warmed `next dev --port 3001 --hostname 127.0.0.1` + Docker PG 17 on `127.0.0.1:5439`)  
**Exit Code:** `0`  
**Summary:** **`5 passed, 1 skipped, 0 failed` (`1.9m`)**

| # | Project | Spec | Outcome | Duration |
|---|---|---|---|---|
| 1 | `desktop-chromium` | `01-critical-commerce-journey.spec.ts` | **PASS** | `19.4s` |
| 2 | `desktop-chromium` | `02-acknowledgements-and-security.spec.ts` | **PASS** | `31.4s` |
| 3 | `desktop-chromium` | `03-mobile-drawer-accessibility.spec.ts` | SKIP (mobile-only) | — |
| 4 | `mobile-chromium` (`Pixel 5`) | `01-critical-commerce-journey.spec.ts` | **PASS** | `18.8s` |
| 5 | `mobile-chromium` (`Pixel 5`) | `02-acknowledgements-and-security.spec.ts` | **PASS** | `31.2s` |
| 6 | `mobile-chromium` (`Pixel 5`) | `03-mobile-drawer-accessibility.spec.ts` | **PASS** | `9.7s` |

### Coverage Verified
- **Auth & Profile:** Unauthenticated `/` redirect to `/auth`, HS256 login flow, profile update (`City`, `Default budget`, `Delivery address`) persisted in PG 17.
- **Discovery -> Cart -> Totals:** `search_restaurants` -> `get_menu` -> `add_to_cart` -> server-derived total (`₹250` item + `₹30` simulated fee = `₹280`) verified in both conversation output and Live Cart / mobile Cart Drawer.
- **Order Preview, Cancellation & Confirmation Guard:** `Escape` closes preview drawer with zero order placed; reopening and clicking `Confirm & Place Order` redirects to `/orders/[orderId]` (`Placed`); inline cancellation transitions order to `Order Cancelled`.
- **Security & Isolation:** Conversational `place_order` blocked with `TOOL_NOT_ALLOWED`; `Royal Family Thali` (`₹2,230` > `₹500` budget and > `₹2,000` high-value threshold) requires **both** independent acknowledgements before enabling confirmation; User B in a separate browser context cannot read User A's conversation or order (`Order not found.`) and sees `No orders yet`.
- **Mobile Accessibility:** Zero horizontal overflow, no `aria-live` on `<main>`, single discrete `role="status" aria-live="polite"` region, dialog semantics + initial focus + `Escape` focus restoration on both mobile nav and cart drawers.

---

## 5. Files Modified / Added (WP-4)

**Added:**
- `backend/tests/e2e_backend.py`
- `frontend/tests/e2e/auth-helper.ts`
- `frontend/tests/e2e/fixtures.ts`
- `frontend/tests/e2e/01-critical-commerce-journey.spec.ts`
- `frontend/tests/e2e/02-acknowledgements-and-security.spec.ts`
- `frontend/tests/e2e/03-mobile-drawer-accessibility.spec.ts`

**Modified:**
- `frontend/playwright.config.ts`
- `frontend/src/components/chat/ConversationWorkspace.tsx` (shared WP-3/WP-4 fix for Turn 1 `replaceState`)
- `frontend/src/components/chat/ConversationWorkspace.test.tsx` (Turn 1 `replaceState` regression check)

---

## 6. Known Limitations & Risks

1. **Deterministic LLM stub:** External Gemini/Groq HTTP APIs are stubbed in `e2e_backend.py` for reproducibility and zero API spend. Live LLM behavior verification remains separate (WP-5 / post-WP-4).
2. **Supabase Auth stub:** Auth tokens are locally signed HS256 JWTs verified by the real FastAPI JWT dependency; live Supabase hosted Auth UI / email verification is not exercised in automated E2E.
3. **E2E runs against `next dev` (warmed):** Chosen so `.env.local` is never overwritten and no E2E URL (`127.0.0.1:8001`) is baked into `.next`. A production `next build` + `next start` test requires injecting E2E env vars at build time.
4. **Post-run cleanup complete:** Both temporary daemons (`8001`, `3001`) were stopped, and `docker compose -f backend/docker-compose.test.yml down -v` cleanly removed `twiggy-genie-pg-test` and its network.
