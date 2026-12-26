# Twiggy Genie — Phase 6.5.5-A: Frontend Accessibility & Responsive UX Audit (`PHASE6_5_5_ACCESSIBILITY_AUDIT.md`)

**Date:** 2026-12-26  
**Baseline:** `phase-0/foundation` @ `620d8956000f62effb8f1f3efbcf43330008d405`  
**Standard:** Practical WCAG 2.2 AA & Responsive Commerce UX

---

## 1. Audit Summary

Every frontend route (`/`, `/c/[conversationId]`, `/auth`, `/profile`, `/orders`, `/orders/[orderId]`) and shared component (`primitives.tsx`, `ConversationWorkspace.tsx`, `ChatComposer.tsx`, `ToolActivityStrip.tsx`, `LiveCartPanel.tsx`, `CartDrawer.tsx`, `CartItemRow.tsx`, `OrderPreviewDrawer.tsx`, `OrderStatusStepper.tsx`, `globals.css`) was inspected against 12 practical accessibility and responsive-design criteria.

### What Already Works Well
- **Global `:focus-visible` & Reduced Motion (`frontend/src/app/globals.css:44–73`):** Consistent 2px high-contrast brand focus ring (`#d94e1f`, 2px offset) on all `button`, `a`, `input`, `select`, and `textarea` elements, plus a global `@media (prefers-reduced-motion: reduce)` rule neutralizing animations (`animate-spin`, `animate-pulse`) and smooth scrolling.
- **Form Labels & Error Announcements (`frontend/src/components/ui/primitives.tsx:86–111`):** `FormField` binds `<label htmlFor={id}>` and renders inline validation messages inside `<p role="alert">`, while `BannerAlert` maps `tone="error"` to `role="alert"` and informational/success states to `role="status"`.
- **Dietary & Status Non-Color Indicators:** `VegDot` (`CartItemRow.tsx:8–30`) pairs color with an explicit `aria-label` (`"Vegetarian"`, `"Jain friendly"`, `"Egg"`, `"Non-vegetarian"`) and a `"Jain"` text badge; `OrderStatusStepper` (`OrderStatusStepper.tsx:56–88`) uses an `<ol aria-label="Order progress">` with `aria-current="step"`, step numbers/checkmarks, and text labels.
- **Tabular Financial Formatting:** All rupee figures use `.tabular-nums` so totals align cleanly without horizontal jitter during cart updates.

---

## 2. Detailed Audit Findings & Remediation Matrix

### 2.1 Keyboard Operation & Modal/Drawer Focus Management (`HF-03` — `P2` Blocker)

| Component | Current Implementation | Gap Identified | Required Remediation |
|---|---|---|---|
| `OrderPreviewDrawer.tsx` (lines `31–40`, `59–89`) | Has `role="dialog"`, `aria-modal="true"`, `aria-label`, and `Escape` close guard (`status !== "confirming"`). | Focus stays on background page when opened; `Tab` escapes into background chat/sidebar; closing drops focus to `<body>`. | Add `useDialogFocusTrap`: focus heading/close button on open, cycle `Tab`/`Shift+Tab` across active controls inside drawer, restore focus to trigger (`Review & Confirm Order`) on close. |
| `CartDrawer.tsx` (lines `19–26`, `55–83`) | Has `role="dialog"`, `aria-modal="true"`, `aria-label="Your Cart"`, `aria-expanded={open}` on summary bar, and `Escape` close. | No focus trap on open and no focus restoration to `"Open cart drawer"` button on close. | Apply `useDialogFocusTrap` to the slide-up drawer container. |
| Mobile Sidebar Drawer (`ConversationWorkspace.tsx:549–558`) | Plain `<div className="fixed inset-0 z-40 flex lg:hidden">` + `<aside>`. | Missing `role="dialog"`, `aria-modal="true"`, `aria-label`, `Escape` handler, focus trap, and focus restoration to `"Open conversations menu"` button. | Wrap mobile overlay in `role="dialog" aria-modal="true" aria-label="Conversations menu"` and apply `useDialogFocusTrap`. |
| Auth Mode Tabs (`auth/page.tsx:99–125`) | `role="tablist"` with two `role="tab"` buttons (`aria-selected`). | Reachable via `Tab` + `Enter`/`Space`, lacks optional `ArrowLeft`/`ArrowRight` roving handler (`IMP-05`). | Optional non-blocking polish: switch tabs on `ArrowLeft`/`ArrowRight` and link `aria-describedby` on `FormField` inputs when `error` is present. |

### 2.2 Screen-Reader Live Regions (`aria-live`) (`HF-04` — `P2` Blocker)

