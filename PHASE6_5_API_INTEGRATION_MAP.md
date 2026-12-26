# Twiggy Genie — Phase 6.5 API Integration Map

**Source of Truth:** Verified directly against `backend/app/api/routes_*.py` and `backend/app/schemas/*.py`.  
**Auth Header:** All `/api/*` endpoints (except `/health/*`) require `Authorization: Bearer <supabase_access_token>`.

---

## 1. Authentication & Profile Endpoints (`routes_profile.py`)

| Method & Path | Request Body / Query | Response (`200`) | Error Codes & Notes |
|---|---|---|---|
| `GET /api/auth/me` | — | `{ user_id, auth_method, is_eval }` | `401` if token missing/invalid/expired |
| `GET /api/profile` | — | `ProfileResponse` (`user_id, diet, allergens, unsupported_allergens, city, delivery_address, lat, lng, default_budget_paise`) | `404 NOT_FOUND` if profile not yet created; JWT-only (`get_current_user_jwt_only`) |
| `PUT /api/profile` | `ProfilePayload`: `{ diet: "veg"\|"egg"\|"nonveg"\|"jain", allergens: string[], city?, delivery_address?, lat?, lng?, default_budget_paise? }` | `ProfileResponse` | `422 VALIDATION_ERROR`; JWT-only |

---

## 2. Catalog Discovery Endpoints (`routes_catalog.py`, `schemas/catalog.py`)

| Method & Path | Query Params | Response (`200`) | Notes |
|---|---|---|---|
| `GET /api/restaurants` | `city, cuisine, dish_query, min_price_paise, max_price_paise, diet, allergens, min_rating, max_eta_minutes, spice_level_min, spice_level_max, price_band, open_only, page, page_size` | `RestaurantDiscoveryResponse` (`items`, `pagination`, `applied_diet`, `applied_allergens`, `unsupported_allergens`, `filtered_out_*_count`, `cross_contamination_warning`, `filter_explanations`, `empty_result_suggestions`) | `422 VALIDATION_ERROR` on inverted ranges |
| `GET /api/dishes` | `q, restaurant_id, city, cuisine, min_price_paise, max_price_paise, diet, allergens, spice_level_min, spice_level_max, available_only, open_only, page, page_size` | `DishSearchResponse` | Deterministic `dish_id` + safety status |
| `GET /api/restaurants/{id}/menu` | `diet, allergens, available_only` | `MenuResponse` (`dishes`, `hidden_for_safety_count`, `cross_contamination_warning`, `filter_explanations`) | `404 NOT_FOUND` if restaurant absent |

---

## 3. Cart Endpoints (`routes_cart.py`, `schemas/cart.py`)

| Method & Path | Request Body (`extra="forbid"`) | Response (`200`) | Key Error Codes |
|---|---|---|---|
| `GET /api/cart` | — | `CartResponse` (`cart_id`, `version` [`0` if unpersisted], `restaurant`, `items`, `subtotal_paise`, `delivery_fee_paise`, `platform_fee_paise`, `gst_paise`, `total_paise`, `has_stale_items`, `stale_reasons`, `warnings`) | `401` |
| `POST /api/cart/items` | `CartMutationRequest`: `{ dish_id, quantity (0..50), mode: "add"\|"set", mutation_id, expected_version? }` | `CartResponse` | `404` (`DISH_NOT_FOUND`), `409` (`DIFFERENT_RESTAURANT`, `CART_VERSION_CONFLICT`, `IDEMPOTENCY_CONFLICT`, `PRICE_CHANGED`, `RESTAURANT_CLOSED`, `DISH_UNAVAILABLE`), `422` (`QUANTITY_LIMIT_EXCEEDED`, `DIETARY_CONFLICT`, `ALLERGEN_CONFLICT`, `UNKNOWN_ALLERGEN_COVERAGE`, `INVALID_MUTATION`) |
| `DELETE /api/cart` | `CartClearRequest`: `{ mutation_id, expected_version? }` | `CartResponse` (empty, `version` incremented or `0`) | `409` (`CART_VERSION_CONFLICT`, `IDEMPOTENCY_CONFLICT`) |

---

## 4. Order Preview, Confirmation & Tracking (`routes_orders.py`, `schemas/order.py`)

