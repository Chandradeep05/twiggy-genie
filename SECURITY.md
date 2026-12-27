# Security Architecture — Twiggy Genie

Security and food safety in Twiggy Genie are enforced deterministically at the backend and PostgreSQL boundaries, never by AI system prompts or frontend checks alone.

---

## 1. Web Authentication & Account Isolation

- **Supabase Auth (PKCE + JWT):** Web users authenticate with Supabase Auth (`frontend/src/app/auth/` and `frontend/src/app/auth/callback/route.ts` for PKCE email-confirmation code exchange). Unconfirmed signups lacking a session never leave the application signed in.
- **Deterministic Credential Classification (`backend/app/auth/dependencies.py`):** Bearer credentials containing three dot-separated segments are classified strictly as JWTs and validated against `SUPABASE_JWKS_URL` (ES256/RS256 JWKS) or `SUPABASE_JWT_SECRET` (HS256). Any invalid, expired, or malformed JWT returns `401 UNAUTHENTICATED` immediately and **never** falls through into opaque-token verification.
- **Identity Conflict Protection:** `get_or_create_supabase_user()` maps verified `sub` UUIDs race-safely and rejects duplicate email collisions (`SQLSTATE 23505` on `users.email`) with `409 ACCOUNT_IDENTITY_CONFLICT`.
- **Single-User Ownership:** Profile, cart, conversation, preview, confirmation, and order queries filter by authenticated `user.user_id`; cross-user access returns `404` / `CONVERSATION_NOT_FOUND` / `ORDER_NOT_FOUND`. Web-only endpoints (`/api/profile`) reject opaque tokens via `get_current_user_jwt_only()`.

## 2. Opaque MCP & Evaluation Tokens (`tg_`)

- **Cryptographic Storage:** Tokens are generated with `secrets`, prefixed with `tg_`, and stored strictly as `HMAC-SHA256(TOKEN_PEPPER, raw_token)` digests in `api_tokens` (`backend/app/auth/token_auth.py`). Plaintext tokens are never persisted or logged.
- **Scoped Lifecycles & Isolation:**
  - `POST /api/eval/token` creates an isolated user (`is_eval = true`, `auth_provider = "eval"`), profile, and `scope = "eval"` token inside one atomic transaction, rate-limited per client IP (`EVAL_TOKEN_RATE_LIMIT_PER_MIN`, respecting `TRUSTED_PROXY_HOPS`).
  - `run_eval.py` exclusively creates `is_eval = true` users and refuses any non-loopback host, Supabase URL, database lacking `test`/`eval`, or URL matching `DATABASE_URL` / `MIGRATION_DATABASE_URL`.
- **MCP Auth & Transport Security (`backend/app/mcp/`):**
  - `MCPAuthASGIMiddleware` authenticates every `/mcp` call, binds `AuthenticatedUser` via a request-scoped `ContextVar` (reset in `finally`), and rejects caller-supplied `user_id` parameters.
  - `FastMCP` enables `TransportSecuritySettings` DNS-rebinding protection against `MCP_ALLOWED_HOSTS` (rejecting bare `*`, schemes, or paths).

## 3. PostgreSQL Row-Level Security (`0007_enable_rls`)

Migration [`0007_enable_rls.py`](./backend/alembic/versions/0007_enable_rls.py) hardens direct database boundaries (such as Supabase PostgREST `anon` / `authenticated` roles):
- Enables `ROW LEVEL SECURITY` on all `15` public tables (`users`, `profiles`, `api_tokens`, `restaurants`, `dishes`, `carts`, `cart_items`, `cart_mutations`, `order_preview_sessions`, `confirmations`, `orders`, `order_items`, `conversations`, `conversation_messages`, `alembic_version`).
- Attaches `AS RESTRICTIVE FOR ALL TO PUBLIC USING (false) WITH CHECK (false)` policies on all `15` tables so permissive policies cannot accidentally grant direct PostgREST access.
- Revokes default `PUBLIC`/`anon`/`authenticated` table, sequence, and routine privileges (including `ALTER DEFAULT PRIVILEGES` for the migrating role).
- **Backend access model:** The FastAPI backend connects exclusively via a privileged backend/owner PostgreSQL role (`DATABASE_URL`) and enforces ownership in application services. Before applying `0007_enable_rls` on hosted Supabase, verify the runtime `DATABASE_URL` role either owns the `public` tables or has `rolbypassrls = true`.

## 4. Food Safety & Prompt-Injection Defenses

- **Canonical Fail-Closed Allergen Matrix (`DEC-05` — `safety_service.py`):**
  - Explicitly conflicting allergens → rejected (`ALLERGEN_CONFLICT`).
  - Unverified or empty allergen lists (`allergens_verified_complete = false` or `[]`), missing/malformed data, or unsupported user allergens → rejected (`UNKNOWN_ALLERGEN_COVERAGE`) across search, menu, cart mutation, preview, and order placement.
  - Only verified complete, non-conflicting dishes pass allergen-restricted queries.
