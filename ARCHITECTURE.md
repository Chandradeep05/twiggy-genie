# Architecture Overview — Twiggy Genie

Twiggy Genie is implemented as a **single FastAPI modular monolith** paired with a **Next.js 15 App Router frontend** and a **PostgreSQL database**. Both the Web Genie conversational agent and the Streamable HTTP MCP server delegate exclusively to the same authoritative domain services (`catalog_service`, `safety_service`, `cart_service`, `order_service`, `eta_service`, `profile_service`, `conversation_service`).

---

## 1. System Architecture

```mermaid
flowchart LR
    WebUser["Web Browser User"] --> NextUI["Next.js 15 Frontend (App Router)"]
    NextUI -->|"Supabase Auth PKCE / JWT"| SupaAuth["Supabase Auth"]
    NextUI -->|"REST + SSE + Bearer JWT"| FastAPI["FastAPI Modular Monolith"]

    MCPClient["External MCP Client (Inspector / Cursor)"] -->|"Streamable HTTP POST /mcp + tg_ Bearer Token"| MCPAuth["MCPAuthASGIMiddleware + Host Allowlist"]
    MCPAuth --> FastMCPServer["FastMCP 8-Tool Server (/mcp)"]

    FastAPI --> DomainServices["Authoritative Commerce Domain Services"]
    FastMCPServer --> DomainServices
    FastAPI --> GenieOrch["GenieOrchestrator (7-Tool Loop)"]
    GenieOrch --> DomainServices

    GenieOrch --> AIGateway["FallbackAIProvider + CircuitBreaker"]
    AIGateway -->|"Primary (v1beta)"| Gemini["GeminiProvider (gemini-3.1-flash-lite)"]
    AIGateway -->|"Pre-Output Fallback"| Groq["GroqProvider (openai/gpt-oss-120b)"]

    DomainServices --> Postgres["PostgreSQL 17 / Supabase PostgreSQL (RLS 0007)"]
```

---

## 2. Repository Module Layout

### Backend (`backend/app/`)
- **`main.py`:** Constructs FastAPI, attaches `RequestIDMiddleware` and `CORSMiddleware`, mounts health/API routers, and mounts `MCPAuthASGIMiddleware`-wrapped `FastMCP.streamable_http_app()` at `/`.
- **`config.py`:** `Settings` (`pydantic-settings`), reading runtime config from `backend/.env` or process environment (`DATABASE_URL`, `MIGRATION_DATABASE_URL`, `TEST_DATABASE_URL`, `SUPABASE_*`, `TOKEN_PEPPER`, `GEMINI_*`, `GROQ_*`, `AI_REQUEST_TIMEOUT_SECONDS`, `AI_MAX_TOOL_ITERATIONS`, `MCP_ALLOWED_HOSTS`, `CORS_ORIGINS`, `TRUSTED_PROXY_HOPS`).
- **`db/models.py` & `db/session.py` & `db/conversation_primitives.py`:** SQLAlchemy ORM models, pooled SQLAlchemy engine (`prepare_threshold=None`, `pool_pre_ping=True`, `pool_size=5`, `max_overflow=5`), atomic turn-lease acquisition (`acquire_turn_lease`), lease renewal, fenced message append, and release.
- **`auth/`:** Deterministic JWT vs. opaque `tg_` bearer classification (`dependencies.py`, `jwt_auth.py`, `token_auth.py`, `rate_limit.py`). Failed JWTs return `401 UNAUTHENTICATED` immediately without opaque-token fallthrough.
- **`services/`:**
  - `safety_service.py`: Dietary compatibility (`veg`, `egg`, `nonveg`, `jain`), controlled allergen synonym normalization, clause-based multilingual English/Hindi/Hinglish chat constraint & lethality extraction, ambiguous-symptom clarification detection, and canonical 8-condition `DEC-05` allergen checks.
  - `catalog_service.py`: Parameterized SQL restaurant discovery (including `restaurant_query`), dish search, and paginated/filtered menu retrieval (`page`, `page_size`, `veg_type`, `dish_query`) excluding untrusted `restaurants.description` from AI payloads.
  - `eta_service.py`: IST (`Asia/Kolkata`) operating-hours evaluator (including overnight schedules) + injectable evaluation clock (`override_eval_clock`) + Haversine/city ETA simulator (`DEC-03`).
  - `cart_service.py`: `INSERT ... ON CONFLICT DO NOTHING` + `SELECT ... FOR UPDATE` cart locking, monotonic `carts.version`, `mutation_id` idempotency with safety-inclusive fingerprints, authoritative authenticated-user / active-cart temporary safety restrictions (`carts.active_diet`, `carts.active_allergens`, mirrored across conversations) surviving conversation switches/deletion, explicit restriction retraction/promotion helpers, and server-side total calculation.
  - `order_service.py`: 5-minute `order_preview_sessions`, authoritative checkout safety validation strictly against `Profile + Cart` (validating optional `conversation_id` ownership without letting it alter/bypass safety rules), budget warning (`BUDGET_EXCEEDED`) and `> ₹2,000` (`200000` paise) acknowledgements, mandatory `approval_channel`, deadlock-free `carts -> confirmations` row locking, `UNIQUE(orders.confirmation_id)`, `CONFIRMATION_ALREADY_USED` replay lookup, and `DEC-04` deterministic time-derived status progression.
  - `conversation_service.py`: Conversation CRUD, turn-boundary history windowing (`DEFAULT_HISTORY_MAX_MESSAGES = 20`), interrupted unpaired `tool_call` filtering (`rows_to_provider_messages`), and grounded `build_system_prompt()` separating persistent profile from active cart / conversation restrictions.
  - `genie_orchestrator.py`: Lease-fenced multi-iteration tool loop (`max_tool_calls_per_turn = 12`, `tool_timeout_seconds = 10.0`, `ai_max_tool_iterations = 8`), user-scoped active-cart constraint recording via conversation entrypoints, duplicate recovered-turn `add_to_cart` protection, and `SET LOCAL statement_timeout='10000'` / `lock_timeout='5000'` per tool DB session.
