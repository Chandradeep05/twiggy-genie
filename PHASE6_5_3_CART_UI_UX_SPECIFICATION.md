# Twiggy Genie — Phase 6.5.3 Cart UI/UX Specification

Preserves existing Twiggy Genie tokens (`globals.css`), typography (`Plus Jakarta Sans` + `Inter`), and `tabular-nums` currency alignment. **Zero fake images, zero fabricated fees, zero order-placement UI.**

---

## 1. Desktop Layout (`xl:` Right Panel, `360px`)
Replaces the Phase 6.5.2 placeholder panel in `ConversationWorkspace.tsx`:
- **Header:** ShoppingBag icon + **"Your Cart"** + subtle spinning indicator when `status === "refreshing"` + manual refresh icon button.
- **Empty State (`cart.items.length === 0`):** Clean dashed card — *"Your cart is empty"* + *"Ask Genie to find dishes or add items from a restaurant."*
- **Loading State (`status === "loading"`):** Compact skeleton rows (restaurant header, 2 items, total bar).
- **Error State (`status === "error"` and `cart === null`):** `BannerAlert` + **"Retry"** button.
- **Populated State:**
  - **Restaurant Header:** Name, cuisine, open/closed badge, `eta_minutes` (`eta_assumptions` tooltip).
  - **Warnings / Stale Banners:** Renders `cart.warnings[]`, `cart.has_stale_items`, `cart.cross_contamination_warning`, and `mutationError` verbatim from backend.
  - **Line Items (`CartItemRow`):**
    - Veg/Egg/Non-Veg/Jain accessible badge.
    - Dish name + unit price (`formatPaise(item.unit_price_paise)`).
    - Price-drift badge if `item.price_changed` (shows previous `unit_price_paise_at_add`).
    - Unavailable/stale badge if `!item.is_available` or `item.stale_reasons.length > 0`.
    - Quantity stepper: `−` (`quantity - 1`, removes at `0` with `mode="set"`), current `quantity`, `+` (`quantity + 1`, disabled at `50`), Trash remove button (`quantity = 0`).
    - Line subtotal (`formatPaise(item.line_subtotal_paise)`).
  - **Totals Breakdown (backend-authoritative integer paise only):**
    - Item Subtotal (`subtotal_paise`)
    - Delivery Fee (`delivery_fee_paise`) — labeled *"Simulation policy"* when `is_simulation_policy`
    - Platform Fee (`platform_fee_paise`) — shown if `> 0` or muted `₹0`
    - GST (`gst_paise`) — shown if `> 0` or muted `₹0`
    - **Total** (`total_paise`, bold `tabular-nums`)
  - **Clear Cart:** Subtle secondary/ghost button with inline `Confirm Clear / Cancel` (no accidental single-click wipe).
  - **Phase 6.5.4 Reservation:** Disabled/informational note (*"Order preview & confirmation coming in Phase 6.5.4"*) — do **not** wire `POST /api/orders/preview` or `/confirm` in Phase 6.5.3.

---

## 2. Mobile Layout (`< xl:`)
- **Compact Sticky Summary Bar** anchored above the composer (or inside the top bar) showing `Restaurant • N items • ₹Total` (or *"Cart empty"*), tapping opens a **slide-up bottom sheet (`MobileCartDrawer`)** with full item steppers, totals, Clear Cart, and `Escape`/backdrop close.
- Keyboard-accessible (`aria-label` on steppers, `role="dialog"`, `aria-modal="true"` on mobile drawer, `aria-live="polite"` on totals updates).