| Method & Path | Request Body (`extra="forbid"`) | Response (`200`) | Key Error Codes |
|---|---|---|---|
| `POST /api/orders/preview` | — | `OrderPreviewResponse` (`preview_session_id`, `confirmation_id?`, `cart_version`, `items`, totals, `eta_minutes`, `budget_exceeded`, `high_value_required`, `required_acknowledgements`, `warnings`, `expires_at`) | `422 CART_EMPTY`, `409` (`RESTAURANT_CLOSED`, `DISH_UNAVAILABLE`, `PRICE_CHANGED`), `422` safety |
| `POST /api/orders/preview/{id}/acknowledge` | `{ acknowledge_budget_exceeded: bool, acknowledge_high_value: bool }` | `OrderPreviewResponse` (issues `confirmation_id` when all required acks satisfied) | `404 PREVIEW_NOT_FOUND`, `409 PREVIEW_EXPIRED` / `PREVIEW_STALE` |
| `POST /api/orders/confirm` | `{ confirmation_id: UUID, customer_instructions?: str (<=500) }` | `OrderResponse` (`id`, `order_number`, `status`, `items`, totals, `eta_minutes`, `delivery_address`, `placed_at`) | `409 CONFIRMATION_ALREADY_USED` (includes `existing_order_id`), `CONFIRMATION_EXPIRED`, `CONFIRMATION_STALE` |
| `GET /api/orders` | `?page=1&page_size=20` | `OrderListResponse` (`items: OrderResponse[]`, `pagination`) | `401` |
| `GET /api/orders/{order_id}` | — | `OrderResponse` | `404 ORDER_NOT_FOUND` |
| `POST /api/orders/{order_id}/cancel` | — | `OrderResponse` (`status: "CANCELLED"`, `cancelled_at`) | `404 ORDER_NOT_FOUND`, `409 ORDER_NOT_CANCELLABLE` |

---

## 5. Conversation & SSE Streaming (`routes_chat.py`, `schemas/chat.py`)

| Method & Path | Request Body / Query | Response | Notes |
|---|---|---|---|
| `POST /api/conversations` | `{ title?: str (<=120) }` | `201 ConversationResponse` | Owned by JWT user |
| `GET /api/conversations` | `?page=1&page_size=20` | `200 ConversationListResponse` | Ordered by `updated_at DESC` |
| `GET /api/conversations/{id}` | — | `200 ConversationDetailResponse` (`conversation`, `messages`, `cart`) | `404 CONVERSATION_NOT_FOUND` |
| `DELETE /api/conversations/{id}` | — | `204 No Content` | Never deletes `orders` |
| `POST /api/conversations/{id}/messages` | `{ content (1..4000), client_turn_id (1..128) }` | `200 text/event-stream` (`Cache-Control: no-cache`, `X-Accel-Buffering: no`) | Precheck errors: `404 CONVERSATION_NOT_FOUND`, `409 IDEMPOTENCY_CONFLICT`, `409 CONVERSATION_BUSY` |

### Actual SSE Event Payloads Emitted by `routes_chat.py`
1. `message_started`: `{ conversation_id, turn_id, user_message_id, seq }`
2. `tool_call_started`: `{ tool_call_id, tool_name, arguments_summary }`
3. `tool_call_completed`: `{ tool_call_id, tool_name, summary, data }`
4. `tool_call_failed`: `{ tool_call_id, tool_name, code, message }`
5. `cart_updated`: `CartResponse` (emitted after `add_to_cart` or `view_cart` succeeds)
6. `order_preview_ready`: `OrderPreviewResponse` (emitted after `preview_order` succeeds)
7. `confirmation_required`: `{ preview_session_id, required_acknowledgements, total_paise }` (emitted after `preview_order` if `required_acknowledgements` non-empty or `confirmation_id` present)
8. `assistant_delta`: `{ turn_id, delta }`
9. `message_completed`: `{ turn_id, assistant_message_id, provider, model, state: "completed" | "replayed" }`
10. `error`: `{ code, message, retryable }` (e.g. `CONVERSATION_BUSY`, `PROVIDER_UNAVAILABLE`, `PROVIDER_STREAM_INTERRUPTED`, `LEASE_LOST`, `INTERNAL_ERROR`)
11. Keepalive comment: `: ping\n\n` every `15s`.

---

## 6. Contract Mismatches & Missing Backend Capabilities
1. **`status` SSE event not emitted:** `PHASE6_STREAMING_API_CONTRACT.md` lists `status` (`"thinking"` | `"falling_back"`), but `GenieOrchestrator` and `routes_chat.py` do **not** emit it. Frontend must derive "Thinking..." UI from `message_started` until the first `tool_call_started` or `assistant_delta`.
2. **No restaurant/dish image URLs:** Neither `RestaurantDiscoveryItem`, `DishDiscoveryItem`, nor `CartItemResponse` includes image URLs. Frontend must use deterministic cuisine/veg visual tiles.
3. **No live order-status push:** Order tracking (`PLACED` -> `DELIVERED`) has no SSE/WebSocket endpoint; frontend must poll `GET /api/orders/{order_id}`.
4. **Profile 404 on first visit:** New Supabase users have no `profiles` row until first `PUT /api/profile`; frontend must handle `404 NOT_FOUND` on `GET /api/profile` gracefully.
5. **Precheck-to-lease race:** Simultaneous sub-millisecond `POST /messages` calls can pass `_precheck_conversation_turn` and receive `200 text/event-stream` followed by SSE `event: error` (`CONVERSATION_BUSY`); frontend must treat SSE `CONVERSATION_BUSY` identically to HTTP `409 CONVERSATION_BUSY`.
