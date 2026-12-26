# Twiggy Genie — Phase 6: Streaming & Conversation API Contract

**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`  
**Transport:** Server-Sent Events (`text/event-stream`) over HTTP `POST` (existing FastAPI monolith, `DEC-08`).

---

## 1. Endpoints (All Require `get_current_user`)

| Method & Path | Purpose | Request / Response & Bounds |
|---|---|---|
| `POST /api/conversations` | Create a new conversation | Optional `title` (max 120 chars); returns `ConversationResponse` (`201`) |
| `GET /api/conversations` | List user's conversations | Paginated (`page >= 1`, `1 <= page_size <= 50`); ordered by `updated_at DESC` |
| `GET /api/conversations/{conversation_id}` | Fetch conversation + history + live cart/preview state | `404` if not owned; returns `ConversationDetailResponse` |
| `DELETE /api/conversations/{conversation_id}` | Delete owned conversation & messages | `204` (never deletes `orders` or `confirmations`) |
| `POST /api/conversations/{conversation_id}/messages` | Submit user message & stream SSE turn | `{ "content": str (1..4000 chars, stripped), "client_turn_id": str (1..128 chars, stripped) }` (`extra="forbid"`) → `text/event-stream` |

> **Proposed Input Bounds (`P6-DEC-07`, pending founder confirmation):** `content` is capped at **4,000 characters** and `client_turn_id` at **128 characters**. Oversized, empty, or whitespace-only inputs are rejected with HTTP **`422 VALIDATION_ERROR`** before acquiring a lease or invoking any AI provider.

---

## 2. SSE Event Types & Ordering Guarantees

Every SSE frame includes `id: <turn_id>:<seq>`, `event`, and JSON `data`:

| # | Event | Payload Fields | Purpose |
|---|---|---|---|
| 1 | `message_started` | `conversation_id`, `turn_id`, `user_message_id`, `seq` | Turn accepted & fenced lease acquired |
| 2 | `status` | `stage` (`"thinking"` \| `"falling_back"`), `provider` | User-safe progress (never raw chain-of-thought) |
| 3 | `tool_call_started` | `tool_call_id`, `tool_name`, `arguments_summary` | Visible tool activity trace |
| 4 | `tool_call_completed` | `tool_call_id`, `tool_name`, `summary`, `data` | Authoritative tool output |
| 5 | `tool_call_failed` | `tool_call_id`, `tool_name`, `code`, `message` | Structured domain/validation error |
| 6 | `cart_updated` | `CartResponse` | Triggers live desktop/mobile cart panel sync |
| 7 | `order_preview_ready` | `OrderPreviewResponse` | Renders itemized preview card |
| 8 | `confirmation_required` | `preview_session_id`, `required_acknowledgements`, `total_paise` | Prompts explicit UI ack / confirm button |
| 9 | `assistant_delta` | `turn_id`, `delta` | Streamed natural-language text chunk (fallback forbidden once emitted) |
| 10 | `message_completed` | `turn_id`, `assistant_message_id`, `provider`, `model`, `state` | Terminal success event |
| 11 | `error` | `code`, `message`, `retryable` | Terminal error (`PROVIDER_UNAVAILABLE`, `PROVIDER_STREAM_INTERRUPTED`, `LEASE_LOST`) |

> **Critical rule:** `order_placed` is **not** emitted by the AI chat stream because Genie never calls `place_order` (`DEC-11`). Order placement happens exclusively via `POST /api/orders/confirm`.

---

## 3. Idempotency, Concurrency & Reconnection

- **Pre-stream `409` responses:**
  - Concurrent active turn or in-flight `client_turn_id` retry → HTTP **`409 CONVERSATION_BUSY`**.
  - Completed `client_turn_id` reused with different normalized `content` → HTTP **`409 IDEMPOTENCY_CONFLICT`**.
  - Completed `client_turn_id` with identical normalized `content` → replays stored turn (`message_started` → `assistant_delta` → `message_completed`) without invoking any provider or tool.
- **Partial stream failure:** If a provider fails after emitting `assistant_delta`, the server emits `event: error` with `code: "PROVIDER_STREAM_INTERRUPTED", retryable: true` and does **not** append a fallback provider answer.
- **Reconnection / Reload:** `GET /api/conversations/{conversation_id}` + `GET /api/cart` restores authoritative persisted messages and cart state.
- **Keepalive:** Emit SSE comment `: ping\n\n` every `15s` during slow provider calls.
