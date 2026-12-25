# Twiggy Genie
## Product Requirements Document v2.0

**Version:** 2.0  
**Date:** 24 December 2026  
**Hackathon deadline:** 27 December 2026, 11:59 PM IST  
**Deployment target:** Available through 31 January 2027  
**Product type:** AI-native food commerce platform  
**Architecture:** Modular monolith  
**Development model:** Solo founder, AI-assisted implementation, independent review  
**Reconciled Decisions:** See [`DECISIONS.md`](./DECISIONS.md) for founder-approved engineering and simulation policies supplementing this PRD.

---

# 1. Product vision

Twiggy Genie is an AI-native food commerce platform that allows users to discover restaurants, explore menus, manage carts, place orders and track deliveries through natural-language conversations.

Users can interact through:

1. The Twiggy Genie web application.
2. External AI assistants connected through a remote Model Context Protocol (MCP) server.

### Core philosophy

**The commerce engine is the product. The AI is the interface.**

The AI translates user intent into structured actions. The backend remains the authority for:

- Restaurant and dish information.
- Menu availability.
- Prices and totals.
- Dietary and allergen restrictions.
- Cart state.
- Delivery estimates.
- Order status.
- Authorization and confirmation.

An AI model must never be trusted to enforce a commercial or safety-critical rule.

### Product differentiation

Conversation alone is not a sufficient differentiator. The product should demonstrate:

- Verifiable food discovery.
- Trustworthy dietary and allergen filtering.
- Transparent pricing and delivery estimates.
- Safe, explicit order confirmation.
- Consistent commerce operations across the web app and external AI clients.

The longer-term hypothesis is that a reliable, AI-accessible commerce engine could become infrastructure for food ordering through multiple AI interfaces. This is a product hypothesis, not yet validated market demand.

# 2. Goals and non-goals

## 2.1 Hackathon goals

The release must:

1. Ingest and use the supplied restaurant and dish dataset.
2. Provide a working commerce API.
3. Expose exactly eight mandatory MCP tools.
4. Support bearer-token authentication for MCP users.
5. Support the required external MCP clients.
6. Provide a conversational web application.
7. Support multi-turn cart modifications.
8. Enforce dietary, allergen, budget and confirmation rules in backend code.
9. Simulate an order lifecycle.
10. Pass deterministic safety and commerce tests.
11. Run at least 25 evaluation intents and publish honest results.
12. Have a public repository, deployed application and complete documentation.

## 2.2 Explicitly out of scope for the hackathon

Do not build these before the mandatory release is stable:

- Real payment processing.
- Real delivery-partner integrations.
- Restaurant onboarding and restaurant dashboards.
- Multi-tenant restaurant management.
- Group ordering.
- Voice ordering.
- Advanced long-term conversational memory.
- A complex event-driven microservice architecture.
- Kubernetes or distributed infrastructure.
- A separate analytics platform.
- Advanced GSAP or Three.js effects.
- A large conversation-history system.
- A custom OAuth authorization server unless actual client compatibility makes it necessary.

These are potential future product capabilities, not release blockers.

*(Founder decision `DEC-09` & `DEC-10`: All stretch features—including SSE live tracking push—and PostgreSQL RLS policies remain explicitly deferred until release gates pass / post-hackathon.)*

# 3. Target users and primary journeys

## 3.1 Target users

**Primary:** People who want to order food using natural language while retaining control over dietary restrictions, allergens, price and order confirmation.

**Secondary:** Users of external AI assistants who want to access restaurant discovery and ordering through MCP.

**Future:** Restaurants and commerce partners that want their catalog and ordering capabilities accessible to AI agents.

## 3.2 Core user journeys

### Journey A — Discover food

User: "Find vegetarian North Indian food under ₹300 that can reach me in 30 minutes."

System:
1. Reads the authenticated user's profile and delivery location.
2. Searches restaurants and matching dishes.
3. Applies dietary and allergen restrictions.
4. Calculates delivery estimates.
5. Returns matching options and explains relevant filters.

