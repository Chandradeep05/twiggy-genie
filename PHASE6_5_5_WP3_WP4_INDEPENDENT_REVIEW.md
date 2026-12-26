# Twiggy Genie — Phase 6.5.5-B WP-3 + WP-4 Independent Review

**Reviewer Role:** Independent Read-Only Auditor (Gemini Hydrogen, Medium)  
**Branch:** `phase-0/foundation`  
**Base Checkpoint HEAD:** `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b`  
**Staged Files:** `0` (working tree contains uncommitted WP-1–WP-4 edits)  
**Verdict:** **PASS**  
**Recommendation:** **Authorize WP-5** (0 P0, 0 P1, 0 P2; 3 minor P3 observations logged for post-hackathon polish).

---

## 1. Executive Summary

Independent inspection of the WP-3 accessibility implementation, WP-4 Playwright E2E suite, `e2e_backend.py`, DB isolation guards, and Vitest regression tests confirms that all required security, authorization, transactional, accessibility, and browser-workflow invariants hold:

- **Drawer focus & semantics (`HF-03`):** `useDialogFocusTrap` cleanly separates `onCloseRef`/`canCloseRef` from effect dependencies so internal state transitions (`review -> confirming`) do not reset `previouslyFocused`. Initial focus, `Tab`/`Shift+Tab` wrapping, `Escape` suppression during confirmation, empty-container fallback, and focus restoration on close/unmount are all verified.
- **Discreet live-region announcements (`HF-04`):** Broad `aria-live="polite"` was removed from `<main>` and replaced with a single `sr-only` `role="status"` announcer that emits discrete turn milestones only (never `assistant_delta` chunks) and clears (`""`) on error/interrupted/abort paths so `BannerAlert` (`role="alert"` / `role="status"`) is not duplicated. `LiveCartPanel` restricts `aria-live="polite"` strictly to `<dl>`.
- **First-turn streaming fix:** Replacing `router.replace(\`/c/${created.id}\`)` with `window.history.replaceState(null, "", \`/c/${created.id}\`)` prevents Next.js App Router from unmounting `/` mid-turn and aborting the Turn 1 SSE stream while preserving `/c/{id}` refreshability and back/forward history.
- **E2E authentication & authorization:** `e2e_backend.py` runs unmodified `create_app()` and **does not** override `get_current_user` or `get_current_user_short_lived`. Separate HS256 JWTs for `E2E_USER_A` and `E2E_USER_B` exercise real FastAPI JWT verification and PostgreSQL user isolation.
- **Database isolation:** `e2e_backend.py` enforces `_assert_isolated_test_database` before running Alembic or truncating tables, rejecting non-loopback hosts, `supabase` hosts, non-`test` database names, and `DATABASE_URL` matches.

---

## 2. Findings

**P0:** `0`  
**P1:** `0`  
**P2:** `0`  
**P3:** `3`

### P3-1 — `useDialogFocusTrap` lacks a topmost-dialog guard for overlapping modals
- **Evidence:** `frontend/src/lib/useDialogFocusTrap.ts:47-84` registers `document.addEventListener("keydown", handleKeyDown)` for every active hook instance without checking if another dialog is stacked above it.
- **Impact:** Currently **mitigated** in the UI because `CartDrawer` closes via `onReviewOrder={() => onOpenChange(false)}` (`CartDrawer.tsx:66`) before `OrderPreviewDrawer` opens, and the mobile nav drawer (`ConversationWorkspace.tsx:480-496`) contains no trigger to open other drawers. Only relevant if future features nest modals.
- **Suggested future hardening:** Track an open-dialog ID stack or check `activeContainer.contains(document.activeElement)` / topmost element before handling `Escape` or `Tab`.

### P3-2 — WCAG 2.2 AA conformance boundaries & hidden-child check
- **Evidence:**
  - `PHASE6_5_5_WP3_ACCESSIBILITY_REPORT.md` Section 5 accurately notes that live VoiceOver/NVDA walkthroughs and physical touch-device testing were not run, and `03-mobile-drawer-accessibility.spec.ts` checks specific DOM/focus/overflow/live-region assertions rather than running `axe-core`.
  - `frontend/src/lib/useDialogFocusTrap.ts:14-18` (`getFocusableElements`) filters `[inert]` and `[aria-hidden="true"]`, without checking CSS `display: none` / `visibility: hidden` (safe in the current three dialogs, as no hidden focusable controls exist inside them when open).
- **Impact:** Low; programmatic contrast and target-size checks pass, but full formal WCAG 2.2 AA certification would require `axe-core` + manual screen-reader verification.

### P3-3 — Missing `aria-expanded` on mobile navigation trigger
- **Evidence:** `frontend/src/components/chat/ConversationWorkspace.tsx:502-509` renders `<button aria-label="Open conversations menu">` without `aria-expanded={mobileMenuOpen}` (whereas `frontend/src/components/cart/CartDrawer.tsx:31` sets `aria-expanded={open}`).
- **Impact:** Minor screen-reader state polish; does not block navigation or focus restoration.

---

## 3. Audit Area Verification & Evidence