- **`ai/`:** `provider.py` (`FallbackAIProvider`, error classification, telemetry), `gemini_provider.py` (`v1beta`, camelCase `functionDeclarations`, thought signatures, `HttpRetryOptions(attempts=1)`), `groq_provider.py` (`AsyncGroq(max_retries=0)`, incremental tool-call assembly), and `tool_registry.py` (`GENIE_ALLOWED_TOOLS`, `normalize_search_filters`, `compact_tool_payload`).
- **`mcp/`:** `server.py` (8-tool async `FastMCP` server offloading sync DB work via `anyio.to_thread.run_sync` with `after_begin` PG timeout listener and shared `normalize_search_filters`), `auth.py` (`MCPAuthASGIMiddleware` offloading sync DB/JWKS verification via `anyio.to_thread.run_sync` + `current_mcp_user` ContextVar).
- **`scripts/`:** `seed_dataset.py` (idempotent catalog ingestion) and `run_eval.py` (isolated evaluation harness supporting `--provider auto|gemini|groq`).
- **`alembic/versions/`:** Ordered schema migrations `0001_initial_phase1` through `0008_clarification_persistence` (`0008` persists `carts.pending_clarification` across turns and routes).

### Frontend (`frontend/src/`)
- **Pages (`app/`):** `/` & `/c/[conversationId]` (chat + live cart + order drawer workspace), `/auth` & `/auth/callback` (Supabase login/signup + PKCE code exchange), `/profile` (diet, allergen, city, delivery address, budget management), `/orders` & `/orders/[orderId]` (history, `DEC-04` tracking with visibility-aware 10s polling, cancellation).
- **State & Components:** `AuthContext`, `CartContext`, `OrderPreviewContext`, `OrderPreviewDrawer`, `LiveCartPanel` / `CartDrawer`, `ConversationWorkspace`, and `useDialogFocusTrap`.

---

## 3. Authenticated REST Endpoints vs. Tool Surfaces

### Web / API Endpoints (`backend/app/api/`)
- **Health:** `GET /health/live`, `GET /health/ready` (verifies `SELECT 1`, all `15` public tables, and `alembic_version == 0008_clarification_persistence`), `GET /health`.
- **Auth, Profile & Restrictions:** `GET /api/auth/me`, `GET /api/profile`, `PUT /api/profile`, `GET /api/restrictions`, `POST /api/restrictions/promote`, `POST /api/restrictions/clarify`.
- **Catalog:** `GET /api/restaurants`, `GET /api/dishes`, `GET /api/restaurants/{restaurant_id}/menu`.
- **Cart:** `GET /api/cart`, `POST /api/cart/items`, `DELETE /api/cart`, `DELETE /api/cart/restrictions`.
- **Orders:** `POST /api/orders/preview`, `POST /api/orders/preview/{preview_session_id}/acknowledge`, `POST /api/orders/confirm`, `GET /api/orders`, `GET /api/orders/{order_id}`, `POST /api/orders/{order_id}/cancel`.
- **Conversations:** `POST /api/conversations`, `GET /api/conversations`, `GET /api/conversations/{conversation_id}`, `DELETE /api/conversations/{conversation_id}`, `DELETE /api/conversations/{conversation_id}/restrictions`, `POST /api/conversations/{conversation_id}/messages` (SSE stream).
- **Evaluation:** `POST /api/eval/token` (IP rate-limited atomic provisioning of an `is_eval=true` user + scoped `tg_` token).