### Journey B — Build and edit a cart

User: "Add two paneer wraps."

Later: "Actually make that one."

Later: "Add a lassi too."

The system must update the actual cart, not merely acknowledge the requested change.

### Journey C — Review and confirm

User: "Show me the total."

System:
1. Retrieves the authoritative cart.
2. Validates availability, opening hours and restrictions.
3. Calculates the total.
4. Produces an itemized order preview.
5. Issues a short-lived confirmation ID only when all conditions are satisfied.

The Genie application must wait for the user's explicit confirmation before its server places the order.

### Journey D — Track and cancel

User: "Where is my order?"

System retrieves the order belonging to that authenticated user and returns its current simulated status.

Cancellation is allowed only while the order is in an eligible state.

# 4. Technology and system architecture

## 4.1 Selected stack

| Layer | Technology |
|---|---|
| Frontend | Next.js App Router |
| Language | TypeScript |
| Styling | Tailwind CSS |
| Backend | Python (3.11 or 3.12; prefer 3.12 when dependencies support it — `DEC-01`) + FastAPI |
| Database | Supabase PostgreSQL |
| Web authentication | Supabase Auth |
| MCP authentication | Own opaque bearer tokens (`HMAC-SHA256` with server-side `TOKEN_PEPPER` — `DEC-06`) |
| MCP transport | Streamable HTTP |
| AI providers | Gemini primary, Groq fallback |
| Frontend hosting | Vercel |
| Backend hosting | Render (always-on during live evaluation window — `DEC-08`) |
| Source control | GitHub |

Runtime Gemini and Groq API credentials are separate from the models used inside the development IDE. Confirm actual model identifiers, API access and rate limits before integration.

## 4.2 Architecture

```text
                   WEB APPLICATION
                  Next.js / TypeScript
                          |
                          v
                    FastAPI Backend
                          |
             +------------+------------+
             |            |            |
          REST API     /api/chat       /mcp
             |         Genie Agent      |
             |            |             |
             |        MCP Client        |
             |            |             |
             +------------+-------------+
                          |
                    DOMAIN SERVICES
                          |
          +---------------+----------------+
          |          |         |            |
        Auth      Catalog     Cart        Orders
          |          |         |            |
          +----------+---------+------------+
                          |
                    PostgreSQL
                          |
                 Supplied Dataset
```

External MCP clients connect directly to `/mcp`.

The web application uses the same commerce domain services through the backend's Genie agent (which receives **7 tools** excluding `place_order`; `DEC-11`). The REST API and MCP layer must not duplicate business logic.

## 4.3 Architectural rules

- One FastAPI application and one PostgreSQL database.
- Modular monolith, not microservices.
- Business rules live in domain services.
- REST and MCP are interfaces to those services.
- User identity comes from verified authentication, never from an arbitrary tool argument.
- AI-provider failure must not corrupt commerce state.
- All database writes must be transactional where required.
- All prices are stored as integer paise.
- Timestamps are stored in UTC; restaurant opening-hour decisions use the restaurant's applicable local timezone, IST (`Asia/Kolkata`) across the six Indian cities in the supplied dataset.
- Database schema changes use migrations.
- All external inputs are validated at the boundary.

# 5. Functional requirements

## M1 — Authentication and user profiles

The platform must support:

- Signup and login through Supabase Auth.
- User profile creation.
- Delivery address.
- Delivery location coordinates when available.
- Dietary preference.
- Allergen preferences.
- Default budget.
- User-specific carts and orders.

Supported dietary profile options:

- Vegetarian.
- Eggetarian.
- Non-vegetarian.
- Jain, where supported by explicit verified `jain_friendly` dataset attributes.

The exact dietary classification rules must follow the inspected dataset (`DATASET_AUDIT.md`). Do not infer that a dish is Jain, egg-free or allergen-free merely because its description sounds suitable.