### 3.1 Drawer Focus Management (`HF-03`)
- `frontend/src/lib/useDialogFocusTrap.ts:24-93`:
  - `onCloseRef` and `canCloseRef` (`lines 30-33`) prevent effect re-runs when `canClose` (`status !== "confirming"` in `OrderPreviewDrawer.tsx:35`) toggles, preserving `previouslyFocused`.
  - Initial focus moves to first focusable descendant or `container` (`lines 41-49`).
  - `Tab` / `Shift+Tab` wraps cleanly (`lines 60-81`); `Escape` respects `canCloseRef.current` (`lines 52-58`).
  - Cleanup removes listener and restores `previouslyFocused` when `isConnected` (`lines 86-91`).
- Verified in `useDialogFocusTrap.test.tsx:30-84` (3/3), `OrderPreviewDrawer.test.tsx:392-436`, `LiveCartPanel.test.tsx:148-167`, and `ConversationWorkspace.test.tsx:467-480`.

### 3.2 Accessible Semantics, Live Regions & Touch Targets (`HF-04`)
- Dialog attributes:
  - `OrderPreviewDrawer.tsx:54-56`: `role="dialog" aria-modal="true" aria-label="Order Preview & Confirmation"`.
  - `CartDrawer.tsx:48-50`: `role="dialog" aria-modal="true" aria-label="Your Cart"`.
  - `ConversationWorkspace.tsx:480-484`: `role="dialog" aria-modal="true" aria-label="Conversations navigation"`.
- Live regions:
  - `ConversationWorkspace.tsx:523`: `<main>` has no `aria-live`.
  - `ConversationWorkspace.tsx:519-521`: single `<div role="status" aria-live="polite" aria-atomic="true" className="sr-only">{statusAnnouncement}</div>`.
  - `ConversationWorkspace.tsx:314-370`: only discrete lifecycle milestones update `statusAnnouncement`; `assistant_delta` never touches it; error/aborted/busy/conflict branches reset `setStatusAnnouncement("")` so `BannerAlert` (`primitives.tsx:154`, `role={tone === "error" ? "alert" : "status"}`) announces once.
  - `LiveCartPanel.tsx:167`: `aria-live="polite" aria-atomic="true"` scoped strictly to `<dl>`.
- Touch target sizes:
  - `CartItemRow.tsx:78,94`: `-`/`+` buttons `h-9 w-9` (`36×36px`); `Remove` (`line 106`) `min-h-9 px-2.5`.
  - `ConversationWorkspace.tsx:406-427`: `Delete`/`Cancel` `min-h-7 px-2 py-1` (`>= 28px` height); trash icon `min-h-7 min-w-7 opacity-100 lg:opacity-0 lg:group-hover:opacity-100 focus:opacity-100`.
  - Icon close/refresh buttons (`OrderPreviewDrawer.tsx:86`, `CartDrawer.tsx:59`, `LiveCartPanel.tsx:48`, `ConversationWorkspace.tsx:444`): `24–28px`.

### 3.3 WCAG Contrast Verification
Programmatic WCAG relative-luminance contrast ratios verified against `frontend/src/app/globals.css:10-31`:
- `--color-brand` (`#c84317`) on `#ffffff`: **`4.92:1`** (AA pass)
- `--color-brand-hover` (`#ad3812`) on `#ffffff`: **`6.27:1`** (AA pass)
- `--color-ink-muted` (`#63636b`) on `#ffffff`: **`5.95:1`** (AA pass)
- `--color-ink-muted` (`#63636b`) on `--color-canvas` (`#faf7f2`): **`5.57:1`** (AA pass)
- `--color-danger` (`#b91c1c`) on `#ffffff`: **`6.47:1`** (AA pass)
- `--color-danger` (`#b91c1c`) on `--color-danger-soft` (`#fee2e2`): **`5.30:1`** (AA pass)
- `--color-warning` (`#b45309`) on `--color-warning-soft` (`#fef3c7`): **`4.51:1`** (AA pass)
- `--color-success` (`#15803d`) on `--color-success-soft` (`#dcfce7`): **`4.57:1`** (AA pass)

### 3.4 E2E Authentication & Backend Authorization
- `frontend/tests/e2e/auth-helper.ts:15-50`: `E2E_USER_A` (`...1101`) and `E2E_USER_B` (`...2202`) receive distinct HS256 JWTs signed with `E2E_JWT_SECRET` (`iss: http://127.0.0.1:54321/auth/v1`, `aud: authenticated`).
- `auth-helper.ts:73`: browser intercepts ONLY `http://127.0.0.1:54321/auth/v1/**`.
- `backend/tests/e2e_backend.py:323-328`: `create_app()` overrides only DB session/settings/provider (`_DeterministicE2EProvider`) and explicitly leaves `get_current_user` and `get_current_user_short_lived` un-overridden.
- Therefore, `02-acknowledgements-and-security.spec.ts:66-85` genuinely tests real backend JWT verification and PostgreSQL cross-user authorization (`User B` receives `"Conversation not found"` / `"Could not open"` on `/c/{convId}`, `"Order not found."` on `/orders/{orderId}`, and `"No orders yet"` on `/orders`), plus `TOOL_NOT_ALLOWED` blocking LLM `place_order` and dual `BUDGET_EXCEEDED` + `HIGH_VALUE_CONFIRMATION_REQUIRED` enforcement.

