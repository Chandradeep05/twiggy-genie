# Twiggy Genie — Requirements Analysis (`REQUIREMENTS_ANALYSIS.md`)

**Sources:** Twiggy Genie PRD v2.0, [`AGENTS.md`](./AGENTS.md), [`DATASET_AUDIT.md`](./DATASET_AUDIT.md), [`DECISIONS.md`](./DECISIONS.md)  
**Date:** 2026-12-24  
**Status:** Reconciled Baseline — Awaiting Phase 0 Authorization

---

## 1. Product & Engineering Objectives

1. Build an AI-native food commerce platform ("**The commerce engine is the product. The AI is the interface.**") as a single FastAPI + PostgreSQL modular monolith with a Next.js App Router frontend.
2. Expose authoritative commerce capabilities consistently across:
   - The Twiggy Genie web application (`REST` + `/api/chat` + server-controlled `POST /api/orders/confirm`).
   - The remote Streamable HTTP MCP server (`/mcp`) with **exact** 8 mandatory tools.
3. Enforce food safety (diet + allergen validation + fail-closed unknown coverage), transactional integrity (integer paise, race-safe cart initialization/locking/versioning, atomic single-order placement), explicit human confirmation, and prompt-injection resilience in deterministic backend code.
4. Pass 100% of deterministic critical-path/safety tests on an isolated real PostgreSQL database (`DEC-07`), evaluate >= 25 (target 40) `intents.json` scenarios with 0 safety violations / 0 unconfirmed Genie orders / 0 duplicate orders, and deploy publicly before **27 Dec 2026, 23:59 IST**.

---

## 2. Requirements Matrix