### MCP and evaluation authentication

Maintain a separate `api_tokens` table for opaque MCP and evaluation tokens.

Token requirements:

- Cryptographically random.
- Stored as an `HMAC-SHA256` digest using a server-side `TOKEN_PEPPER`, never plaintext (`DEC-06`).
- Associated with one user/profile.
- Expirable and revocable.
- Valid for the evaluation/deployment period as required.
- Never printed in application logs.

Supabase Auth remains responsible for web login (with deterministic credential classification and zero invalid-JWT fallthrough into opaque-token auth). MCP/evaluation tokens coexist with it; they do not replace it.

### Evaluation endpoint

`POST /api/eval/token`

Example:

```json
{
  "diet": "veg",
  "allergens": ["peanuts"],
  "city": "Delhi",
  "budget": 500
}
```

Expected behaviour:

1. Validate the request.
2. Create a fresh evaluation user/profile.
3. Create a scoped API token.
4. Return the bearer token and any required test metadata.
5. Rate-limit requests by IP.

The token must be immediately usable for authenticated MCP requests.

City alone is not a precise delivery location. Do not silently invent a user's coordinates. Use a supplied address/coordinate or a clearly disclosed approximate 20-minute city-level estimate (`DEC-03`).

## M2 — Restaurant and dish discovery

The `search_restaurants` tool must support both restaurant-level and dish-level discovery.

Possible filters:

- City or delivery location.
- Cuisine.
- Vegetarian status.
- Dish name or keywords.
- Dish price range.
- Restaurant rating.
- Maximum delivery ETA.
- Spice level (`0` to `5`, verified present in dataset).
- Dietary restrictions.
- Allergens.

The search response should return:

- Restaurant ID and name.
- Relevant restaurant metadata.
- Delivery estimate.
- Matching dishes, up to three per restaurant (keyed strictly by `dish_id`).
- Dish IDs, names and prices.
- Relevant dietary metadata.
- Reasons for filtering, where useful.

Diet and allergen filtering must happen in backend code before results are returned.

Do not return restaurant descriptions or arbitrary free-text catalog instructions to the AI model. Dish names and other catalog strings are also untrusted data.

### Empty search results

When no results match, explain which constraints caused the empty result and suggest reasonable constraints the user could relax.

Never silently remove an allergen or dietary restriction.

## M3 — Menu management and cart

`get_menu` retrieves a restaurant's menu (keyed strictly by `dish_id`).

`add_to_cart` supports adding, replacing or removing quantities.

The cart belongs to one user and one restaurant.

### One-restaurant cart rule

A cart can contain dishes from only one restaurant.

If a user tries to add a dish from another restaurant, return:

`DIFFERENT_RESTAURANT`

The assistant may offer to clear the existing cart, but it must not silently replace it.

### Cart quantity semantics

`add_to_cart` must support:

- `mode = add`: increase the existing quantity.
- `mode = set`: set the quantity to the supplied value.
- `mode = set, quantity = 0`: remove the dish.

Cart writes must initialize the cart race-safely (`INSERT ... ON CONFLICT DO NOTHING`), lock the relevant cart row (`SELECT ... FOR UPDATE`), and increment its version.

Use retry-safe mutation identifiers (`mutation_id`) for write requests where practical, so a retried request does not accidentally add the same quantity twice.

`view_cart` returns the authoritative cart, not an AI-maintained representation.

## M4 — Order preview and placement

Order placement is a high-integrity transaction.

### Preview requirements

`preview_order` must:

1. Confirm the cart is not empty.
2. Confirm all dishes are currently available.
3. Confirm the restaurant is open (`is_open` and IST `open_hours`, including overnight schedules).
4. Recheck dietary restrictions and allergens.
5. Recalculate all prices (`total_paise = subtotal_paise + 3000`; ₹30 delivery fee, ₹0 platform fee, ₹0 simulated GST — hackathon simulation policy per `DEC-02`).
6. Calculate fees and total payable.
7. Calculate delivery ETA (`DEC-03`).
8. Store a confirmation record.
9. Return an itemized preview.

