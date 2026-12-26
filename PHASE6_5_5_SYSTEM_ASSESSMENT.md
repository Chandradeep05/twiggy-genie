# Twiggy Genie — Phase 6.5.5-A: Complete System Assessment (`PHASE6_5_5_SYSTEM_ASSESSMENT.md`)

**Date:** 2026-12-26  
**Branch:** `phase-0/foundation`  
**Verified Baseline Commit (`HEAD`):** `620d8956000f62effb8f1f3efbcf43330008d405` (`feat(phase-5): implement remote Streamable HTTP MCP server with 8 mandatory tools`)  
**Assessment Mode:** Strictly Read-Only Systems Inspection & Hardening Architecture  
**Core Product Principle:** *"The commerce engine is the product. The AI is the interface."*

---

## 1. Executive Summary

Twiggy Genie has completed Phases 0 through 5 (committed locally up to `620d8956000f62effb8f1f3efbcf43330008d405`) and Phases 6.1–6.4 plus Phases 6.5.1–6.5.4 (present in the uncommitted working tree on `phase-0/foundation`, each independently audited at the sub-phase level).

Across the full stack, the **core commerce authority model is architecturally sound**:
- PostgreSQL and deterministic Python domain services (`safety_service`, `eta_service`, `catalog_service`, `cart_service`, `order_service`) are the sole authority for prices (integer paise), availability, IST operating hours, `DEC-05` 8-condition fail-closed dietary/allergen safety, `SELECT ... FOR UPDATE` row locking, idempotency ledgers, 5-minute previews/confirmations, and deterministic `DEC-04` order lifecycle derivation.
- Both external MCP (`/mcp`, 8 mandatory tools) and internal Genie web orchestration (`tool_registry.py`, strictly 7 tools excluding `place_order` per `DEC-11`) call the exact same Python domain functions—zero duplicated commerce logic exists.
- The Next.js 15 / React 19 frontend never fabricates prices, totals, cart mutations, or order confirmations; every state transition reconciles against validated backend responses.

However, **whole-system cross-boundary inspection uncovered 11 confirmed defects (`0 P0`, `2 P1`, `5 P2`, `4 P3`) and 6 runtime-verification risks** that unit and sub-phase tests did not catch—most notably:
1. **`HF-01` (`P1`)**: `POST /api/conversations/{id}/messages` (`backend/app/api/routes_chat.py:326`) still injects `Depends(get_current_user)`, which transitively injects generator `Depends(get_db)` (`backend/app/auth/dependencies.py:96`), holding a checked-out PostgreSQL connection across the entire SSE stream lifetime in production HTTP requests (masked in tests because `get_current_user` was overridden).
2. **`HF-02` (`P1`)**: `.env.example:55` and `ENVIRONMENT_SETUP.md:117` document `NEXT_PUBLIC_API_URL`, whereas `frontend/src/lib/api/client.ts:46` reads `NEXT_PUBLIC_API_BASE_URL` and falls back to `http://127.0.0.1:8000`; meanwhile `backend/app/config.py:33` defaults `CORS_ORIGINS` to `http://localhost:3000` (excluding `http://127.0.0.1:3000`).

Resolving these targeted integration, concurrency, accessibility, and E2E gaps in **Phase 6.5.5-B** will prepare Twiggy Genie for live full-stack end-to-end testing, 25–40 intent AI evaluation, and production deployment.

---

## 2. Repository & Architecture Inventory (20 Inspection Areas)

### 2.1 System Topology

