# Twiggy Genie — Implementation Plan (`IMPLEMENTATION_PLAN.md`)

**Date:** 2026-12-24  
**Governance:** [`AGENTS.md`](./AGENTS.md) §11–12 & [`DECISIONS.md`](./DECISIONS.md)  
**Status:** Reconciled Baseline (`[PROPOSED]`) — Awaiting Founder Approval

---

## 1. Canonical Critical Path & Release-Gate Structure

Per the founder-approved release sequence, implementation proceeds across **7 release-gated stages** (mapped cleanly to Phases 0–8 below):

1. **Stage 1 — Foundation, runtime, database, migrations, dataset validation and seeding** *(Phases 0 & 1)*
2. **Stage 2 — Authentication and profiles** *(Phase 2)*
3. **Stage 3 — Commerce engine and deterministic food safety** *(Phase 3)*
4. **Stage 4 — MCP interface and authentication** *(Phase 4)*
5. **Stage 5 — AI orchestration and confirmation** *(Phase 5)*
6. **Stage 6 — Frontend integration** *(Phase 6)*
7. **Stage 7 — Evaluation, deployment, documentation and release sign-off** *(Phases 7 & 8)*

### Safe Parallel Workstreams
- **Parallel with Stages 3–4:** Static Next.js UI shell (`frontend/src/components/` layout, chat UI, cart drawer, preview modal) using typed interfaces (replaced with real backend integration in Stage 6).
- **Parallel with Stages 4–5:** Evaluation runner harness (`eval/run_eval.py`) & `ARCHITECTURE.md` draft.
- **Parallel with Stages 1–2:** Supabase/Render/Vercel service provisioning and `/health` skeleton smoke checks.

### Mandatory Independent Audit Gate (`AGENTS.md` §11–12)
Every release-gate stage follows: `Investigation → Design → Implementation → Verification → Independent Audit → Remediation → Final Sign-Off (PASS)`. **No transaction safety, authentication, food safety, confirmation integrity, or idempotency guarantee may be reduced to meet the deadline.**

---

## 2. Detailed Phase Execution Plan

### Phase 0 — Foundation and Project Setup *(Stage 1A)*

1. **Objective:** Establish project-isolated Python 3.12 (or 3.11 fallback; `DEC-01`) + Node 24 runtime, Git repo, verified lockfiles, redacted logging, distinct health endpoints, and skeleton Render/Vercel deployment.
2. **Scope:** `git init`, create `backend/.venv` via `py -3.12 -m venv` (never modifying system Python `3.9.7`), finalize manifests & lockfiles, FastAPI skeleton (`/health/live`, `/health/ready`, `/health`), dummy `/mcp` probe, Next.js skeleton.
3. **Explicit Non-Scope:** Real business logic, app tables/migrations, auth, AI providers, real MCP tools.
4. **Prerequisites:** Founder approval of baseline, external accounts (`OPS-01`).
5. **Dependencies on Earlier Phases:** None.
6. **Exact Implementation Tasks:**
   - Initialize Git (`main` + working branch).
   - Create `backend/.venv` using `py -3.12` (fallback `3.11` if any Render/SDK issue appears); resolve and pin dependencies; generate `frontend/package-lock.json`.
   - Implement `backend/app/config.py`, `backend/app/logging.py` (request ID + redaction of tokens/passwords/addresses), and `backend/app/main.py` exposing `/health/live` (process liveness), `/health/ready` & `/health` (PostgreSQL `SELECT 1` readiness).
   - Scaffold Next.js App Router shell; deploy skeleton to Render (always-on tier; `DEC-08`) + Vercel.
7. **Proposed Files Affected:** `backend/requirements.txt`, `backend/app/{main,config,logging}.py`, `frontend/{package.json,package-lock.json,tsconfig.json,eslint.config.mjs,playwright.config.ts}`, `frontend/src/app/*`.
8. **Database or API Changes:** `GET /health/live`, `GET /health/ready`, `GET /health`, temporary `/mcp` probe.
9. **Security Considerations:** Exclude `.env` from Git; redact `Authorization`, `token`, `TOKEN_PEPPER`, API keys, and delivery addresses in logs.
10. **Failure Scenarios:** Accidentally invoking `python` (`3.9.7`) instead of `backend/.venv`; Render sleeping tier selected; CORS mismatch.
11. **Required Tests:** `test_health_live_200`, `test_health_ready_db_down_503`, `test_log_redaction`.
12. **Expected Test Results:** All pass; live `/health` returns 200; MCP Inspector connects to probe `/mcp`.
13. **Acceptance Criteria:** Clean boot locally & on Render/Vercel; lockfiles committed; zero secrets in Git.
14. **Independent Audit Requirements:** Verify `.venv` Python version (`3.12` or `3.11`), lockfile integrity, log redaction, live `/health/ready`.
15. **Exit Criteria:** Independent Auditor `PASS`.
16. **Estimated Effort:** 2–3 hours.
17. **Risks & Blockers:** External account provisioning latency (`OPS-01`).

