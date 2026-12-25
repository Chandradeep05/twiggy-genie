# Twiggy Genie — Proposed Architecture (`PROPOSED_ARCHITECTURE.md`)

**Date:** 2026-12-24  
**Status:** Reconciled Baseline (`[PROPOSED]` — aligned with [`DECISIONS.md`](./DECISIONS.md))

---

## 1. Architectural Style

**Modular Monolith** (per PRD §4, `AGENTS.md` §16, `DECISIONS.md`):
- **Single Backend Service:** Python (`3.12` preferred, `3.11` fallback; `DEC-01`) + FastAPI + Pydantic deployed on an always-on backend (`DEC-08`). Exposes REST endpoints (`/api/*`), distinct health probes (`/health/live`, `/health/ready`, `/health`), Genie chat SSE endpoint (`/api/chat`), dedicated server confirmation endpoint (`POST /api/orders/confirm`), and remote Streamable HTTP MCP server (`/mcp`).
- **Single Database:** Supabase PostgreSQL accessed exclusively by the FastAPI backend (`DEC-10`: RLS deferred post-hackathon; service-role + strict application-layer ownership scoping).
- **Single Frontend Application:** Next.js App Router + TypeScript + Tailwind CSS on Vercel.
- **Single Source of Truth:** All commerce logic, integer-paise math (`total_paise = subtotal_paise + 3000`; `DEC-02`), fail-closed dietary/allergen safety (`DEC-05`), ETA (`DEC-03`), lifecycle simulation (`DEC-04`), and PostgreSQL transactions live exclusively in backend **Domain Services** (`backend/app/services/`).

---

## 2. System Architecture Diagram

```mermaid
flowchart TB
    subgraph Clients["External & Web Clients"]
        WebUser["Web User Browser"]
        ExtMCP["External MCP Clients (Inspector / Cursor / Claude Desktop)"]
    end

    subgraph Vercel["Vercel Hosting"]
        NextJS["Next.js App Router (TypeScript + Tailwind)\nAuth UI | SSE Chat | Tool Trace | Live Cart | Explicit Confirm | Tracker"]
    end

    subgraph Render["Always-On Render Hosting — Single FastAPI Modular Monolith"]
        direction TB
        AuthMW["Deterministic Credential Classifier & Rate Limiter\n(1. Supabase JWT Verifier -> 401 on invalid JWT, NO fallthrough\n2. HMAC-SHA256(TOKEN_PEPPER) Lookup for Opaque Tokens\n3. IP Rate Limiter on /api/eval/token)"]

        subgraph Interfaces["Thin Transport Adapters"]
            HealthEP["Health Probes\n/health/live | /health/ready | /health"]
            REST["REST API (/api/*)\nprofile, catalog, cart, preview, POST /api/orders/confirm, orders, eval/token"]
            ChatEP["Genie SSE (/api/chat)\nServer Confirmation Gate"]
            MCPEP["Streamable HTTP (/mcp)\nExact 8 Tools | Session Identity Isolated"]
        end

        subgraph Agent["Provider-Neutral AI Gateway"]
            Gateway["Orchestrator (<= 8 tool calls | 1 retry)\nPreserves completed mutation results across fallback"]
            Gemini["Gemini (Primary)"]
            Groq["Groq (Fallback: timeout/429/5xx)"]
        end

        subgraph Domain["Authoritative Domain Services (PostgreSQL-Backed)"]
            ProfileSvc["Profile & HMAC Token Service"]
            SafetySvc["Fail-Closed Diet & Allergen Engine"]
            CatalogSvc["Catalog Service (Strips descriptions from AI)"]
            CartSvc["Race-Safe Cart & Versioning Service"]
            OrderSvc["Preview, Confirmation & Atomic Order Service\n(Lock Order: confirmations -> carts)"]
            ETASvc["ETA & Injectable-Clock Lifecycle Simulator"]
        end
    end

    subgraph Data["Supabase Platform"]
        SupaAuth["Supabase Auth"]
        PG["Supabase PostgreSQL (Backend-Only Ownership; RLS Deferred)\nusers, profiles, api_tokens, restaurants, dishes,\ncarts, cart_items, cart_mutations, confirmations, orders, order_items"]
    end

    WebUser -->|HTTPS + Supabase Session| NextJS
    WebUser -->|Login/Signup| SupaAuth
    NextJS -->|REST + SSE /api/chat + JWT| AuthMW
    ExtMCP -->|Streamable HTTP /mcp + Opaque Bearer| AuthMW

    AuthMW --> REST
    AuthMW --> ChatEP
    AuthMW --> MCPEP

    ChatEP --> Gateway
    Gateway --> Gemini
    Gateway -.->|Fallback without mutation replay| Groq
    Gateway -->|7 Genie-Callable Tools ONLY\n(place_order EXCLUDED)| Domain

    REST --> Domain
    REST -->|Explicit User Confirm Action| OrderSvc
    MCPEP -->|8 MCP Tools| Domain

    Domain -->|INSERT ON CONFLICT + SELECT FOR UPDATE| PG
    AuthMW -.->|JWKS / JWT Verify| SupaAuth
```