```mermaid
flowchart LR
  subgraph Browser["Next.js 15 Web App (Vercel / localhost:3000)"]
    AuthUI["AuthProvider + /auth + /profile"]
    ChatUI["ConversationWorkspace + SSE Consumer"]
    CartUI["CartProvider + LiveCartPanel / CartDrawer"]
    OrderUI["OrderPreviewProvider + OrderPreviewDrawer + /orders"]
  end

  subgraph ExternalMCP["External MCP Clients (Inspector / Cursor / Claude)"]
    MCPClient["Streamable HTTP Client (Bearer tg_...)"]
  end

  subgraph Monolith["FastAPI Modular Monolith (Render / localhost:8000)"]
    REST["REST Routers (/api/profile, /restaurants, /cart, /orders, /eval/token)"]
    ChatSSE["SSE Router (/api/conversations/{id}/messages)"]
    Orch["GenieOrchestrator + 7-Tool Registry (NO place_order)"]
    Adapters["FallbackAIProvider (Gemini -> Groq)"]
    MCPSrv["MCPAuthASGIMiddleware + FastMCP /mcp (8 Tools)"]
    Services["Domain Services (catalog, safety, eta, cart, order, profile)"]
  end

  subgraph Data["External Infrastructure"]
    SupaAuth["Supabase Auth (JWT / JWKS)"]
    PG[("PostgreSQL 17 / Supabase PG (14 Tables)")]
    LLMs["Gemini & Groq APIs"]
  end

  AuthUI --> SupaAuth
  AuthUI --> REST
  ChatUI --> ChatSSE
  CartUI --> REST
  OrderUI --> REST
  MCPClient --> MCPSrv

  REST --> Services
  ChatSSE --> Orch
  Orch --> Adapters
  Adapters --> LLMs
  Orch --> Services
  MCPSrv --> Services
  Services --> PG
```

### 2.2 Area-by-Area Inspection Matrix