---

### Phase 1 — Dataset and Database Design *(Stage 1B)*

1. **Objective:** Implement canonical PostgreSQL schema via Alembic (`MIGRATION_DATABASE_URL`) and idempotently seed all 120 restaurants (`R001`–`R120`) and 3,000 dishes (`D0001`–`D3000`).
2. **Scope:** SQLAlchemy models, Alembic migration (`users`, `profiles`, `api_tokens`, `restaurants`, `dishes`, `carts`, `cart_items`, `cart_mutations`, `confirmations`, `orders`, `order_items`), idempotent seed script, seed verification.
3. **Explicit Non-Scope:** Auth routes, domain commerce endpoints, AI/MCP logic.
4. **Prerequisites:** Phase 0 `PASS`; `MIGRATION_DATABASE_URL` (direct) & `TEST_DATABASE_URL` (isolated real PostgreSQL; `DEC-07`).
5. **Dependencies on Earlier Phases:** Phase 0.
6. **Exact Implementation Tasks:**
   - Implement schema per `DATASET_AUDIT.md` §5 (`price_paise` integer, `price_band BETWEEN 1 AND 4` per `DEC-12`, `UNIQUE(carts.user_id)`, `UNIQUE(cart_mutations.cart_id, cart_mutations.mutation_id)`, `UNIQUE(orders.confirmation_id)`).
   - Add indexes on `restaurants(city, cuisine, is_open)`, `dishes(restaurant_id, veg_type, jain_friendly, price_paise)`, GIN index on `dishes(allergens)`.
   - Write `backend/app/scripts/seed_dataset.py` parsing `restaurants.json` and `dishes.json`, converting INR -> paise (`* 100`), parsing `open_hours` (`18:00-02:00` overnight supported), validating 7 allowed allergen slugs.
   - Verify Alembic upgrade/downgrade and seed idempotency against isolated real PostgreSQL.
7. **Proposed Files Affected:** `backend/alembic.ini`, `backend/alembic/versions/0001_initial_schema.py`, `backend/app/db/{base,session,models}.py`, `backend/app/scripts/seed_dataset.py`.
8. **Database or API Changes:** Creates all 11 PostgreSQL tables.
9. **Security Considerations:** `api_tokens` stores `token_hash` only; `MIGRATION_DATABASE_URL` distinct from runtime `DATABASE_URL` pooler.
10. **Failure Scenarios:** Non-idempotent seed duplicates rows; PgBouncer prepared-statement conflict if `prepare_threshold=None` omitted; overnight `open_hours` misparsed.
11. **Required Tests:** `test_seed_idempotency`, `test_seed_counts_and_ids` (120/3,000, `R001`, `D0001.price_paise == 34300`), `test_pg_constraints` (real PostgreSQL).
12. **Expected Test Results:** Exact dataset counts; constraint violations raise PostgreSQL `IntegrityError`.
13. **Acceptance Criteria:** Clean Alembic upgrade/downgrade + repeatable seed on real PostgreSQL.
14. **Independent Audit Requirements:** Inspect migration SQL, integer paise columns, uniqueness constraints, and `R001`/`D0001` parity.
15. **Exit Criteria:** Independent Auditor `PASS` (Stage 1 Release Gate).
16. **Estimated Effort:** 3–4 hours.
17. **Risks & Blockers:** Pooler vs direct migration URL misconfiguration.

---

### Phase 2 — Authentication and User Profiles *(Stage 2)*

