"""Persist unresolved safety clarifications across turns on user carts.

Revision ID: 0008_clarification_persistence
Revises: 0007_enable_rls
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008_clarification_persistence"
down_revision = "0007_enable_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "carts",
        sa.Column("pending_clarification", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("carts", "pending_clarification")