| # | Area | Inspected Modules | Current Status & Assessment |
|---|---|---|---|
| 1 | **Git & Workspace State** | `.git`, `.gitignore`, root `PHASE6*.md` | Branch `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`. Phases 1–5 committed; Phases 6.1–6.5.4 uncommitted in working tree. `.gitignore` properly excludes `.env*`, `backend/.env*`, `frontend/.env*`. |
| 2 | **Configuration & Env Contracts** | `backend/app/config.py`, `.env.example`, `frontend/src/lib/api/client.ts`, `frontend/src/lib/supabase.ts` | Backend `Settings` uses `SecretStr`, rejects identical primary/fallback providers, rejects wildcard `*` in `MCP_ALLOWED_HOSTS`, and rejects placeholder model IDs. **Gap (`HF-02`)**: `NEXT_PUBLIC_API_URL` vs `NEXT_PUBLIC_API_BASE_URL` mismatch and single-origin `http://localhost:3000` CORS default. |
| 3 | **Database Schema & Migrations** | `backend/app/db/models.py`, `backend/alembic/env.py`, `versions/0001..0005` | 14 tables across 5 linear Alembic revisions (`0001_initial_phase1` -> `0005_phase6_conversations`). `NUMERIC`/`INTEGER` paise constraints, `ON DELETE RESTRICT` on `orders.user_id` & `orders.confirmation_id` (`DEC-14`), partial unique index `uq_conv_messages_client_turn`. |
| 4 | **Connection Pool & Session Lifecycle** | `backend/app/db/session.py`, `backend/app/api/health.py` | `pool_size=5, max_overflow=5, pool_pre_ping=True, connect_args={"prepare_threshold": None}` (PgBouncer-safe). `/health/ready` uses single-flight lock + 5s TTL cache via short-lived `psycopg.connect(timeout=3)`. **Gap (`HF-01`, `HF-06`)**: Transitive `get_db` leak in SSE route via `get_current_user`; no DB-level `statement_timeout`. |
| 5 | **Dataset & Seed Pipeline** | `backend/app/scripts/seed_dataset.py`, `DATASET_AUDIT.md` | Validates 120 restaurants & 3,000 dishes strictly; batch-upserts idempotently via `ON CONFLICT DO UPDATE`; forces `allergens_verified_complete=False` (`DEC-05`); converts integer rupees to `price_paise = price * 100`. |
| 6 | **Authentication & Credential Classification** | `backend/app/auth/jwt_auth.py`, `token_auth.py`, `dependencies.py`, `mcp/auth.py` | Strict `DEC-06` classifier: 3-segment JWT-shaped tokens route exclusively to `verify_supabase_jwt` (`HS256` or `ES256`/`RS256` JWKS) and never fall through to opaque `tg_` `HMAC-SHA256(TOKEN_PEPPER, token)` verification. **Gap (`HF-05`)**: Recreating a Supabase user with an existing email hits `users.email` unique constraint and returns `401`. |
| 7 | **Rate Limiting & Eval Tokens** | `backend/app/auth/rate_limit.py`, `backend/app/api/routes_eval.py` | `POST /api/eval/token` rate-limited per IP (`eval_token_rate_limit_per_min=10`) with `trusted_proxy_hops` awareness; raw token returned once and never logged. **Gap (`HF-09`)**: Empty IP keys in `_hits` dict are never evicted. |
| 8 | **Food Safety Engine (`DEC-05`)** | `backend/app/services/safety_service.py` | Complete 8-condition allergen matrix + deterministic `veg`/`egg`/`nonveg`/`jain` checks. Because `twiggy_genie_v1` sets `allergens_verified_complete=False`, any user with declared allergens fails closed (`UNKNOWN_ALLERGEN_COVERAGE`) across search, menu, cart, preview, and order placement. |
| 9 | **ETA & Operating Hours (`DEC-03`, `DEC-04`)** | `backend/app/services/eta_service.py` | Validates coordinate finiteness and WGS84 bounds; computes `Haversine * 1.35 @ 25 km/h` (10-min floor) or 20-min city fallback; evaluates `is_open` + `Asia/Kolkata` local minutes including overnight wrap-around schedules (`closes_at_minute < opens_at_minute`). |
| 10 | **Catalog & Prompt-Injection Isolation** | `backend/app/services/catalog_service.py`, `backend/app/api/routes_catalog.py` | Parameterized SQLAlchemy queries, escaped `ILIKE` wildcards, zero N+1 dish queries in `search_restaurants`, and explicit column projection that **never selects `restaurants.description`** (neutralizing all 8 dataset prompt-injection payloads at the SQL boundary). |
| 11 | **Transactional Cart Engine** | `backend/app/services/cart_service.py`, `backend/app/api/routes_cart.py`, `schemas/cart.py` | Race-safe `INSERT ... ON CONFLICT (user_id) DO NOTHING RETURNING id` + `SELECT ... FOR UPDATE` on `carts` then `cart_items ORDER BY dish_id FOR UPDATE`. Checks `cart_mutations` idempotency *before* `expected_version`, preserves `unit_price_paise_at_add` for drift visibility, and invalidates previews/confirmations on state change. |
| 12 | **Transactional Order Engine** | `backend/app/services/order_service.py`, `backend/app/api/routes_orders.py`, `schemas/order.py` | Revalidates openness, availability, safety, and live prices at preview, acknowledgement, and placement. Independent budget & high-value (`> 200000` paise) acknowledgements; `UNIQUE(orders.confirmation_id)` returns `409 CONFIRMATION_ALREADY_USED` + `existing_order_id` on replay; atomic cart clear + version increment on commit; deterministic `derive_order_status` and `PLACED`/`ACCEPTED`-only cancellation. |
| 13 | **Remote Streamable HTTP MCP (`/mcp`)** | `backend/app/mcp/server.py`, `backend/app/mcp/auth.py` | Official `mcp` SDK `FastMCP` (`stateless_http=True`, `json_response=True`, DNS-rebinding `TransportSecuritySettings`). Exposes exact 8 PRD tools; `MCPAuthASGIMiddleware` enforces bearer auth on every `/mcp` call and binds `ContextVar` `current_mcp_user` inside `try/finally`. |
| 14 | **AI Provider Adapters** | `backend/app/ai/provider.py`, `gemini_provider.py`, `groq_provider.py` | Provider-neutral event protocol, canonical `tc_{turn_seq}_{index}` IDs, strict tool-pairing validation, secret-safe `classify_provider_exception`, pre-output-only fallback (`FallbackAIProvider`), and terminal `PROVIDER_STREAM_INTERRUPTED` after partial text output. |
| 15 | **Genie Orchestration & Lease Fencing** | `backend/app/db/conversation_primitives.py`, `services/conversation_service.py`, `services/genie_orchestrator.py`, `ai/tool_registry.py` | 7-tool allowlist (`place_order` blocked with `TOOL_NOT_ALLOWED`); DB-backed `active_turn_id` fencing token (`90s` initial, `+60s` renewal, conditional writes/release); turn-boundary history window (`<= 20` msgs); live profile + cart system grounding; short-lived DB sessions per step. **Gaps (`HF-06`, `HF-11`)**: `deterministic_mutation_id` uses `turn_id` instead of `client_turn_id`; acknowledgement UX guidance in system prompt. |
| 16 | **Chat REST & SSE Streaming Layer** | `backend/app/api/routes_chat.py`, `schemas/chat.py` | 5 authenticated endpoints, `4000`-char message & `128`-char `client_turn_id` limits (`extra="forbid"`), 15s `: ping` keepalives, `X-Accel-Buffering: no`, disconnect cancellation, completed-turn SSE replay. **Gap (`HF-01`)**: `Depends(get_current_user)` holds `get_db` session open during stream. |
| 17 | **Logging & Secret Hygiene** | `backend/app/logging.py` | Structured JSON logs with `X-Request-ID`, recursive key redaction (`authorization`, `token_pepper`, `api_key`, etc.), Bearer/PostgreSQL URI scrubbing. **Gap (`HF-07`)**: Add `AQ.` Google API key regex pattern. |
| 18 | **Frontend Architecture & State Sync** | `frontend/src/contexts/*`, `frontend/src/lib/api/*` | Runtime type guards (`isCartResponse`, `isOrderPreviewResponse`, `isOrderResponse`, etc.), strict account-switch state resets across `AuthContext`, `CartContext`, `OrderPreviewContext`, `ConversationWorkspace`, and `/orders`, non-idempotent `401` retry block (`SESSION_REFRESHED_RETRY_REQUIRED`), mutation-vs-refresh race serialization in `CartContext`, and TTL/cart-version staleness detection in `OrderPreviewContext`. |
| 19 | **Frontend Accessibility & Responsive UX** | `frontend/src/app/**`, `frontend/src/components/**` | Semantic tokens, `:focus-visible` outlines, `prefers-reduced-motion` media rule, `tabular-nums` currency formatting, desktop 3-column + mobile drawer layouts. **Gaps (`HF-03`, `HF-04`)**: Drawer focus trap/restoration, `<main aria-live="polite">` chatter, small stepper touch targets. |
| 20 | **Test Suites & Deployment Readiness** | `backend/tests/*`, `frontend/src/**/*.test.*`, `playwright.config.ts` | Backend: **230/230 pytest tests passing** on disposable Docker PostgreSQL 17. Frontend: **13/13 Vitest files (65/65 tests) passing**, `tsc --noEmit`, `eslint`, and `next build` clean. **Gaps (`HF-08`, `HF-10`)**: `frontend/tests/e2e/` not yet created; Vitest worker pool cap needed on Windows; Render/Vercel env checklist & `MCP_ALLOWED_HOSTS` runtime verification required. |

