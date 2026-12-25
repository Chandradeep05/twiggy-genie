"""Phase 4.1 retention policy: change orders.user_id FK to ON DELETE RESTRICT.

Revision ID: 0004_phase4_retention
Revises: 0003_phase4_orders
Create Date: 2026-12-25
"""

from __future__ import annotations

from alembic import op

revision = "0004_phase4_retention"
down_revision = "0003_phase4_orders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("orders_user_id_fkey", "orders", type_="foreignkey")
    op.create_foreign_key(
        "orders_user_id_fkey",
        "orders",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint("orders_user_id_fkey", "orders", type_="foreignkey")
    op.create_foreign_key(
        "orders_user_id_fkey",
        "orders",
        "users",
        ["user_id"],
        ["id"],
        ondelete="CASCADE",
    )
