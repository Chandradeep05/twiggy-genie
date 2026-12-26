# Twiggy Genie — Phase 6.5 UI/UX Specification

**Core Philosophy:** *"The commerce engine is the product. The AI is the interface."*  
**Design Goal:** A warm, appetizing, high-trust food-commerce workspace where natural language drives discovery and cart building, while structured commerce panels provide immediate price, safety, and order clarity.

---

## 1. Visual Identity & Design Tokens

### Color System (Warm Culinary Editorial + High-Contrast Commerce)
- **Canvas / Surfaces:**
  - App Background: `#FAF7F2` (warm alabaster)
  - Elevated Card / Panel: `#FFFFFF`
  - Subtle Muted Surface (tool activity, secondary rails): `#F3EFE8`
  - Border / Divider: `#E6DFD3`
- **Brand & Accent:**
  - Primary Brand (Saffron / Terracotta): `#D94E1F` (hover: `#BF4117`)
  - Soft Brand Tint: `#FDECE6`
  - Genie Accent (Deep Cardamom / Slate Ink): `#1E242B`
- **Semantic & Dietary Safety Tokens:**
  - Veg Indicator: `#15803D` (green square-dot icon)
  - Jain Friendly Badge: `#0F766E`
  - Egg / Non-Veg Indicator: `#B91C1C` / `#A16207`
  - Warning / Budget / Allergen Caution: `#B45309` on `#FEF3C7`
  - Error / Conflict: `#DC2626` on `#FEE2E2`
  - Success / Delivered: `#15803D` on `#DCFCE7`
- **Text Hierarchy:**
  - Primary Ink: `#18181B`
  - Secondary Ink: `#52525B`
  - Muted Metadata: `#71717A`

### Typography
- **Display / Headings:** `Plus Jakarta Sans` (via `next/font/google`), weights `600`, `700`.
- **Body / Chat:** `Inter` (`next/font/google`), weights `400`, `500`, `600`, `15px` base chat copy, `1.55` line-height.
- **Prices, ETAs, Order Numbers:** `tabular-nums` (`font-variant-numeric: tabular-nums`) so rupee amounts (`₹240.00`) align cleanly in cart and preview tables.

### Spacing, Radii & Restraint
- **Radii:** `12px` for cards/panels (`rounded-xl`), `8px` for inputs/buttons (`rounded-lg`), `9999px` only for small status pills. Avoid over-rounded bubbles or heavy shadows.
- **No Fake Imagery or Glassmorphism:** Backend `restaurants` and `dishes` schemas do not store image URLs. Use crisp, deterministic **cuisine/veg-type visual tiles** (warm monochrome-accent SVG/iconography + restaurant initial monogram + cuisine tag) instead of scraping or inventing stock food photos.

---

## 2. Screen Layouts & Key Decisions

### A. Main Genie Workspace (`/` & `/c/[conversationId]`)
1. **Left Sidebar (`260px` desktop, drawer on mobile):**
   - Twiggy Genie wordmark + **"New Order Chat"** primary CTA.
   - Scrollable conversation list (`GET /api/conversations`), showing title/fallback timestamp and active-turn badge if busy.
   - Bottom user pill linking to `/orders` and `/profile` + Sign Out.
2. **Center Conversational Stage (`1fr`, max reading width `760px` centered):**
   - **Empty State:** Warm greeting using user's saved city/diet from `/api/profile` (or prompt to set preferences if `404`), plus 4 clickable **starter prompts** (e.g., *"Find veg North Indian under ₹350"*, *"Show Jain-friendly dinners nearby"*, *"What's in my cart?"*, *"Track my latest order"*).
   - **Message Stream:**
     - User bubbles: right-aligned, subtle `#1E242B` or `#F3EFE8` surface, clean 12px radius.
     - Assistant turns: left-aligned editorial blocks with Genie badge, **compact collapsible Tool Activity strip** above/inline with the response, streamed markdown-safe text (`assistant_delta`), and **structured commerce cards** when `cart_updated` or `order_preview_ready` fires.
   - **Composer:** Multi-line auto-growing textarea (`max 4000 chars` counter near limit), Enter to send / Shift+Enter newline, disabled while a turn is streaming (`409 CONVERSATION_BUSY` prevention), with **"Stop"** button (`AbortController`) during active streaming.