---

## 3. Inspection Coverage & Existing Verification Baseline

### 3.1 Source Inspection Coverage
- **Backend Python runtime source (`backend/app/**`, `backend/alembic/**`):** **100% of runtime modules inspected** (`config.py`, `main.py`, `logging.py`, `db/base.py`, `db/session.py`, `db/models.py`, `db/conversation_primitives.py`, `alembic/env.py`, `alembic/versions/0001..0005`, `auth/jwt_auth.py`, `auth/token_auth.py`, `auth/dependencies.py`, `auth/rate_limit.py`, `services/safety_service.py`, `services/eta_service.py`, `services/profile_service.py`, `services/catalog_service.py`, `services/cart_service.py`, `services/order_service.py`, `services/conversation_service.py`, `services/genie_orchestrator.py`, `ai/provider.py`, `ai/gemini_provider.py`, `ai/groq_provider.py`, `ai/tool_registry.py`, `mcp/auth.py`, `mcp/server.py`, `api/health.py`, `api/routes_profile.py`, `api/routes_eval.py`, `api/routes_catalog.py`, `api/routes_cart.py`, `api/routes_orders.py`, `api/routes_chat.py`, `schemas/catalog.py`, `schemas/cart.py`, `schemas/order.py`, `schemas/chat.py`, `scripts/seed_dataset.py`).
- **Frontend TypeScript/React source (`frontend/src/**`, configs):** **100% of runtime pages, contexts, components, API modules, and build/test configs inspected** (`package.json`, `tsconfig.json`, `next.config.ts`, `eslint.config.mjs`, `vitest.config.ts`, `playwright.config.ts`, `app/globals.css`, `app/layout.tsx`, `app/page.tsx`, `app/c/[conversationId]/page.tsx`, `app/auth/page.tsx`, `app/profile/page.tsx`, `app/orders/page.tsx`, `app/orders/[orderId]/page.tsx`, `contexts/AuthContext.tsx`, `contexts/CartContext.tsx`, `contexts/OrderPreviewContext.tsx`, `components/ui/primitives.tsx`, `components/chat/*`, `components/cart/*`, `components/orders/*`, `lib/supabase.ts`, `lib/format.ts`, `lib/api/*`).
- **Governance & Planning Docs:** `AGENTS.md`, `DECISIONS.md`, `ENVIRONMENT_SETUP.md`, `RISK_REGISTER.md`, `.env.example`, `.gitignore`, and Phase 5 / Phase 6 / Phase 6.5 architecture & contract specifications. (Secret-bearing `.env` / `.env.local` files were intentionally never read.)

