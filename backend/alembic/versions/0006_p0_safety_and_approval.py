"""P0 remediation: persistent safety constraints and human approval binding.

Revision ID: 0006_p0_safety_and_approval
Revises: 0005_phase6_conversations
Create Date: 2026-12-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006_p0_safety_and_approval"
down_revision = "0005_phase6_conversations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # P0-1: Persistent session/chat dietary & allergen constraints on carts & conversations
    op.add_column("carts", sa.Column("active_diet", sa.String(length=16), nullable=True))
    op.add_column(
        "carts",
        sa.Column(
            "active_allergens",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )
    op.create_check_constraint(
        "ck_carts_active_diet",
        "carts",
        "active_diet IS NULL OR active_diet IN ('veg', 'egg', 'nonveg', 'jain')",
    )

    op.add_column("conversations", sa.Column("constraint_diet", sa.String(length=16), nullable=True))
    op.add_column(
        "conversations",
        sa.Column(
            "constraint_allergens",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )
    op.create_check_constraint(
        "ck_conversations_constraint_diet",
        "conversations",
        "constraint_diet IS NULL OR constraint_diet IN ('veg', 'egg', 'nonveg', 'jain')",
    )

    # P0-3: Approval channel + delivery address binding on previews & confirmations
    for table in ("order_preview_sessions", "confirmations"):
        op.add_column(
            table,
            sa.Column(
                "approval_channel",
                sa.String(length=24),
                nullable=False,
                server_default="pending",
            ),
        )
        op.add_column(
            table,
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.add_column(
            table,
            sa.Column("delivery_address_snapshot", sa.Text(), nullable=True),
        )
        op.add_column(
            table,
            sa.Column("delivery_city_snapshot", sa.String(length=100), nullable=True),
        )
        op.create_check_constraint(
            f"ck_{table}_approval_channel",
            table,
            "approval_channel IN ('pending', 'web_human', 'eval_mcp')",
        )


def downgrade() -> None:
    for table in ("confirmations", "order_preview_sessions"):
        op.drop_constraint(f"ck_{table}_approval_channel", table, type_="check")
        op.drop_column(table, "delivery_city_snapshot")
        op.drop_column(table, "delivery_address_snapshot")
        op.drop_column(table, "approved_at")
        op.drop_column(table, "approval_channel")

    op.drop_constraint("ck_conversations_constraint_diet", "conversations", type_="check")
    op.drop_column("conversations", "constraint_allergens")
    op.drop_column("conversations", "constraint_diet")

    op.drop_constraint("ck_carts_active_diet", "carts", type_="check")
    op.drop_column("carts", "active_allergens")
    op.drop_column("carts", "active_diet")
