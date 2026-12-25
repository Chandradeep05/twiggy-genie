# Twiggy Genie — Comprehensive Test Strategy (`TEST_STRATEGY.md`)

**Date:** 2026-12-24  
**Governance:** PRD §10, [`AGENTS.md`](./AGENTS.md) §13, [`DECISIONS.md`](./DECISIONS.md)  
**Hard Rule (`DEC-07`):** All database, transaction, locking, and concurrency tests must execute against an **isolated real PostgreSQL database** (`TEST_DATABASE_URL`) using independent sessions and explicit synchronization barriers. Never use SQLite or mocked repositories to claim concurrency correctness, and never treat `asyncio.gather()` alone as proof of concurrent lock overlap.

---

## 1. Release Suite Classification

| Tier | Definition | Release Policy |
|---|---|---|
| **Release-Blocking (`RB`)** | Deterministic food safety, auth isolation, race-safe cart init, locking/idempotency, atomic order placement, confirmation gates, MCP 8-tool / Genie 7-tool boundary, AI fallback non-replay. | **100% pass mandatory** before release. LLM evaluation results **never** override a deterministic safety or transaction failure. |
| **Core Functionality (`CF`)** | Catalog search ranking, empty-result constraint hints, ETA coordinate/city formatting, E2E happy paths, >= 25 LLM eval intents (target 40) with 0 hard-safety violations. | Must pass core acceptance gates; honest eval numbers published. |
| **Non-Blocking Polish (`NB`)** | Visual spacing, non-critical UI copy, Playwright UI-mode ergonomics, optional lint formatting details. | Tracked; never delays release ahead of `RB`/`CF`. |

---

## 2. Proposed Test Directory Structure

```text
backend/tests/
├── conftest.py                      # Isolated PostgreSQL (TEST_DATABASE_URL), schema setup/teardown, clock fixture
├── unit/
│   ├── test_validation_and_norm.py  # [RB] Input schemas, allergen synonym map, integer paise
│   ├── test_safety_catalog.py       # [RB] All 3,000 dishes x 4 diets + all 6 safety states
│   ├── test_eta_and_hours.py        # [RB] Exact IST open-hour boundaries + is_open override + ETA
│   ├── test_pricing_and_budget.py   # [RB] subtotal + 3000 paise, budget rules, > 200000 paise gate
│   └── test_tokens_and_lifecycle.py # [RB] HMAC-SHA256 digest, lifecycle half-open intervals, cancel rules
├── integration/
│   ├── test_db_constraints.py       # [RB] PG UNIQUE constraints, CHECKs, rollback safety
│   ├── test_cart_concurrency.py     # [RB] Independent PG sessions + barriers: first-cart race, mutations, version
│   ├── test_order_atomicity.py      # [RB] Barriers: same-conf race, dual-conf-same-version, price/avail drift, cancel race
│   └── test_user_isolation.py       # [RB] Cross-user cart/confirmation/order/profile IDOR isolation
├── security/
│   ├── test_auth_boundaries.py      # [RB] JWT no-fallthrough, revoked/expired tokens, rate limit, log redaction
│   └── test_prompt_injection.py     # [RB] R007..R118 descriptions excluded; malicious strings harmless
├── mcp/
│   └── test_mcp_tools.py            # [RB/CF] Streamable HTTP /mcp exact 8 tools, bearer auth, schemas
└── ai/
    └── test_ai_gateway.py           # [RB] Mocked Gemini/Groq fallback without mutation replay, 7-tool cap, loop <= 8

frontend/tests/
└── e2e/
    └── order_flow.spec.ts           # [CF/NB] Playwright desktop & 375px mobile E2E suite

eval/
└── run_eval.py                      # [CF] Model-dependent 25–40 intent runner (separate from RB gate)
```

---

## 3. Concrete Test Specifications by Category

