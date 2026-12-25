"""Phase 3.1 cart foundation: carts, cart_items, cart_mutations.

Revision ID: 0002_phase3_carts
Revises: 0001_initial_phase1
Create Date: 2026-12-25

Notes:
- ``carts.restaurant_id`` and ``cart_items.dish_id`` use ``Text`` to match the
  existing Phase 1 primary keys ``restaurants.id`` (``R001..R120``) and
  ``dishes.id`` (``D0001..D3000``).
- Persisted ``carts.version`` starts at 1 (``CHECK (version >= 1)``); virtual
  version ``0`` is API-only for users without a persisted cart row.
- Deleting a row from ``cart_mutations`` ends idempotency protection for that
  ``mutation_id``. Cleanup/retention automation is deferred.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_phase3_carts"
down_revision = "0001_initial_phase1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "carts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "restaurant_id",
            sa.Text(),
            sa.ForeignKey("restaurants.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("user_id", name="uq_carts_user_id"),
        sa.CheckConstraint("version >= 1", name="ck_carts_version_positive"),
    )

    op.create_table(
        "cart_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "cart_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("carts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "dish_id",
            sa.Text(),
            sa.ForeignKey("dishes.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_paise_at_add", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("cart_id", "dish_id", name="uq_cart_items_cart_dish"),
        sa.CheckConstraint("quantity BETWEEN 1 AND 50", name="ck_cart_items_quantity_range"),
        sa.CheckConstraint("unit_price_paise_at_add > 0", name="ck_cart_items_price_positive"),
    )
    op.create_index("ix_cart_items_cart_id", "cart_items", ["cart_id"])

    op.create_table(
        "cart_mutations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "cart_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("carts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("mutation_id", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("resulting_version", sa.Integer(), nullable=False),
        sa.Column("response_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("cart_id", "mutation_id", name="uq_cart_mutations_cart_mutation"),
        sa.CheckConstraint("resulting_version >= 1", name="ck_cart_mutations_version_positive"),
    )
    op.create_index("ix_cart_mutations_cart_id", "cart_mutations", ["cart_id"])


def downgrade() -> None:
    op.drop_index("ix_cart_mutations_cart_id", table_name="cart_mutations")
    op.drop_table("cart_mutations")
    op.drop_index("ix_cart_items_cart_id", table_name="cart_items")
    op.drop_table("cart_items")
    op.drop_table("carts")
