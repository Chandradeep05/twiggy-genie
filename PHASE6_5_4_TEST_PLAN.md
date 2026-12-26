# Twiggy Genie — Phase 6.5.4 Test Plan

| Area | Test Cases (Vitest + Testing Library) |
|---|---|
| **Order Types & Validation (`order-types.test.ts`)** | `isOrderPreviewResponse`, `isOrderResponse`, `isOrderListResponse` accept valid payloads and reject non-integer paise or missing fields. |
| **API Client (`client.test.ts`)** | `previewOrder`, `acknowledgePreview`, `confirmOrder` (`nonIdempotent: true`), `listOrders`, `getOrder`, `cancelOrder` (`nonIdempotent: true`); `401` refresh does not auto-retry `confirmOrder` or `cancelOrder`; `409` `existing_order_id` preserved on `ApiError`. |
| **Preview & Confirmation (`OrderPreviewDrawer.test.tsx`)** | Opens preview and renders items/totals/warnings; enforces independent `BUDGET_EXCEEDED` and `HIGH_VALUE_CONFIRMATION_REQUIRED` checkboxes + `/acknowledge` call before enabling Confirm; `customer_instructions` capped at 500 chars; disables Confirm during `confirming` (blocks double click); handles `409 CONFIRMATION_ALREADY_USED` by refreshing cart and navigating to `/orders/{existing_order_id}`; marks preview `stale` when `cart.version` advances or `expires_at` passes; `Escape` closes drawer. |
| **SSE Boundary (`ConversationWorkspace.test.tsx`)** | `order_preview_ready` and `confirmation_required` surface review button without ever calling `confirmOrder` automatically. |
| **Order History (`/orders/page.test.tsx`)** | Loading, empty state, populated pagination, error retry, account switch clearing. |
| **Order Tracking (`/orders/[orderId]/page.test.tsx`)** | 5-step lifecycle rendering (`PLACED`..`DELIVERED`), `CANCELLED` banner, 10s polling only when non-terminal & `document.visibilityState === "visible"`, polling stops on terminal status & unmount, inline cancel confirmation, `409 ORDER_NOT_CANCELLABLE` refreshes order state. |
| **E2E (Deferred to Phase 6.5.5 Playwright)** | Full browser flow against live FastAPI + PG 17: chat -> cart -> preview -> ack -> confirm -> `/orders/[id]` -> cancel/track. |