3. **Right Live Cart & Order Panel (`380px` desktop, sticky bottom bar + drawer on mobile):**
   - Always displays authoritative `CartResponse`:
     - Restaurant name, cuisine, open/closed badge, ETA (`eta_minutes` + `eta_assumptions` tooltip).
     - Line items: Veg/Jain indicator, dish name, unit price, `- [qty] +` stepper (`mode="set"`), remove button (`quantity=0`), line subtotal, and `price_changed` / `is_available` / `stale_reasons` warnings.
     - Breakdown: Item Subtotal, Delivery Fee (`₹30.00` when non-empty), Platform Fee (`₹0`), GST (`₹0`), **Total** (`tabular-nums`).
     - Primary CTA: **"Review Order & Confirm"** (triggers `POST /api/orders/preview` and opens the Order Preview Drawer/Modal).
     - Clear Cart button (`DELETE /api/cart` with `mutation_id` + `expected_version`).

### B. Tool Activity Visualization
- **Decision:** Render tool calls as a **compact, single-line live status pill** while running (e.g., *"Searching restaurants in Bengaluru..."*, *"Checking menu safety..."*, *"Updating cart..."*, *"Preparing order preview..."*), which collapses into an expandable **"3 steps completed"** summary once the assistant finishes. Never dump raw JSON to the user.
- Human-readable label mapping:
  - `search_restaurants` -> "Searching restaurants"
  - `get_menu` -> "Fetching safe menu"
  - `add_to_cart` -> "Updating your cart"
  - `view_cart` -> "Checking cart"
  - `preview_order` -> "Preparing order preview"
  - `track_order` -> "Checking order status"
  - `cancel_order` -> "Cancelling order"
- Failures (`tool_call_failed`) render an inline amber/red notice with the backend's safe `message` (e.g., dietary/allergen conflict or restaurant closed).

### C. Order Preview & Confirmation (Drawer / Modal)
- **Decision:** Present Order Preview in a **focused right-side Drawer (desktop) / Full-height Sheet (mobile)** triggered either by clicking **"Review Order & Confirm"** in the Live Cart or clicking **"Review & Confirm"** on an inline `order_preview_ready` chat card.
- Contains:
  - Restaurant, itemized list, price-drift badge if `price_drift_detected`, delivery fee, total, ETA (`eta_minutes` + `eta_basis`), and `expires_at` countdown.
  - **Customer Instructions** textarea (`max 500 chars`).
  - **Dietary/Allergen Warnings** banner (`warnings[]`, `cross_contamination_warning`).
  - **Explicit Acknowledgement Checkboxes** when `required_acknowledgements` includes `BUDGET_EXCEEDED` or `HIGH_VALUE_CONFIRMATION_REQUIRED` (calls `POST /api/orders/preview/{id}/acknowledge` before enabling confirmation).
  - **Single-click guarded "Confirm & Place Order" button** (`POST /api/orders/confirm` with `confirmation_id` + `customer_instructions`).

### D. Order Tracking (`/orders` and `/orders/[orderId]`)
- Horizontal 5-step stepper: `PLACED` -> `ACCEPTED` -> `PREPARING` -> `OUT_FOR_DELIVERY` -> `DELIVERED` (or `CANCELLED` terminal banner).
- Displays `order_number`, restaurant, items, delivery address, customer instructions, timestamps (`placed_at`, `cancelled_at`).
- **Polling Strategy:** Since the backend provides REST `GET /api/orders/{orderId}` without WebSockets/SSE for order status, poll every `10s` while status is non-terminal (`PLACED`, `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY`), pausing when tab is hidden (`document.visibilityState === "hidden"`), plus a manual **"Refresh status"** button.
- **Cancel Order:** Enabled when status allows cancellation; handles `409 ORDER_NOT_CANCELLABLE` gracefully.

---

## 3. States, Accessibility & Motion
- **Empty / Loading / Error States:** Skeleton loaders for conversation list, cart, and order detail; explicit retry buttons on transient failures; inline validation messages matching backend bounds (`4000` chars chat, `500` chars instructions, `1..50` item quantity).
- **Accessibility (WCAG 2.1 AA):** Keyboard-navigable drawers (`Escape` to close, focus trap), `aria-live="polite"` region for streaming assistant deltas and tool status updates, `aria-label` on quantity steppers, color never used as the sole indicator of veg/non-veg or error states.
- **Motion:** CSS-only (`150ms–200ms ease-out`) transitions for drawer slide-in and subtle typing cursor pulse, gated behind `@media (prefers-reduced-motion: reduce)`.