---

## 3. System & Module Boundaries

| Layer | Module / Path | Responsibility | Must NOT Do |
|---|---|---|---|
| **Frontend** | `frontend/src/` | Auth UI, profile editor, SSE chat, tool trace, live cart, explicit confirmation button/modal, order tracker | Calculate authoritative totals, store secrets (`NEXT_PUBLIC_*` secret banned), or place orders without explicit user confirmation |
| **Health** | `backend/app/api/routes_health.py` | Distinct `/health/live` (process alive), `/health/ready` & `/health` (DB `SELECT 1` readiness) | Report healthy when DB connection fails |
| **Auth Boundary** | `backend/app/auth/` | Deterministic credential classification (JWT vs opaque token), `HMAC-SHA256(TOKEN_PEPPER, token)` verification, IP rate limiting | Allow invalid JWTs to fall through into opaque-token auth; accept caller-supplied `user_id` |
| **MCP Boundary** | `backend/app/mcp/` | Streamable HTTP `/mcp` exposing exact **8** typed tools; binds session identity from bearer token | Expose `user_id` param, duplicate domain rules, or claim backend proof of external human consent |
| **AI Gateway** | `backend/app/ai/` | Provider-neutral interface, Gemini primary + Groq fallback, max 8 tool iterations, 1 retry, preserves mutation results on fallback | Expose `place_order` to Genie LLM (**7 tools only**); replay completed mutations; return `restaurants.description` |
| **Domain Services** | `backend/app/services/` | Safety checks, catalog, race-safe cart, fees (`+3000` paise), ETA, preview/confirmations, atomic orders, lifecycle | Call LLMs or use process-local locks/in-memory state for commerce |
| **Persistence** | `backend/app/db/` | SQLAlchemy async pool, Alembic migrations, PostgreSQL transactions & row locks | Use SQLite/in-memory substitutes for concurrency guarantees |

---

## 4. Critical Boundary Designs

### 4.1 Deterministic Authentication Classification & Token Security (`DEC-06`)
1. **Deterministic Credential Classification:**
   - Web endpoints (`/api/profile`, `/api/cart*`, `/api/orders*`, `/api/chat`) expect Supabase Auth JWTs (three-segment `header.payload.signature` tokens) or explicitly classified auth schemes.
   - **No Fallthrough Rule:** If a credential is classified as a JWT (or arrives on a JWT-authenticated route) and fails signature/expiry/issuer verification, the resolver immediately returns `401 UNAUTHENTICATED`. It **never** falls through to opaque-token lookup.
   - Remote `/mcp` accepts **opaque bearer tokens** (`tg_...` prefix or non-JWT opaque token) validated via `HMAC-SHA256(TOKEN_PEPPER, raw_token)` against `api_tokens` (`revoked_at IS NULL AND expires_at > NOW()`).
   - **Isolation:** Every service/repository call receives `auth_user.user_id` strictly from verified credentials. Tool schemas never accept `user_id`.
