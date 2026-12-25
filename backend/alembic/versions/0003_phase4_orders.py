"""Phase 4 order engine: order_preview_sessions, confirmations, orders, order_items.

Revision ID: 0003_phase4_orders
Revises: 0002_phase3_carts
Create Date: 2026-12-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_phase4_orders"
down_revision = "0002_phase3_carts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "order_preview_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("cart_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("carts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("restaurant_id", sa.Text(), sa.ForeignKey("restaurants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("cart_version", sa.Integer(), nullable=False),
        sa.Column("subtotal_paise", sa.Integer(), nullable=False),
        sa.Column("delivery_fee_paise", sa.Integer(), nullable=False),
        sa.Column("platform_fee_paise", sa.Integer(), nullable=False),
        sa.Column("gst_paise", sa.Integer(), nullable=False),
        sa.Column("total_paise", sa.Integer(), nullable=False),
        sa.Column("prep_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("eta_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("eta_basis", sa.String(length=32), nullable=False),
        sa.Column("effective_budget_paise", sa.Integer(), nullable=True),
        sa.Column("budget_exceeded", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("high_value_required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("budget_acknowledged", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("high_value_acknowledged", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("cart_version >= 1", name="ck_preview_sessions_cart_version"),
        sa.CheckConstraint("subtotal_paise > 0", name="ck_preview_sessions_subtotal_pos"),
        sa.CheckConstraint("delivery_fee_paise = 3000", name="ck_preview_sessions_delivery_fee"),
        sa.CheckConstraint("platform_fee_paise = 0", name="ck_preview_sessions_platform_fee"),
        sa.CheckConstraint("gst_paise = 0", name="ck_preview_sessions_gst"),
        sa.CheckConstraint(
            "total_paise = subtotal_paise + delivery_fee_paise + platform_fee_paise + gst_paise",
            name="ck_preview_sessions_total",
        ),
        sa.CheckConstraint("prep_minutes > 0", name="ck_preview_sessions_prep_pos"),
        sa.CheckConstraint("eta_minutes > prep_minutes", name="ck_preview_sessions_eta_gt_prep"),
        sa.CheckConstraint("eta_basis IN ('coordinate_estimate', 'city_estimate')", name="ck_preview_sessions_eta_basis"),
    )
    op.create_index("ix_preview_sessions_user_cart", "order_preview_sessions", ["user_id", "cart_id", "cart_version"])

    op.create_table(
        "confirmations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "preview_session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("order_preview_sessions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("cart_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("carts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("restaurant_id", sa.Text(), sa.ForeignKey("restaurants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("cart_version", sa.Integer(), nullable=False),
        sa.Column("subtotal_paise", sa.Integer(), nullable=False),
        sa.Column("delivery_fee_paise", sa.Integer(), nullable=False),
        sa.Column("platform_fee_paise", sa.Integer(), nullable=False),
        sa.Column("gst_paise", sa.Integer(), nullable=False),
        sa.Column("total_paise", sa.Integer(), nullable=False),
        sa.Column("prep_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("eta_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("eta_basis", sa.String(length=32), nullable=False),
        sa.Column("budget_acknowledged", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("high_value_acknowledged", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("cart_version >= 1", name="ck_confirmations_cart_version"),
        sa.CheckConstraint("subtotal_paise > 0", name="ck_confirmations_subtotal_pos"),
        sa.CheckConstraint("delivery_fee_paise = 3000", name="ck_confirmations_delivery_fee"),
        sa.CheckConstraint("platform_fee_paise = 0", name="ck_confirmations_platform_fee"),
        sa.CheckConstraint("gst_paise = 0", name="ck_confirmations_gst"),
        sa.CheckConstraint(
            "total_paise = subtotal_paise + delivery_fee_paise + platform_fee_paise + gst_paise",
            name="ck_confirmations_total",
        ),
        sa.CheckConstraint("prep_minutes > 0", name="ck_confirmations_prep_pos"),
        sa.CheckConstraint("eta_minutes > prep_minutes", name="ck_confirmations_eta_gt_prep"),
        sa.CheckConstraint("eta_basis IN ('coordinate_estimate', 'city_estimate')", name="ck_confirmations_eta_basis"),
    )
    op.create_index("ix_confirmations_user_cart", "confirmations", ["user_id", "cart_id", "cart_version"])

    op.create_table(
        "orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("order_number", sa.String(length=32), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("restaurant_id", sa.Text(), sa.ForeignKey("restaurants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("restaurant_name_snapshot", sa.Text(), nullable=False),
        sa.Column("confirmation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("confirmations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PLACED"),
        sa.Column("subtotal_paise", sa.Integer(), nullable=False),
        sa.Column("delivery_fee_paise", sa.Integer(), nullable=False),
        sa.Column("platform_fee_paise", sa.Integer(), nullable=False),
        sa.Column("gst_paise", sa.Integer(), nullable=False),
        sa.Column("total_paise", sa.Integer(), nullable=False),
        sa.Column("prep_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("eta_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("eta_basis", sa.String(length=32), nullable=False),
        sa.Column("delivery_address_snapshot", sa.Text(), nullable=True),
        sa.Column("delivery_city_snapshot", sa.String(length=100), nullable=True),
        sa.Column("customer_instructions", sa.String(length=500), nullable=True),
        sa.Column("placed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("order_number", name="uq_orders_order_number"),
        sa.UniqueConstraint("confirmation_id", name="uq_orders_confirmation_id"),
        sa.CheckConstraint(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')",
            name="ck_orders_status",
        ),
        sa.CheckConstraint("subtotal_paise > 0", name="ck_orders_subtotal_pos"),
        sa.CheckConstraint("delivery_fee_paise = 3000", name="ck_orders_delivery_fee"),
        sa.CheckConstraint("platform_fee_paise = 0", name="ck_orders_platform_fee"),
        sa.CheckConstraint("gst_paise = 0", name="ck_orders_gst"),
        sa.CheckConstraint(
            "total_paise = subtotal_paise + delivery_fee_paise + platform_fee_paise + gst_paise",
            name="ck_orders_total",
        ),
        sa.CheckConstraint("prep_minutes > 0", name="ck_orders_prep_pos"),
        sa.CheckConstraint("eta_minutes > prep_minutes", name="ck_orders_eta_gt_prep"),
        sa.CheckConstraint("eta_basis IN ('coordinate_estimate', 'city_estimate')", name="ck_orders_eta_basis"),
    )
    op.create_index("ix_orders_user_placed", "orders", ["user_id", "placed_at"])

    op.create_table(
        "order_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("dish_id", sa.Text(), sa.ForeignKey("dishes.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("dish_name_snapshot", sa.Text(), nullable=False),
        sa.Column("veg_type_snapshot", sa.String(length=16), nullable=False),
        sa.Column("jain_friendly_snapshot", sa.Boolean(), nullable=False),
        sa.Column("unit_price_paise_snapshot", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("line_total_paise", sa.Integer(), nullable=False),
        sa.CheckConstraint("unit_price_paise_snapshot > 0", name="ck_order_items_price_pos"),
        sa.CheckConstraint("quantity BETWEEN 1 AND 50", name="ck_order_items_quantity_range"),
        sa.CheckConstraint("line_total_paise = unit_price_paise_snapshot * quantity", name="ck_order_items_line_total"),
    )
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])


def downgrade() -> None:
    op.drop_index("ix_order_items_order_id", table_name="order_items")
    op.drop_table("order_items")
    op.drop_index("ix_orders_user_placed", table_name="orders")
    op.drop_table("orders")
    op.drop_index("ix_confirmations_user_cart", table_name="confirmations")
    op.drop_table("confirmations")
    op.drop_index("ix_preview_sessions_user_cart", table_name="order_preview_sessions")
    op.drop_table("order_preview_sessions")