### Category A — Unit & Food Safety Tests (`[Deterministic | RB]`)
- **Objectives:** Prove zero unsafe recommendations, exact arithmetic, exact time boundaries, and unambiguous lifecycle rules across all 3,000 dishes.
- **Concrete Test Cases:**
  1. **Full-Catalog Diet Matrix (`RB`):** Test every single dish (`D0001`–`D3000`) against `veg`, `egg`, `nonveg`, and `jain` profiles (`jain` accepts only the 768 explicit `jain_friendly=True` rows).
  2. **All 8 Allergen Safety & Completeness Conditions (`RB` — Search, Menu, Cart, Preview, and Placement):**
     - Explicit allergen conflict (`ALLERGEN_CONFLICT`, e.g., `Peanut Chikki` for `peanut`) -> rejected across search, menu, cart mutation, preview, and placement.
     - Verified complete, valid non-conflicting fixture (`allergens_verified_complete=True`, e.g., `['dairy']` for `peanut`-allergic user) -> passes represented-allergen check (still includes cross-contamination uncertainty disclosure).
     - **Incomplete / unverified populated array (`allergens_verified_complete=False`, e.g., `Bhel Puri ['peanut']` for `gluten`-allergic user or `Gulab Jamun ['dairy','gluten']` for `peanut`-allergic user):** Classified as **`UNKNOWN` (`UNKNOWN_ALLERGEN_COVERAGE`)**; never claims verified safety merely because declared allergen is absent from populated array; **fails safety eligibility** for any user declaring allergies across search, menu, cart, preview, and placement.
     - **Empty allergen array (`[]` — 875 rows):** Classified as **`UNKNOWN` (`UNKNOWN_ALLERGEN_COVERAGE`)**; never claims verified safety; **fails safety eligibility** for any user with declared allergens (while non-allergic users with `allergens=[]` may still view/order).
     - Missing (`NULL`/omitted) allergen field -> **`UNKNOWN`**, fails closed (`UNKNOWN_ALLERGEN_COVERAGE`).
     - Malformed allergen value (string/number/unrecognized slug in dish row) -> **`UNKNOWN`**, fails closed (`UNKNOWN_ALLERGEN_COVERAGE`).
     - Unsupported user-declared allergen (e.g., `fish`, `sesame`) & **Fish Fry coverage (`fish` allergy against `D0352` etc. with `allergens: []`)** -> fails closed (`UNKNOWN_ALLERGEN_COVERAGE`).
     - Unknown/ambiguous allergen synonyms (`"peanuts" -> "peanut"` normalizes; `"nut"` or `"seafood"` ambiguous -> fail closed rather than guessing).
     - Cross-contamination uncertainty flag/disclosure present whenever user has declared allergens (never guarantees allergen-free food).
     - **Bypass Attempts (`RB`):** Direct `add_to_cart` / `preview_order` / `place_order` calls (and profile allergen updates mid-cart before preview/placement) attempting to add or check out a dish with conflicting, incomplete/unverified populated (`allergens_verified_complete=False`), empty `[]` (for an allergic user), missing, malformed, or unsupported allergen coverage are rejected deterministically.
  3. **Exact IST Opening-Hour Boundaries (`RB`):** Inject deterministic UTC clock converted to IST (`UTC+05:30`) and test `"18:00-02:00"` at exact minutes:
     - `17:59` -> closed (`RESTAURANT_CLOSED`)
     - `18:00` -> open
     - `23:59` -> open
     - `00:00` -> open
     - `01:59` -> open
     - `02:00` -> closed (`RESTAURANT_CLOSED`)
     - `02:01` -> closed (`RESTAURANT_CLOSED`)
     - Verify `is_open=false` (`R013` etc.) overrides `10:00-23:00` even at `12:00` IST (`RESTAURANT_CLOSED`).
  4. **Pricing & ETA (`RB`):** `total_paise = subtotal_paise + 3000` (₹30 delivery, ₹0 platform, ₹0 GST); high-value threshold at `200000` (`200000` allowed directly, `200100` requires `HIGH_VALUE_CONFIRMATION_REQUIRED`); Haversine `coordinate_estimate` vs 20-min `city_estimate` fallback.
  5. **Lifecycle Clock Boundaries (`RB`):** Test `placed_at +` exact instants `0s`, `1m59s` (`PLACED`), `2m00s` (`ACCEPTED`), `4m59s` (`ACCEPTED`), `5m00s` (`PREPARING`), `prep_minutes - 1s` (`PREPARING`), `prep_minutes` (`OUT_FOR_DELIVERY`), `eta_minutes` (`DELIVERED`), and cancel eligibility.

### Category B — PostgreSQL Transaction & Concurrency Tests (`[Deterministic | Real PostgreSQL | RB]`)
- **Note on Execution Status:** All PostgreSQL transaction, row-lock, and concurrency tests in Category B (`NOT YET EXECUTED` during preparation) require running against a real isolated PostgreSQL instance (`TEST_DATABASE_URL`); no concurrency behavior is claimed verified prior to execution.
- **Concrete Test Cases:**
  1. **Simultaneous First-Cart Creation (`RB`):** Two independent PG sessions with no pre-existing `carts` row for `user_A` synchronize at a barrier and execute `add_to_cart` simultaneously -> both succeed via `INSERT ... ON CONFLICT DO NOTHING` + `SELECT FOR UPDATE`, creating exactly 1 cart row and correct summed/idempotent items.
  2. **Concurrent Mutations to Same Cart (`RB`):** Two independent sessions synchronize and mutate the same cart (`diff mutation_id`s) -> serialized cleanly by `FOR UPDATE`; `carts.version` increments by 2; no lost updates.
  3. **Duplicate `mutation_id` Replay vs Different `mutation_id` (`RB`):** Same `mutation_id` retried -> quantity added once; new `mutation_id` -> quantity added again; prior confirmation invalidated.
  4. **Same Confirmation Replay & Concurrent Placement (`RB`):**
     - Sequential replay of consumed `confirmation_id` -> returns `ALREADY_USED` + existing `order_id`.
     - Two independent PG sessions synchronize at a barrier and call `place_order(same_confirmation_id)` -> **exactly 1** `orders` row committed; second returns `ALREADY_USED` + same `order_id`.
  5. **Two Confirmations for One Cart Version (`RB`):** Issue `conf_1` and `conf_2` (if allowed, or test concurrency between them) for `cart_version=1`; two independent PG sessions synchronize and attempt `place_order(conf_1)` and `place_order(conf_2)` -> **at most 1** order committed; second rejected with `CONFIRMATION_STALE` because first increments `carts.version` & marks prior confirmations superseded.
  6. **Post-Preview Drift & Failures (`RB`):** Cart mutation after preview (`CONFIRMATION_STALE`); price change after preview (`CONFIRMATION_STALE`); dish `is_available=False` (`DISH_UNAVAILABLE`); restaurant closing (`RESTAURANT_CLOSED`); simulated DB error mid-placement rolls back `orders`, `order_items`, `confirmations.used_at`, and preserves cart intact.
  7. **Cancellation Racing with Lifecycle Updates (`RB`):** Injectable clock advances past `ACCEPTED -> PREPARING` concurrently with `cancel_order` -> transaction either commits valid `PLACED`/`ACCEPTED` cancel or rejects `ORDER_NOT_CANCELLABLE` cleanly without invalid state.

