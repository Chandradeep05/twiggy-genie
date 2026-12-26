# Twiggy Genie — Phase 6: Conversation Data Model

**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`  
**Target Migration:** `0005_phase6_conversations.py` (`down_revision = "0004_phase4_retention"`)

---

## 1. Proposed Tables

### A. `conversations`
- `id`: `UUID` PK.
- `user_id`: `UUID` FK → `users.id` (`ON DELETE CASCADE`), `NOT NULL`.
- `title`: `String(120)`, nullable.
- `active_turn_id`: `UUID`, nullable (**fencing token** for the active orchestration worker).
- `active_turn_expires_at`: `DateTime(timezone=True)`, nullable (renewable lease deadline; `NULL` when idle).
- `created_at`, `updated_at`: `DateTime(timezone=True)`, `server_default=now()`.
- **Index:** `ix_conversations_user_updated (user_id, updated_at DESC)`.

### B. `conversation_messages`
- `id`: `UUID` PK.
- `conversation_id`: `UUID` FK → `conversations.id` (`ON DELETE CASCADE`), `NOT NULL`.
- `turn_id`: `UUID`, `NOT NULL` (groups `user`, `tool_call`, `tool_result`, and `assistant` rows for one turn).
- `client_turn_id`: `String(128)`, nullable (client-supplied idempotency key for `POST /api/conversations/{id}/messages`).
- `client_turn_hash`: `String(64)`, nullable (SHA-256 hex digest of normalized `content.strip()`, set on `role='user'` rows).
- `seq`: `Integer`, `NOT NULL` (strict per-conversation monotonic sequence).
- `role`: `String(24)`, `NOT NULL`, `CHECK (role IN ('user', 'assistant', 'tool_call', 'tool_result'))`.
- `content`: `Text`, nullable (user/assistant text; never stores raw bearer tokens).
- `tool_name`: `String(64)`, nullable.
- `tool_call_id`: `String(128)`, nullable (canonical normalized tool-call identifier).
- `tool_payload`: `JSONB`, nullable (validated args for `tool_call`, sanitized JSON result/error for `tool_result`).
- `provider`: `String(32)`, nullable (`"gemini"` | `"groq"`).
- `model`: `String(128)`, nullable.
- `created_at`: `DateTime(timezone=True)`, `server_default=now()`.
- **Constraints & Indexes:**
  - `uq_conv_messages_seq (conversation_id, seq)`
  - `uq_conv_messages_client_turn (conversation_id, client_turn_id)` *(partial unique index `WHERE client_turn_id IS NOT NULL AND role = 'user'`)*

---

## 2. Fenced Renewable Turn Lease & Concurrency Control

1. **Atomic Lease Acquisition (Short Transaction):**
   - Lock conversation row: `SELECT ... FROM conversations WHERE id = :id AND user_id = :uid FOR UPDATE`. (`404` if absent).
   - Check `client_turn_id` idempotency (see §3).
   - If `active_turn_id IS NOT NULL AND active_turn_expires_at > now()`: commit/release lock and return **`409 CONVERSATION_BUSY`**.
   - If `active_turn_id IS NULL` OR `active_turn_expires_at <= now()` (prior worker crashed/stalled): set `active_turn_id = :new_turn_id`, `active_turn_expires_at = now() + interval '90 seconds'`, persist the `user` message, and **commit immediately** so the DB row lock is never held across LLM HTTP calls.
2. **Lease Renewal During Long Turns:**
   - Before each provider call and after each tool execution, renew the lease conditionally:
     ```sql
     UPDATE conversations
     SET active_turn_expires_at = now() + interval '60 seconds', updated_at = now()
     WHERE id = :id AND active_turn_id = :turn_id;
     ```
   - If `rowcount == 0`, this worker was superseded (`LEASE_LOST`) and **must abort immediately** without emitting `message_completed` or writing further messages.
3. **Fenced Turn-Owned Writes & Lease Release:**
   - Every `tool_call`, `tool_result`, and `assistant` insert runs in a short transaction that locks `conversations` (`FOR UPDATE`), verifies `conversation.active_turn_id == turn_id`, allocates `seq = MAX(seq) + 1`, inserts the row, and commits. If `active_turn_id != turn_id`, roll back and abort (`LEASE_LOST`).
   - Conditional lease release in `finally`:
     ```sql
     UPDATE conversations
     SET active_turn_id = NULL, active_turn_expires_at = NULL, updated_at = now()
     WHERE id = :id AND active_turn_id = :turn_id;
     ```
   - A stale worker can **never** clear a newer worker's `active_turn_id`. If an external provider call finishes after lease loss, its output is discarded safely (committed commerce mutations remain authoritative in PostgreSQL `carts`/`orders`).

---

## 3. Atomic `client_turn_id` Idempotency Semantics

1. Look up existing `role = 'user'` row by `(conversation_id, client_turn_id)`:
   - **In-flight match** (`existing.turn_id == conversation.active_turn_id` and `active_turn_expires_at > now()`): return **`409 CONVERSATION_BUSY`**.
   - **Different content** (`existing.client_turn_hash != sha256(normalized_content)`): return **`409 IDEMPOTENCY_CONFLICT`**.
   - **Completed match with identical hash** (an `assistant` row exists for `existing.turn_id`): replay the stored `assistant` message / terminal SSE summary without re-invoking any LLM or tool.
   - **Abandoned match** (no `assistant` row and `active_turn_id != existing.turn_id` or expired): treat as recoverable interrupted turn — acquire new fenced lease and continue/re-run safely without duplicating already-committed `cart_mutations` (which remain protected by `mutation_id`).
2. Concurrent identical `client_turn_id` inserts are serialized by `SELECT ... FOR UPDATE` on `conversations` and backed by `uq_conv_messages_client_turn`.

---

## 4. Turn-Boundary Context Windowing

- **Trimming unit:** Complete `turn_id` groups ordered by `MIN(seq)`.
- **Selection rule:** Select the most recent complete turns whose combined message count is `<= 20`. Never slice inside a `turn_id` and never separate a `tool_call` from its `tool_result`.
- **Single oversized turn:** If the most recent single turn alone exceeds 20 rows (e.g., 1 user + 8 tool calls + 8 tool results + 1 assistant = 18 rows, or up to 26 rows), include that **entire** turn intact so provider call/result pairing remains valid, and omit all older turns.
- **Authoritative grounding:** Prepend a freshly queried system snapshot of `profile` (`diet`, `allergens`, `city`, `default_budget_paise`) and `view_cart(db, user_id)` so external cart/order changes always override chat memory.

---

## 5. Persistence & Retention

- **Persisted:** `user`, `tool_call`, `tool_result`, `assistant` rows, `provider`, `model`, `client_turn_hash`.
- **Ephemeral (NOT persisted):** Streaming `assistant_delta` chunks, `status` events, SSE pings, bearer tokens, secrets.
- **Deletion:** `DELETE /api/conversations/{id}` cascades only to `conversation_messages`; never touches `carts`, `confirmations`, or `orders` (`DEC-14`).
