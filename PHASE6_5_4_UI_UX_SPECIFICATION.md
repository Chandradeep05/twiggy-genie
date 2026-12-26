# Twiggy Genie — Phase 6.5.4 UI/UX Specification

Maintains existing Twiggy Genie tokens (`globals.css`), `Plus Jakarta Sans` + `Inter`, and `tabular-nums` alignment. Zero external animation libraries.

---

## 1. Order Preview Drawer (`OrderPreviewDrawer`)
- **Desktop (`xl:`):** Slide-over right drawer (`max-w-lg`, `role="dialog"`, `aria-modal="true"`).
- **Mobile (`< xl:`):** Full-height bottom sheet (`max-h-[90dvh]`, `Escape` + backdrop close).
- **Visual Sections (top to bottom):**
  1. **Header:** Restaurant name, `eta_minutes` + `eta_assumptions`, and preview expiry notice (`expires_at`).
  2. **Delivery Context:** User's saved `delivery_address` / `city` from `/profile` (with a link to `/profile` if missing).
  3. **Items & Price Drift:** Each `OrderPreviewItemResponse` with Veg/Jain indicator, qty, `unit_price_paise`, `line_total_paise`, and `price_changed` badge if price shifted since cart add.
  4. **Safety & Policy Warnings:** `warnings[]`, `cross_contamination_warning` alert, `price_drift_detected` notice.
  5. **Charges Breakdown:** `subtotal_paise`, `delivery_fee_paise` (labeled `(simulated)` when applicable), `platform_fee_paise`, `gst_paise`, and bold **Total (`total_paise`)**.
  6. **Customer Instructions:** Textarea (`maxLength={500}`, live `0/500` counter).
  7. **Acknowledgements (when `required_acknowledgements.length > 0`):**
     - `BUDGET_EXCEEDED`: Warning banner showing `total_paise` vs `effective_budget_paise` + independent checkbox *"I acknowledge this order exceeds my default budget"*.
     - `HIGH_VALUE_CONFIRMATION_REQUIRED`: Warning banner for orders > ₹2,000 + independent checkbox *"I confirm this high-value order"*.
     - **"Acknowledge & Continue"** button (`POST /api/orders/preview/{id}/acknowledge`).
  8. **Final Action:** **"Confirm & Place Order"** button (enabled *only* when `confirmation_id !== null` and `required_acknowledgements.length === 0`; shows spinner while `confirming`).

---

## 2. Entry Points & Navigation
- `LiveCartPanel` & `CartDrawer`: Replace Phase 6.5.4 placeholder note with **"Review & Confirm Order"** primary CTA when cart is non-empty.
- `ConversationWorkspace` sidebar & mobile top bar: Add **"Orders"** link (`/orders`) alongside **Profile** and **Sign Out**.
- Inline chat turn card: When `order_preview_ready` or `confirmation_required` fires, render a compact **"Order preview ready — Review & Confirm"** action button that opens `OrderPreviewDrawer`.

---

## 3. `/orders` & `/orders/[orderId]`
- Clean card list on `/orders` with status pill (`PLACED`/`ACCEPTED`/`PREPARING`/`OUT_FOR_DELIVERY` in warm amber/brand, `DELIVERED` in green, `CANCELLED` in muted/red).
- `/orders/[orderId]` features a 5-step horizontal/vertical status stepper, full itemized receipt, delivery address & customer instructions, and inline-confirmed cancellation when `is_cancellable === true`.
