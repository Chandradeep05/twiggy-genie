# Twiggy Genie — Phase 6.5.4 Order Tracking Specification

**Verified Against:** `backend/app/services/order_service.py` (`derive_order_status`, `cancel_order`, `list_orders`, `get_order`) and `backend/app/schemas/order.py`.

---

## 1. Routes
- **`/orders` (`src/app/orders/page.tsx`):** Paginated order history (`GET /api/orders?page=1&page_size=20`). Shows `order_number`, `restaurant_name`, item count, `total_paise`, `status` badge, `placed_at`, and link to `/orders/[orderId]`. Includes empty state (*"No orders yet"* + link to `/`), loading skeleton, and error retry.
- **`/orders/[orderId]` (`src/app/orders/[orderId]/page.tsx`):** Individual order tracker (`GET /api/orders/{orderId}`).

---

## 2. Lifecycle Visualization (`OrderStatus`)
Five sequential non-cancelled stages derived by the backend simulator:
1. `PLACED` (0–120s)
2. `ACCEPTED` (120–300s)
3. `PREPARING`
4. `OUT_FOR_DELIVERY`
5. `DELIVERED`

Terminal states: `DELIVERED` and `CANCELLED`. When `status === "CANCELLED"`, render a dedicated cancellation banner showing `cancelled_at` instead of an active progress stepper.

---

## 3. Polling & Visibility Strategy
- Backend provides REST `GET /api/orders/{orderId}` only (no WebSocket or order-status SSE).
- **Polling rule:**
  - Poll `GET /api/orders/{orderId}` every **10,000 ms** *only* while:
    1. `order.status` is non-terminal (`PLACED`, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`), AND
    2. `document.visibilityState === "visible"`, AND
    3. Authenticated `user?.id` matches `ownerUserId`.
  - When tab returns to `visible` and order is non-terminal, trigger an immediate refresh and resume the 10s interval.
  - Also provide a manual **"Refresh Status"** button.
  - Abort in-flight `GET` and clear interval on unmount, route change, logout, or account switch.

---

## 4. Cancellation Policy
- Render **"Cancel Order"** button *only* when `order.is_cancellable === true`.
- Require an inline confirmation step (*"Cancel this order?"* -> **"Confirm Cancellation"** / **"Keep Order"**) before calling `POST /api/orders/{orderId}/cancel` (`nonIdempotent: true`).
- If `409 ORDER_NOT_CANCELLABLE` returns (e.g., elapsed past the `PLACED` window between polls), refresh `GET /api/orders/{orderId}` and display the backend's message cleanly.