1. **Objective:** Implement deterministic dual authentication (Supabase Auth JWT for web + `HMAC-SHA256(TOKEN_PEPPER, token)` opaque bearer tokens for MCP/eval), profile CRUD, and IP-rate-limited `POST /api/eval/token`.
2. **Scope:** Deterministic credential classifier (zero JWT->opaque fallthrough), opaque token generation/verification/revocation, `GET/PUT /api/profile`, `POST /api/eval/token`, IP rate limiter.
3. **Explicit Non-Scope:** Catalog search, cart, orders, AI chat.
4. **Prerequisites:** Stage 1 Release Gate `PASS`; Supabase JWT config & `TOKEN_PEPPER`.
5. **Dependencies on Earlier Phases:** Phase 1 (`users`, `profiles`, `api_tokens`).
6. **Exact Implementation Tasks:**
   - Implement `backend/app/auth/jwt_auth.py` (Supabase JWT verifier).
   - Implement `backend/app/auth/token_auth.py` (`secrets.token_urlsafe(32)`, `HMAC-SHA256(TOKEN_PEPPER, raw_token)`, checks `revoked_at IS NULL AND expires_at > NOW()`).
   - Implement deterministic `get_current_user`: invalid JWT immediately raises `401 UNAUTHENTICATED` and **never** falls through to opaque-token lookup.
   - Implement `ProfileService` with controlled allergen synonym normalization (mapping valid synonyms to the 7 slugs, flagging unknown allergens cleanly) and `default_budget_paise`.
   - Implement IP-rate-limited `POST /api/eval/token`.
7. **Proposed Files Affected:** `backend/app/auth/{jwt_auth,token_auth,dependencies,rate_limit}.py`, `backend/app/services/profile_service.py`, `backend/app/api/routes_{profile,eval}.py`.
8. **Database or API Changes:** `GET /api/profile`, `PUT /api/profile`, `POST /api/eval/token`.
9. **Security Considerations:** Zero `user_id` accepted from callers; plaintext tokens never logged/stored; pepper rotation impact documented (`DEC-06`).
10. **Failure Scenarios:** Invalid JWT falls through to opaque check; revoked/expired token accepted; `TOKEN_PEPPER` empty at startup.
11. **Required Tests:** Valid/invalid/expired JWT; revoked/expired opaque token; **no JWT->opaque fallthrough**; cross-user profile isolation; token log leak check; `429` rate limit.
12. **Expected Test Results:** 100% deterministic pass on PostgreSQL test DB.
13. **Acceptance Criteria:** Web JWT and MCP bearer token resolve isolated `AuthenticatedUser`; eval endpoint works end-to-end.
14. **Independent Audit Requirements:** Audit classifier branching, `HMAC-SHA256` logic, `caplog` leak tests, and IDOR checks.
15. **Exit Criteria:** Independent Auditor `PASS` (Stage 2 Release Gate).
16. **Estimated Effort:** 4 hours.
17. **Risks & Blockers:** Supabase JWKS vs HS256 secret mismatch.

---

### Phase 3 — Commerce Engine and Deterministic Food Safety *(Stage 3)*

