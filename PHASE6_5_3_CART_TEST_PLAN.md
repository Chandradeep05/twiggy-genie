# Twiggy Genie — Phase 6.5.3 Cart Test Plan

| Case | Layer | Verification Target |
|---|---|---|
| Initial cart loading (`loading` -> `confirmed`) | Vitest | Shows skeleton then renders restaurant, items, totals |
| Empty cart (`version: 0, items: []`) | Vitest | Renders empty state with zero fabricated fees |
| Populated cart rendering & INR paise formatting | Vitest | `20000` -> `₹200`, `3000` -> `₹30`, `23000` -> `₹230` (`tabular-nums`) |
| UI quantity increment/decrement/remove (`mode="set"`) | Vitest | Calls `POST /api/cart/items` with `mutation_id` + `expected_version`; updates from response |
| Clear cart with inline confirmation | Vitest | Calls `DELETE /api/cart` with `mutation_id` + `expected_version` |
| Mutation failure preserves last confirmed cart | Vitest | Displays backend error banner; old quantities & total unchanged |
| `CART_VERSION_CONFLICT` (`409`) | Vitest | Marks stale, auto-refreshes `GET /api/cart`, surfaces clear message |
| `cart_updated` SSE triggers `GET /api/cart` | Vitest | Never trusts compacted SSE payload verbatim; reconciles via API |
| Repeated `cart_updated` events deduplicated | Vitest | Single-flight + at most one trailing `GET /api/cart` |
| Delayed/stale `GET /api/cart` response discarded | Vitest | Monotonic `requestSeq` prevents older response from overwriting newer cart |
| Account switch / logout during cart load | Vitest | Aborts in-flight fetch; previous user's cart never leaks |
| Conversation switch preserves user cart | Vitest | Cart stays mounted above `/c/[id]` without duplication |
| Mobile cart drawer open/close & accessibility | Vitest + Playwright | Sticky summary bar opens drawer, `Escape` closes, steppers accessible |
| Real PG 17 concurrent UI + Genie mutation | Playwright + Backend (Phase 6.5.5) | End-to-end `expected_version` conflict recovery against FastAPI + PG 17 |