### Web Genie vs. External MCP Tools

| Tool Name | Web Genie (7 Tools) | MCP `/mcp` (8 Tools) | Backing Service |
|---|:---:|:---:|---|
| `search_restaurants` | Yes | Yes | `catalog_service.search_restaurants` (shared `normalize_search_filters`) |
| `get_menu` | Yes | Yes | `catalog_service.get_restaurant_menu` |
| `add_to_cart` | Yes | Yes | `cart_service.mutate_cart` |
| `view_cart` | Yes | Yes | `cart_service.view_cart` |
| `preview_order` | Yes (`approval_channel="pending"`) | Yes | `order_service.preview_order` |
| `place_order` | **Excluded (`TOOL_NOT_ALLOWED`)** | Yes | `order_service.place_order` |
| `track_order` | Yes | Yes | `order_service.get_order` / `list_orders` |
| `cancel_order` | Yes | Yes | `order_service.cancel_order` |

**Why Web Genie excludes `place_order`:** Conversational text ("yes, order it") and untrusted catalog descriptions can never authorize a real-user web purchase. Web Genie may call `preview_order` (`approval_channel="pending"`, `confirmation_id=None` for real users), after which the frontend opens `OrderPreviewDrawer`, creates a `web_human` preview via `POST /api/orders/preview`, collects any required budget/high-value acknowledgements, and places the order only when the user clicks **Confirm & Place Order** (`POST /api/orders/confirm`).

---

## 4. Lifecycle Diagrams

### 4.1 Conversation & Tool-Call Lifecycle

```mermaid
sequenceDiagram
    participant UI as "Next.js Chat UI"
    participant Route as "POST /api/conversations/:id/messages"
    participant Orch as "GenieOrchestrator"
    participant DB as "PostgreSQL"
    participant LLM as "FallbackAIProvider"
    participant Tools as "execute_genie_tool"

    UI->>Route: "POST content + client_turn_id (JWT)"
    Route->>DB: "Read-only precheck (404 / 409)"
    Route->>Orch: "Start streaming SSE turn"
    Orch->>DB: "acquire_turn_lease (FOR UPDATE)"
    Orch->>DB: "extract constraints, load profile/cart & trimmed history"
    loop "Up to AI_MAX_TOOL_ITERATIONS (default 8)"
        Orch->>DB: "renew_turn_lease"
        Orch->>LLM: "stream_turn(messages, 7 tool schemas)"
        alt "Model requests tool_call"
            Orch->>DB: "append tool_call + run execute_genie_tool (10s timeout)"
            Orch->>Tools: "Dispatch to domain service (SET LOCAL timeouts)"
            Tools-->>Orch: "Compact JSON result or structured error"
            Orch->>DB: "append tool_result + emit SSE tool events"
        else "Model emits final assistant text"
            Orch->>DB: "append assistant message"
            Orch-->>UI: "SSE message_completed"
        end
    end
    Orch->>DB: "finally: release_turn_lease"
```

### 4.2 Order Preview & Explicit Confirmation

