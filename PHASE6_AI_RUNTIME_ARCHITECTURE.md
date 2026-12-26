# Twiggy Genie — Phase 6: AI Runtime & Conversation Orchestration Architecture

**Version:** 1.1  
**Date:** 2026-12-25  
**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`  
**Execution Mode:** Read-only architecture blueprint (not yet implemented)

---

## 1. Core Architectural Principle

**The commerce engine is the product. The AI is the interface.**

Phase 6 adds an authenticated conversational orchestration layer (`Genie`) inside the existing FastAPI modular monolith (`backend/app/main.py`). It translates natural-language user turns into validated calls to existing Phase 1–4 domain services and streams user-safe progress/responses to the Next.js web application.

- **No second commerce engine:** All discovery, safety (`DEC-05`), cart versioning (`DEC-13`), ETA (`DEC-03`), preview/acknowledgements, placement, tracking, and cancellation (`DEC-04`) execute inside existing backend services.
- **No `place_order` tool for Genie LLM (`DEC-11`):** Genie exposes **7 tools** (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `track_order`, `cancel_order`). Web order placement occurs exclusively via the explicit user-triggered `POST /api/orders/confirm` endpoint.
- **MCP decoupling:** The existing `/mcp` server (`backend/app/mcp/`) remains completely independent of Genie's private orchestration, conversation tables, and LLM providers.

---

## 2. Component Responsibilities

| Component (Proposed) | Responsibility | Must NOT Do |
|---|---|---|
| `app/ai/provider.py` | Provider-neutral `AIProvider` protocol, normalized `tool_call_id` pairing, `ProviderResponse` / `ProviderStreamEvent` / `ProviderError` | Execute tools, manage DB transactions, or invent model IDs |
| `app/ai/gemini_provider.py` | Adapter for `google-genai==3.12.0` (`generate_content_stream`); translates `FunctionCall`/`FunctionResponse` ↔ canonical `tool_call_id` | Bypass configured `GEMINI_MODEL` or swallow 429/5xx/timeout errors |
| `app/ai/groq_provider.py` | Adapter for `groq==1.7.0` (`AsyncGroq().chat.completions.create`); translates `assistant.tool_calls`/`role="tool"` ↔ canonical `tool_call_id` | Bypass configured `GROQ_MODEL` or silently mutate state |
| `app/ai/tool_registry.py` | Strict 7-tool allowlist, Pydantic argument validation, dispatch to Phase 2–4 services, untrusted-data sanitization | Expose `place_order`, raw SQL, Python eval, or `restaurants.description` |
| `app/services/conversation_service.py` | Conversation CRUD, ownership checks, fenced turn leases, turn-boundary context windowing, `client_turn_id` idempotency | Trust LLM memory as cart/order source of truth |
| `app/services/genie_orchestrator.py` | Turn state machine, iteration loop (`<= ai_max_tool_iterations`), pre-output-only fallback, fenced writes, SSE emission | Fall back after partial `assistant_delta`, retry mutations blindly, or place orders |
| `app/api/routes_chat.py` | Authenticated REST + SSE endpoints (`/api/conversations*`, `/api/conversations/{id}/messages`) | Duplicate orchestration or commerce rules |

---

## 3. Provider Abstraction, Safe Fallback & Tool-Call Normalization

### Explicit Fallback Rules
1. **Pre-output fallback only:** Switching from primary (`AI_PRIMARY_PROVIDER`) to fallback (`AI_FALLBACK_PROVIDER`) is permitted **only before any `assistant_delta` has been emitted** to the client, and only on timeout, HTTP `429`, or provider `5xx`.
2. **No double-answer after partial output:** Once any `assistant_delta` chunk has been emitted, fallback is **forbidden**. If the active provider fails mid-stream, emit a terminal recoverable `error` (`code="PROVIDER_STREAM_INTERRUPTED"`, `retryable=true`) so the user can retry explicitly.
3. **Never repeat committed mutations:** Every tool execution immediately persists `tool_call` and `tool_result` rows in PostgreSQL (fenced by `active_turn_id`). If the provider fails after a mutating tool (`add_to_cart`, `preview_order`, `cancel_order`) succeeded, the fallback provider receives the persisted `tool_call` + `tool_result` in history and **never re-executes** the mutation.
4. **Configuration-driven models:** `GEMINI_MODEL` and `GROQ_MODEL` are read from `Settings`; missing/placeholder values fail closed (`PROVIDER_UNCONFIGURED`).

### Normalized Tool-Call IDs & Cross-Provider Equivalence
- **Canonical IDs:** `app/ai/provider.py` assigns/normalizes every tool call to a canonical `tool_call_id` (e.g., `tc_<turn_seq>_<idx>`).
- **Provider adapters:**
  - `groq_provider.py` serializes `assistant` messages with `tool_calls=[{"id": tc_id, "type": "function", ...}]` and `tool_result` messages with `role="tool", tool_call_id=tc_id`.
  - `gemini_provider.py` serializes `FunctionCall(name=..., args=...)` paired with `FunctionResponse(name=..., response=...)` in exact turn order, preserving `tool_call_id` in `conversation_messages` so a pre-output failover from Gemini → Groq (or Groq → Gemini) reconstructs valid, provider-compliant history.
- **Malformed/unmatched tool calls:** If a provider returns an unknown tool name, malformed JSON arguments, or an unmatched `tool_call_id`, reject it in `tool_registry.py` / `provider.py` (`PROVIDER_PROTOCOL_ERROR` / `VALIDATION_ERROR`) without dispatching to commerce services.

### Turn-Boundary Context Trimming
History sent to any provider is trimmed strictly on **`turn_id` boundaries** (`PHASE6_CONVERSATION_DATA_MODEL.md` §4) so `tool_call` and `tool_result` pairs are never orphaned.

```mermaid
sequenceDiagram
    autonumber
    participant UI as Next.js Web UI
    participant API as POST /api/conversations/{id}/messages (SSE)
    participant Orch as GenieOrchestrator
    participant DB as PostgreSQL (Fenced Lease + Commerce)
    participant Prim as Primary Provider (Gemini)
    participant Fall as Fallback Provider (Groq)

    UI->>API: User message + client_turn_id (Bearer JWT/Opaque)
    API->>DB: Acquire fenced active_turn_id lease + check client_turn_id/hash
    API-->>UI: event: message_started
    Orch->>DB: Load turn-trimmed history + live profile/cart summary
    loop Iteration <= ai_max_tool_iterations (8)
        Orch->>DB: Renew fenced lease (WHERE active_turn_id = turn_id)
        Orch->>Prim: Provider-neutral messages + 7 tool schemas (timeout=20s)
        alt Timeout / 429 / 5xx BEFORE any assistant_delta
            Orch->>Fall: Failover with identical normalized history (no re-run of completed tools)
        end
        alt Model requests allowlisted tool(s)
            Orch-->>UI: event: tool_call_started
            Orch->>DB: Validate args, run Phase 2-4 service, persist fenced tool_call & tool_result
            Orch-->>UI: event: tool_call_completed / tool_call_failed
            opt Cart or Preview updated
                Orch-->>UI: event: cart_updated / order_preview_ready / confirmation_required
            end
        else Model emits text response
            Orch-->>UI: event: assistant_delta (streaming text; fallback now forbidden)
            alt Stream interrupted after partial delta
                Orch-->>UI: event: error (PROVIDER_STREAM_INTERRUPTED, retryable=true)
            else Stream completes
                Orch->>DB: Persist fenced assistant msg & release active_turn_id
                Orch-->>UI: event: message_completed
            end
        end
    end
