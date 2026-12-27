"""Enable PostgreSQL Row-Level Security and deny direct PostgREST access.

Revision ID: 0007_enable_rls
Revises: 0006_p0_safety_and_approval
Create Date: 2026-12-27

Security model:
- All application data access goes through authenticated FastAPI endpoints and
  domain services; the frontend uses Supabase Auth strictly for authentication
  and performs zero direct PostgREST (``.from()`` / ``.rpc()``) queries.
- Enable RLS on every public table (including ``alembic_version`` and shared
  catalog tables, since ``restaurants.description`` may contain untrusted
  prompt-injection data and ``dishes`` safety filtering must pass through
  backend DEC-05 services).
- Create explicit ``AS RESTRICTIVE`` deny-all policies for non-owner /
  non-``BYPASSRLS`` access (covering ``PUBLIC``, ``anon``, and
  ``authenticated``) so any accidentally added permissive policy cannot OR with
  it to expose rows.
- Revoke table, sequence, and routine/function privileges from ``PUBLIC``, and
  from ``anon`` and ``authenticated`` where those roles exist.
- Revoke future default table, sequence, and function privileges for the
  migration role:
  * PostgreSQL evaluates default ``FUNCTIONS`` privileges by merging the
    global (schema-less) ``ALTER DEFAULT PRIVILEGES`` entry (which grants
    ``EXECUTE`` to ``PUBLIC`` by default) with any schema-specific entry.
    Therefore ``ALTER DEFAULT PRIVILEGES REVOKE ALL ON FUNCTIONS FROM PUBLIC``
    (global scope) is required in addition to schema-scoped table/sequence
    revocations so future functions created by the migration role do not remain
    executable by ``anon``/``authenticated``.
  * Limitation: ``ALTER DEFAULT PRIVILEGES`` without ``FOR ROLE`` governs only
    objects created later by the exact role executing this migration. If a
    hosted environment or future migration creates tables/routines under a
    different role (for example ``supabase_admin``), that migration must
    explicitly enable RLS, add restrictive policies, and revoke grants.
- Do NOT apply ``FORCE ROW LEVEL SECURITY`` so privileged table-owner /
  ``BYPASSRLS`` backend roles continue operating without disruption while
  unprivileged PostgREST roles remain blocked.
- Downgrade behavior: ``downgrade()`` drops ``deny_direct_postgrest_access``
  policies and disables RLS on the 15 listed tables, but intentionally does
  **not** restore revoked table, sequence, routine, or default privileges so
  rolling back does not silently re-expose PostgREST access.
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0007_enable_rls"
down_revision = "0006_p0_safety_and_approval"
branch_labels = None
depends_on = None

ALL_PUBLIC_TABLES: tuple[str, ...] = (
    "alembic_version",
    "users",
    "profiles",
    "api_tokens",
    "restaurants",
    "dishes",
    "carts",
    "cart_items",
    "cart_mutations",
    "order_preview_sessions",
    "confirmations",
    "orders",
    "order_items",
    "conversations",
    "conversation_messages",
)

POLICY_NAME = "deny_direct_postgrest_access"


def upgrade() -> None:
    for table in ALL_PUBLIC_TABLES:
        op.execute(sa.text(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY"))
        op.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY_NAME} ON public.{table}"))
        op.execute(
            sa.text(
                f"CREATE POLICY {POLICY_NAME} ON public.{table} "
                "AS RESTRICTIVE FOR ALL TO PUBLIC USING (false) WITH CHECK (false)"
            )
        )
        op.execute(sa.text(f"REVOKE ALL ON TABLE public.{table} FROM PUBLIC"))

    op.execute(
        sa.text(
            """
            DO $$
            DECLARE
                role_name TEXT;
            BEGIN
                EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC';
                EXECUTE 'REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM PUBLIC';
                EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM PUBLIC';
                EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM PUBLIC';
                -- Global (schema-less) revoke is required in PostgreSQL so newly created
                -- functions/procedures by the migration role do not inherit PUBLIC EXECUTE.
                EXECUTE 'ALTER DEFAULT PRIVILEGES REVOKE ALL ON FUNCTIONS FROM PUBLIC';
                EXECUTE 'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM PUBLIC';

                FOREACH role_name IN ARRAY ARRAY['anon', 'authenticated'] LOOP
                    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = role_name) THEN
                        EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', role_name);
                        EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', role_name);
                        EXECUTE format('REVOKE ALL ON ALL ROUTINES IN SCHEMA public FROM %I', role_name);
                        EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %I', role_name);
                        EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %I', role_name);
                        EXECUTE format('ALTER DEFAULT PRIVILEGES REVOKE ALL ON FUNCTIONS FROM %I', role_name);
                        EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM %I', role_name);
                    END IF;
                END LOOP;
            END
            $$;
            """
        )
    )


def downgrade() -> None:
    # Intentionally asymmetric and fail-closed: drops RLS policies and disables RLS,
    # without re-granting revoked table, sequence, routine, or default privileges.
    for table in reversed(ALL_PUBLIC_TABLES):
        op.execute(sa.text(f"DROP POLICY IF EXISTS {POLICY_NAME} ON public.{table}"))
        op.execute(sa.text(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY"))
