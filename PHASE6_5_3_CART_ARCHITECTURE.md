# Twiggy Genie — Phase 6.5.3 Cart Architecture

**Core Principle:** *"The backend is the source of truth. The frontend renders confirmed backend state."*  
**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405` (Phases 0–6.4 backend + Phases 6.5.1–6.5.2 frontend complete).

---

## 1. Architectural Decisions

### Cart Scope: User-Scoped, Not Conversation-Scoped
- In PostgreSQL and `CartService`, carts are keyed uniquely by `user_id` (`uq_carts_user_id`), not `conversation_id`.
- Therefore, **one `CartProvider` sits above the workspace routes (`/` and `/c/[conversationId]`)**, mounted inside the authenticated shell (or `RootLayout` below `AuthProvider`), so:
  - Switching conversations never creates duplicate carts or triggers redundant cart reloads.
  - Logging out or switching `user.id` immediately aborts in-flight cart requests and resets all cart state to `unauthenticated / empty`.

### SSE Reconciliation Strategy: Always Reconcile via `GET /api/cart`
- **Source verification (`backend/app/ai/tool_registry.py:349-361`):** Both `add_to_cart` and `view_cart` pass their `CartResponse` through `compact_tool_payload(res.model_dump(mode="json"))` (`MAX_COMPACT_LIST_ITEMS = 15`, `MAX_TOOL_PAYLOAD_BYTES = 12_000`) before `routes_chat.py` emits SSE `cart_updated`.
- **Decision:** Treat SSE `cart_updated` as an **invalidation signal**, not a guaranteed complete snapshot. When `cart_updated` arrives:
  1. Trigger a deduplicated `refreshCart({ reason: "sse_cart_updated", sourceConversationId })` calling `GET /api/cart`.
  2. Ignore repeated `cart_updated` events within the same burst when a refresh is already queued/in-flight (single-flight trailing refresh: if a second `cart_updated` arrives while a `GET /api/cart` is already running, mark `needsFollowupRefresh = true` and run exactly one more `GET /api/cart` once the current one finishes).
  3. Never infer cart mutations from `tool_call_started`, `tool_call_completed` of unrelated tools, or assistant text.
  4. Never apply a response whose `userId !== currentUserIdRef.current` or whose `requestSeq < latestAppliedSeqRef.current` (or whose `version < currentCart.version` when both refer to the same `cart_id` and not an explicit reset/new cart).

### No Optimistic Mutations
- Quantity changes, removals, and clear-cart actions **do not optimistically mutate** items, quantities, or totals.
- Controls display a loading indicator and prevent conflicting concurrent mutations while the backend transaction executes. On success, the backend's returned `CartResponse` updates state directly; on failure, the last confirmed `CartResponse` remains intact alongside a structured error message.

---

## 2. Component & Provider Boundaries

```text
AuthProvider (existing — user, session, apiClient)
└── CartProvider (NEW — src/contexts/CartContext.tsx)
    ├── state: CartStoreState (see PHASE6_5_3_CART_STATE_MODEL.md)
    ├── actions: refreshCart(), updateItemQuantity(), clearCart()
    └── ConversationWorkspace (updated — replaces placeholder right panel)
        ├── Desktop Right Aside (360px at lg:/xl:) -> <LiveCartPanel />
        ├── Mobile Sticky Summary Bar -> opens <MobileCartDrawer />
        └── onCartUpdated callback -> calls cart.handleSseCartUpdated()
```

### Zero New Dependencies
- Uses existing React Context + `useReducer`, existing `ApiClient`, existing `formatPaise`, and existing Tailwind v4 tokens + `lucide-react` icons.
- No Zustand, Redux, React Query, or animation libraries added.
