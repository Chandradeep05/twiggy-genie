# Twiggy Genie — Phase 6.5 Frontend Architecture

**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405` (Phases 0–6.4 complete on backend)  
**Core Principle:** *"The commerce engine is the product. The AI is the interface."*

---

## 1. Existing Frontend Baseline (Verified)

Inspection of `frontend/` confirms a minimal Phase 0 Next.js 15 App Router skeleton:
- **Framework:** `next@^15.1.3`, `react@^19.0.0`, `react-dom@^19.0.0`, `typescript@^5.7.2`.
- **Styling & Icons:** `tailwindcss@^4.0.0`, `@tailwindcss/postcss@^4.0.0`, `lucide-react@^0.469.0`.
- **Auth:** `@supabase/ssr@^0.5.2`, `@supabase/supabase-js@^2.47.10` via `frontend/src/lib/supabase.ts` (`createSupabaseBrowserClient()`).
- **Testing:** `@playwright/test@^1.49.1` configured for `desktop-chromium` and `mobile-chromium` in `frontend/playwright.config.ts`.
- **Pages:** Only `src/app/layout.tsx`, `src/app/page.tsx` (Phase 0 placeholder), `src/app/globals.css` (`@import "tailwindcss";`), and `src/lib/supabase.ts`.

---

## 2. Overall Architecture & Dependency Decisions

### Proposed Dependencies
- **Retain all existing dependencies:** `next`, `react`, `react-dom`, `@supabase/ssr`, `@supabase/supabase-js`, `lucide-react`, `tailwindcss`, `@playwright/test`. None should be removed.
- **Add `zustand` (optional, ~1KB) vs React Context:** **Recommendation: Use React Context + `useReducer` hooks for scoped domain stores (`AuthContext`, `CommerceStoreContext`, `ChatStreamContext`)**, or `zustand` only if cross-tree selector performance becomes necessary. With a single-workspace layout and 3 distinct domains (Auth/Profile, Cart/Order, Conversation/SSE), typed React Context providers with `useReducer` avoid adding external runtime dependencies while keeping state transitions deterministic and unit-testable.
- **Unit/Component Testing (DevDependency only):** Add `vitest`, `@testing-library/react`, `@testing-library/jest-dom`, and `jsdom` in Phase 6.5 implementation so SSE parser, API client, and component tests run fast alongside Playwright E2E.
- **Motion:** **Do NOT add `framer-motion` or `gsap`.** Tailwind CSS transitions + keyframe micro-animations (`prefers-reduced-motion` compliant) satisfy all subtle UI feedback requirements without bundle bloat.

---

## 3. Application Routing (Next.js App Router)

| Route | Purpose | Auth Requirement |
|---|---|---|
| `/` | Main Twiggy Genie workspace (Conversation + Live Cart + Inline Discovery/Preview cards) | Redirects to `/auth` if unauthenticated (or shows clean sign-in gate) |
| `/c/[conversationId]` | Deep-link to a specific persisted conversation (`GET /api/conversations/{id}`) | Authenticated |
| `/auth` | Email/password sign-in & sign-up via Supabase Auth (`supabase.auth.signInWithPassword` / `signUp`) | Public (redirects to `/` if signed in) |
| `/orders` | Order history list (`GET /api/orders`) | Authenticated |
| `/orders/[orderId]` | Order confirmation & lifecycle tracker (`GET /api/orders/{orderId}`) + cancellation | Authenticated |
| `/profile` | Dietary preference, allergens, city, delivery address, coordinates, default budget (`GET`/`PUT /api/profile`) | Authenticated |

> **Decision (History Placement):** Conversation history belongs in a **collapsible left sidebar** on desktop (`/` and `/c/[conversationId]`) and a **slide-over drawer** on mobile—not a separate route—so users can switch threads without losing sight of their active cart.

---

## 4. Layout & State Architecture

### Desktop vs. Mobile Layout Decision
- **Desktop (`lg:` >= 1024px):** **Three-column shell (`260px` collapsible History Sidebar | `1fr` Conversational Commerce Stage | `360px`–`400px` Persistent Live Cart & Order Panel).**
  - *Why 3-column over 2-panel:* Users need simultaneous visibility of (1) thread history/new-chat control, (2) streaming discovery & preview conversation, and (3) authoritative live cart totals/quantities. The history rail collapses to `0px` (toggle button) on smaller laptops (`md:`).
- **Mobile (`< 1024px`):** Single-column conversation stage + **sticky bottom Cart Summary Bar** (`Restaurant • N items • ₹Total`) that opens a **bottom sheet / drawer** (`CartDrawer`) for quantity edits and preview/confirm.

### State Ownership
1. **`AuthSession`:** Supabase browser client (`createSupabaseBrowserClient()`). Listens to `onAuthStateChange`. Obtains `session.access_token` (JWT) for `Authorization: Bearer <jwt>` on every backend request. Never stores or touches `/api/eval/*` tokens or service-role keys.
2. **`ProfileState`:** Loaded via `GET /api/profile`. Note: backend returns `404 NOT_FOUND` when a new user has not yet saved a profile; frontend treats `404` as "onboarding profile incomplete" and prompts completion cleanly without treating it as a crash.
3. **`CartState`:** Authoritative `CartResponse` from `GET /api/cart`, `POST /api/cart/items`, `DELETE /api/cart`, or SSE `cart_updated` events. Tracks `version` for optimistic concurrency (`expected_version`).
4. **`OrderPreviewState`:** Authoritative `OrderPreviewResponse` from `POST /api/orders/preview`, `POST /api/orders/preview/{id}/acknowledge`, or SSE `order_preview_ready` / `confirmation_required`. Cleared if `cart.version` advances past `preview.cart_version`.
5. **`ConversationState`:** Active conversation metadata, persisted `ConversationMessageResponse[]`, active streaming buffer (`pendingTurnId`, `streamingText`, `activeTools[]`), and `AbortController`.

---

## 5. Typed API Client & SSE Streaming Architecture

### Typed API Client (`src/lib/api/client.ts`)
- Base URL from `NEXT_PUBLIC_API_BASE_URL` (defaults to `http://127.0.0.1:8000` in dev).
- Attaches `Authorization: Bearer <supabase_access_token>` dynamically per request via `supabase.auth.getSession()`.
- Handles `401 Unauthorized` by attempting one `supabase.auth.refreshSession()` retry; if still `401`, clears local state and redirects to `/auth?reason=session_expired`.
- Parses structured backend error bodies (`detail: { code, message, existing_order_id?, details? }`) into a typed `ApiError`.

### SSE Streaming Client (`src/lib/api/sse.ts`)
Uses `fetch()` + `ReadableStream` (`getReader()` + `TextDecoder`) rather than native `EventSource`, because `POST /api/conversations/{id}/messages` requires a `POST` body and `Authorization: Bearer` header.
- **Line-buffered parser:** Splits on `\n\n`, ignores `: ping` keepalive comments, parses `id:`, `event:`, `data:` JSON.
- **Duplicate submission & Replay:** Each send generates a UUID `client_turn_id` stored in-flight on the client. Retrying a failed turn reuses the **same** `client_turn_id` + `content` so the backend replays (`state: "replayed"`) or continues safely without duplicating user messages or cart mutations.
- **Interrupted Stream Recovery:** If `error` (`PROVIDER_STREAM_INTERRUPTED` or network abort) occurs, UI marks the partial assistant turn as interrupted, offers a **"Retry turn"** action (reusing `client_turn_id` if no partial assistant message was finalized, or fetching `GET /api/conversations/{id}` + `GET /api/cart` first to reconcile persisted state).
- **Reload Synchronization:** On `/c/[id]` mount or page reload, frontend fetches `GET /api/conversations/{id}` (which returns authoritative `conversation`, `messages`, and `cart` in one response) and syncs `CartState` directly from `detail.cart`.

---

## 6. Security & Commerce Boundaries (Mandatory)

1. **Zero Client Authority:** Frontend never computes authoritative totals, delivery fees, GST, or dish availability—always renders backend `*_paise` integers formatted via `formatPaise(paise)`.
2. **Explicit Confirmation Gate:** `POST /api/orders/confirm` is called **only** when the user explicitly clicks **"Confirm & Place Order"** in the Order Preview UI, using a `confirmation_id` issued by `POST /api/orders/preview` (after any required `acknowledge` calls).
3. **Duplicate Confirmation Guard:** Disable the confirm button immediately on click (`isConfirming = true`) and handle HTTP `409` (`CONFIRMATION_ALREADY_USED` with `existing_order_id`) by navigating directly to `/orders/{existing_order_id}`.
4. **No `place_order` in AI Stream:** Frontend never expects `order_placed` in SSE and never exposes any mechanism for the AI to trigger `POST /api/orders/confirm`.
5. **No Secrets / Eval Tokens in Browser:** Only `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, and `NEXT_PUBLIC_API_BASE_URL` exist in browser env.
6. **Untrusted Text Safety:** Render all restaurant names, dish names, and assistant markdown/text as escaped React text nodes (no `dangerouslySetInnerHTML`).
