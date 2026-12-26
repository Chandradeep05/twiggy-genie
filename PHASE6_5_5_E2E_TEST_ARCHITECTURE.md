# Twiggy Genie — Phase 6.5.5-A: Live End-to-End Test Architecture (`PHASE6_5_5_E2E_TEST_ARCHITECTURE.md`)

**Date:** 2026-12-26  
**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`

---

## 1. Architectural Principles & Safety Guardrails

Live end-to-end (E2E) verification must exercise the **real browser (Playwright Chromium desktop & mobile), real Next.js frontend, real FastAPI backend, real PostgreSQL 17 database, and real authentication verification**—without ever risking destructive operations against a shared development or production Supabase PostgreSQL instance.

### 1.1 Non-Negotiable Database Isolation Guard (`DEC-07`)
1. **Local Automated E2E Stack (Default & Mandatory Gate):**
   - Uses the disposable Docker PostgreSQL 17 container defined in `backend/docker-compose.test.yml` (`127.0.0.1:5439/twiggy_genie_test`, `tmpfs`-backed).
   - Both `DATABASE_URL` and `MIGRATION_DATABASE_URL` for the E2E FastAPI server process point **exclusively** to `postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test`.
   - Before any `TRUNCATE` or seed reset runs in E2E global setup, the setup script enforces the same strict database-name and loopback-host assertion used in `backend/tests/test_phase3_pg_integration.py` (`_assert_isolated_test_database`):
     - Host **must** be `127.0.0.1` or `localhost`.
     - Database name **must** end with `_test`.
     - Host **must never** contain `supabase.co` or `supabase.com`.
     - If any check fails, global setup **aborts immediately with exit code 1** before opening a connection.
2. **Post-Deployment Smoke E2E (Read/Scoped Non-Destructive Mode):**
   - Runs against deployed Vercel + Render + Supabase using two dedicated, pre-provisioned evaluation/smoke accounts (`E2E_USER_A_EMAIL`, `E2E_USER_B_EMAIL`).
   - **Never runs `TRUNCATE`, `DROP`, or schema resets.** Cleanup deletes only conversations owned by the smoke user via `DELETE /api/conversations/{id}` and clears the smoke user's cart via `DELETE /api/cart`.

---

## 2. Authentication Strategy for Playwright E2E

Because the web frontend (`frontend/src/contexts/AuthContext.tsx`) authenticates directly with Supabase Auth (`@supabase/ssr` `createBrowserClient`) while the FastAPI backend verifies Supabase JWTs via `SUPABASE_JWT_SECRET` / `SUPABASE_JWKS_URL`, there are **two complementary E2E execution tiers**:

### Tier 1 — Deterministic Full-Stack E2E (Local CI / Pre-Commit Gate, Zero External Flakiness)
- **Backend:** Real `uvicorn app.main:app` on `127.0.0.1:8000` backed by disposable Docker PostgreSQL 17 (`127.0.0.1:5439/twiggy_genie_test`), real Alembic migrations (`0001..0005`), and the full seeded `twiggy_genie_v1` dataset (`120` restaurants, `3,000` dishes, plus deterministic 24/7 E2E fixture restaurant/dishes or open-schedule clock safety so tests pass at any hour of IST!).
- **Authentication:**
  - **Option A (Live Supabase Auth + Local PG 17 — Recommended when Supabase Auth is reachable):** Browser signs in with two dedicated pre-confirmed Supabase test accounts (`User A` and `User B`); the local FastAPI backend verifies real Supabase JWTs against `SUPABASE_JWKS_URL` / `SUPABASE_JWT_SECRET` while persisting all profiles, carts, previews, confirmations, orders, and conversations in local disposable PostgreSQL 17 (`127.0.0.1:5439`)! This tests **real Supabase Auth + real JWT verification + isolated disposable PostgreSQL** with zero touch on the Supabase database.
  - **Option B (Offline / Self-Contained Local Supabase Auth Mock Only When Offline):** Playwright route-fulfills ONLY the external `https://<ref>.supabase.co/auth/v1/*` HTTP endpoints using a local test-only HS256 JWT signer sharing a disposable test `SUPABASE_JWT_SECRET` with the local FastAPI process. (All `/api/*` and `/mcp` calls still hit the real FastAPI + PostgreSQL 17 stack unmodified.)
  - *Founder decision requested in `PHASE6_5_5_DECISIONS.md` (`P6_5_5-DEC-03`) on provisioning two dedicated pre-confirmed Supabase test users (`e2e-user-a@twiggy-test.local`, `e2e-user-b@twiggy-test.local`) in Supabase Auth Dashboard so Tier 1 Option A and Tier 2 Live Smoke both run against real Supabase Auth without email-inbox bottlenecks.*

### Tier 2 — Live AI + Live Supabase Auth Full-Stack E2E
- Exercises real Gemini primary (`GEMINI_MODEL`) and Groq fallback (`GROQ_MODEL`) over live SSE (`POST /api/conversations/{id}/messages`) on at least 3 core conversational commerce journeys (keeping LLM quota usage bounded while proving true end-to-end provider integration).

---

## 3. Dataset Seeding & Time-of-Day (`Asia/Kolkata`) Determinism