1. **Objective:** Implement the complete AI-free commerce engine with PostgreSQL concurrency guarantees, deterministic food safety, simulation pricing (`DEC-02`), ETA (`DEC-03`), and lifecycle (`DEC-04`).
2. **Scope:** `SafetyService`, `ETAService`, `CatalogService`, `CartService`, `OrderService`, and REST adapters.
3. **Explicit Non-Scope:** `/mcp` endpoint, LLM gateway, frontend UI.
4. **Prerequisites:** Stage 2 Release Gate `PASS`.
5. **Dependencies on Earlier Phases:** Phases 1 & 2.
6. **Exact Implementation Tasks:**
   - **Safety Engine (`safety_service.py`):** Implement the 8-condition fail-closed allergen enforcement matrix (`DEC-05`: conflict -> reject; verified complete non-conflicting `allergens_verified_complete=True` -> pass represented check; incomplete/unverified populated arrays, empty `[]`, missing, malformed, and unsupported allergens -> `UNKNOWN_ALLERGEN_COVERAGE`, failing closed for allergic users; cross-contamination uncertainty disclosed); never infer Jain.
   - **ETA & IST Hours (`eta_service.py`):** Injectable UTC clock (`DEC-04`); IST schedule boundaries including overnight `18:00-02:00` + `is_open=false` override; Haversine × `1.35` @ `25 km/h` (10-min floor) `coordinate_estimate` vs `20`-min `city_estimate` (`DEC-03`).
   - **Catalog (`catalog_service.py`):** `search_restaurants` (max 3 dishes/restaurant, excludes `description`, explains filtered counts) & `get_menu` keyed by `dish_id`.
   - **Cart (`cart_service.py`):** Race-safe initialization (`INSERT INTO carts ... ON CONFLICT (user_id) DO NOTHING` followed by `SELECT ... FOR UPDATE`), `cart_mutations` idempotency (`mutation_id`), single-restaurant rule (`DIFFERENT_RESTAURANT`), `carts.version` increment, invalidates unused confirmations for that cart, `total_paise = subtotal_paise + 3000`.
   - **Orders (`order_service.py`):**
     - `preview_order`: validates cart/open/availability/safety/budget; > ₹2,000 (`200000` paise) returns `HIGH_VALUE_CONFIRMATION_REQUIRED` unless `acknowledge_high_value=true` (never places order); stores 5-min `confirmations` bound to `(user_id, cart_id, cart_version, total_paise)`.
     - `place_order`: single PostgreSQL transaction locking **`carts` THEN `confirmations`** (`SELECT ... FOR UPDATE` in fixed deadlock-free order), checking ownership, unused, non-invalidated, unexpired, `cart_version` match, non-empty cart, open/availability/price parity/safety; inserts `orders` (`UNIQUE confirmation_id`) + `order_items`; marks confirmation used; clears cart + **increments `carts.version`** (blocking any second confirmation for the same version); replay returns `ALREADY_USED` + `order_id`.
     - `track_order` & `cancel_order`: time-derived status from `placed_at` using injectable clock (`[0,2m) PLACED`, `[2m,5m) ACCEPTED`, `[5m,prep) PREPARING`, `[prep,eta) OUT_FOR_DELIVERY`, `[eta,+inf) DELIVERED`); cancellation allowed only in `PLACED`/`ACCEPTED`.
7. **Proposed Files Affected:** `backend/app/services/{safety,eta,catalog,cart,order}_service.py`, `backend/app/api/routes_{restaurants,cart,orders}.py`, `backend/app/schemas/commerce.py`.
8. **Database or API Changes:** REST endpoints for restaurants, menu, cart, preview, `POST /api/orders/confirm`, track, cancel.
9. **Security Considerations:** Zero process-local locks; zero client prices; `description` omitted from AI DTOs.
10. **Failure Scenarios:** Simultaneous first-cart creation; two confirmations on one cart version; concurrent placement race; DB failure mid-tx; cancel racing with transition; price/availability drift.
11. **Required Tests:** Release-blocking PostgreSQL suite (`TEST_STRATEGY.md` Categories A–D) with explicit synchronization barriers across independent sessions.
12. **Expected Test Results:** 100% pass on isolated real PostgreSQL.
13. **Acceptance Criteria:** Full ordering lifecycle works end-to-end via domain services/REST without any AI model.
14. **Independent Audit Requirements:** Audit lock ordering (`carts -> confirmations`), barrier concurrency tests, paise math, boundary clocks, and full 3,000-dish safety checks.
15. **Exit Criteria:** Independent Auditor `PASS` (Stage 3 Release Gate).
16. **Estimated Effort:** 8–10 hours.
17. **Risks & Blockers:** Lock-order inversion; subtle time-boundary bugs.

---

### Phase 4 — MCP Interface and Authentication *(Stage 4)*

1. **Objective:** Expose exact **8** mandatory tools over Streamable HTTP `/mcp` calling Phase 3 domain services with Phase 2 opaque bearer authentication.
2. **Scope:** `/mcp` Streamable HTTP server, opaque bearer token enforcement, exact 8 typed tool schemas (zero `user_id` args), structured error mapping, Inspector/Cursor/Claude Desktop (`mcp-remote`) tests.
3. **Explicit Non-Scope:** Adding/renaming tools, duplicating domain logic, AI agent loop.
4. **Prerequisites:** Stage 3 Release Gate `PASS`.
5. **Dependencies on Earlier Phases:** Phases 2 & 3.
6. **Exact Implementation Tasks:**
   - Mount official `mcp` Streamable HTTP server at `/mcp`.
   - Enforce bearer token auth per request/session (`auth_user` isolated per MCP session; invalid JWT never falls through).
   - Register exact 8 tools delegating 1:1 to domain services; document external client consent limitation honestly (`DEC-11`).
   - Test with MCP Inspector, Cursor, and Claude Desktop (`mcp-remote`).