| ID | Category | Description | Priority | Dependencies | Critical Path Stage | Acceptance Criteria | Required Verification |
|---|---|---|---|---|---|---|---|
| `REQ-F01` | Foundation / Data | Ingest `restaurants.json` (120) and `dishes.json` (3,000), preserving IDs `R001`–`R120`, `D0001`–`D3000`, `price_paise = price * 100`, parsed IST `open_hours`, validated 7-slug allergens. | P0 | None | Stage 1 | Idempotent seed of 120 restaurants + 3,000 dishes; CSV/JSON parity; `price_paise` integer math. | Seed idempotency + DB constraint tests (PostgreSQL) |
| `REQ-F02` | Auth & Profile (M1) | Supabase Auth JWT for web users; `users` + `profiles` (delivery address, optional lat/lng, diet `veg\|egg\|nonveg\|jain`, normalized allergens, default budget in paise). | P0 | `REQ-F01` | Stage 2 | Valid JWT resolves `sub` -> `user_id`; invalid JWT returns `401` and never falls through to opaque-token auth. | JWT boundary + cross-user isolation tests |
| `REQ-F03` | MCP / Eval Auth (M1) | `api_tokens` storing `HMAC-SHA256(TOKEN_PEPPER, token)` digests, expiry, revocation; IP-rate-limited `POST /api/eval/token` creating isolated eval user + profile + token. | P0 | `REQ-F02` | Stage 2 | Token usable on `/mcp`; zero plaintext token persisted/logged; expired/revoked tokens rejected; 429 on rate breach. | Token digest, expiry, revocation, leak & 429 tests |
| `REQ-F04` | Discovery (M2) | `search_restaurants` filters by city/location, cuisine, veg/diet, dish query, price range, rating, max ETA, spice level (0–5), allergens; max 3 dishes/restaurant; excludes `description` from AI payload; explains filtered/empty results. | P0 | `REQ-F01`, `REQ-F02` | Stage 3 | Backend applies diet/allergen/open filters; empty results suggest relaxing non-safety constraints only; zero descriptions leaked. | Full-catalog safety + search + injection tests |
| `REQ-F05` | Menu (M3) | `get_menu` retrieves available dishes for a restaurant keyed strictly by `dish_id`, respecting diet/allergens and open metadata without leaking `description`. | P0 | `REQ-F01`, `REQ-F02` | Stage 3 | Handles all 739 duplicate `(restaurant_id, name)` pairs via `dish_id`; blocks/flags unsafe dishes deterministically. | Menu service + duplicate-name disambiguation tests |
| `REQ-F06` | Cart (M3) | `add_to_cart` (`mode=add\|set`, `quantity=0` removes, `mutation_id` idempotency) and `view_cart`; race-safe `INSERT ... ON CONFLICT` cart init + `SELECT FOR UPDATE`; 1 restaurant/cart (`DIFFERENT_RESTAURANT`); increments `carts.version` & invalidates prior confirmations; rejects closed/unsafe dishes. | P0 | `REQ-F02`, `REQ-F05` | Stage 3 | Simultaneous first-cart writes succeed without race failure; retried `mutation_id` applies once; mixing restaurants returns `DIFFERENT_RESTAURANT`. | Multi-session PostgreSQL barrier concurrency + safety tests |
| `REQ-F07` | Order Preview (M4) | `preview_order` verifies non-empty cart, `is_open` & IST `open_hours`, availability, diet/allergens, budget policy; computes `total_paise = subtotal_paise + 3000` (`DEC-02`); computes ETA (`DEC-03`); enforces `> 200000` paise `HIGH_VALUE_CONFIRMATION_REQUIRED` until `acknowledge_high_value=true`; stores 5-min user/cart-version confirmation. | P0 | `REQ-F06` | Stage 3 | High-value acknowledgement never places order; prior previews invalidated on cart change; itemized fees & ETA basis shown transparently. | Preview boundary, budget, high-value, & expiry tests |
| `REQ-F08` | Order Placement (M4) | `place_order(confirmation_id)` executes atomic PostgreSQL transaction locking `carts` then `confirmations` (`SELECT ... FOR UPDATE`), re-validating ownership, expiry, unused state, `cart_version`, open hours, availability, price parity, diet/allergens; creates `orders` (`UNIQUE confirmation_id`) + `order_items`; marks confirmation used; clears cart + increments `carts.version`. | P0 | `REQ-F07` | Stage 3 | Concurrent same-confirmation or same-cart-version dual-confirmation calls produce at most 1 order; replay returns `ALREADY_USED` + `order_id`; price/avail drift returns `CONFIRMATION_STALE` / `DISH_UNAVAILABLE` / `RESTAURANT_CLOSED`. | Multi-session PostgreSQL barrier concurrency + rollback + replay tests |
| `REQ-F09` | Lifecycle & Cancel (M6) | Deterministic time-derived simulator (`DEC-04`: `[0,2m)` `PLACED`, `[2m,5m)` `ACCEPTED`, `[5m,prep)` `PREPARING`, `[prep,eta)` `OUT_FOR_DELIVERY`, `[eta,+inf)` `DELIVERED`) via injectable UTC clock; `track_order`; `cancel_order` permitted only in `PLACED`/`ACCEPTED`. | P0 | `REQ-F08` | Stage 3 | Unambiguous boundary behavior; cancellation blocked in `PREPARING+` (`ORDER_NOT_CANCELLABLE`); owner-only access. | Injectable-clock boundary + cancel-race + IDOR tests |
| `REQ-F10` | Safety Engine (M5) | Deterministic diet (`veg`, `egg`, `nonveg`, `jain`), controlled allergen normalization, fail-closed 8-condition allergen enforcement (`DEC-05`: reject conflicts; pass only when `allergens_verified_complete=true` & no conflict; incomplete/unverified populated arrays, empty `[]`, missing, malformed, and unsupported allergens all return `UNKNOWN_ALLERGEN_COVERAGE` and fail for allergic users), cross-contamination disclosure, untrusted catalog isolation. | P0 | `REQ-F01` | Stage 3 | Unknown allergen data (including unverified populated arrays in `twiggy_genie_v1`) never passes for users with declared allergens across search, menu, cart, preview, or placement; 0 false-safe claims; zero prompt-injection impact. | Full-catalog deterministic safety + bypass + injection suite |
| `REQ-F11` | ETA Policy (§9) | `ETA = prep_minutes + travel_minutes` (`DEC-03`): Haversine × `1.35` @ `25 km/h` (min `10` min) for `coordinate_estimate`, or `20`-min fallback for `city_estimate`; never invents coordinates or claims real courier ETA. | P0 | `REQ-F01`, `REQ-F02` | Stage 3 | Exposes `eta_minutes` and `eta_basis` + assumptions deterministically. | ETA coordinate & city-fallback unit tests |
| `REQ-F12` | MCP Server (§6) | Streamable HTTP `/mcp` exposing exact 8 tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`), HMAC-SHA256 bearer auth, typed schemas, structured errors, no `user_id` arg; verified on Inspector, Cursor, Claude Desktop (`mcp-remote`). | P0 | `REQ-F03`, `REQ-F04`–`F11` | Stage 4 | All 8 tools discoverable & callable over `/mcp`; human-consent limitation for external MCP clients documented honestly. | MCP protocol tests + live Inspector/Cursor/Claude Desktop tests |
| `REQ-F13` | AI Gateway (§7.3) | Provider-neutral gateway: Gemini primary, Groq fallback (timeout / 429 / 5xx), max 8 tool iterations, 1 controlled retry, preserves completed mutation results without replay; Genie LLM receives **7 tools** (`place_order` excluded per `DEC-11`); placement only via server confirmation endpoint. | P0 | `REQ-F12` | Stage 5 | `place_order` absent from Genie tool list; conversational "yes" alone cannot trigger placement; provider fallback never duplicates cart writes. | Mocked fallback + loop-cap + confirmation-gate tests |
| `REQ-F14` | Web UI (§7.1–7.2) | Next.js App Router + Tailwind: Supabase Auth, profile settings, streaming chat, collapsible tool trace, persistent desktop cart / mobile bottom sheet, inline edit/remove, itemized preview & explicit Confirm button (`POST /api/orders/confirm`), > ₹2,000 acknowledgement flow, tracker & cancel. | P0 | `REQ-F02`, `REQ-F13` | Stage 6 | Fresh incognito user completes end-to-end journey on desktop & mobile; frontend never computes authoritative totals. | Playwright E2E + mobile 375px + error-state tests |
| `REQ-F15` | Deterministic & LLM Eval (§10) | Release-blocking deterministic pytest suite (PostgreSQL) + resumable, rate-limited LLM eval runner on >= 25 (target 40) `intents.json` scenarios; capture >= 1 genuine failure & fix. | P0 | `REQ-F14` | Stage 7 | 100% deterministic release-blocking pass; 0 safety violations, 0 unconfirmed Genie orders, 0 duplicate orders; honest metrics published. | Pytest release gate + `eval/run_eval.py` report |
| `REQ-F16` | Deploy & Docs (§11–12) | Always-on Render backend (`DEC-08`, `/health/live`, `/health/ready`, `/health`), Vercel frontend, Supabase PG pooler, redacted logs + request IDs, complete docs (`README.md`, `ARCHITECTURE.md`, `.env.example`, `DECISIONS.md`, AI usage log, eval results). | P0 | `REQ-F15` | Stage 7 | Incognito live E2E pass; `/health` 200; live `/mcp` verified; public repo free of secrets. | Live smoke + incognito E2E + final audit |
| `REQ-S01` | Stretch (M6) | SSE live order tracking auto-push, OAuth server, RLS hardening, conversation archive. | **DEFERRED** (`DEC-09`) | Release gates | Post-Hackathon | Explicitly out of scope until P0 release passes. | N/A for hackathon gate |

---

## 3. Non-Functional Requirements

- **Correctness & Atomicity (`NFR-01`):** Integer paise only; PostgreSQL `INSERT ... ON CONFLICT`, `SELECT ... FOR UPDATE`, unique constraints, and rollback safety (no Python/in-memory/frontend state as source of truth).
- **Security & Privacy (`NFR-02`):** Deterministic JWT vs HMAC-SHA256 opaque-token classification (no fallthrough); `TOKEN_PEPPER` rotation documented; strict user scoping (`WHERE user_id = :auth_user_id`); IP rate-limited `/api/eval/token`; redacted logs; zero secrets in `NEXT_PUBLIC_*`.
- **Resilience (`NFR-03`):** Always-on backend (`DEC-08`); bounded AI retries + safe Groq fallback without mutation replay; separate `/health/live` vs `/health` (`/health/ready`).
- **Governance (`NFR-04`):** Mandatory staged delivery and Independent Auditor `PASS` gate (`AGENTS.md` §11–12).

---

## 4. Reconciled Decisions vs Remaining Unresolved Items

### Resolved by Founder Approval ([`DECISIONS.md`](./DECISIONS.md))
- Python `3.11` or `3.12` (prefer `3.12`; `3.12.10` verified installed locally).
- Canonical checkout formula: `total_paise = subtotal_paise + 3000` (₹30 delivery, ₹0 platform, ₹0 simulated GST — hackathon simulation policy).
- ETA: Haversine × `1.35` @ `25 km/h` (10-min travel floor) as `coordinate_estimate`, or `20`-min fallback as `city_estimate`.
- Order lifecycle: Exact half-open schedule `[0,2m) -> [2m,5m) -> [5m,prep) -> [prep,eta) -> [eta,+inf)` via one injectable clock; cancel only in `PLACED`/`ACCEPTED`.
- Unsupported allergens: Fail closed with `UNKNOWN_ALLERGEN_COVERAGE`.
- Opaque token storage: `HMAC-SHA256` with server-side `TOKEN_PEPPER`.
- DB transaction tests: Isolated real PostgreSQL (`TEST_DATABASE_URL`) with multi-session barriers.
- Always-on backend hosting + all stretch features & RLS deferred.

### Still Unresolved (`UNRESOLVED` — Operational Readiness `OPS-01`..`OPS-03`)
1. **External Credentials & PostgreSQL URIs (`OPS-01`):** Actual Supabase Direct & Pooler connection strings, Supabase JWT secret/JWKS URL, `TOKEN_PEPPER`, `GEMINI_API_KEY` + verified model ID, `GROQ_API_KEY` + verified model ID, and local isolated `TEST_DATABASE_URL`.
2. **External MCP Client Live Compatibility (`OPS-02`):** Actual connection behavior of MCP Inspector, Cursor, and Claude Desktop (`mcp-remote`) against deployed `/mcp` (verified in Stage 4 / Phase 4).
3. **Lockfiles & Dependency Resolution (`OPS-03`):** Final lockfile pinning deferred until Phase 0 installation is authorized.