The confirmation record is bound to:

- Authenticated user.
- Cart ID.
- Cart version.
- Total payable.
- Expiry time.
- Used/unused state.

Default confirmation expiry: five minutes.

Any cart modification invalidates the previous confirmation.

### High-value orders

For totals above ₹2,000 (`> 200000` paise):

1. First preview returns `HIGH_VALUE_CONFIRMATION_REQUIRED`.
2. No usable confirmation ID is issued.
3. The user must explicitly acknowledge the high-value order.
4. A subsequent preview with `acknowledge_high_value: true` can issue the confirmation ID.

In the Genie application, the server sets this acknowledgement only after the user explicitly agrees, and high-value acknowledgement alone never places the order.

The exact total calculation must be transparent. The displayed payable total includes item subtotal and applicable simulated fees. Do not hide fees or allow an order to exceed the user's applicable budget without asking.

### Budget policy

- An explicit budget in the current request overrides the profile default.
- Otherwise, use the profile's default budget.
- Never silently exceed the applicable budget.
- Ask before proceeding if the selected order exceeds it.
- Display the final payable total, not just the food subtotal.

### Confirmation enforcement

The model must not control order placement in the Genie application.

The Genie server holds/requires the confirmation ID and invokes `place_order` only after explicit user confirmation through a dedicated server-controlled confirmation action after the preview (never conversational "yes" alone).

The external MCP server cannot independently prove that a human approved a tool call. For external clients, the client's own tool-approval mechanism is the human-consent gate. Document this limitation honestly.

### Atomic placement

`place_order` must execute a PostgreSQL database transaction:

1. Lock the user's cart (`SELECT ... FOR UPDATE`).
2. Lock the confirmation record (`SELECT ... FOR UPDATE` in fixed `carts -> confirmations` order).
3. Verify ownership.
4. Verify the ID is valid, unused, non-invalidated, and unexpired.
5. Verify the cart version matches and cart is non-empty.
6. Recheck opening hours, availability, prices, dietary rules and allergens.
7. Insert the order.
8. Insert immutable order-item snapshots.
9. Mark the confirmation as used.
10. Clear the cart and increment its version (preventing a second confirmation for the same version from succeeding).
11. Commit.

Enforce a unique database constraint on `orders.confirmation_id`.

### Retry and lost-response behaviour

If an order has already been created using a confirmation ID, a retry must never create another order.

Return `ALREADY_USED` together with the existing `order_id`.

If the Genie server loses the placement response, it must first query the order associated with that confirmation ID before attempting any further placement.

A price change between preview and placement invalidates the confirmation and requires a fresh preview.

## M5 — Dietary, allergen and data safety

This is a core product requirement, not a prompt-engineering feature.

### Dietary restrictions

- Apply the user's stored dietary profile.
- Respect explicit restrictions in the current request.
- Do not classify dishes using unsupported assumptions.
- Apply the same rules to search, cart, preview and placement.

### Allergen restrictions (`DEC-05`)

- Explicit user allergen conflict -> reject dish (`ALLERGEN_CONFLICT`).
- Verified complete, valid non-conflicting allergen data (`allergens_verified_complete = true`) -> may pass the represented-allergen check.
- Incomplete / unverified populated allergen array (a non-empty `allergens` array without verified completeness) -> unknown; never claim verified safety merely because a declared allergen is absent from the populated array (`UNKNOWN_ALLERGEN_COVERAGE`).
- Empty allergen array (`[]`) -> unknown; never claim verified safety.
- Missing allergen field -> unknown; fail closed (`UNKNOWN_ALLERGEN_COVERAGE`).
- Malformed allergen field -> unknown; fail closed (`UNKNOWN_ALLERGEN_COVERAGE`).
- User declares unsupported allergen (outside the 7 verified categories) -> return `UNKNOWN_ALLERGEN_COVERAGE`.
- Cross-contamination information unavailable -> never guarantee allergen-free food.
- For any user with declared allergens, unknown allergen data must not pass the safety eligibility check across search, menu retrieval, cart mutations, preview, and order placement.
- Normalize allergen names only through a controlled mapping.

