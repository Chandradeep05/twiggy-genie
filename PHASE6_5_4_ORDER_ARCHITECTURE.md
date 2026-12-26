# Twiggy Genie — Phase 6.5.4 Order Architecture

**Core Principle:** *"The AI can prepare an order, but only an explicit user confirmation can place it."*  
**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405` (Phases 0–6.4 backend + Phases 6.5.1–6.5.3 frontend complete).

---

## 1. Architectural Overview

Phase 6.5.4 connects the existing Phase 4 Order Engine (`backend/app/api/routes_orders.py`) to the Next.js App Router frontend across three integrated surfaces:
1. **Order Preview & Explicit Confirmation Drawer (`OrderPreviewDrawer`):**
   - Triggered by the user clicking **"Review & Confirm Order"** in `LiveCartPanel` / `CartDrawer`, or clicking **"Review & Confirm"** on an inline chat card surfaced when SSE emits `order_preview_ready` / `confirmation_required`.
   - Fetches/refreshes an authoritative `OrderPreviewResponse` via `POST /api/orders/preview`.
   - Submits explicit acknowledgements via `POST /api/orders/preview/{preview_session_id}/acknowledge`.
   - Places the order **only** on deliberate user click of **"Confirm & Place Order"** (`POST /api/orders/confirm` with `confirmation_id` and optional `customer_instructions` <= 500 chars).
2. **Order History (`/orders`):**
   - Displays paginated `OrderListResponse` (`GET /api/orders`).
3. **Order Lifecycle & Tracking (`/orders/[orderId]`):**
   - Displays `OrderResponse` (`GET /api/orders/{orderId}`), 5-step lifecycle timeline (`PLACED` -> `ACCEPTED` -> `PREPARING` -> `OUT_FOR_DELIVERY` -> `DELIVERED`, or `CANCELLED`), and cancellation (`POST /api/orders/{orderId}/cancel`) gated by `order.is_cancellable`.

---

## 2. Security & Authority Boundaries

1. **Zero AI Placement (`DEC-11`):** `place_order` is excluded from the 7-tool web Genie allowlist (`backend/app/ai/tool_registry.py`). The frontend never calls `POST /api/orders/confirm` from any SSE event handler, assistant message, or tool callback.
2. **SSE Events as UI Signals Only:** `routes_chat.py` emits `order_preview_ready` (compacted `OrderPreviewResponse`) and `confirmation_required` (`{ preview_session_id, required_acknowledgements, total_paise }`) when Genie calls `preview_order`. Because `tool_registry.py` runs `compact_tool_payload`, the frontend treats `order_preview_ready` / `confirmation_required` as signals to open/refresh the authoritative preview via `POST /api/orders/preview` (or reconcile) rather than trusting compacted SSE payloads as permanent records.
3. **Non-Idempotent Confirmation Guard:** `POST /api/orders/confirm` uses `nonIdempotent: true` in `ApiClient` so `401` refresh never auto-replays placement. On click, `isSubmitting` locks the button immediately; HTTP `409 CONFIRMATION_ALREADY_USED` with `existing_order_id` navigates straight to `/orders/{existing_order_id}`.
4. **Post-Placement Cart Sync:** When `POST /api/orders/confirm` returns `200 OrderResponse`, `CartContext.refreshCart()` is called immediately so `LiveCartPanel` reflects the emptied backend cart.
5. **Account Isolation:** `OrderPreviewProvider` / hooks and `/orders*` pages abort in-flight requests and reset state immediately when `user?.id` changes or logs out.