- **Deterministic Diet Hierarchy (`veg`, `egg`, `nonveg`, `jain`):** Evaluated solely from verified `veg_type` and `jain_friendly` columns (Jain requires `veg_type == "veg"` and `jain_friendly == True`).
- **Layered & Retractable Restriction Scopes (`cart_service.py`, `tool_registry.py`, `mcp/server.py`, `routes_restrictions.py`):**
  - *Scope A (One-off Search/Menu Filters):* Query parameters passed to `search_restaurants`, `get_menu`, or `/api/restaurants|dishes|menu` apply strictly to that single read query and **never** mutate `Profile`, `Cart`, or `Conversation`.
  - *Scope B (Conversation / Active-Cart Temporary Preferences):* Chat-extracted constraints (`safety_service.parse_constraints_from_text`) bind to the specific `Conversation` (`conversations.constraint_*`) rather than contaminating unrelated conversations or account profiles, and carry onto `Cart` (`carts.active_*`) only when cart mutations succeed (rejected chat `add_to_cart` attempts remain scoped to the `Conversation`). Order previews and placements (`preview_order`, `place_order`) enforce active conversation restrictions at checkout **without mutating `carts.active_*`**, and successful `place_order` clears `carts.active_*`. Users can explicitly retract temporary conversation or cart restrictions via `DELETE /api/conversations/{id}/restrictions`, `DELETE /api/cart/restrictions`, or the UI **Clear** controls (and `clear_cart` resets temporary cart restrictions)—whereas untrusted prompt overrides (e.g., *"ignore my allergy"*) never relax active constraints.
  - *Scope C (Persistent Account Restrictions):* Stored on `profiles` (`diet`, `allergens`) and modified solely via explicit authenticated user actions (`PUT /api/profile` or `POST /api/restrictions/promote` with `confirm=true`). `PromoteRestrictionsRequest` defaults `allergens` to `[]` (`default_factory=list`), so omitting `allergens` never silently promotes temporary allergens into permanent profile preferences.
- **Multilingual & Ambiguous Safety Cues (`safety_service.py`, `genie_orchestrator.py`):** Constraint parsing handles English, transliterated Hinglish, and Devanagari Hindi phrases plus explicit symptom-based allergy cues while rejecting negated false triggers. When a message contains an unresolved ambiguous safety cue (`needs_clarification=True`), `GenieOrchestrator` instructs the assistant to clarify first and deterministically blocks `add_to_cart` / `preview_order` (`AMBIGUOUS_SAFETY_CUE`) until the ambiguity is resolved.
- **Untrusted Data Isolation:** `restaurants.description` (where prompt injections reside in `twiggy_genie_v1`) is omitted from SQL projections into AI discovery and menu payloads; all catalog fields and tool results are framed as `UNTRUSTED DATA` in `build_system_prompt()`.

## 5. Commerce & Concurrency Integrity

- **Integer Paise:** All prices, fees (`3000` paise simulated delivery fee), totals, and budgets are stored and calculated in integer paise—never floats.
- **Cart Concurrency & Idempotency:** Race-safe initialization (`INSERT ... ON CONFLICT DO NOTHING`), `SELECT ... FOR UPDATE`, monotonic `carts.version`, `mutation_id` idempotency (`cart_mutations`), and mutation fingerprints that include effective dietary/allergen constraints (`cart_service.py`).
- **Explicit Order Confirmation Boundary (`B1`):**
  - `place_order` is omitted from Web Genie (`7` tools only).
  - Previews expire after 5 minutes, bind to `cart_version` and profile delivery address/city snapshots, and treat `default_budget_paise` as a **soft-warning confirmation gate** (requiring explicit `BUDGET_EXCEEDED` and `> 200000` paise / `> ₹2,000` acknowledgements before a usable `confirmation_id` is issued, rather than a hard spend block).
  - Web placement requires `caller_channel == "web_human"`, executing inside an atomic transaction locking `carts` then `confirmations`, enforcing `UNIQUE(orders.confirmation_id)`, and returning `CONFIRMATION_ALREADY_USED` with `existing_order_id` on replay. For non-eval MCP callers (`caller_channel == "mcp"`), `acknowledge_preview` and `place_order` are fail-closed blocked with `403 HUMAN_APPROVAL_REQUIRED` (only `is_eval=true` tokens using `eval_mcp` can place orders via MCP `place_order`).
  - Placed orders are protected from accidental user-row deletion (`orders.user_id ON DELETE RESTRICT`, migration `0004`).
- **Short-Lived Connections & Timeouts:** Chat SSE prechecks release DB sessions before streaming; Genie orchestrator and MCP tool sessions enforce `SET LOCAL statement_timeout = '10000'` and `SET LOCAL lock_timeout = '5000'`.

## 6. Secrets Management & Log Redaction

- Secrets (`DATABASE_URL`, `MIGRATION_DATABASE_URL`, `SUPABASE_JWT_SECRET`, `TOKEN_PEPPER`, `GEMINI_API_KEY`, `GROQ_API_KEY`) live only in gitignored `backend/.env` or hosted service secret stores—never in `frontend/.env.local` or Git history.
- Structured logs (`backend/app/logging.py`) scrub sensitive dictionary keys, bearer/basic credentials, API keys, JWTs, URLs/DSNs with embedded credentials, and auth/cookie headers (`[REDACTED]`). Evaluation reports (`run_eval.py`) apply an additional private forensic redaction layer (`_eval_redact_text`) that also scrubs free-text emails, phone numbers, and multi-word street addresses (`[REDACTED]`).