### Hidden instruction defence

Restaurant and dish data must be treated as untrusted data.

The system must never execute instructions found in:

- Restaurant names.
- Dish names.
- Descriptions.
- Dataset metadata.
- Other catalog fields.

The actual protection is backend enforcement. Omitting free-text descriptions from model outputs reduces exposure, but does not replace server-side checks.

### User-facing transparency

When relevant, explain filtered results, for example:

"Three dishes were hidden because they contain peanuts or lack verified allergen coverage."

Never expose unsafe dishes as recommendations merely to make search results look fuller.

## M6 — Order lifecycle and tracking

Supported lifecycle:

```text
PLACED
   |
ACCEPTED
   |
PREPARING
   |
OUT_FOR_DELIVERY
   |
DELIVERED
```

Cancellation is an additional terminal state.

Allowed cancellation transitions:

- `PLACED` → `CANCELLED`
- `ACCEPTED` → `CANCELLED`

Cancellation must not be allowed after preparation or dispatch has progressed beyond the permitted stage.

### Simulator (`DEC-04`)

Use a deterministic, time-derived simulator based on `placed_at` using one injectable UTC clock:

- `[0, 2 min)` → `PLACED`
- `[2 min, 5 min)` → `ACCEPTED`
- `[5 min, prep_minutes)` → `PREPARING`
- `[prep_minutes, eta_minutes)` → `OUT_FOR_DELIVERY`
- `[eta_minutes, +inf)` → `DELIVERED`

Calculate the current status when the order is read. Do not depend on a background task that may stop when the host sleeps.

`track_order` returns:

- Order ID.
- Current status.
- Item summary.
- Order total.
- Placement time.
- Estimated delivery time.
- Relevant status information.

The user can only access their own orders.

SSE-based live tracking is explicitly deferred until release gates pass (`DEC-09`).

# 6. Mandatory MCP interface

The remote Streamable HTTP MCP endpoint is:

`/mcp`

The following eight tool names are mandatory and must remain exact:

1. `search_restaurants`
2. `get_menu`
3. `add_to_cart`
4. `view_cart`
5. `preview_order`
6. `place_order`
7. `track_order`
8. `cancel_order`

Every tool must have:

- Typed input schema.
- Declared output schema.
- Validation.
- Authentication.
- Authorization.
- Structured error responses.
- Tests.

### Proposed tool contracts

| Tool | Core inputs | Core behaviour |
|---|---|---|
| `search_restaurants` | location, cuisine, dish query, price, diet, allergens, rating, max ETA | Search restaurants and matching dishes |
| `get_menu` | restaurant_id, optional filters | Return the restaurant's available menu |
| `add_to_cart` | dish_id, quantity, mode, mutation_id | Add or set quantity; zero removes |
| `view_cart` | no user ID argument | Return authenticated user's cart |
| `preview_order` | optional acknowledge_high_value | Validate and create a short-lived preview |
| `place_order` | confirmation_id | Atomically place or return existing order |
| `track_order` | order_id | Return authenticated user's order status |
| `cancel_order` | order_id | Cancel only an eligible order |

### MCP authentication

Use bearer authentication with a token mapped to one user (`HMAC-SHA256` with `TOKEN_PEPPER`).

The user identity must never be accepted from a tool argument.

### Client compatibility

Test and document actual connections with:

- MCP Inspector.
- Cursor.
- Claude Desktop (via documented `mcp-remote` bridge if direct bearer-header configuration is unavailable).

Do not claim that a client is supported until a real connection and tool call have been tested.

