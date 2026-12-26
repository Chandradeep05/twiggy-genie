# Twiggy Genie — Phase 6.5.3 Cart State Model

---

## 1. State Machine

```ts
export type CartSyncStatus =
  | "idle"        // Unauthenticated or not yet fetched
  | "loading"     // Initial GET /api/cart in flight
  | "confirmed"   // Authoritative CartResponse loaded
  | "refreshing"  // Background GET /api/cart in flight (last confirmed cart still shown)
  | "mutating"    // POST /api/cart/items or DELETE /api/cart in flight
  | "stale"       // CART_VERSION_CONFLICT or stale warning detected; refresh pending/recommended
  | "error";      // Initial load failed (or mutation error stored separately in mutationError)

export interface CartStoreState {
  ownerUserId: string | null;
  status: CartSyncStatus;
  cart: CartResponse | null;           // Last confirmed backend CartResponse
  loadError: string | null;            // Error from GET /api/cart when cart is null
  mutationError: {
    code: string;
    message: string;
    dishId?: string;
  } | null;
  pendingDishIds: string[];            // Dishes with an in-flight mutation (or ["__clear__"])
  lastUpdatedAt: string | null;
  lastAppliedVersion: number;
}
```

---

## 2. State Transitions

| Event / Action | Preconditions | Next State |
|---|---|---|
| `USER_CHANGED(nextUserId)` | `nextUserId !== ownerUserId` | Abort all in-flight cart controllers; reset `cart = null`, `status = nextUserId ? "loading" : "idle"`, clear errors & `pendingDishIds`, `lastAppliedVersion = 0`. |
| `FETCH_START` | Authenticated | If `cart === null` -> `loading`; else -> `refreshing`. Clear `loadError`. |
| `FETCH_SUCCESS(cart, seq, userId)` | `userId === currentUserId` AND `seq >= latestAppliedSeq` | `cart = payload`, `status = "confirmed"`, `loadError = null`, `lastAppliedVersion = payload.version`, `lastUpdatedAt = now`. |
| `FETCH_ERROR(err, seq, userId)` | `userId === currentUserId` AND not aborted | If `cart === null` -> `status = "error", loadError = err.message`. Else keep last confirmed `cart`, `status = "stale"`, `mutationError = { code, message }`. |
| `MUTATION_START(target)` | Not already mutating | `status = "mutating"`, `pendingDishIds = [target]`, clear `mutationError`. |
| `MUTATION_SUCCESS(cart, seq, userId)` | `userId === currentUserId` AND `seq >= latestAppliedSeq` | `cart = payload`, `status = "confirmed"`, `pendingDishIds = []`, `lastAppliedVersion = payload.version`, `mutationError = null`. |
| `MUTATION_ERROR(err, userId)` | `userId === currentUserId` | Retain last confirmed `cart` unchanged, `pendingDishIds = []`, `mutationError = { code, message }`. If `CART_VERSION_CONFLICT` -> `status = "stale"` + auto-trigger `refreshCart()`. Else -> `status = "confirmed"`. |
| `SSE_CART_UPDATED` | Active user matches | Trigger single-flight `refreshCart()` (queues one trailing refresh if already refreshing). |

---

## 3. Race-Condition & Isolation Invariants

1. **Monotonic Sequence Numbers:** Every `GET /api/cart`, `POST /api/cart/items`, and `DELETE /api/cart` call increments `requestSeqRef.current` before sending. Any response with `seq < latestAppliedSeqRef.current` is discarded.
2. **User-Identity Guard:** Every async continuation compares `currentUserIdRef.current === requestUserId`. Switching accounts or logging out immediately aborts `fetchAbortRef` and invalidates old responses.
3. **Single-Flight Mutations:** While `status === "mutating"`, UI quantity steppers and Clear Cart are disabled so concurrent conflicting `expected_version` writes cannot originate from the same browser tab.
4. **Conversation Switching:** `CartProvider` lives above `/c/[conversationId]`, so switching threads preserves the confirmed user cart without resetting or duplicating it.
