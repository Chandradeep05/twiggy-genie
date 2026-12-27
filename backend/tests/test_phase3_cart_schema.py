"""Phase 3.1 cart database foundation tests (models, metadata, offline Alembic SQL).

Live PostgreSQL upgrade/downgrade/constraint integration tests require an isolated
``TEST_DATABASE_URL`` (DEC-07) and are explicitly skipped when unset; they NEVER
run against the shared Supabase development database.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import CheckConstraint, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.models import Cart, CartItem, CartMutation, Dish, Restaurant, User

BACKEND_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = BACKEND_ROOT / "alembic" / "versions" / "0002_phase3_carts.py"


def _load_migration():
    spec = importlib.util.spec_from_file_location("m0002_phase3_carts", MIGRATION_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cart_models_column_types_and_fk_actions():
    # carts
    c_tbl = Cart.__table__
    assert isinstance(c_tbl.c.id.type, UUID)
    assert isinstance(c_tbl.c.user_id.type, UUID)
    assert isinstance(c_tbl.c.restaurant_id.type, type(Restaurant.__table__.c.id.type))
    assert isinstance(c_tbl.c.restaurant_id.type, Text)
    assert c_tbl.c.restaurant_id.nullable is True
    assert c_tbl.c.version.nullable is False

    c_fks = {fk.parent.name: (fk.target_fullname, fk.ondelete) for fk in c_tbl.foreign_keys}
    assert c_fks["user_id"] == ("users.id", "CASCADE")
    assert c_fks["restaurant_id"] == ("restaurants.id", "RESTRICT")

    # cart_items
    ci_tbl = CartItem.__table__
    assert isinstance(ci_tbl.c.id.type, UUID)
    assert isinstance(ci_tbl.c.cart_id.type, UUID)
    assert isinstance(ci_tbl.c.dish_id.type, type(Dish.__table__.c.id.type))
    assert isinstance(ci_tbl.c.dish_id.type, Text)
    ci_fks = {fk.parent.name: (fk.target_fullname, fk.ondelete) for fk in ci_tbl.foreign_keys}
    assert ci_fks["cart_id"] == ("carts.id", "CASCADE")
    assert ci_fks["dish_id"] == ("dishes.id", "RESTRICT")

    # cart_mutations
    cm_tbl = CartMutation.__table__
    assert isinstance(cm_tbl.c.id.type, UUID)
    assert isinstance(cm_tbl.c.cart_id.type, UUID)
    assert cm_tbl.c.mutation_id.type.length == 128
    assert cm_tbl.c.request_fingerprint.type.length == 64
    assert isinstance(cm_tbl.c.response_payload.type, JSONB)
    cm_fks = {fk.parent.name: (fk.target_fullname, fk.ondelete) for fk in cm_tbl.foreign_keys}
    assert cm_fks["cart_id"] == ("carts.id", "CASCADE")

    # User relationship uses passive_deletes=True matching Phase 1 convention
    assert User.cart.property.passive_deletes is True
    assert Cart.items.property.passive_deletes is True
    assert Cart.mutations.property.passive_deletes is True


def test_cart_models_constraints_and_indexes():
    c_constraints = {c.name: c for c in Cart.__table__.constraints if c.name}
    assert isinstance(c_constraints["uq_carts_user_id"], UniqueConstraint)
    assert isinstance(c_constraints["ck_carts_version_positive"], CheckConstraint)
    assert "version >= 1" in str(c_constraints["ck_carts_version_positive"].sqltext)

    ci_constraints = {c.name: c for c in CartItem.__table__.constraints if c.name}
    assert isinstance(ci_constraints["uq_cart_items_cart_dish"], UniqueConstraint)
    assert isinstance(ci_constraints["ck_cart_items_quantity_range"], CheckConstraint)
    assert "BETWEEN 1 AND 50" in str(ci_constraints["ck_cart_items_quantity_range"].sqltext)
    assert isinstance(ci_constraints["ck_cart_items_price_positive"], CheckConstraint)
    assert "unit_price_paise_at_add > 0" in str(ci_constraints["ck_cart_items_price_positive"].sqltext)
    assert {idx.name for idx in CartItem.__table__.indexes} == {"ix_cart_items_cart_id"}

    cm_constraints = {c.name: c for c in CartMutation.__table__.constraints if c.name}
    assert isinstance(cm_constraints["uq_cart_mutations_cart_mutation"], UniqueConstraint)
    assert isinstance(cm_constraints["ck_cart_mutations_version_positive"], CheckConstraint)
    assert {idx.name for idx in CartMutation.__table__.indexes} == {"ix_cart_mutations_cart_id"}


def test_alembic_0002_revision_chain_and_offline_sql():
    mod = _load_migration()
    assert mod.revision == "0002_phase3_carts"
    assert mod.down_revision == "0001_initial_phase1"
    assert callable(mod.upgrade)
    assert callable(mod.downgrade)

    offline_env = {
        **os.environ,
        "MIGRATION_DATABASE_URL": os.environ.get("MIGRATION_DATABASE_URL")
        or "postgresql+psycopg://offline:offline@127.0.0.1:5439/offline_sql",
    }
    up = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0001_initial_phase1:0002_phase3_carts",
            "--sql",
        ],
        cwd=BACKEND_ROOT,
        env=offline_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert up.returncode == 0, up.stderr
    assert "CREATE TABLE carts" in up.stdout
    assert "CREATE TABLE cart_items" in up.stdout
    assert "CREATE TABLE cart_mutations" in up.stdout
    assert "ON DELETE RESTRICT" in up.stdout
    assert "ON DELETE CASCADE" in up.stdout
    assert "JSONB" in up.stdout
    assert "uq_carts_user_id" in up.stdout
    assert "uq_cart_items_cart_dish" in up.stdout
    assert "uq_cart_mutations_cart_mutation" in up.stdout
    assert "ck_cart_items_quantity_range" in up.stdout
    assert "ck_cart_items_price_positive" in up.stdout

    down = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "downgrade",
            "0002_phase3_carts:0001_initial_phase1",
            "--sql",
        ],
        cwd=BACKEND_ROOT,
        env=offline_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert down.returncode == 0, down.stderr
    assert "DROP TABLE cart_mutations" in down.stdout
    assert "DROP TABLE cart_items" in down.stdout
    assert "DROP TABLE carts" in down.stdout
    assert (
        down.stdout.index("DROP TABLE cart_mutations")
        < down.stdout.index("DROP TABLE cart_items")
        < down.stdout.index("DROP TABLE carts")
    )


@pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"),
    reason="BLOCKED: isolated TEST_DATABASE_URL not configured (never substitutes dev DB).",
)
def test_phase3_cart_migration_live_isolated_postgres():
    """Verify live isolated PostgreSQL schema matches 0002_phase3_carts models (DEC-07)."""
    from sqlalchemy import create_engine, inspect

    from tests.test_phase3_pg_integration import _assert_isolated_test_database, _get_test_db_url, _run_alembic

    url = _get_test_db_url()
    assert url is not None
    _assert_isolated_test_database(url)
    _run_alembic("head", "upgrade", url)

    engine = create_engine(url, pool_pre_ping=True, connect_args={"prepare_threshold": None})
    try:
        insp = inspect(engine)
        assert {"carts", "cart_items", "cart_mutations"}.issubset(set(insp.get_table_names()))
        check_names = {c["name"] for c in insp.get_check_constraints("cart_items")}
        assert {"ck_cart_items_quantity_range", "ck_cart_items_price_positive"}.issubset(check_names)
    finally:
        engine.dispose()
