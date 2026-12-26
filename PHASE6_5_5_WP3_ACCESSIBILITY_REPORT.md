# Twiggy Genie — Phase 6.5.5-B WP-3 Accessibility Report

**Package:** WP-3 — Accessibility and Interaction Quality  
**Branch:** `phase-0/foundation`  
**Base Checkpoint HEAD:** `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b`  
**Git State:** Uncommitted working tree (no commits, staging, resets, or pushes)  
**Status:** Implemented and verified (ready for independent read-only review)

---

## 1. Executive Summary

WP-3 remediated the accessibility defects identified in `PHASE6_5_5_ACCESSIBILITY_AUDIT.md` (`HF-03`, `HF-04`, interactive target sizing, and WCAG AA contrast tokens) with zero new runtime dependencies. All 9 verification gates passed, including Vitest (`14/14` files, `76/76` tests) and live Playwright mobile drawer accessibility checks (`Pixel 5`).

---

## 2. Findings Remediated

### 2.1 HF-03 — Drawer Focus Management, Dialog Semantics & Escape Handling
- **New reusable hook:** `frontend/src/lib/useDialogFocusTrap.ts`
  - Uses `onCloseRef` and `canCloseRef` so internal dialog state changes (e.g., `preview -> confirming`) do not reset `previouslyFocused`.
  - Captures `document.activeElement` when opened, moves initial focus inside the dialog container, traps `Tab` / `Shift+Tab` across focusable descendants, suppresses `Escape` when `canClose === false`, and restores focus to the trigger on close or unmount.
- **`frontend/src/components/orders/OrderPreviewDrawer.tsx`**
  - Wired `useDialogFocusTrap(isOpen, drawerRef, closePreview, status !== "confirming")`.
  - Removed the duplicate `window` `Escape` listener so Escape handling and focus restoration share one path.
- **`frontend/src/components/cart/CartDrawer.tsx`**
  - Wired `useDialogFocusTrap(open, drawerRef, () => onOpenChange(false))`.
  - Removed the duplicate `window` `Escape` listener.
- **`frontend/src/components/chat/ConversationWorkspace.tsx`**
  - Added `role="dialog" aria-modal="true" aria-label="Conversations navigation"` to the mobile navigation drawer wrapper.
  - Wired `useDialogFocusTrap(mobileMenuOpen, mobileDrawerRef, () => setMobileMenuOpen(false))`.

### 2.2 HF-04 — Discreet Live Status Announcements (No Streaming Chatter)
- **`frontend/src/components/chat/ConversationWorkspace.tsx`**
  - Removed broad `aria-live="polite"` from `<main>`.
  - Added a dedicated visually hidden announcer `<div role="status" aria-live="polite" aria-atomic="true" className="sr-only">{statusAnnouncement}</div>`.
  - Announces only discrete turn milestones (`"Genie is thinking."`, `"Running step: ..."`, `"Step failed: ..."`, `"Cart updated."`, `"Order preview ready for review."`, `"Genie response completed."`).
  - Does **not** announce individual streamed `assistant_delta` chunks.
  - **Refinement caught by Vitest:** Clears `statusAnnouncement` (`""`) on `ev.event === "error"`, `STREAM_CLOSED`, `REQUEST_ABORTED`, `CONVERSATION_BUSY`, `IDEMPOTENCY_CONFLICT`, and generic network errors so visible `BannerAlert` (`role="alert"` / `role="status"`) announcements are not duplicated to screen readers.
- **`frontend/src/components/cart/LiveCartPanel.tsx`**
  - Scoped `aria-live="polite" aria-atomic="true"` strictly to the `<dl>` totals summary element, keeping interactive footer buttons outside the live region.

### 2.3 Interactive Target Sizing (WCAG 2.2 AA `>= 24×24px`)
- **`frontend/src/components/cart/CartItemRow.tsx`**
  - Enlarged quantity `-` / `+` buttons from `h-7 w-7` (`28×28px`) to `h-9 w-9` (`36×36px`).
  - Enlarged `Remove` button to `min-h-9 px-2.5`.