7. **Proposed Files Affected:** `backend/app/mcp/{server,tools,errors}.py`, `backend/app/main.py`.
8. **Database or API Changes:** `/mcp` Streamable HTTP endpoint.
9. **Security Considerations:** Verify `description` stripped; verify cross-user MCP isolation.
10. **Failure Scenarios:** Session state leaking user identity across requests; client header incompatibility (`mcp-remote` required for Claude Desktop).
11. **Required Tests:** `TEST_STRATEGY.md` Category E + live client connections.
12. **Expected Test Results:** All 8 tools discoverable & executable; auth/isolation enforced.
13. **Acceptance Criteria:** External MCP client executes full search -> cart -> preview -> place -> track -> cancel flow.
14. **Independent Audit Requirements:** Verify exact 8 tools, zero duplicated logic, session isolation, real client evidence.
15. **Exit Criteria:** Independent Auditor `PASS` (Stage 4 Release Gate).
16. **Estimated Effort:** 4–5 hours.
17. **Risks & Blockers:** Streamable HTTP transport nuances in client tooling.

---

### Phase 5 — AI Orchestration and Confirmation *(Stage 5)*

1. **Objective:** Implement provider-neutral AI gateway (Gemini primary, Groq fallback), bounded tool loop (max 8 calls, 1 retry), mutation preservation across fallback, and strict 7-tool Genie gate (`place_order` excluded).
2. **Scope:** `AIMessage`/`AIProvider` gateway, Gemini + Groq adapters, SSE `/api/chat`, prompt-injection wrapping, server confirmation gate.
3. **Explicit Non-Scope:** Frontend React UI.
4. **Prerequisites:** Stage 4 Release Gate `PASS`; verified Gemini & Groq API credentials/models (`OPS-01`).
5. **Dependencies on Earlier Phases:** Phases 3 & 4.
6. **Exact Implementation Tasks:**
   - Implement `gateway.py`, `gemini_provider.py`, `groq_provider.py`.
   - Expose **only 7 tools** (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `track_order`, `cancel_order`) to Genie LLM; `place_order` is strictly withheld (`DEC-11`).
   - Preserve completed tool execution results in `TurnState` so transient timeout/429/5xx fallback to Groq never replays completed mutations.
   - Stream SSE events (`text_delta`, `tool_start`, `tool_result`, `cart_updated`, `order_preview`, `error`, `done`).
7. **Proposed Files Affected:** `backend/app/ai/{gateway,gemini_provider,groq_provider,orchestrator,prompts}.py`, `backend/app/api/routes_chat.py`.
8. **Database or API Changes:** `POST /api/chat` (SSE).
9. **Security Considerations:** Conversational "yes" alone cannot place an order; untrusted catalog data JSON-wrapped without `description`.
10. **Failure Scenarios:** Fallback replays `add_to_cart`; model loops > 8 calls; schema mismatch between Gemini & Groq.
11. **Required Tests:** `TEST_STRATEGY.md` Category F deterministic gateway tests (mocked providers).
12. **Expected Test Results:** 100% pass; zero mutation replays; `place_order` absent from LLM tools.
13. **Acceptance Criteria:** `/api/chat` orchestrates discovery/cart/preview while order placement remains exclusively under `POST /api/orders/confirm`.
14. **Independent Audit Requirements:** Verify 7-tool registry, mutation preservation on fallback, prompt-injection resistance.
15. **Exit Criteria:** Independent Auditor `PASS` (Stage 5 Release Gate).
16. **Estimated Effort:** 6–7 hours.
17. **Risks & Blockers:** Provider quota or schema compatibility differences.

---

### Phase 6 — Frontend Integration *(Stage 6)*

1. **Objective:** Integrate the responsive Next.js App Router + Tailwind web application with Supabase Auth and the FastAPI backend.
2. **Scope:** Login/signup, profile preferences, streaming chat, collapsible tool trace, persistent desktop cart / mobile bottom-sheet, inline quantity edits/removal, itemized preview & explicit Confirm button (`POST /api/orders/confirm`), > ₹2,000 acknowledgement flow, tracker & cancel.
3. **Explicit Non-Scope:** Stretch features (`DEC-09`).
4. **Prerequisites:** Stage 5 Release Gate `PASS`.
5. **Dependencies on Earlier Phases:** Phases 2, 3, 5.
6. **Exact Implementation Tasks:**
   - Connect Supabase Auth (`@supabase/ssr`, `@supabase/supabase-js`) with `frontend/.env.local` public vars only.
   - Connect SSE `/api/chat` + live cart sync (`GET /api/cart`) + cart mutation buttons with client `mutation_id`.
   - Connect `OrderPreviewCard` to `POST /api/orders/confirm` (dedicated server confirmation action) and > ₹2,000 checkbox -> re-preview flow.
   - Connect `OrderTracker` and eligible `Cancel Order`.
