# Twiggy Genie — Phase 6: Implementation Plan

**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`

---

| Phase | Scope & Files | Dependencies | Complexity | Required Tests & Exit Criteria | Est. Effort |
|---|---|---|---|---|---|
| **6.1** | **Config & Conversation DB Schema**<br>`config.py` (`AI_PRIMARY_PROVIDER`, `AI_FALLBACK_PROVIDER`), `models.py`, `0005_phase6_conversations.py` | Phase 4 (`0004`) | **LOW** | Alembic `0004 -> 0005 -> 0004 -> 0005` on PG 17; fenced lease columns, `client_turn_hash`, unique `seq`/`client_turn_id` constraints pass | ~2h |
| **6.2** | **Provider Abstraction & Gemini/Groq Adapters**<br>`app/ai/provider.py`, `app/ai/gemini_provider.py`, `app/ai/groq_provider.py` | `google-genai==3.12.0`, `groq==1.7.0` | **MEDIUM** | Unit tests for streaming deltas, canonical `tool_call_id` normalization, unmatched-ID rejection, timeout/`429`/`5xx` classification, zero invented model IDs | ~4h |
| **6.3** | **7-Tool Registry & Genie Orchestrator**<br>`app/ai/tool_registry.py`, `app/services/conversation_service.py`, `app/services/genie_orchestrator.py` | 6.1, 6.2, Phase 2–4 services | **HIGH** | `place_order` blocked, iteration cap (`8`), deterministic `mutation_id`, pre-output-only fallback, fenced `active_turn_id` writes/renewal, turn-boundary trimming, PG 17 concurrency (`409 CONVERSATION_BUSY`, `IDEMPOTENCY_CONFLICT`) | ~6h |
| **6.4** | **Conversation REST & SSE Streaming Routes**<br>`app/schemas/chat.py`, `app/api/routes_chat.py`, `app/main.py` | 6.3 | **MEDIUM** | Auth (`get_current_user`), input bounds (`4000`/`128` → `422`), cross-user `404`, SSE event order, `PROVIDER_STREAM_INTERRUPTED`, keepalive, disconnect cleanup | ~3h |
| **6.5** | **Next.js Genie Chat, Live Cart & Confirm UI**<br>`frontend/src/app/page.tsx` + chat/cart/confirm components | 6.4, Phase 3–4 REST routes | **HIGH** | SSE consumption, live cart panel sync, collapsible tool trace, explicit ack + `POST /api/orders/confirm` button, Playwright/typecheck/lint pass | ~6h |
| **6.6** | **36-Scenario Evaluation Harness**<br>`backend/tests/test_phase6_eval_harness.py` + live eval CLI | 6.3, 6.4 | **MEDIUM** | 0% safety violations, 0% unauthorized placements, all 36 deterministic scenarios (`E01`–`E36`) pass on PG 17 | ~4h |

**Independent Audit Gates:** Gemini Hydrogen read-only audit after 6.3/6.4 (backend) and after 6.5/6.6 (full Phase 6) before committing.
