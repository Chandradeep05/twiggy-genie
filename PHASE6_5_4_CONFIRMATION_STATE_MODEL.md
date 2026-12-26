# Twiggy Genie — Phase 6.5.4 Confirmation State Model

---

## 1. State Machine (`OrderPreviewState`)

```ts
export type PreviewStatus =
  | "closed"
  | "loading"         // POST /api/orders/preview in flight
  | "review"          // Preview loaded; may require acknowledgements or be ready to confirm
  | "acknowledging"   // POST /api/orders/preview/{id}/acknowledge in flight
  | "confirming"      // POST /api/orders/confirm in flight (single-flight locked)
  | "stale"           // Cart version changed, preview expired, or PREVIEW_STALE / CONFIRMATION_STALE
  | "error";

export interface OrderPreviewStoreState {
  ownerUserId: string | null;
  isOpen: boolean;
  status: PreviewStatus;
  preview: OrderPreviewResponse | null;
  ackBudgetChecked: boolean;
  ackHighValueChecked: boolean;
  customerInstructions: string;
  error: { code: string; message: string; existingOrderId?: string | null } | null;
}
```

---

## 2. State Transitions & Invariants

1. **Cart-Version Staleness Guard:**
   - Whenever `CartContext.state.cart?.version` changes while `preview !== null` and `cart.version !== preview.cart_version`:
     - Immediately mark `status = "stale"` and clear `confirmation_id` usability in UI, prompting **"Cart changed — Refresh Preview"** (`POST /api/orders/preview`).
2. **TTL Expiry Guard:**
   - Track `preview.expires_at` (5-minute backend TTL). If `Date.now() >= Date.parse(preview.expires_at)`, transition to `status = "stale"` and prompt **"Preview expired — Refresh Preview"**.
3. **Independent Acknowledgements:**
   - `ackBudgetChecked` and `ackHighValueChecked` are stored independently.
   - A checkbox alone never authorizes placement. When `preview.required_acknowledgements.length > 0`, the user must check all required boxes and click **"Acknowledge & Continue"** (or submit `POST /api/orders/preview/{id}/acknowledge` before **"Confirm & Place Order"** becomes enabled with a non-null `preview.confirmation_id`).
   - Only when `preview.confirmation_id !== null && preview.required_acknowledgements.length === 0 && status === "review"` is **"Confirm & Place Order"** enabled.
4. **Duplicate Submission & `409 CONFIRMATION_ALREADY_USED`:**
   - On **"Confirm & Place Order"** click, a synchronous `confirmingRef.current` lock + `status = "confirming"` disables the button immediately.
   - Never auto-retry `POST /api/orders/confirm` (`nonIdempotent: true`).
   - If `409 CONFIRMATION_ALREADY_USED` returns with `existing_order_id`, call `cart.refreshCart()`, close the drawer, and navigate to `/orders/${existingOrderId}`.
   - If `PREVIEW_EXPIRED`, `PREVIEW_STALE`, `CONFIRMATION_EXPIRED`, or `CONFIRMATION_STALE` returns, transition to `status = "stale"` and offer one-click **"Refresh Preview"** (`POST /api/orders/preview`).
5. **Account Switch / Logout:**
   - Reset `OrderPreviewStoreState` to `"closed"` (`preview = null`) and abort all in-flight preview/ack/confirm controllers immediately when `user?.id` changes.
