# Twiggy Genie — Phase 6.5.3 Cart API Integration Map

**Verified Against:** `backend/app/api/routes_cart.py`, `backend/app/schemas/cart.py`, `backend/app/ai/tool_registry.py`, `backend/app/api/routes_chat.py`.

---

## 1. REST Endpoints (All Require `Authorization: Bearer <supabase_jwt>`)

### `GET /api/cart`
- **Purpose:** Authoritative read-only cart fetch.
- **Response (`200 CartResponse`):**
  - `cart_id: string | null` (`null` when unpersisted empty cart)
  - `version: number` (`0` when unpersisted; starts at `1` once persisted)
  - `restaurant_id: string | null`
  - `restaurant: CartRestaurantSummary | null` (`id, name, city, cuisine, open_hours, timezone, currently_open, eta_minutes, eta_basis, eta_assumptions`)
  - `items: CartItemResponse[]`:
    - `cart_item_id`, `dish_id`, `name`, `veg_type`, `jain_friendly`, `quantity` (`1..50`)
    - `unit_price_paise` (authoritative live integer paise)
    - `unit_price_paise_at_add` (snapshot when added)
    - `price_changed: boolean`
    - `line_subtotal_paise: number` (integer paise)
    - `is_available: boolean`
    - `safety_status: string`, `safety_reason: string`, `cross_contamination_warning: boolean`
    - `stale_reasons: CartErrorCode[]`
  - `subtotal_paise: number`
  - `delivery_fee_paise: number` (`3000` for non-empty cart, `0` for empty cart — backend simulation policy)
  - `platform_fee_paise: number` (`0` — backend simulation policy)
  - `gst_paise: number` (`0` — backend simulation policy)
  - `total_paise: number`
  - `is_simulation_policy: boolean`
  - `has_stale_items: boolean`, `stale_reasons: CartErrorCode[]`
  - `cross_contamination_warning: boolean`, `warnings: string[]`
  - `idempotent_replay: boolean`

### `POST /api/cart/items`
- **Request Body (`CartMutationRequest`, `extra="forbid"`):**
  - `dish_id: string` (`1..32`, never dish name)
  - `quantity: number` (`StrictInt`, `0..50`; `0` removes item when `mode="set"`)
  - `mode: "add" | "set"` (UI steppers/remove always use `mode="set"`)
  - `mutation_id: string` (`1..128`, UUID generated once per logical click/action)
  - `expected_version: number | null` (pass current confirmed `cart.version`)
- **Response (`200 CartResponse`)**
- **Idempotency Note:** Because `mutation_id` is required and backend-deduplicated, retrying a `POST /api/cart/items` with the *same* `mutation_id` is safe. Do **not** blindly generate a new `mutation_id` on timeout/retry.

### `DELETE /api/cart`
- **Request Body (`CartClearRequest`, `extra="forbid"`):**
  - `mutation_id: string` (`1..128`)
  - `expected_version: number | null`
- **Response (`200 CartResponse`):** Empty cart with incremented version (or `0` if unpersisted).

---

## 2. Error Code Mapping (`CartErrorCode`)

| HTTP | Code | Frontend Behavior |
|---|---|---|
| `404` | `CART_NOT_FOUND` / `DISH_NOT_FOUND` | Retain confirmed cart; show error banner; offer refresh |
| `409` | `CART_VERSION_CONFLICT` | Mark cart stale, automatically run `GET /api/cart` to reconcile, inform user cart changed |
| `409` | `DIFFERENT_RESTAURANT` | Retain confirmed cart; show clear conflict message |
| `409` | `PRICE_CHANGED` / `RESTAURANT_CLOSED` / `DISH_UNAVAILABLE` | Refresh cart via `GET /api/cart` and display inline warning |
| `409` | `IDEMPOTENCY_CONFLICT` | Show error without silently generating a new `mutation_id` |
| `422` | `QUANTITY_LIMIT_EXCEEDED` / `DIETARY_CONFLICT` / `ALLERGEN_CONFLICT` / `UNKNOWN_ALLERGEN_COVERAGE` / `INVALID_MUTATION` | Retain confirmed cart; surface backend `detail.message` verbatim |

---

## 3. SSE Events Observed from `routes_chat.py`
- **`cart_updated`:** Emitted after `add_to_cart` or `view_cart` succeeds. Payload is `compact_tool_payload(CartResponse)` — **may be truncated if >15 items or >12KB**, so frontend always triggers `GET /api/cart`.
- **`tool_call_started` / `tool_call_completed` / `tool_call_failed`:** Rendered only in `ToolActivityStrip`; never mutates `CartState` directly.
- **`message_completed` / `error`:** No special cart mutation; if a turn ends with `cart_updated` already seen, refresh is already triggered.

---

## 4. Contract Gaps Identified
1. **`cart_updated` is compacted:** Because `tool_registry.py` compacts tool payloads (`MAX_COMPACT_LIST_ITEMS = 15`), `cart_updated` cannot safely replace `CartResponse` without a `GET /api/cart` reconciliation.
2. **No per-item mutation endpoint (`PATCH /api/cart/items/{id}`):** All quantity edits and removals use `POST /api/cart/items` with `mode: "set"` and `quantity: 0` to remove.
3. **No `delivery_address` or tax breakdown beyond simulation policy:** `platform_fee_paise` and `gst_paise` are `0`, `delivery_fee_paise` is `3000` when non-empty (`is_simulation_policy: true`). UI must display exact backend fields without inventing taxes or discounts.
