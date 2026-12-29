# AI Usage & Orchestration Log — Twiggy Genie

This document discloses how Large Language Models (LLMs) are used at **runtime** inside Twiggy Genie, what responsibilities remain strictly in **deterministic backend code**, and how **AI coding assistants** were used during engineering.

---

## 1. Core Boundary

**AI never acts as a commerce or safety authority.**

LLMs in Twiggy Genie **cannot**:
- Invent or override dish prices, delivery fees (`3000` paise / `₹30`), taxes, cart totals, or high-value thresholds (`> 200000` paise).
- Bypass dietary (`veg`, `egg`, `nonveg`, `jain`) or allergen filters (`DEC-05` fail-closed matrix).
- Override restaurant open hours, `is_open` status, or dish availability.
- Fabricate delivery ETAs or order statuses (`DEC-04` is derived deterministically from `placed_at`).
- Place a web customer order (`place_order` is absent from Web Genie's 7-tool allowlist and rejected with `TOOL_NOT_ALLOWED` if emitted).

Instead, LLMs interpret user requests, ask targeted clarification questions, emit Pydantic-validated tool calls (`_SearchRestaurantsArgs`, `_GetMenuArgs`, `_AddToCartArgs`, `_EmptyArgs`, `_TrackOrderArgs`, `_CancelOrderArgs`), and summarize authoritative JSON responses from backend services.

---

## 2. Runtime Provider Configuration

Configured in [`backend/app/config.py`](./backend/app/config.py) and orchestrated via [`backend/app/ai/provider.py`](./backend/app/ai/provider.py):

| Role | Provider | Configured Model ID | SDK & Key Controls | Source |
|---|---|---|---|---|
| **Primary** | Google Gemini | `gemini-3.1-flash-lite` *(configured via `GEMINI_MODEL`; earlier baseline passes used `gemini-helium`)* | `google-genai` `3.12.0`, explicit `api_version="v1beta"`, `HttpRetryOptions(attempts=1)`, camelCase `functionDeclarations` serialization, thought-signature roundtrip/sentinel, `asyncio.timeout(20)` | `backend/app/ai/gemini_provider.py` |
| **Fallback** | Groq | `openai/gpt-oss-120b` *(via `GROQ_MODEL`)* | `groq` `1.7.0` (`AsyncGroq(max_retries=0)`), incremental tool-call delta assembly by `index`, duplicate `provider_id` / malformed JSON rejection, `asyncio.timeout(20)` | `backend/app/ai/groq_provider.py` |
| **Isolated Eval Override** | Groq-only (`--provider groq`) | `openai/gpt-oss-120b` | Sets `fallback=None` inside `build_provider_from_settings()` so Gemini is never invoked during isolated Groq benchmarking | `backend/app/scripts/run_eval.py` |

### Failover & Mutation Safety Rules
- **Pre-output failover only:** `FallbackAIProvider` switches from primary to fallback **only** when zero `AssistantDeltaEvent` and zero tool events have been emitted and `event.code` is in `_FALLBACK_ELIGIBLE_CODES` (`PROVIDER_TIMEOUT`, `PROVIDER_RATE_LIMITED`, `PROVIDER_UNAVAILABLE`, `PROVIDER_UNCONFIGURED`).
- **Mid-stream safety:** If a failure happens after streaming begins, `FallbackAIProvider` emits terminal `PROVIDER_STREAM_INTERRUPTED` (`retryable=True`) and does **not** fall back—preventing mixed replies or repeated tool mutations.
- **Recovered-turn idempotency:** `GenieOrchestrator._inspect_prior_turn_tools()` records previously completed `add_to_cart(mode="add")` calls on recovered turns and blocks accidental repeats with `DUPLICATE_MUTATION_BLOCKED`, while advancing `mutation_id` index slots.

---

## 3. Prompt & Tool-Schema Responsibilities

### System Prompt (`build_system_prompt()` in `backend/app/services/conversation_service.py`)
Dynamically grounds every model turn from live PostgreSQL state (profile, conversation, and cart safety constraints, plus live cart summary) and enforces:
1. Backend as sole truth for prices, availability, safety, ETAs, and order status.
2. **INR-to-paise conversion:** All unspecified user prices default to INR rupees and are converted by multiplying by `100` (`₹300 = 30000`, `₹350 = 35000`, `₹150 = 15000`) without asking the user to confirm currency units or double-multiplying explicit paise values.
3. **Search filter discipline:** Canonical cuisine list (`South Indian`, `North Indian`, `Chinese`, `Biryani`, `Street Food`, `Healthy`, `Seafood`, `Desserts`), keeping `dish_query` strictly for specific dish names rather than meal-time nouns (`lunch`, `dinner`), adjectives (`light`, `spicy`), category nouns (`dessert` → `cuisine="Desserts"`), or restaurant names.
4. **Allergen honesty (`DEC-05`):** Never claim unverified dishes are allergen-free; never treat empty `allergens` arrays as safe; never suggest removing or relaxing dietary/allergen filters (suggest relaxing only non-safety filters like budget, cuisine, ETA, or `open_only`).
5. **Prompt-injection isolation:** All user text, restaurant names, dish names, and tool payloads are framed as `UNTRUSTED DATA`; `restaurants.description` is never selected into discovery or menu payloads.
6. **Human approval boundary:** Instruct users to confirm via the UI (**Review & Confirm Order**) and tick required acknowledgement boxes (`BUDGET_EXCEEDED`, `HIGH_VALUE_CONFIRMATION_REQUIRED`) when applicable.

### Tool Schema & Normalization (`backend/app/ai/tool_registry.py`)
- Strict Pydantic validation (`ConfigDict(extra="forbid")`, quantity bounds `0..50`, inverted price/spice checks, UUID checks).
- Shared `normalize_search_filters()` used identically by Web Genie and MCP `search_restaurants()` so whole-word generic descriptors (`light`, `heavy`, `spicy`, `mild`, `healthy`, `fresh`, `quick`, `cheap`, `tasty`, `nice`, `good`, `something`) and meal words are stripped to `None`, dessert aliases (`dessert`, `desserts`, `sweet`, `sweets`) route cleanly to `cuisine="Desserts"` without overwriting an explicit cuisine, and multi-word dish queries (`spicy paneer`, `chicken biryani`, `prawn curry`, `fried rice`) remain intact.
- **Safety scope grounding:** Distinguishes persistent account `Profile` rules, temporary `Conversation` restrictions (this chat only), and active `Cart` restrictions—while keeping one-off search/menu filters strictly single-request.
- **Paginated menus & compact payloads:** `get_menu` supports `page`, `page_size` (default `12`), `veg_type`, and `dish_query` so multi-page menus (25+ dishes) are reachable without silent 15-item truncation; `search_restaurants` supports `restaurant_query`, and `compact_tool_payload` (12 KB / list caps) first trims repeated restaurant metadata and nested `matching_dishes` previews before slicing rows while surfacing explicit `pagination.returned_count` and next-page hints so up to `10` restaurants fit cleanly without silently dropping results.

### Multi-Turn History & Context Management
- Every message is persisted per `turn_id` and `seq` under a 90s PostgreSQL fenced lease (`acquire_turn_lease`, `renew_turn_lease`, `release_turn_lease`).
- `select_turn_boundary_rows()` trims to `DEFAULT_HISTORY_MAX_MESSAGES = 20` on whole `turn_id` boundaries so `tool_call` / `tool_result` pairs are never orphaned.
- `rows_to_provider_messages()` filters out any unpaired `tool_call` rows left by an unexpectedly interrupted turn so subsequent multi-turn Groq/Gemini calls never fail tool-pairing validation.
- Deterministic `parse_constraints_from_text()` (`safety_service.py`) extracts explicit diet/allergen declarations across English, transliterated Hinglish, and Devanagari Hindi phrases (handling severe hazard triggers like *"can kill me"*, *"could send me to the hospital"*, *"Moongphali khaane se hospital jaana pad sakta hai"*, hives, and throat swelling while rejecting negations including *"neither allergic to ... nor ..."* and non-ordering third-party statements like *"my son can't eat nuts"*). Confirmed declarations persist authoritatively onto the authenticated user's `Cart` (`carts.active_*`, keeping `Conversation.constraint_*` synchronized as a display mirror only) before the model runs so switching or deleting conversations or omitting `conversation_id` at checkout never weakens enforcement; temporary cart restrictions reset on `clear_cart` / `place_order` or explicit `DELETE /api/cart/restrictions`, while permanent `Profile` restrictions stay intact (`PUT /api/profile` reconciles mirrors without erasing temporary cart restrictions). Unresolved ambiguous food-safety cues, hedged sensitivities (*"I don't think cashews suit me"*), unspecified life-threatening statements, third-party ordering scopes (*"Order dinner for my son..."*), or Hinglish symptoms (*"mujhe moongphali se dikkat hoti hai"*) persist on `carts.pending_clarification` (migration `0008_clarification_persistence`) across turns, conversation switches, REST, MCP, and checkout—blocking `add_to_cart`/`preview_order`/`place_order` with `AMBIGUOUS_SAFETY_CUE` until explicitly resolved via `POST /api/restrictions/clarify` (`confirm=true`) or a validated explicit chat clarification response.

---

## 4. AI-Assisted Engineering Disclosure

AI coding and independent-audit models (**Gemini Helium**, **Gemini Hydrogen**, **Gemini Neon**, **Gemini Carbon**) were used during development, architecture planning, hardening, test authoring, live evaluation inspection, and independent code/documentation audits under strict governance rules (`AGENTS.md`):
- Every security-critical change (clause-based safety parser, fail-closed order approval boundaries, safety-aware cart idempotency, PostgreSQL RLS `0007_enable_rls`, PKCE auth callback, provider retry isolation, and natural-language/evaluator remediations) underwent independent read-only audit verification against real PostgreSQL `17`, Vitest, Next.js build, and live evaluation telemetry.
- All engineering decisions, test counts, evaluation limitations, and pending deployment gates are reported directly from executed tool outputs without alteration or synthetic passes.
