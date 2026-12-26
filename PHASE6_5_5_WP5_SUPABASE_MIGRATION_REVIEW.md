# Twiggy Genie — Phase 6.5.5-B WP-5 Supabase Migration Safety Review

**Date:** 2026-12-26 (IST)  
**Target:** Configured Supabase PostgreSQL database (`DATABASE_URL` / `MIGRATION_DATABASE_URL` — never printed)  
**Data Context:** Seeded/demo catalog data only (`120` restaurants, `3,000` dishes); no real customer data.  
**Current Schema Version in DB (read-only verified in WP-5 Phase A):** **`0001_initial_phase1`**  
**Expected Repository Head:** **`0005_phase6_conversations`**  
**Gap:** **4 pending migrations (`0002`, `0003`, `0004`, `0005`)**  
**Execution Status:** **NOT EXECUTED — REQUIRES SEPARATE EXPLICIT FOUNDER APPROVAL**

---

## 1. Migration-by-Migration Audit (`0001` -> `0005`)

Verified directly from `backend/alembic/versions/*.py`:

| Revision | Down Revision | Summary of Changes | Destructive Ops? | Extensions Required? | Safe for Current Seeded DB? |
|---|---|---|---|---|---|
| `0001_initial_phase1` | `None` | Creates `users`, `profiles`, `api_tokens`, `restaurants`, `dishes` with check constraints & indexes. | **Already applied.** | None (uses built-in `UUID`, `ARRAY(Text)`, `now()`). | **YES** (current state). |
| `0002_phase3_carts` | `0001_initial_phase1` | Creates **new** tables `carts`, `cart_items`, `cart_mutations` (FKs: `users.id CASCADE`, `restaurants.id RESTRICT`, `dishes.id RESTRICT`). Uses `Text` IDs matching `R001..R120` / `D0001..D3000`. | **None** (additive `CREATE TABLE` only). | None (built-in `UUID`, `JSONB`). | **YES** — does not touch `restaurants` or `dishes` rows. |
| `0003_phase4_orders` | `0002_phase3_carts` | Creates **new** tables `order_preview_sessions`, `confirmations`, `orders`, `order_items` with monetary/ETA/status `CHECK` constraints. | **None** (additive `CREATE TABLE` only). | None (built-in `UUID`). | **YES** — purely additive. |
| `0004_phase4_retention` | `0003_phase4_orders` | Alters FK `orders_user_id_fkey` from `ON DELETE CASCADE` to `ON DELETE RESTRICT` so user deletion cannot silently erase placed order records (`DEC-14`). | Drops/recreates FK constraint on **empty** `orders` table (zero data loss). | None. | **YES** — `orders` table is brand new/empty right after `0003`. |
| `0005_phase6_conversations` | `0004_phase4_retention` | Creates **new** tables `conversations`, `conversation_messages` with partial unique index `uq_conv_messages_client_turn` (`WHERE client_turn_id IS NOT NULL AND role = 'user'`). | **None** (additive `CREATE TABLE` only). | None (built-in `UUID`, `JSONB`). | **YES** — purely additive. |

### Key Safety Notes
- **Zero data-loss risk to seeded catalog:** Migrations `0002`–`0005` never `DROP`, `TRUNCATE`, or `ALTER` `restaurants`, `dishes`, `users`, `profiles`, or `api_tokens`.
- **Direct connection requirement (`backend/alembic/env.py`):** Alembic strictly reads `MIGRATION_DATABASE_URL` (Direct PostgreSQL connection, `pool.NullPool`) and refuses to run if unset. Do **not** point Alembic at a transaction-mode PgBouncer pooler URL.
- **No PostgreSQL extensions required:** Zero `CREATE EXTENSION` statements exist in `0001`–`0005`.
- **Downgrade caveat:** Running `downgrade` on `0002`–`0005` **would** drop the newly created tables (`carts`, `orders`, `conversations`, etc.). Never run downgrade in production once user data exists.

---

## 2. Backup & Recovery Recommendations (Before Migrating)

Even though the database currently holds only seeded/demo data:
1. **Supabase Dashboard Backup / Snapshot:** In Supabase Dashboard -> Database -> Backups, note the latest automated snapshot timestamp (or trigger a manual snapshot if on a paid plan).
2. **Optional Logical Export (local, gitignored — never commit dumps!):**
   - You can export `restaurants`/`dishes` or schema via `pg_dump` using your direct connection URI from Supabase Dashboard.
   - Even if anything failed unexpectedly, `restaurants` (`120` rows) and `dishes` (`3,000` rows) are deterministically re-seedable from `dataset/twiggy_genie_v1/`.
3. **Recovery plan:** Because `0002`–`0005` run inside Alembic's transaction (`with context.begin_transaction():`), a failed DDL step rolls back cleanly on PostgreSQL without leaving partial tables.

---

## 3. Exact Commands (Inspect vs Apply)

### 3.1 Read-Only Status Inspection (Safe)
```powershell
Set-Location 'C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie\backend'
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m alembic heads
```
Expected before approval: `current` prints `0001_initial_phase1`; `heads` prints `0005_phase6_conversations (head)`.

### 3.2 Dry-Run SQL Preview (Offline, Safe — Zero DB Writes)
```powershell
Set-Location 'C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie\backend'
.\.venv\Scripts\python.exe -m alembic upgrade 0001_initial_phase1:0005_phase6_conversations --sql
```

### 3.3 Apply Migrations (REQUIRES SEPARATE EXPLICIT FOUNDER APPROVAL — DO NOT RUN YET)
```powershell
# APPROVAL GATE: Run ONLY after explicit founder sign-off!
Set-Location 'C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie\backend'
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
```
Expected after approved execution: `0005_phase6_conversations (head)`, and `public` schema contains all 14 tables:
`alembic_version`, `api_tokens`, `cart_items`, `cart_mutations`, `carts`, `confirmations`, `conversation_messages`, `conversations`, `dishes`, `order_items`, `order_preview_sessions`, `orders`, `profiles`, `restaurants`, `users` *(15 tables including `alembic_version`)*.

---

## 4. Supabase Values Mapping (No Secrets Printed)

- **Goes to Render (private/backend):** `DATABASE_URL` (Pooler URI), `SUPABASE_URL`, `SUPABASE_JWKS_URL` (or `SUPABASE_JWT_SECRET` if HS256).
- **Used only for CLI migrations (private):** `MIGRATION_DATABASE_URL` (Direct URI).
- **Goes to Vercel (public/browser):** `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY` (anon/publishable key only).