- **`frontend/src/components/chat/ConversationWorkspace.tsx`**
  - Enlarged sidebar inline `Delete` and `Cancel` buttons to `min-h-7 px-2 py-1` (`>= 28px` height).
  - Made conversation row trash icon button always visible on touch viewports (`min-h-7 min-w-7 opacity-100 lg:opacity-0 lg:group-hover:opacity-100 focus:opacity-100`).

### 2.4 Contrast Token Refinements
- **`frontend/src/app/globals.css`**
  - Updated `--color-brand` (`#c84317`), `--color-brand-hover` (`#ad3812`), `--color-ink-muted` (`#63636b`), and `--color-danger` (`#b91c1c`) for stronger WCAG AA text/control contrast.

---

## 3. Verification Evidence

### 3.1 Unit & Component Tests
- `frontend/src/lib/useDialogFocusTrap.test.tsx`: `3/3` passed (initial focus, `Tab`/`Shift+Tab` wrap, `Escape` focus restoration, `canClose` guard).
- `frontend/src/components/orders/OrderPreviewDrawer.test.tsx`: `7/7` passed (focus trap, `Escape` blocked while confirming, focus restoration).
- `frontend/src/components/cart/LiveCartPanel.test.tsx`: `4/4` passed (`aria-live` scoped to `<dl>`, `h-9 w-9` stepper controls, `Escape` focus restoration).
- `frontend/src/components/chat/ConversationWorkspace.test.tsx`: `12/12` passed (no `aria-live` on `<main>`, single discrete status announcer without streaming delta chatter, mobile nav drawer dialog semantics/focus trap/`Escape` restoration, plus Turn 1 `replaceState` regression check).
- Full frontend gate (final run after all edits):
  - `npm run typecheck` (`tsc --noEmit`): **exit `0`**
  - `npm run lint` (`eslint .`): **exit `0`**
  - `npm test` (`vitest run`): **exit `0`** — **14/14 test files passed, 76/76 tests passed**
  - `npm run build` (`next build`): **exit `0`** — Next.js `15.5.31`, **0 errors, 0 `outputFileTracingRoot` warnings**

### 3.2 Live Mobile Browser Verification (Playwright `Pixel 5`)
- `frontend/tests/e2e/03-mobile-drawer-accessibility.spec.ts` (**passed**, `9.7s`):
  - Zero horizontal overflow (`scrollWidth <= innerWidth`).
  - `<main>` has no `aria-live` attribute.
  - Exactly one `[role='status'][aria-live='polite']` announcer present.
  - Mobile nav drawer: `role="dialog"`, `aria-modal="true"`, `aria-label="Conversations navigation"`, initial focus moves inside, `Escape` closes and restores focus to `Open conversations menu`.
  - Mobile cart drawer: `role="dialog"`, `aria-modal="true"`, `aria-label="Your Cart"`, initial focus moves inside, `Escape` closes and restores focus to `Open cart drawer`.

---

## 4. Files Modified / Added (WP-3)

**Added:**
- `frontend/src/lib/useDialogFocusTrap.ts`
- `frontend/src/lib/useDialogFocusTrap.test.tsx`

**Modified:**
- `frontend/src/app/globals.css`
- `frontend/src/components/cart/CartDrawer.tsx`
- `frontend/src/components/cart/CartItemRow.tsx`
- `frontend/src/components/cart/LiveCartPanel.tsx`
- `frontend/src/components/cart/LiveCartPanel.test.tsx`
- `frontend/src/components/chat/ConversationWorkspace.tsx`
- `frontend/src/components/chat/ConversationWorkspace.test.tsx`
- `frontend/src/components/orders/OrderPreviewDrawer.tsx`
- `frontend/src/components/orders/OrderPreviewDrawer.test.tsx`

---

## 5. Known Limitations & Notes

1. **Automated screen-reader testing not run:** Live VoiceOver / NVDA walkthroughs were not executed in this headless Windows environment; aria-live behavior and dialog semantics were verified via Testing Library and Playwright Chromium DOM assertions.
2. **Non-blocking Vitest warning:** `vitest.config.ts` emits Vite's future `configLoader: 'native'` ESM-in-CJS notice (pre-existing, outside WP-3 scope).
3. **Manual keyboard/touch verification:** While `>= 24×24px` (`28–36px`) sizing and `Tab`/`Shift+Tab` trapping are verified in unit and headless browser tests, physical mobile device touch ergonomics remain recommended before public launch.