```mermaid
sequenceDiagram
    participant User as "Authenticated Web User"
    participant Drawer as "OrderPreviewDrawer (Next.js)"
    participant API as "Order REST Routes"
    participant Svc as "order_service"
    participant PG as "PostgreSQL"

    User->>Drawer: "Open Review & Confirm Order"
    Drawer->>API: "POST /api/orders/preview (Supabase JWT)"
    API->>Svc: "preview_order(approval_channel='web_human')"
    Svc->>PG: "Re-validate cart, open hours, diet/allergens, prices, ETA"
    alt "Budget exceeded or Total > 200000 paise"
        Svc-->>Drawer: "required_acknowledgements non-empty, confirmation_id=null"
        User->>Drawer: "Check acknowledgement box(es)"
        Drawer->>API: "POST /api/orders/preview/:id/acknowledge"
        API->>Svc: "acknowledge_preview -> issue confirmation_id (5m TTL)"
    else "No acknowledgements needed"
        Svc-->>Drawer: "preview + confirmation_id (5m TTL)"
    end
    User->>Drawer: "Click Confirm & Place Order"
    Drawer->>API: "POST /api/orders/confirm {confirmation_id}"
    API->>Svc: "place_order(caller_channel='web_human')"
    Svc->>PG: "Lock carts -> confirmations, check address & TTL, insert Order + OrderItems, mark used, bump cart version"
    Svc-->>Drawer: "200 OrderResponse (PLACED)"
```

### 4.3 Provider Fallback Lifecycle

```mermaid
flowchart TD
    Start["FallbackAIProvider.stream_turn"] --> Validate["validate_message_tool_pairing(messages)"]
    Validate --> Primary["Stream Primary Provider (Gemini / Groq override)"]
    Primary --> OutputCheck{"Any text delta or tool event emitted?"}
    OutputCheck -->|"Completed normally"| Done["Emit ProviderCompleteEvent + Telemetry(completed)"]
    OutputCheck -->|"Failed BEFORE first output & error in _FALLBACK_ELIGIBLE_CODES"| HasFallback{"Fallback configured? (None in --provider groq)"}
    HasFallback -->|"Yes (429 / 5xx / timeout / unconfigured)"| Fallback["Stream Fallback Provider (Groq)"]
    HasFallback -->|"No"| ErrOut["Emit ProviderErrorEvent + Telemetry(error)"]
    OutputCheck -->|"Failed AFTER text delta emitted"| StreamInt["Emit PROVIDER_STREAM_INTERRUPTED (no fallback, no duplicate retry)"]
    Fallback --> Done
```

### 4.4 MCP Request Lifecycle

```mermaid
sequenceDiagram
    participant Client as "External MCP Client"
    participant AuthMW as "MCPAuthASGIMiddleware"
    participant HostCheck as "TransportSecuritySettings (MCP_ALLOWED_HOSTS)"
    participant Server as "FastMCP /mcp (stateless_http=True)"
    participant Svc as "Domain Services"

    Client->>AuthMW: "POST /mcp + Host + Authorization Bearer JWT or tg_..."
    AuthMW->>AuthMW: "Verify Supabase JWT (401 on invalid JWT, no opaque fallthrough) or HMAC-SHA256(TOKEN_PEPPER, tg_)"
    AuthMW->>HostCheck: "Bind AuthenticatedUser into ContextVar"
    HostCheck-->>Client: "421 Misdirected Request (if Host disallowed)"
    HostCheck->>Server: "Allowed Host"
    Server->>Svc: "Open Session with after_begin PG timeouts (10s/5s) + execute tool"
    Svc-->>Client: "JSON CallToolResult (or structured error)"
    AuthMW->>AuthMW: "finally: reset ContextVar"
```

---

## 5. Deployment Topology

- **Frontend (Vercel):** Hosts the Next.js `15` App Router build, configured with `NEXT_PUBLIC_API_BASE_URL`, `NEXT_PUBLIC_SUPABASE_URL`, and `NEXT_PUBLIC_SUPABASE_ANON_KEY`.
- **Backend (Render Web Service):** Runs `uvicorn app.main:app --host 0.0.0.0 --port $PORT` from `backend/`, serving `/api/*`, `/health/*`, and `/mcp` behind `CORSMiddleware`, `MCP_ALLOWED_HOSTS`, and `TRUSTED_PROXY_HOPS`.
- **Database & Auth (Supabase):** Provides Supabase Auth (`/auth/v1` + PKCE `/auth/callback`), runtime pooled PostgreSQL (`DATABASE_URL` with `prepare_threshold=None`), and direct PostgreSQL (`MIGRATION_DATABASE_URL`) for Alembic migrations `0001`–`0008`.
- **Deployment Status:** The P1 release baseline (`59c32b4`) is deployed across Vercel (`frontend`), Render (`backend` with `/health/ready` and live `/mcp`), and hosted Supabase (`0007_enable_rls` on `15/15` public tables). Local post-P1 remediation changes (`P1-2` multilingual/ambiguous-cue hardening and `P2` stabilization/CI fixes) remain uncommitted pending independent review before release authorization (see [`README.md`](./README.md)).
