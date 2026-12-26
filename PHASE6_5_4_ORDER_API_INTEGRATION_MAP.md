# Twiggy Genie — Phase 6.5.4 Order API Integration Map

**Verified Against:** `backend/app/api/routes_orders.py`, `backend/app/schemas/order.py`, `backend/app/services/order_service.py`, `backend/app/api/routes_chat.py`.

---

## 1. Order REST Endpoints (`Authorization: Bearer <supabase_jwt>`)

| Method & Path | Request Body | Response (`200`) | Key Error Codes (`OrderErrorDetail`) |
|---|---|---|---|
| `POST /api/orders/preview` | — | `OrderPreviewResponse` | `422 CART_EMPTY`, `409 RESTAURANT_CLOSED` / `DISH_UNAVAILABLE` / `PRICE_CHANGED`, `422 DIETARY_CONFLICT` / `ALLERGEN_CONFLICT` / `UNKNOWN_ALLERGEN_COVERAGE` |
| `POST /api/orders/preview/{preview_session_id}/acknowledge` | `OrderPreviewAcknowledgeRequest`: `{ acknowledge_budget_exceeded: bool, acknowledge_high_value: bool }` (`extra="forbid"`) | `OrderPreviewResponse` (`confirmation_id` issued once `required_acknowledgements` is empty) | `404 PREVIEW_NOT_FOUND`, `409 PREVIEW_EXPIRED` / `PREVIEW_STALE` |
| `POST /api/orders/confirm` | `OrderPlaceRequest`: `{ confirmation_id: UUID, customer_instructions?: string \| null (<=500) }` (`extra="forbid"`) | `OrderResponse` (`200`) | `404 CONFIRMATION_NOT_FOUND`, `409 CONFIRMATION_ALREADY_USED` (with `existing_order_id`), `409 CONFIRMATION_EXPIRED` / `CONFIRMATION_STALE`, `409 RESTAURANT_CLOSED` / `DISH_UNAVAILABLE` / `PRICE_CHANGED`, `422` safety |
| `GET /api/orders` | `?page=1&page_size=20` (`page>=1`, `1<=page_size<=50`) | `OrderListResponse`: `{ items: OrderResponse[], pagination: PaginationMeta }` | `401` |
| `GET /api/orders/{order_id}` | — | `OrderResponse` | `404 ORDER_NOT_FOUND` |
| `POST /api/orders/{order_id}/cancel` | — | `OrderResponse` (`status: "CANCELLED"`, `cancelled_at`, `is_cancellable: false`) | `404 ORDER_NOT_FOUND`, `409 ORDER_NOT_CANCELLABLE` |

---

## 2. Exact Response Fields Verified (`schemas/order.py`)

### `OrderPreviewResponse`
- `preview_session_id: string`, `confirmation_id: string | null`
- `cart_version: number` (`>= 1`)
- `restaurant_id: string`, `restaurant_name: string`
- `items: OrderPreviewItemResponse[]` (`dish_id, name, veg_type, jain_friendly, quantity, unit_price_paise, unit_price_paise_at_add, price_changed, line_total_paise, prep_minutes`)
- `subtotal_paise`, `delivery_fee_paise`, `platform_fee_paise`, `gst_paise`, `total_paise`
- `prep_minutes`, `eta_minutes`, `eta_basis`, `eta_assumptions`
- `effective_budget_paise: number | null`
- `budget_exceeded: boolean`, `budget_acknowledged: boolean`
- `high_value_required: boolean` (true when `total_paise > 200_000`), `high_value_acknowledged: boolean`
- `required_acknowledgements: ("BUDGET_EXCEEDED" | "HIGH_VALUE_CONFIRMATION_REQUIRED")[]`
- `price_drift_detected: boolean`, `cross_contamination_warning: boolean`, `warnings: string[]`
- `expires_at: string` (ISO 8601; 5-minute TTL)

> **Backend Limitation Verified:** `OrderPreviewResponse` does **not** include `delivery_address` (`delivery_address` and `delivery_city` are snapshotted into `OrderResponse` during `POST /api/orders/confirm` from `Profile`). If the UI displays the delivery address during preview, it must read it from `GET /api/profile` (or prompt `/profile` setup if unset).

### `OrderResponse`
- `id`, `order_number` (`TG-YYYYMMDD-XXXXXXXX`), `status` (`PLACED | ACCEPTED | PREPARING | OUT_FOR_DELIVERY | DELIVERED | CANCELLED`)
- `restaurant_id`, `restaurant_name`, `items: OrderItemResponse[]`
- `subtotal_paise`, `delivery_fee_paise`, `platform_fee_paise`, `gst_paise`, `total_paise`
- `prep_minutes`, `eta_minutes`, `eta_basis`
- `delivery_address: string | null`, `delivery_city: string | null`, `customer_instructions: string | null`
- `placed_at: string`, `cancelled_at: string | null`, `is_cancellable: boolean`

---

## 3. SSE Integration (`routes_chat.py`)
- `order_preview_ready`: Emitted when Genie calls `preview_order`. Triggers a UI prompt/button (*"Review & Confirm Order"*) and optionally opens/refreshes `POST /api/orders/preview` if the drawer is open.
- `confirmation_required`: Emitted after `order_preview_ready` when `required_acknowledgements` is non-empty or `confirmation_id` is present. Updates inline chat card badge; never auto-acknowledges or auto-confirms.
- `message_completed` / `error`: Standard turn completion / error display; never places an order.