2. **`TOKEN_PEPPER` Management & Rotation Impact:**
   - `TOKEN_PEPPER` must be >= 32 random bytes (`openssl rand -hex 32`), stored only in `backend/.env` / secret manager, never logged.
   - **Rotation Impact:** Because tokens are stored as `HMAC-SHA256(TOKEN_PEPPER, raw_token)`, rotating `TOKEN_PEPPER` immediately invalidates all existing opaque `api_tokens` unless a temporary dual-pepper verification window (`TOKEN_PEPPER_PREVIOUS`) is supported during rotation. For hackathon operations, rotation requires re-issuing MCP/eval tokens.

### 4.2 Food Safety & Prompt-Injection Boundary (`DEC-05`)
- **Allergen Completeness & 8-Condition Enforcement Matrix (Never Collapsed to a Naive Boolean):**
  Applied identically across search, menu retrieval, cart mutations, order preview, and order placement; an LLM can never override backend results. A non-empty `allergens` array is **not** automatically treated as exhaustive (`dishes.allergens_verified_complete = FALSE` for `twiggy_genie_v1`):
  1. **Explicit allergen conflict** → reject dish (`ALLERGEN_CONFLICT`).
  2. **Verified complete, valid non-conflicting data (`allergens_verified_complete = TRUE`)** → may pass the represented-allergen check.
  3. **Incomplete / unverified populated `allergens` array (`allergens_verified_complete = FALSE`)** → `UNKNOWN` (`UNKNOWN_ALLERGEN_COVERAGE`); never claim verified safety merely because declared allergen is absent.
  4. **Empty allergen array (`[]`)** → `UNKNOWN` (`UNKNOWN_ALLERGEN_COVERAGE`); never claim verified safety.
  5. **Missing allergen field (`NULL`/omitted)** → `UNKNOWN`; fail closed (`UNKNOWN_ALLERGEN_COVERAGE`).
  6. **Malformed allergen field** → `UNKNOWN`; fail closed (`UNKNOWN_ALLERGEN_COVERAGE`).
  7. **User declares unsupported allergen** (outside the 7 tracked slugs, e.g., `fish`, `sesame`) → fail closed (`UNKNOWN_ALLERGEN_COVERAGE`).
  8. **Cross-contamination information unavailable** → never guarantee allergen-free food.
  - **Eligibility Rule:** For any user with declared allergens, `UNKNOWN` allergen data (incomplete/unverified populated arrays, `[]`, missing, or malformed) must **not** pass the safety eligibility check.
- **Untrusted Catalog Isolation:** `restaurants.description` (containing 8 prompt injections) is stripped from all AI tool outputs. All catalog strings are treated as untrusted data and never influence permissions, instructions, or identity.

