# Twiggy Genie — Phase 6: Architecture Decisions (`PHASE6_DECISIONS.md`)

**Date:** 2026-12-25  
**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`

---

## 1. Existing Founder-Approved Decisions Preserved

| ID | Decision | Status | Source |
|---|---|---|---|
| `DEC-11` | Genie LLM receives **7 tools** (`place_order` excluded); web placement exclusively via `POST /api/orders/confirm` | `APPROVED` | `DECISIONS.md` |
| `DEC-05` | Fail-closed diet & allergen safety in backend services across all flows | `APPROVED` | `DECISIONS.md` |
| `DEC-07` | Real isolated PostgreSQL 17 tests for all DB locking & concurrency | `APPROVED` | `DECISIONS.md` |
| `DEC-08` | Always-on modular monolith hosting (no Redis/brokers/microservices) | `APPROVED` | `DECISIONS.md` |

---

## 2. Proposed Phase 6 Decisions (Requiring Founder Approval Before Implementation)

| ID | Area | Proposed Decision | Alternatives Considered | Rationale | Status |
|---|---|---|---|---|---|
| `P6-DEC-01` | Streaming Transport | Use **HTTP `POST` returning `text/event-stream` (SSE)** for `POST /api/conversations/{id}/messages` | WebSockets (bidirectional complexity, proxy issues); non-streaming `POST` (poor UX) | Fits FastAPI natively, supports `Authorization: Bearer` headers cleanly (unlike browser `EventSource` GET), works with Render HTTP/2 | `PROPOSED` |
| `P6-DEC-02` | Tool Execution Path | Genie calls **in-process Python domain services** directly (`catalog_service`, `cart_service`, `order_service`) via `tool_registry.py` | Loopback HTTP calls to `/mcp` | Eliminates HTTP serialization/loopback overhead while guaranteeing identical business logic and DB transactions | `PROPOSED` |
| `P6-DEC-03` | Fenced Renewable Turn Lease | Use a DB-backed `active_turn_id` fencing token + `active_turn_expires_at` (`90s` initial, `+60s` renewal per step, `WHERE active_turn_id = :turn_id` on every write/clear), returning `409 CONVERSATION_BUSY` on overlap | Static non-renewable `60s` timeout; Redis distributed lock | Avoids Redis while preventing slow healthy turns from expiring mid-execution and preventing stale workers from overwriting or clearing newer turns | `PROPOSED` |
| `P6-DEC-04` | Turn-Boundary Context Window | Trim history strictly on complete **`turn_id` boundaries** (`<= 20` msgs, keeping a single oversized turn intact) + freshly queried live profile & cart summary | Fixed `LIMIT 20` row slice; unlimited replay; vector DB RAG | Prevents orphaned `tool_result` rows (HTTP 400 from Gemini/Groq) and prevents stale chat cart memory | `PROPOSED` |
| `P6-DEC-05` | Runtime Model IDs | Require explicit `GEMINI_MODEL` & `GROQ_MODEL` env vars (fail-closed `PROVIDER_UNCONFIGURED` if missing or placeholder) | Hardcoding model strings in Python | Prevents silent breakage from deprecated model names (`AGENTS.md` evidence-first rule) | `PROPOSED` |
| `P6-DEC-06` | Provider Order Configuration | Add `AI_PRIMARY_PROVIDER` (`"gemini"`) and `AI_FALLBACK_PROVIDER` (`"groq"`) in `Settings`; allow fallback **only before** any `assistant_delta` is emitted | Hardcoded Gemini → Groq order; mid-stream provider switching | Enables env-var provider swap and guarantees users never receive stitched double-answers after partial output | `PROPOSED` |
| `P6-DEC-07` | Chat Input Bounds | Enforce `content` max **4,000 characters** and `client_turn_id` max **128 characters** (`422 VALIDATION_ERROR` before lease/LLM) | Unbounded text | Protects token budgets and prevents oversized prompt DoS | `PROPOSED` |