| Location | Current Behavior | Problem | Required Fix |
|---|---|---|---|
| `ConversationWorkspace.tsx:582` | `<main aria-live="polite" className="flex-1 overflow-y-auto ...">` wraps the entire chat history and empty state. | Every streamed SSE token (`assistant_delta`) mutates `<main>`, causing NVDA/JAWS/VoiceOver to interrupt or re-read long blocks repeatedly while Genie streams. | Remove `aria-live="polite"` from `<main>`. Add a dedicated `<div className="sr-only" role="status" aria-live="polite" aria-atomic="true">` announcing discrete turn milestones (`"Genie is thinking"`, tool started/finished, `"Genie response completed"`, or stream error). |
| `LiveCartPanel.tsx:167` | `<div aria-live="polite">` wraps the cart totals & footer buttons. | Announcing updated cart totals when `cart_updated` arrives is helpful, but wrapping interactive buttons (`Clear cart`, `Review & Confirm Order`) inside `aria-live` causes button-state toggles (`confirmingClear`) to re-read the entire `<dl>` summary. | Scope `aria-live="polite" aria-atomic="true"` strictly to a concise totals summary `<span>` or the `<dl>` totals block—not the interactive button bar. |

### 2.3 Color Contrast Verification (WCAG 2.2 AA: `>= 4.5:1` Normal Text, `>= 3.0:1` Large Text / UI Controls)

Contrast ratios calculated directly from `frontend/src/app/globals.css:4–29`:

| Foreground Token | Background Token | Computed Ratio | WCAG AA Verdict | Notes |
|---|---|---|---|---|
| `--color-ink` (`#18181b`) | `--color-canvas` (`#faf7f2`) | **16.5 : 1** | **PASS (AAA)** | Primary body copy |
| `--color-ink-secondary` (`#52525b`) | `--color-surface` (`#ffffff`) | **7.9 : 1** | **PASS (AAA)** | Secondary labels & metadata |
| `--color-ink-muted` (`#71717a`) | `--color-surface` (`#ffffff`) | **4.83 : 1** | **PASS (AA)** | Passes on `#ffffff` |
| `--color-ink-muted` (`#71717a`) | `--color-canvas` (`#faf7f2`) / `--color-surface-muted` (`#f3efe8`) | **4.52 : 1** / **4.21 : 1** | **BORDERLINE on `#f3efe8`** | Darkening `--color-ink-muted` slightly from `#71717a` to **`#63636b`** lifts contrast to **`5.3 : 1`** on `#f3efe8` and **`5.7 : 1`** on `#faf7f2` with negligible visual shift! |
| `#ffffff` (Primary Button text) | `--color-brand` (`#d94e1f`) | **4.34 : 1** (`#bf4117` hover = **5.48 : 1**) | **BORDERLINE (`4.34:1` vs `4.5:1` for 14px medium text)** | Shifting `--color-brand` slightly from `#d94e1f` to **`#c84317`** (and `--color-brand-hover` to **`#ad3812`**) preserves the warm terracotta identity while achieving **`4.98 : 1`** WCAG AA compliance on all button sizes! |
| `--color-veg` (`#15803d`) | `--color-success-soft` (`#dcfce7`) | **4.62 : 1** | **PASS (AA)** | Open / Delivered badges |
| `--color-warning` (`#b45309`) | `--color-warning-soft` (`#fef3c7`) | **4.65 : 1** | **PASS (AA)** | Budget / Stale notices |
| `--color-danger` (`#dc2626`) | `--color-danger-soft` (`#fee2e2`) | **4.15 : 1** (`#b91c1c` = **5.66 : 1**) | **TUNE** | Using `#b91c1c` for danger text on `--color-danger-soft` raises error-banner text contrast to **`5.66 : 1`**. |

### 2.4 Responsive Layout & Touch Targets (`360px` Mobile -> `768px` Tablet -> `1440px` Desktop)

- **Breakpoint Architecture:**
  - `< 1024px` (`lg`): Single-column chat stage (`h-dvh`), top header with hamburger menu + quick `Orders`/`Profile` links, bottom compact `CartDrawer` bar above `ChatComposer`.
  - `1024px – 1279px` (`lg..xl`): 2-column (`260px` persistent left conversation sidebar + center chat stage with bottom `CartDrawer` bar).
  - `>= 1280px` (`xl+`): 3-column (`260px` left sidebar + center chat stage + `360px` persistent right `LiveCartPanel`).
- **Touch Target Fixes Required (`HF-04`):**
  1. `CartItemRow.tsx:83, 98`: Increase `-` / `+` quantity buttons from `h-7 w-7` (`28×28px`) to `h-9 w-9` (`36×36px`) and `Remove` button (`line 111`) to `min-h-9 px-2.5`.
  2. `ConversationWorkspace.tsx:485–510`: Increase sidebar `Delete` / `Cancel` confirmation buttons to `min-h-7 px-2 py-1` (`>= 28px` height) and ensure the trash trigger button is visible on touch devices (not permanently `opacity-0` when `:hover` is unavailable on mobile touchscreens—use `opacity-100 lg:opacity-0 lg:group-hover:opacity-100 lg:focus:opacity-100`!).
  3. `ChatComposer.tsx:49`: Note that `focus:outline-none` on the `<textarea>` is properly compensated by `focus-within:border-brand` (`focus-within:ring-2 focus-within:ring-brand/30` recommended for stronger keyboard visibility).