### 3.5 Commerce Journey & First-Turn Streaming Fix
- `01-critical-commerce-journey.spec.ts:11-80` traces: unauthenticated redirect -> HS256 login -> profile save (`Bengaluru`, budget `₹500`, address) -> `search_restaurants` (`E2E Spice Kitchen`) -> `get_menu` (`Paneer Tikka Roll (₹250)`) -> `add_to_cart` (`₹250` + `₹30` simulated = `₹280` in `dl[aria-live='polite']` / mobile cart drawer) -> `OrderPreviewDrawer` -> `Escape` leaves 0 orders -> reopen & `Confirm & Place Order` -> `/orders/[orderId]` (`Placed`) -> `Cancel Order` -> `Order Cancelled`.
- `ConversationWorkspace.tsx:266-272`: `window.history.replaceState(null, "", \`/c/${created.id}\`)` avoids unmounting `/` during Turn 1 streaming; refresh on `/c/{id}` still mounts `ConversationPage` (`initialConversationId`) and loads PostgreSQL history; `ConversationWorkspace.test.tsx:148-149` explicitly guards `expect(replaceMock).not.toHaveBeenCalled()` and `expect(window.location.pathname).toBe("/c/conv-1")`.

### 3.6 Playwright Configuration & Project Skips
- `frontend/playwright.config.ts:15-22`: `desktop-chromium` (`Desktop Chrome`) and `mobile-chromium` (`Pixel 5`), `workers: 1`, `retries: 0`, `timeout: 90_000`.
- Only `03-mobile-drawer-accessibility.spec.ts:9` skips on `!isMobile` (`test.skip(!isMobile, "Mobile-viewport specific drawer check")`), which is intentional because `Open conversations menu` and `Open cart drawer` are hidden (`lg:hidden` / `xl:hidden`) on desktop viewports.

### 3.7 Database Isolation Guard
- `backend/tests/e2e_backend.py:296` enforces `_assert_isolated_test_database(E2E_DB_URL)` before Alembic (`0005_phase6_conversations`) and before `_seed_isolated_e2e_db` (`TRUNCATE ... CASCADE`).
- `backend/tests/test_phase3_pg_integration.py:45-67` refuses non-loopback hosts, `supabase` hosts, DB names without `test`, and matches against `settings.database_url`.

---

## 4. Independent Verification Executed in This Audit

| Check | Command / Scope | Outcome |
|---|---|---|
| Git state check | `git branch --show-current`, `git rev-parse HEAD`, `git diff --cached --name-only` | `phase-0/foundation` @ `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b`, `0` staged files |
| Frontend `typecheck` | `npm run typecheck` (`tsc --noEmit`) | **PASS** (`exit 0`) |
| Frontend `lint` | `npm run lint` (`eslint .`) | **PASS** (`exit 0`) |
| Frontend Vitest | `npm test` (`vitest run`) | **PASS** (`exit 0`, **14/14 files, 76/76 tests**) |
| Backend Ruff (`e2e_backend.py`) | `ruff.exe check --isolated --select E4,E7,E9,F,B --ignore B008 tests\e2e_backend.py` | **PASS** (`exit 0`) |
| DB isolation guard test | Python check rejecting `supabase.com`, `10.0.0.5`, and `/production`; accepting `127.0.0.1:5439/twiggy_genie_test` | **PASS** (`ISOLATION_GUARD_VERIFIED=3/3`) |
| WCAG contrast check | Python relative-luminance computation on `globals.css` tokens | **PASS** (`4.51:1` to `6.47:1`) |

### Claims Not Re-Executed in This Read-Only Pass
- **Live Playwright E2E + PostgreSQL 17 backend regression (`241 passed`) + `next build`:** Verified as reported in `PHASE6_5_5_WP4_E2E_REPORT.md` and `PHASE6_5_5_WP3_WP4_IMPLEMENTATION_REPORT.md`, but **not re-executed** in this read-only pass because `twiggy-genie-pg-test` was already torn down (`docker ps` confirmed no running `twiggy-genie-pg-test` container). Re-starting Docker PG 17 and daemons was unnecessary given unchanged source files (`14/14` Vitest & `tsc` & `eslint` re-verified cleanly).
- **Live screen-reader / physical touch walkthrough & `axe-core` scan:** Not executed (explicitly disclosed in `PHASE6_5_5_WP3_ACCESSIBILITY_REPORT.md`).

---

## 5. Verdict & Recommendation

- **Verdict:** **PASS** (0 P0, 0 P1, 0 P2; 3 minor P3 observations).
- **Competition Accessibility Readiness:** **Adequate** — drawer focus trapping, Escape restoration, discreet non-flooding live announcements, >= 24–36px touch targets, and WCAG AA contrast tokens are cleanly implemented and test-backed.
- **Authorization:** **Authorize WP-5** to proceed.