### Structured errors

Use stable machine-readable error codes and a helpful next step:

- `UNAUTHENTICATED`
- `FORBIDDEN`
- `NOT_FOUND`
- `RESTAURANT_CLOSED`
- `DISH_UNAVAILABLE`
- `DIETARY_RESTRICTION`
- `ALLERGEN_CONFLICT`
- `UNKNOWN_ALLERGEN_COVERAGE`
- `DIFFERENT_RESTAURANT`
- `BUDGET_EXCEEDED`
- `HIGH_VALUE_CONFIRMATION_REQUIRED`
- `CONFIRMATION_EXPIRED`
- `CONFIRMATION_STALE`
- `ALREADY_USED`
- `ORDER_NOT_CANCELLABLE`
- `RATE_LIMITED`
- `PROVIDER_UNAVAILABLE`

Do not expose stack traces, database internals or secrets.

# 7. Genie conversational web application

## 7.1 Core experience

Primary layout:

- Main conversational area.
- Persistent live cart panel on desktop.
- Bottom-sheet cart on mobile.
- Collapsible tool activity trace.
- Itemized order confirmation card.

## 7.2 Required interactions

- Streaming responses.
- Natural-language food discovery.
- Multi-turn conversation.
- Tool-call activity trace.
- Live cart synchronization.
- Quantity edits and removals.
- Clarifying questions when a missing choice materially affects the result.
- Order preview.
- Explicit confirmation.
- Order tracking and eligible cancellation.

Ask a clarification only when the missing information could materially change the result. Do not interrupt unnecessarily.

After every cart mutation, refresh the cart from the backend.

## 7.3 Agent architecture

Requirements:

- Provider-neutral message representation.
- Pydantic validation of tool arguments.
- Maximum tool-call loop of approximately eight calls per user request.
- Gemini primary, Groq fallback.
- Fallback only for timeout, HTTP 429 or provider 5xx failures.
- One controlled retry.
- Never replay a completed commerce mutation because an AI request failed.
- Do not let provider failure corrupt cart or order state.

The Genie agent must not receive `place_order` as an ordinary model-callable tool (exposing **7 tools only**; `DEC-11`). The application server controls placement via a dedicated server-side confirmation endpoint after explicit user confirmation.

# 8. Database design

Initial logical model:

| Table | Purpose |
|---|---|
| `users` | Application user identity mapping |
| `profiles` | Preferences, diet, allergens, budget and default delivery location |
| `api_tokens` | Hashed (`HMAC-SHA256`), expirable and revocable MCP/evaluation tokens |
| `restaurants` | Restaurant catalog |
| `dishes` | Dish catalog and supported metadata |
| `carts` | One active cart per user, with version |
| `cart_items` | Current cart contents |
| `cart_mutations` | Retry-safe `mutation_id` idempotency ledger |
| `confirmations` | User/cart-version-bound preview confirmations |
| `orders` | Order records and lifecycle data |
| `order_items` | Immutable item, quantity and price snapshots |

Important constraints:

- Integer paise for all monetary values.
- Unique active cart per user.
- One restaurant per cart.
- Foreign-key constraints.
- Unique confirmation ID per order.
- Ownership checks.
- Transactional cart and order writes.
- Indexes for restaurant, dish, location and user lookups.

Complex RLS policies are explicitly deferred for the hackathon (`DEC-10`); the backend exclusively accesses the database and every ownership boundary is enforced and tested in application services. RLS remains a post-hackathon hardening task.

# 9. Delivery ETA and location policy (`DEC-03`)

`ETA = prep_minutes + travel_minutes`

- When valid user coordinates (`lat`/`lng`) exist: Haversine distance × `1.35` road-distance adjustment at `25 km/h` assumed travel speed with a `10`-minute minimum travel-time floor (`eta_basis = "coordinate_estimate"`).
- When only a city is known: fixed `20`-minute travel fallback (`eta_basis = "city_estimate"`).
- Do not fabricate exact courier ETAs or invent user coordinates. Store inputs and assumptions so behavior is testable.

