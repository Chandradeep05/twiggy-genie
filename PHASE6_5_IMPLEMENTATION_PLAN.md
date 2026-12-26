# Twiggy Genie — Phase 6.5 Implementation & Testing Plan

**Goal:** Deliver a complete, production-minded Next.js App Router frontend in small, independently verifiable sub-phases, prioritizing end-to-end ordering correctness before visual polish.

---

## 1. Phased Implementation Sequence

### Phase 6.5.1 — Foundation, Design System, Auth & Profile
- **Complexity:** Medium
- **Scope:**
  - Configure `Plus Jakarta Sans` + `Inter` fonts and Tailwind v4 design tokens in `src/app/layout.tsx` and `src/app/globals.css`.
  - Build typed `src/lib/api/types.ts`, `src/lib/api/client.ts` (Bearer JWT injection, 401 refresh-and-retry, structured `ApiError`), and `src/lib/format.ts` (`formatPaise`, date/ETA helpers).
  - Implement `AuthProvider`, `/auth` sign-in/sign-up page, and `/profile` page (`GET`/`PUT /api/profile` with graceful `404` onboarding).
  - Add Vitest + Testing Library devDependencies for unit/component tests.
- **Files:** `frontend/package.json`, `frontend/src/app/layout.tsx`, `frontend/src/app/globals.css`, `frontend/src/lib/api/*`, `frontend/src/components/auth/*`, `frontend/src/app/auth/page.tsx`, `frontend/src/app/profile/page.tsx`.
- **Acceptance Criteria:** User can sign up/sign in, session persists across reload, profile saves diet/allergens/city/address/budget, `tsc --noEmit` & `eslint` pass.

### Phase 6.5.2 — SSE Client, Conversation Workspace & Tool Activity
- **Complexity:** High
- **Scope:**
  - Implement `src/lib/api/sse.ts` (`fetch` + `ReadableStream` SSE frame parser for all 10 actual events + `: ping` keepalive).
  - Implement `useConversationStream` hook with `client_turn_id` generation/reuse, `AbortController` stop, duplicate-send guard, and reload reconciliation (`GET /api/conversations/{id}`).
  - Build 3-column desktop / responsive mobile shell, `ConversationSidebar`, `ChatStage`, `ToolActivityStrip`, `ChatComposer`, and inline `CartUpdatedSummary` / `OrderPreviewSummaryCard`.
- **Files:** `frontend/src/lib/api/sse.ts`, `frontend/src/hooks/useConversationStream.ts`, `frontend/src/components/chat/*`, `frontend/src/app/page.tsx`, `frontend/src/app/c/[conversationId]/page.tsx`.
- **Acceptance Criteria:** Streaming text renders incrementally, tool calls display human-readable progress/errors, interrupted streams offer safe `client_turn_id` retry, reload restores persisted history + cart.
- **Risks:** SSE chunk boundaries splitting multi-byte UTF-8 or `\n\n` frames — mitigated by buffered `TextDecoder(..., { stream: true })` unit tests.

### Phase 6.5.3 — Live Cart Panel & Cart Synchronization
- **Complexity:** Medium
- **Scope:**
  - Implement `CommerceProvider` (`GET /api/cart`, `POST /api/cart/items`, `DELETE /api/cart`).
  - Build `LiveCartPanel` (desktop) + sticky mobile bottom bar & `CartDrawer`.
  - Wire SSE `cart_updated` events directly into `CommerceProvider` so chat mutations immediately update the live cart.
  - Handle `CART_VERSION_CONFLICT` (`409`) by auto-refreshing `GET /api/cart` and surfacing a clear stale-cart notice.
- **Files:** `frontend/src/contexts/CommerceContext.tsx`, `frontend/src/components/cart/*`.
- **Acceptance Criteria:** Quantity steppers, item removal, clear cart, and chat `add_to_cart` stay synchronized; `price_changed` and `has_stale_items` render accurately.

### Phase 6.5.4 — Order Preview, Explicit Confirmation & Order Tracking
- **Complexity:** High
- **Scope:**
  - Build `OrderPreviewDrawer` (`POST /api/orders/preview`, `POST /api/orders/preview/{id}/acknowledge`, `POST /api/orders/confirm`).
  - Enforce explicit user confirmation, budget/high-value acknowledgement checkboxes, customer instructions (`<= 500` chars), and duplicate-click guard (`409 CONFIRMATION_ALREADY_USED` -> redirect to `/orders/{existing_order_id}`).
  - Build `/orders` and `/orders/[orderId]` tracking page with 5-step lifecycle stepper, visibility-aware `10s` polling, and order cancellation (`POST /api/orders/{id}/cancel`).
- **Files:** `frontend/src/components/orders/*`, `frontend/src/app/orders/page.tsx`, `frontend/src/app/orders/[orderId]/page.tsx`.
- **Acceptance Criteria:** Preview requires explicit click to confirm; acknowledgements unlock `confirmation_id`; placed orders appear in `/orders/[id]` and can be cancelled when eligible.

### Phase 6.5.5 — Hardening, Accessibility & Playwright E2E Suite
- **Complexity:** Medium
- **Scope:**
  - Accessibility audit (keyboard navigation, `aria-live` streaming, contrast, `prefers-reduced-motion`).
  - Complete Playwright E2E suite in `frontend/tests/e2e/` covering desktop & mobile Chromium.
- **Acceptance Criteria:** All unit, component, `tsc --noEmit`, `eslint`, and Playwright E2E tests pass against live local FastAPI + PostgreSQL 17.

---

## 2. Testing Strategy

1. **Static Checks:** `npm run typecheck` (`tsc --noEmit`) and `npm run lint` (`eslint .`) on every sub-phase.
2. **Unit & Component Tests (Vitest + Testing Library):**
   - SSE parser: chunked frames, `: ping` comments, all 10 event types, malformed JSON resilience.
   - API client: Bearer injection, `401` refresh retry, structured `ApiError` parsing.
   - Cart & Order Preview: `expected_version` conflict refresh, acknowledgement gating, duplicate-confirm button lock.
3. **Playwright E2E (`desktop-chromium` + `mobile-chromium`):**
   - **Primary Happy Path (11 steps):** Sign in -> ask Genie for vegetarian food in Delhi within budget -> Genie searches restaurants -> select restaurant & dishes -> cart updates -> modify quantities -> Genie generates order preview -> review final total -> explicitly confirm -> order created -> track order on `/orders/[orderId]`.
   - **Failure Scenarios:** Interrupted SSE stream + `client_turn_id` retry; expired auth `401` redirect; stale `CART_VERSION_CONFLICT` recovery; duplicate `POST /api/orders/confirm` handling (`existing_order_id` redirect).
