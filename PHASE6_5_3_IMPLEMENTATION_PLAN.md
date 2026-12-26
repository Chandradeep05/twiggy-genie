# Twiggy Genie — Phase 6.5.3 Implementation Plan

**Execution Strategy:** Small, verifiable increments with zero backend edits and zero new dependencies.

---

## Step 1 — Cart Types & API Client Methods (Low)
- **Files:** `frontend/src/lib/api/cart-types.ts` (new), `frontend/src/lib/api/client.ts` (edit), `frontend/src/lib/api/cart-types.test.ts` (new).
- **Scope:** Exact TypeScript interfaces + runtime validators matching `schemas/cart.py`; add `getCart()`, `mutateCartItem()`, and `clearCart()` on `ApiClient` (passing `mutation_id` and `expected_version`).
- **Acceptance:** Runtime validator rejects malformed cart responses; `getCart`/`mutateCartItem`/`clearCart` attach Bearer JWT and normalize `CartErrorCode` errors.

## Step 2 — `CartContext` & Race-Safe State Machine (Medium)
- **Files:** `frontend/src/contexts/CartContext.tsx` (new), `frontend/src/contexts/CartContext.test.tsx` (new), `frontend/src/app/layout.tsx` (mount `CartProvider` inside `AuthProvider`).
- **Scope:** Implement `CartStoreState`, `requestSeq` monotonic guard, `currentUserIdRef` + `AbortController` isolation, single-flight trailing refresh for `handleSseCartUpdated()`, no optimistic mutations, `CART_VERSION_CONFLICT` auto-refresh.
- **Acceptance:** All state-transition, stale-response, repeated-SSE, and account-switch Vitest tests pass.

## Step 3 — `LiveCartPanel` & Mobile `CartDrawer` (Medium)
- **Files:** `frontend/src/components/cart/LiveCartPanel.tsx` (new), `frontend/src/components/cart/CartItemRow.tsx` (new), `frontend/src/components/cart/CartDrawer.tsx` (new), `frontend/src/components/cart/LiveCartPanel.test.tsx` (new).
- **Scope:** Desktop right-panel live cart + mobile sticky summary bar & slide-up drawer; veg/jain badges, price-drift & stale warnings, `−/+/trash` steppers, inline Clear Cart confirm, INR `tabular-nums` breakdown.
- **Acceptance:** Empty, loading, error, populated, mutation-error, and accessible drawer states pass Vitest.

## Step 4 — Wire into `ConversationWorkspace` (Low–Medium)
- **Files:** `frontend/src/components/chat/ConversationWorkspace.tsx` (edit), `frontend/src/components/chat/ConversationWorkspace.test.tsx` (edit).
- **Scope:** Replace placeholder right panel with `<LiveCartPanel />`, mount mobile cart bar/drawer, and invoke `cart.handleSseCartUpdated()` when SSE emits `cart_updated`.
- **Acceptance:** Existing 33 tests + new `cart_updated` reconciliation tests pass; `typecheck`, `lint`, and `next build` exit `0`.

## Risks & Mitigations
- **Compacted `cart_updated` payload:** Always reconcile via `GET /api/cart` instead of overwriting state with SSE payload.
- **Concurrent UI + Genie cart edits:** Handled deterministically via `expected_version` + `409 CART_VERSION_CONFLICT` auto-refresh.
- **Stale cart after account switch:** `CartProvider` aborts in-flight requests and resets immediately when `user?.id` changes.