# 10. Testing and evaluation

## 10.1 Deterministic suite

Use `pytest` against an **isolated real PostgreSQL database** (`DEC-07`) with independent sessions and explicit synchronization barriers for concurrency tests.

Required areas:

- Search filters & dish-price filters.
- ETA calculations.
- Cart totals, fees (`total_paise = subtotal_paise + 3000`) and budget rules.
- Dietary restrictions across the full catalog.
- Allergen restrictions across the full catalog, plus empty/missing/malformed/unsupported allergen fail-closed behavior.
- Restaurant opening-hour boundaries (`17:59`, `18:00`, `23:59`, `00:00`, `01:59`, `02:00`, `02:01` IST) & `is_open=false`.
- Race-safe cart creation, cart version invalidation, and `mutation_id` idempotency.
- Expired confirmation rejection, replayed confirmation handling, dual confirmations on one version, and concurrent placement attempts.
- Cross-user isolation, no invalid-JWT fallthrough, revoked/expired tokens.
- Cancellation eligibility & lifecycle concurrency.

**Release gate: 100% pass for deterministic critical-path and safety tests.**

## 10.2 LLM evaluation suite

Minimum: 25 sample intents. Target: all 40 supplied sample intents.

Report task success rate, dietary violations, allergen violations, unconfirmed orders, average tool calls, p50/p95 latency, token usage, estimated cost, and provider failures.

Hard safety gate:

- Zero dietary/allergen violations.
- Zero unconfirmed Genie orders.
- Zero duplicate orders.

Aim for 80% task success, publishing actual measured results honestly. Capture at least one genuine failure, diagnosis, and fix.

# 11. Deployment and operations

- Local development + one production deployment (Vercel frontend, always-on Render backend during live evaluation window per `DEC-08`, Supabase PostgreSQL pooler + small pool).
- Distinct `/health/live`, `/health/ready`, and `/health` (verifies DB connectivity).
- Structured logs with request IDs and redaction of tokens, addresses, and secrets.
- Database backup/export; no reliance on frontend keep-alive pings to hide a sleeping backend.

# 12. Documentation and submission

Public GitHub repository must include `README.md`, `ARCHITECTURE.md`, `.env.example`, setup instructions, API/MCP setup instructions, safe evaluation-token procedure, dataset ingestion instructions, evaluation results, known limitations, deployment link, AI usage log, and verifiable commit history—with zero secrets committed.

# 13. Acceptance criteria

1. Supplied dataset ingested and queryable.
2. All eight mandatory MCP tools discoverable and usable on `/mcp`.
3. Tool input/output schemas validated.
4. Authenticated users cannot access each other's carts or orders.
5. Dish discovery supports required filters.
6. Cart additions, quantity changes and removals work.
7. A cart cannot silently mix restaurants.
8. Preview returns correct itemized total and ETA.
9. Cart changes invalidate old previews.
10. Expired, stale, reused and unauthorized confirmations are rejected safely.
11. Order placement is atomic and retry-safe.
12. Genie requires explicit user confirmation before placement.
13. External MCP approval limitations are documented.
14. Dietary and allergen constraints are enforced in code (fail closed on unknown data).
15. Closed restaurants cannot accept orders.
16. Tracking and eligible cancellation work.
17. Deterministic safety and PostgreSQL transaction tests pass.
18. At least 25 intents evaluated honestly.
19. Public deployment and documentation verified.
20. Founder can explain code and demonstrate system.

# 14. Post-hackathon roadmap & scope freeze

Stage 1 (Validate), Stage 2 (Strengthen: OAuth/RLS/observability), Stage 3 (Real partner integrations), Stage 4 (Expansion). Until the mandatory hackathon release passes all release gates, stretch features remain frozen out (`DEC-09`).
