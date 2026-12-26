# Twiggy Genie — Phase 6: Tool Orchestration Contract

**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`

---

## 1. Genie 7-Tool Allowlist (`DEC-11`)

Unlike `/mcp` (8 tools), Genie's LLM receives **strictly 7 tools**. `place_order` is **excluded** from the LLM tool declarations and blocked by the runtime dispatcher if hallucinated.

| # | Tool Name | Mutating? | Backend Service Callable |
|---|---|---|---|
| 1 | `search_restaurants` | No | `profile_service.get_profile_for_user` + `catalog_service.search_restaurants` |
| 2 | `get_menu` | No | `profile_service.get_profile_for_user` + `catalog_service.get_restaurant_menu` |
| 3 | `add_to_cart` | **Yes** | `cart_service.mutate_cart` (`CartMutationRequest`) |
| 4 | `view_cart` | No | `cart_service.view_cart` |
| 5 | `preview_order` | **Yes** | `order_service.preview_order` *(initial preview only — acks use dedicated REST UI)* |
| 6 | `track_order` | No | `order_service.get_order` / `order_service.list_orders` |
| 7 | `cancel_order` | **Yes** | `order_service.cancel_order` |

> **Note on Acknowledgements & Placement (`DEC-11`):** Budget/high-value acknowledgements (`POST /api/orders/preview/{id}/acknowledge`) and final placement (`POST /api/orders/confirm`) are **server-controlled UI actions**, never LLM tool calls.

---

## 2. Tool-Call Lifecycle (Per Turn)

1. **Authenticate & Validate Input:** Resolve `AuthenticatedUser` via `get_current_user`; validate `content` (`1..4000` chars) and `client_turn_id` (`1..128` chars) before acquiring a lease or calling any provider.
2. **Acquire Fenced Lease & Check `client_turn_id`:**
   - Lock `conversations` (`FOR UPDATE`), verify ownership (`404` otherwise).
   - Apply `client_turn_id` rules (`PHASE6_CONVERSATION_DATA_MODEL.md` §3): in-flight → `409 CONVERSATION_BUSY`; different content hash → `409 IDEMPOTENCY_CONFLICT`; completed identical hash → replay stored turn.
   - Otherwise acquire `active_turn_id` lease (`90s` initial), persist `user` row, and commit.
3. **Profile, Cart & Turn-Boundary Context:** Load turn-boundary trimmed history (`<= 20` msgs, complete `turn_id`s) + fresh `get_profile_for_user` and `view_cart`.
4. **Provider Call & Normalization:** Call active provider (`timeout = settings.ai_request_timeout_seconds = 20s`). Normalize provider tool calls to canonical `tool_call_id`s (`tc_<turn_seq>_<idx>`). Pre-output-only fallback (`PHASE6_AI_RUNTIME_ARCHITECTURE.md` §3) applies on timeout/`429`/`5xx` before any `assistant_delta`.
5. **Allowlist, Schema & Unmatched-ID Validation:**
   - Reject unknown tool names (including `place_order`) with `TOOL_NOT_ALLOWED`.
   - Reject malformed JSON or unmatched `tool_call_id`s with `VALIDATION_ERROR` / `PROVIDER_PROTOCOL_ERROR`.
   - Validate arguments via Pydantic (`extra="forbid"`).
6. **Fenced Execution & Short Transactions:**
   - Renew lease (`WHERE id = :id AND active_turn_id = :turn_id`). Abort immediately if `rowcount == 0` (`LEASE_LOST`).
   - Execute domain service via `anyio.to_thread.run_sync` in a short DB transaction (never hold a DB transaction across LLM calls).
   - Persist `tool_call` and `tool_result` rows in a fenced transaction verifying `active_turn_id == turn_id`.
7. **Budget Enforcement:** Cap at `ai_max_tool_iterations` (`8`) and `max_tool_calls_per_turn = 12`.
8. **Conditional Lease Release:** In `finally`, clear `active_turn_id` only `WHERE id = :id AND active_turn_id = :turn_id`.

---

## 3. Retry, Idempotency & Partial-Failure Policy

- **Read-only tools:** Safe to retry once on transient DB/timeout error.
- **Mutating tools:**
  - `add_to_cart`: Deterministic `mutation_id` per `(conversation_id, turn_id, tool_call_index)` prevents double-add on retry via `cart_mutations`.
  - `preview_order` / `cancel_order`: Never blindly retried after commit; persisted `tool_result` is passed to any pre-output fallback provider.
- **Tool timeout:** `10s` per tool call; persists `TOOL_TIMEOUT` in `tool_result` so the model never fabricates success.
- **Client disconnect:** Cancel pending LLM stream tasks; any already-committed DB mutation stays consistent and is surfaced on reload.