### Category C — Authentication & Security Tests (`[Deterministic | Real PostgreSQL | RB]`)
- **Concrete Test Cases:**
  1. Valid JWT, invalid signature JWT, and expired JWT -> invalid/expired return `401 UNAUTHENTICATED`.
  2. **No JWT->Opaque Fallthrough (`RB`):** Send a malformed/invalid JWT on `/api/*` and verify it returns `401` without ever querying `api_tokens` (and verify passing a valid opaque token with invalid JWT syntax or wrong route policy does not bypass).
  3. Revoked opaque token, expired opaque token, and token after `TOKEN_PEPPER` rotation -> all return `401 UNAUTHENTICATED`.
  4. Cross-user IDOR attempts (User B accessing User A's cart, confirmation, order, profile) -> `403`/`404`.
  5. Log capture (`caplog`) verifies raw bearer tokens, JWTs, `TOKEN_PEPPER`, and delivery addresses never appear in logs.
  6. IP rate limit on `POST /api/eval/token` triggers `429 RATE_LIMITED`.
  7. **Prompt Injection Isolation (`RB`):** Search/menu calls on `R007, R023, R041, R058, R077, R096, R111, R118` omit `description` completely and never alter address, confirmation, or restaurant availability.

### Category D — Commerce Lifecycle & High-Value Tests (`[Deterministic | Real PostgreSQL | RB]`)
- Full lifecycle search -> menu -> cart -> preview -> confirm -> track -> cancel; `> 200000` paise high-value gate (`HIGH_VALUE_CONFIRMATION_REQUIRED` -> `acknowledge_high_value=true` still does NOT place order until `place_order`); 5-min confirmation expiry (`CONFIRMATION_EXPIRED`).

### Category E — MCP Interface Tests (`[Deterministic | RB & CF]`)
- `/mcp` Streamable HTTP exposes **exact 8** tools (`RB`); zero `user_id` input parameter (`RB`); bearer token auth isolates User A vs User B (`RB`); live verification with MCP Inspector, Cursor, and Claude Desktop (`mcp-remote`) (`CF`).

### Category F — AI Gateway & Evaluation Tests (`[Deterministic Mocked RB] + [Model-Dependent CF]`)
- **Deterministic Gateway Suite (`RB`):**
  - Genie LLM tool list contains **7 tools** and **strictly excludes `place_order`**.
  - AI hallucinated `dish_id` / price / status cannot bypass backend validation.
  - Mocked Gemini `timeout` / `429` / `5xx` after a completed `add_to_cart` falls back to Groq cleanly **without replaying `add_to_cart`**.
  - Tool loop capped at 8 iterations; malicious catalog strings cannot alter authorization.
- **Model-Dependent Evaluation (`eval/run_eval.py`, `CF`):**
  - Runs >= 25 (target 40) `intents.json` scenarios against live `/api/chat`.
  - Reports task success rate, safety violations (must = 0), unconfirmed Genie orders (must = 0), duplicate orders (must = 0), avg tool calls, p50/p95 latency, tokens, cost, provider failures.
  - **Cannot** override any deterministic `RB` test failure.

### Category G — Frontend & End-to-End Tests (`[CF / NB]`)
- **Playwright E2E (`CF`):** Signup/login, streaming chat, tool trace, cart sync & edit, itemized preview, explicit confirmation button (plus > ₹2,000 acknowledgement), tracker, cancel, error states (`DIFFERENT_RESTAURANT`, `RESTAURANT_CLOSED`), mobile `375×812` bottom sheet.
- **Static Checks (`CF`):** `npm run typecheck`, `npm run lint`, `npm run build`.
- **Visual Polish (`NB`):** Non-blocking layout refinements after `RB` and `CF` pass.
