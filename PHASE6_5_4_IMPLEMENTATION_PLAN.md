# Twiggy Genie — Phase 6.5.4 Implementation Plan

Divided into 4 independently verifiable subphases with zero backend modifications and zero new dependencies.

---

## Subphase 6.5.4.1 — Order Types & API Client (Low)
- **Files:** `frontend/src/lib/api/order-types.ts` (new), `frontend/src/lib/api/order-types.test.ts` (new), `frontend/src/lib/api/client.ts` (edit).
- **Scope:** TypeScript contracts + runtime validators matching `backend/app/schemas/order.py` (`OrderPreviewResponse`, `OrderResponse`, `OrderListResponse`); add `previewOrder()`, `acknowledgePreview()`, `confirmOrder()` (`nonIdempotent: true`), `listOrders()`, `getOrder()`, `cancelOrder()` (`nonIdempotent: true`).
- **Acceptance:** Runtime validators and API client Vitest tests pass; `tsc --noEmit` passes.

## Subphase 6.5.4.2 — Order Preview & Confirmation Drawer (High)
- **Files:** `frontend/src/contexts/OrderPreviewContext.tsx` (new), `frontend/src/components/orders/OrderPreviewDrawer.tsx` (new), `frontend/src/components/orders/OrderPreviewDrawer.test.tsx` (new), `frontend/src/app/layout.tsx` (mount `OrderPreviewProvider`).
- **Scope:** Preview fetch, cart-version & TTL staleness detection, independent budget & high-value acknowledgements, 500-char customer instructions, single-flight confirm lock, `409 CONFIRMATION_ALREADY_USED` redirect, post-placement `cart.refreshCart()`, account-switch reset.
- **Acceptance:** All acknowledgement, staleness, double-submit, and `409` redirect tests pass.

## Subphase 6.5.4.3 — Workspace & Cart Integration (Low–Medium)
- **Files:** `frontend/src/components/cart/LiveCartPanel.tsx` (edit), `frontend/src/components/cart/CartDrawer.tsx` (edit), `frontend/src/components/chat/ConversationWorkspace.tsx` (edit), corresponding tests.
- **Scope:** Enable **"Review & Confirm Order"** button in `LiveCartPanel` / `CartDrawer`, add **"Orders"** nav link (`/orders`), and wire `order_preview_ready` / `confirmation_required` SSE cards to open `OrderPreviewDrawer` without ever auto-confirming.
- **Acceptance:** Workspace & cart tests verify SSE never triggers `confirmOrder` automatically.

## Subphase 6.5.4.4 — Order History & Live Tracking Pages (Medium)
- **Files:** `frontend/src/components/orders/OrderStatusStepper.tsx` (new), `frontend/src/app/orders/page.tsx` (new), `frontend/src/app/orders/[orderId]/page.tsx` (new), `frontend/src/app/orders/page.test.tsx` (new), `frontend/src/app/orders/[orderId]/page.test.tsx` (new).
- **Scope:** `/orders` paginated history, `/orders/[orderId]` 5-step tracker, visibility-aware 10s polling, `is_cancellable`-gated inline cancel confirmation, `409 ORDER_NOT_CANCELLABLE` recovery.
- **Acceptance:** `npm run typecheck`, `npm test`, `npm run lint`, and `npm run build` all exit `0`.