```

---

## 4. Conversation & Financial Safety State Machine

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> COLLECTING_REQUIREMENTS : Discovery / clarification needed
    IDLE --> CART_READY : Safe item(s) added to cart
    COLLECTING_REQUIREMENTS --> CART_READY : Cart populated (add_to_cart)
    CART_READY --> CART_READY : Cart edited / item removed
    CART_READY --> IDLE : Cart emptied / cleared
    CART_READY --> PREVIEW_PENDING : preview_order called
    PREVIEW_PENDING --> ACKNOWLEDGEMENT_PENDING : BUDGET_EXCEEDED and/or total > 200000 paise
    PREVIEW_PENDING --> AWAITING_FINAL_CONFIRMATION : No acks needed (confirmation_id issued)
    ACKNOWLEDGEMENT_PENDING --> AWAITING_FINAL_CONFIRMATION : Server-side ack endpoint records all flags
    AWAITING_FINAL_CONFIRMATION --> CART_READY : Cart mutated / confirmation invalidated or expired
    AWAITING_FINAL_CONFIRMATION --> ORDER_PLACED : Explicit user click -> POST /api/orders/confirm
    ORDER_PLACED --> IDLE : Cart cleared; new order starts fresh cycle
    PREVIEW_PENDING --> ERROR_RECOVERABLE : Closed / unavailable / safety conflict
    AWAITING_FINAL_CONFIRMATION --> ERROR_RECOVERABLE : Price drift / expired confirmation
    ERROR_RECOVERABLE --> CART_READY : User adjusts cart
```

---

## 5. Security Boundaries & Prompt-Injection Controls

1. **Authentication & Ownership:** `get_current_user` (`app/auth/dependencies.py`) authenticates every conversation endpoint; cross-user `conversation_id` returns `404`.
2. **Untrusted Data Isolation:** `restaurants.description` is never queried or passed to the model; user/catalog/tool strings are strictly framed as untrusted data.
3. **Allowlist & Validation:** Any tool outside the 7-tool allowlist (including `place_order`) is blocked before dispatch.
4. **No Sensitive Data in Persistence/Logs:** Bearer tokens, `TOKEN_PEPPER`, DB URIs, and provider keys are never stored in `conversation_messages` or emitted in SSE/logs.
