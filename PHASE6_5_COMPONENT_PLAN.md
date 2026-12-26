# Twiggy Genie — Phase 6.5 Component Plan

---

## 1. Component Tree

```text
RootLayout (app/layout.tsx — fonts, AuthProvider, ToastProvider)
├── /auth (app/auth/page.tsx)
│   └── AuthCard (Sign In / Sign Up tabs, Supabase email+password form)
├── AuthenticatedShell (components/layout/AuthenticatedShell.tsx)
│   ├── TopBar (Brand mark, mobile History Drawer toggle, Orders link, Profile link, Sign Out)
│   ├── / & /c/[conversationId] (WorkspacePage)
│   │   ├── ConversationSidebar (Desktop left rail / Mobile drawer)
│   │   │   ├── NewConversationButton
│   │   │   └── ConversationListItem[] (title, timestamp, delete action)
│   │   ├── ChatStage (Center column)
│   │   │   ├── EmptyWorkspaceState (Profile summary banner + 4 starter prompt chips)
│   │   │   ├── MessageTimeline
│   │   │   │   ├── UserMessageBubble
│   │   │   │   └── AssistantTurnBlock
│   │   │   │       ├── ToolActivityStrip (live pill -> collapsible step list)
│   │   │   │       ├── AssistantMarkdownText (safe escaped text + streaming cursor)
│   │   │   │       └── InlineCommerceCard (CartUpdatedSummary | OrderPreviewSummaryCard)
│   │   │   ├── StreamErrorBanner (retry button reusing client_turn_id)
│   │   │   └── ChatComposer (textarea, char counter, Stop / Send buttons)
│   │   ├── LiveCartPanel (Desktop right column / Mobile bottom bar + CartDrawer)
│   │   │   ├── CartRestaurantHeader (name, open/closed badge, ETA + assumptions)
│   │   │   ├── CartItemRow[] (Veg/Jain badge, qty stepper, unit price, stale/price warnings)
│   │   │   ├── CartTotalsBreakdown (subtotal, delivery, platform, GST, total)
│   │   │   └── CartActions ("Review Order & Confirm", "Clear Cart")
│   │   └── OrderPreviewDrawer (opens from LiveCartPanel or InlineCommerceCard)
│   │       ├── PreviewItemsTable & PriceDriftAlert
│   │       ├── SafetyWarningsBanner (cross-contamination / diet / allergen warnings)
│   │       ├── CustomerInstructionsInput (max 500 chars)
│   │       ├── AcknowledgementCheckboxes (Budget Exceeded / High Value -> /acknowledge)
│   │       └── ConfirmOrderButton (single-flight lock -> POST /api/orders/confirm)
│   ├── /orders (app/orders/page.tsx)
│   │   └── OrdersList (OrderSummaryCard[] with pagination)
│   ├── /orders/[orderId] (app/orders/[orderId]/page.tsx)
│   │   └── OrderTrackerView
│   │       ├── OrderStatusStepper (PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED)
│   │       ├── OrderReceiptCard (items, fees, delivery address, customer instructions)
│   │       └── CancelOrderButton (with confirmation & 409 handling)
│   └── /profile (app/profile/page.tsx)
│       └── ProfileForm (diet selector, allergen chips, city, address, lat/lng, budget in ₹)
```

---

## 2. State Ownership & Data Dependencies

| Component / Hook | State Owned | Backend Data Dependencies |
|---|---|---|
| `AuthProvider` | `session`, `user`, `isLoading`, `signOut()` | Supabase Auth (`getSession`, `onAuthStateChange`) + `GET /api/auth/me` |
| `CommerceProvider` | `profile`, `cart`, `activePreview`, `isMutatingCart`, `isConfirmingOrder` | `GET /api/profile`, `GET/POST/DELETE /api/cart*`, `POST /api/orders/preview*`, `POST /api/orders/confirm` |
| `useConversationStream` | `conversation`, `messages`, `streamingTurn`, `toolActivities`, `streamError`, `abortController` | `GET/POST/DELETE /api/conversations*`, `POST /api/conversations/{id}/messages` (SSE) |
| `LiveCartPanel` | Local drawer open/close UI state only; **zero** price/total state | Reads `cart` from `CommerceProvider`; dispatches `mutateCart` with `mutation_id` + `expected_version` |
| `OrderPreviewDrawer` | `instructions`, `ackBudget`, `ackHighValue`, `isSubmitting` | Reads `activePreview` from `CommerceProvider`; calls `acknowledgePreview` & `confirmOrder` |
| `OrderTrackerView` | `order`, `isPolling`, `isCancelling` | `GET /api/orders/{orderId}` (10s visibility-aware poll), `POST /api/orders/{orderId}/cancel` |

---

## 3. Reusable Primitives (`src/components/ui/`)
- `MoneyText` — formats integer paise (`20000` -> `₹200.00`) with `tabular-nums`.
- `VegBadge` — accessible Veg / Egg / Non-Veg / Jain indicator (`aria-label` + icon + text).
- `Button`, `Badge`, `Drawer`, `BannerAlert`, `EmptyState`, `SkeletonBlock`.
- `CuisineVisualTile` — deterministic restaurant/dish visual monogram (no fake external photos).