7. **Proposed Files Affected:** `frontend/src/app/*`, `frontend/src/components/*`, `frontend/src/lib/*`.
8. **Database or API Changes:** None (consumes existing APIs).
9. **Security Considerations:** Zero secrets in `NEXT_PUBLIC_*`; zero `dangerouslySetInnerHTML`; frontend never trusted for totals.
10. **Failure Scenarios:** SSE buffering; stale preview card after manual cart edit; mobile sheet clipping.
11. **Required Tests:** `TEST_STRATEGY.md` Category G (`npm run typecheck`, `npm run lint`, `npm run build`, Playwright E2E desktop + 375px mobile).
12. **Expected Test Results:** Clean build/lint/typecheck; Playwright E2E passes.
13. **Acceptance Criteria:** Fresh incognito user completes end-to-end flow on desktop & mobile.
14. **Independent Audit Requirements:** Verify dedicated confirm action, zero client-authoritative totals, XSS safety.
15. **Exit Criteria:** Independent Auditor `PASS` (Stage 6 Release Gate).
16. **Estimated Effort:** 7–8 hours.
17. **Risks & Blockers:** Proxy SSE buffering on Render/Vercel.

---

### Phase 7 & Phase 8 — Evaluation, Deployment, Documentation & Release Sign-Off *(Stage 7)*

1. **Objective:** Execute full PostgreSQL deterministic release suite (100% gate), run resumable LLM eval (25–40 intents), fix/document >= 1 real failure, verify live production deployment & external MCP clients, finalize docs, and submit.
2. **Scope:** Full `pytest`, `eval/run_eval.py`, regression fixes, Render always-on + Vercel + Supabase pooler verification, `pg_dump` backup, incognito E2E, Inspector/Cursor/Claude Desktop live verification, `README.md`, `ARCHITECTURE.md`, `AI_USAGE_LOG.md`, `EVALUATION.md`.
3. **Explicit Non-Scope:** Weakening tests or fabricating eval numbers.
4. **Prerequisites:** Stage 6 Release Gate `PASS`.
5. **Dependencies on Earlier Phases:** Stages 1–6.
6. **Exact Implementation Tasks:**
   - Run full release-blocking deterministic suite against isolated real PostgreSQL.
   - Run `eval/run_eval.py` across >= 25 (target 40) intents; verify 0 safety violations, 0 unconfirmed Genie orders, 0 duplicate orders; capture & fix >= 1 real failure.
   - Verify live `/health`, `/health/ready`, incognito web flow, and external `/mcp` clients.
   - Finalize docs (`ARCHITECTURE.md`, `AI_USAGE_LOG.md`, `EVALUATION.md`, `README.md`) and verify public repo has zero secrets.
7. **Proposed Files Affected:** `eval/run_eval.py`, `eval/results/*`, `README.md`, `ARCHITECTURE.md`, `AI_USAGE_LOG.md`, `EVALUATION.md`.
8. **Database or API Changes:** None.
9. **Security Considerations:** Secret scan on Git history; production logs verified redacted; rate limiting active.
10. **Failure Scenarios:** Provider 429 during eval sweep; Render/Vercel prod config drift.
11. **Required Tests:** 100% release-blocking pytest suite + >= 25 live LLM intents + live incognito & MCP smoke tests.
12. **Expected Test Results:** Deterministic suite 100% pass; 0 hard-safety violations; honest eval metrics published.
13. **Acceptance Criteria:** All 20 PRD §13 acceptance criteria proven with evidence.
14. **Independent Audit Requirements:** Independent Auditor runs `pytest`, verifies raw eval logs, tests live `/health` & `/mcp`, checks Git state & secrets.
15. **Exit Criteria:** Independent Auditor final `PASS` + Founder submission sign-off (Stage 7 Release Gate).
16. **Estimated Effort:** 9–11 hours total (including 6h test/eval + 4h deploy/recovery buffer).
17. **Risks & Blockers:** Late failure discovery if evaluation starts after 27 Dec 10:00 IST.