### 3.2 Existing Test & Build Baseline
| Suite / Check | Observed Baseline | Notes |
|---|---|---|
| Backend Pytest (Disposable Docker PG 17) | **230 passed, 0 failed, 0 skipped** | Covers Phases 1–6.4 including real PG row locks, idempotency, retention, MCP Streamable HTTP, and conversation leases. |
| Alembic Migration Head | **`0005_phase6_conversations`** | Linear chain `0001 -> 0002 -> 0003 -> 0004 -> 0005` verified on disposable PG 17; pending execution on live Supabase `MIGRATION_DATABASE_URL` once Phase 6 is committed/approved. |
| Frontend TypeScript (`npm run typecheck`) | **PASS (`0` errors)** | Strict mode (`strict: true`). |
| Frontend ESLint (`npm run lint`) | **PASS (`0` errors)** | ESLint 9 + `eslint-config-next`. |
| Frontend Vitest (`npx vitest run --maxWorkers=2`) | **13 files, 65 passed, 0 failed** | Default unbounded `npm test` intermittently hits Windows fork-pool startup timeouts (`HF-10`). |
| Frontend Production Build (`npm run build`) | **PASS** | All routes (`/`, `/auth`, `/profile`, `/c/[conversationId]`, `/orders`, `/orders/[orderId]`) compile cleanly. |
| Playwright Live E2E (`npm run test:e2e`) | **NOT YET IMPLEMENTED (`0` specs)** | `frontend/tests/e2e/` is planned for Phase 6.5.5-B (`HF-08`). |

---

## 4. Cross-Boundary Commerce Integrity Verification

| Security / Commerce Invariant | Enforcement Point(s) | Verification Verdict |
|---|---|---|
| **No floating-point money** | `models.py` (`Integer` paise), `cart_service.py`, `order_service.py`, `frontend/src/lib/format.ts` | **VERIFIED** — All monetary math uses integer paise; UI formats paise via integer division/modulo or `Intl.NumberFormat`. |
| **Web AI cannot place orders (`DEC-11`)** | `backend/app/ai/tool_registry.py:42-50, 232-240` | **VERIFIED** — `GENIE_ALLOWED_TOOLS` has 7 tools; `place_order` returns `TOOL_NOT_ALLOWED`; placement requires `POST /api/orders/confirm` with `confirmation_id`. |
| **Fail-closed diet & allergen safety (`DEC-05`)** | `safety_service.py`, `catalog_service.py`, `cart_service.py`, `order_service.py` | **VERIFIED** — Enforced identically at discovery, menu, cart mutation, order preview, acknowledgement, and order placement. |
| **Prompt-injection isolation (`RSK-03`)** | `catalog_service.py:217-231`, `cart_service.py:139-155`, `conversation_service.py:239-242` | **VERIFIED** — `restaurants.description` is never queried in discovery, menu, cart, or order paths. |
| **Single-use confirmation & replay (`DEC-02`, `RSK-08`)** | `order_service.py:678-805`, `models.py` (`uq_orders_confirmation_id`), `OrderPreviewContext.tsx:419-424` | **VERIFIED** — Duplicate confirm returns `409 CONFIRMATION_ALREADY_USED` + `existing_order_id`, and frontend navigates cleanly to `/orders/{existing_order_id}`. |
| **Deadlock-free PostgreSQL lock ordering** | `cart_service.py:394-419`, `order_service.py:553-715` | **VERIFIED** — Every cart/checkout transaction acquires `carts FOR UPDATE` -> `cart_items ORDER BY dish_id FOR UPDATE` -> `preview/confirmations`. |
| **No cross-user state leakage** | Backend SQL `WHERE user_id = :auth_user_id`; Frontend `RESET_FOR_USER` in `CartContext`, `OrderPreviewContext`, `ConversationWorkspace`, `/orders` | **VERIFIED** — Backend returns `404` on unowned resources; frontend aborts in-flight controllers and clears memory immediately on `user?.id` change. |