A subtle systemic failure mode (`RV-06`) exists in `twiggy_genie_v1`:
- `is_restaurant_open_at` (`backend/app/services/eta_service.py:98`) evaluates the **live wall-clock time in `Asia/Kolkata`**.
- Between `23:00` and `09:00 IST`, daytime restaurants (`10:00-22:30`, `11:00-23:00`) are closed, so `search_restaurants(..., open_only=True)`, `mutate_cart`, and `preview_order` reject them with `RESTAURANT_CLOSED`.

**Solution for 24/7 Deterministic E2E:**
1. Seed the full 120-restaurant / 3,000-dish `twiggy_genie_v1` dataset into `twiggy_genie_test` via `python -m app.scripts.seed_dataset`.
2. In the E2E test-DB bootstrap helper (guarded by `_assert_isolated_test_database`), query `restaurants` dynamically for a restaurant that is **currently open right now in `Asia/Kolkata` with `>= 3` hours remaining before closing** (or normalize 2 specific known test restaurants in `twiggy_genie_test` to `open_hours='00:00-23:59', opens_at_minute=0, closes_at_minute=1439, is_open=True`, while keeping a known closed restaurant `is_open=False` to test closed-restaurant rejection!).
3. Never hardcode a daytime-only restaurant ID without verifying its `opens_at_minute..closes_at_minute` window in `twiggy_genie_test`.

---

## 4. Mandatory Playwright Scenarios & Assertions

All scenarios run under `frontend/tests/e2e/` with an automatic failure-capture fixture (`attachTelemetry`) that fails any test if:
- `page.on("pageerror")` emits an uncaught exception.
- `page.on("console")` emits a `console.error` (excluding explicitly expected `401`/`409`/`422` negative-test responses).
- `page.on("response")` observes any unexpected HTTP `5xx` from FastAPI (`127.0.0.1:8000` / `localhost:8000`).

| Spec File | Scenarios Covered | Key Verifications |
|---|---|---|
| `01-auth-and-profile.spec.ts` | Unauthenticated redirect `/` -> `/auth`; login validation; sign in; profile onboarding (`diet`, `allergens`, `city`, `delivery_address`, `default_budget_paise`); reload persistence; unsupported allergen warning banner (`sesame`); logout & protected-route block. | `PUT /api/profile` persists integer paise (`₹400` -> `40000`), `GET /api/profile` reloads exact state, `Sign Out` clears session and blocks `/orders` & `/`. |
| `02-conversation-and-sse.spec.ts` | Create conversation; send prompt; observe SSE `ToolActivityStrip` (`search_restaurants` / `get_menu`); streaming assistant response; reload page & verify full conversation/tool replay from `GET /api/conversations/{id}`; stop/retry interrupted stream; delete conversation. | SSE headers (`text/event-stream`), zero duplicate user turns on retry (`client_turn_id` reused), sidebar updates, `DELETE` returns `204`. |
| `03-cart-and-safety.spec.ts` | Genie `add_to_cart` triggers `cart_updated` SSE -> `LiveCartPanel` updates automatically; increment/decrement/remove item via REST UI; clear cart confirmation; fail-closed safety check (`veg` or declared allergen profile cannot add incompatible/unverified dish). | Exact integer-paise subtotal + `₹30.00` (`3000` paise) simulated delivery fee = total; version (`v1 -> v2`) increments monotonically. |
| `04-order-preview-confirm-track-cancel.spec.ts` | Open `OrderPreviewDrawer`; budget-exceeded (`total > default_budget_paise`) and high-value (`total > ₹2,000` / `200000` paise) independent acknowledgement checkboxes gate `Confirm & Place Order`; cart mutation while preview open marks preview `stale` requiring refresh; add `customer_instructions`; confirm order -> cart empties -> redirects to `/orders/[orderId]`; verify `OrderStatusStepper` (`PLACED`); cancel order -> `CANCELLED`; verify `/orders` history list. | Web AI never places order without UI confirm click; `POST /api/orders/confirm` single-use; instructions cleared for next order; cancellation transitions cleanly. |
| `05-multi-user-isolation-and-mobile.spec.ts` | **User A vs User B isolation:** User B cannot view/open/delete User A's conversation URL (`/c/{userAConvId}` -> error/404), cannot view/cancel User A's order URL (`/orders/{userAOrderId}` -> 404), and logging out User A into User B in the same browser context leaves zero flashed User A cart/chat/order data. **Mobile viewport (`Pixel 5`, `393×851`):** Hamburger nav drawer, slide-up `CartDrawer`, and `OrderPreviewDrawer` keyboard/Escape/touch operation without horizontal overflow (`scrollWidth <= innerWidth`). | Zero cross-user data leakage; zero mobile layout overflow. |
| `06-mcp-and-api-parity.spec.ts` | Issue eval opaque token via `POST /api/eval/token`; call `/mcp` (`tools/list` = exact 8 tools; `view_cart` / `track_order`) and verify state parity with web API while unauthenticated `/mcp` returns `401`. | Confirms web + `/mcp` share the same modular monolith database truth. |

---

## 5. Failure Diagnostics & Artifact Capture

Update `frontend/playwright.config.ts` in Phase 6.5.5-B so every failure produces actionable evidence without exposing secrets:
- `trace: "retain-on-failure"`
- `screenshot: "only-on-failure"`
- `video: "retain-on-failure"`
- Custom fixture attaches `X-Request-ID` response headers from failed `/api/*` requests (never attaching `Authorization` request headers or tokens!) so any HTTP failure maps 1-to-1 to FastAPI structured JSON log lines.