### 4.3 Genie Confirmation Gate vs External MCP (`DEC-11`)
- **Genie Web App (7 LLM-Callable Tools):**
  1. User requests food -> Genie calls `search_restaurants` / `get_menu` / `add_to_cart` / `view_cart` / `preview_order` / `track_order` / `cancel_order` (**`place_order` is NOT in Genie's tool registry**).
  2. `preview_order` computes authoritative paise total (`subtotal_paise + 3000`) and ETA (`coordinate_estimate` or `city_estimate`), checks > ₹2,000 (`200000` paise) `HIGH_VALUE_CONFIRMATION_REQUIRED`, and binds a 5-min `confirmations` row to `(user_id, cart_id, cart_version, total_paise)`.
  3. Frontend displays the itemized preview card (and > ₹2,000 explicit checkbox/re-preview if required; high-value acknowledgement alone never places the order).
  4. User clicks the dedicated confirmation action -> `POST /api/orders/confirm` validates `confirmation_id` + `user_id` and executes atomic `place_order`. Conversational "yes" alone cannot trigger placement.
- **External `/mcp` (Exact 8 Tools):**
  - Exposes all 8 mandatory tools including `place_order`, authenticated via opaque bearer token and scoped to token owner.
  - **Documented Limitation:** Backend cannot universally prove human consent inside arbitrary third-party MCP clients; the external client's own tool-approval prompt serves as the human authorization gate.

### 4.4 Race-Safe Cart Initialization, PostgreSQL Concurrency & Lock Ordering
- **No Process-Local Locks:** Zero Python `asyncio.Lock`, in-memory dicts, or frontend state used as commerce authority.
- **Race-Safe Cart Initialization:** `add_to_cart` executes:
  ```sql
  INSERT INTO carts (id, user_id, restaurant_id, version)
  VALUES (:id, :user_id, NULL, 1)
  ON CONFLICT (user_id) DO NOTHING;
  ```
  followed immediately inside the same transaction by `SELECT ... FROM carts WHERE user_id = :user_id FOR UPDATE`. Simultaneous first-time cart mutations never fail with duplicate-key errors or skip locking.
- **Mutation Safety:** Checks `(cart_id, mutation_id)` in `cart_mutations` (unique constraint), enforces single-restaurant rule (`DIFFERENT_RESTAURANT`), validates diet/allergen/open status, updates `cart_items`, increments `carts.version`, and marks any unused prior confirmations for that cart superseded.
- **Atomic Order Placement & Fixed Lock Order:**
  To prevent deadlocks and dual-confirmation races:
  1. **Always acquire locks in fixed order:** `confirmations` (`SELECT ... FOR UPDATE`) **first**, then `carts` (`SELECT ... FOR UPDATE`). (Note: `add_to_cart` also locks `carts` and invalidates unused `confirmations` *after* locking `carts` via `UPDATE confirmations SET invalidated_at = NOW() WHERE cart_id = :cid AND used_at IS NULL`, or never acquires a lock on `confirmations` before `carts` — wait: to guarantee strict deadlock freedom, `add_to_cart` updates `confirmations` only after holding `carts`, while `place_order` locks `confirmations` first ONLY by `id`, or even cleaner: **both `add_to_cart` and `place_order` acquire `SELECT ... FOR UPDATE` on `carts` FIRST, then `confirmations`!**)
  - *Check that!* Let's verify:
    - If `add_to_cart` locks `carts` (`FOR UPDATE`), mutates `cart_items`, increments `carts.version`, and updates `confirmations WHERE cart_id = :cid AND used_at IS NULL`...
    - And `place_order` first reads `confirmation.cart_id` (or joins `carts` via `user_id`!), locks `carts WHERE user_id = :uid FOR UPDATE` **FIRST**, and then locks `confirmations WHERE id = :conf_id FOR UPDATE` **SECOND**...
    - Then **EVERY** transaction in the entire system locks **`carts` -> `confirmations`** in the exact same order! Zero circular wait = **mathematically deadlock-free**!
  2. Verify `confirmation.user_id == auth_user_id`, `used_at IS NULL`, `invalidated_at IS NULL`, `expires_at > NOW()`, `confirmation.cart_version == cart.version`, and `cart_items` non-empty.
  3. If `orders` already has `confirmation_id` -> return `ALREADY_USED` + `existing_order_id`.
  4. Re-validate restaurant (`is_open`, IST `open_hours`), dish availability, current `price_paise` parity (`total_paise` match), diet, and allergens.
  5. Insert `orders` (`UNIQUE(confirmation_id)`) + immutable `order_items`; mark `confirmations.used_at = NOW()`; clear `cart_items`, set `carts.restaurant_id = NULL`, and **increment `carts.version`** (so any second confirmation issued for the prior `cart_version` immediately fails with `CONFIRMATION_STALE`!).
  6. Commit (any exception rolls back everything cleanly).

### 4.5 AI Provider Fallback Without Mutation Replay
- Gateway uses provider-neutral `TurnState(messages, executed_tool_calls, mutation_ledger)`.
- Transient failures (`Timeout`, HTTP `429`, `5xx`) trigger up to 1 controlled retry / fallback from Gemini to Groq.
- Because tool execution happens inside the orchestrator and completed tool results (including `add_to_cart` / `cancel_order`) are appended to `TurnState`, the fallback provider resumes strictly from the updated conversation/tool-result state and **never replays** completed commerce mutations.

### 4.6 Canonical Error Code Registry (Shared Across REST, MCP, Domain, AI)

| Error Code | HTTP Status | Meaning & Next Step |
|---|---|---|
| `UNAUTHENTICATED` | 401 | Missing, malformed, invalid, expired, or revoked credential (no JWT->opaque fallthrough). |
| `FORBIDDEN` | 403 | Authenticated user attempted access/mutation on another user's resource. |
| `NOT_FOUND` | 404 | Restaurant, dish, cart item, confirmation, or order ID does not exist (for this user). |
| `RESTAURANT_CLOSED` | 409 | `is_open=false` or current IST time outside `open_hours` (including overnight `18:00-02:00`). |
| `DISH_UNAVAILABLE` | 409 | Dish marked `is_available=false`. |
| `DIETARY_RESTRICTION` | 422 | Dish violates user's dietary profile (`veg`, `egg`, `jain`). |
| `ALLERGEN_CONFLICT` | 422 | Dish contains user's declared allergen. |
| `UNKNOWN_ALLERGEN_COVERAGE` | 422 | Allergen missing/malformed or outside the 7 supported dataset categories (fail closed). |
| `DIFFERENT_RESTAURANT` | 409 | Cart already holds items from another restaurant; user must confirm clearing cart first. |
| `BUDGET_EXCEEDED` | 422 | `total_paise` exceeds applicable budget without explicit user approval. |
| `HIGH_VALUE_CONFIRMATION_REQUIRED` | 409 | `total_paise > 200000` (₹2,000); requires `acknowledge_high_value=true` re-preview. |
| `CONFIRMATION_EXPIRED` | 410 | Confirmation exceeded 5-minute TTL. |
| `CONFIRMATION_STALE` | 409 | Cart version, availability, or prices changed since preview (or superseded by prior placement). |
| `ALREADY_USED` | 409 | Confirmation already consumed; response includes existing `order_id`. |
| `ORDER_NOT_CANCELLABLE` | 409 | Order is in `PREPARING`, `OUT_FOR_DELIVERY`, `DELIVERED`, or `CANCELLED`. |
| `RATE_LIMITED` | 429 | IP rate limit exceeded on `/api/eval/token`. |
| `PROVIDER_UNAVAILABLE` | 503 | Both Gemini and Groq failed transiently; commerce state preserved untouched. |

---

## 5. Deployment Topology, Database Ownership & Connection Verification (`DEC-08`, `DEC-10`, `OPS-01`)

| Component | Host | Configuration Notes |
|---|---|---|
| Frontend Web App | **Vercel** | Next.js App Router; strictly public `NEXT_PUBLIC_*` vars (`frontend/.env.local`) |
| Backend Monolith + `/mcp` | **Render** (always-on tier) | Single FastAPI service; distinct `/health/live` & `/health/ready` (`/health`); Python `3.12` (or `3.11` fallback) |
| Database & Auth | **Supabase** | Managed PostgreSQL + Supabase Auth; periodic `pg_dump` backup outside Git |

- **Backend-Only Database Ownership & Deferred RLS (`DEC-10`):** FastAPI is the sole writer to all 11 PostgreSQL tables. Complex RLS policies remain explicitly deferred post-hackathon; all user isolation is enforced in backend domain services and verified via IDOR tests.
- **Database Connection Modes (`OPS-01`):**
  - **Runtime (`DATABASE_URL`):** Supabase Session Pooler or Transaction Pooler (from Supabase Dashboard -> Connect; Transaction Pooler requires disabling `psycopg` prepared statements via `prepare_threshold=None`).
  - **Migrations (`MIGRATION_DATABASE_URL`):** Direct PostgreSQL connection for Alembic (`alembic upgrade head`).
  - **Isolated Tests (`TEST_DATABASE_URL`):** Dedicated real PostgreSQL instance (`DEC-07`) for transaction, row-lock, and barrier concurrency tests.
- **Pending Verification:** Real Supabase Pooler + Alembic + `psycopg` compatibility and PostgreSQL transaction/lock/concurrency tests have **not been executed yet** and remain `NOT RUN` / `OPS-01` until Phase 0/1.
