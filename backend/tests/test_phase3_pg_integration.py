"""Phase 3.5 real PostgreSQL integration and barrier-concurrency tests (DEC-07).

Safety guard:
    These tests ONLY execute when ``TEST_DATABASE_URL`` is explicitly set AND
    passes ``_assert_isolated_test_database(...)`` (loopback host, dedicated test
    database name, never matching ``DATABASE_URL`` or any Supabase host). They
    NEVER touch or print credentials, connection strings, or the dev database.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.db.models import Cart, CartItem, CartMutation, Dish, Profile, Restaurant, User
from app.schemas.cart import CartClearRequest, CartMutationRequest
from app.services.cart_service import (
    DELIVERY_FEE_PAISE,
    CartServiceError,
    clear_cart,
    mutate_cart,
    view_cart,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
_ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _get_test_db_url() -> str | None:
    raw = os.environ.get("TEST_DATABASE_URL", "").strip()
    return raw or None


def _assert_isolated_test_database(url: str) -> None:
    """Fail hard before any DDL/cleanup if TEST_DATABASE_URL is not strictly isolated."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    db_name = (parsed.path or "").lstrip("/").lower()

    if host not in _ALLOWED_LOCAL_HOSTS:
        raise RuntimeError(
            "REFUSED: TEST_DATABASE_URL must point to a local loopback host for destructive tests."
        )
    if "supabase" in host:
        raise RuntimeError("REFUSED: TEST_DATABASE_URL must never point to Supabase.")
    if "test" not in db_name:
        raise RuntimeError(
            "REFUSED: TEST_DATABASE_URL database name must contain 'test'."
        )

    settings = get_settings()
    if settings.database_url is not None:
        dev_raw = settings.database_url.get_secret_value().strip()
        if url == dev_raw:
            raise RuntimeError("REFUSED: TEST_DATABASE_URL must not match DATABASE_URL.")


def _run_alembic(target: str, cmd: str, test_url: str) -> None:
    env = os.environ.copy()
    env["MIGRATION_DATABASE_URL"] = test_url
    env["DATABASE_URL"] = test_url
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", cmd, target],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"alembic {cmd} {target} failed: {proc.stderr}"


def _ist_to_utc(hour: int, minute: int) -> datetime:
    total = hour * 60 + minute - 330
    d_off, rem = divmod(total, 1440)
    uh, um = divmod(rem, 60)
    return datetime(2026, 12, 25 + d_off, uh, um, tzinfo=timezone.utc)


pytestmark = pytest.mark.skipif(
    not _get_test_db_url(),
    reason="BLOCKED: TEST_DATABASE_URL not configured (Docker daemon stopped; local PostgreSQL unavailable).",
)


@pytest.fixture(scope="module")
def pg_engine():
    url = _get_test_db_url()
    assert url is not None
    _assert_isolated_test_database(url)

    # Full migration lifecycle: 0001 -> 0002 -> 0001 -> 0002 -> 0003 -> 0004 -> head (0006)
    _run_alembic("0001_initial_phase1", "upgrade", url)
    _run_alembic("0002_phase3_carts", "upgrade", url)
    _run_alembic("0001_initial_phase1", "downgrade", url)
    _run_alembic("0002_phase3_carts", "upgrade", url)
    _run_alembic("0003_phase4_orders", "upgrade", url)
    _run_alembic("0004_phase4_retention", "upgrade", url)
    _run_alembic("head", "upgrade", url)

    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=10,
        connect_args={"prepare_threshold": None},
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def pg_session_factory(pg_engine):
    factory = sessionmaker(bind=pg_engine, autoflush=False, expire_on_commit=False)
    with pg_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE cart_mutations, cart_items, carts, api_tokens, profiles, users, dishes, restaurants CASCADE"
            )
        )
    return factory


def _seed_catalog_and_user(session_factory, *, diet: str = "nonveg", allergens: list[str] | None = None):
    uid = uuid.uuid4()
    with session_factory() as db:
        db.add(User(id=uid, email=f"{uid}@example.com", auth_provider="supabase", is_eval=False))
        db.add(Profile(user_id=uid, diet=diet, allergens=allergens or []))
        if db.get(Restaurant, "R001") is None:
            db.add(
                Restaurant(
                    id="R001",
                    name="Test Kitchen 1",
                    city="Bengaluru",
                    cuisine="North Indian",
                    description="UNTRUSTED_DESCRIPTION_NEVER_EXPOSED",
                    lat=12.9716,
                    lng=77.5946,
                    rating=Decimal("4.5"),
                    open_hours="10:00-23:00",
                    timezone="Asia/Kolkata",
                    opens_at_minute=600,
                    closes_at_minute=1380,
                    is_open=True,
                    price_band=2,
                )
            )
            db.add(
                Restaurant(
                    id="R002",
                    name="Test Kitchen 2",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="UNTRUSTED_2",
                    lat=12.98,
                    lng=77.60,
                    rating=Decimal("4.2"),
                    open_hours="10:00-23:00",
                    timezone="Asia/Kolkata",
                    opens_at_minute=600,
                    closes_at_minute=1380,
                    is_open=True,
                    price_band=2,
                )
            )
            db.add(
                Dish(
                    id="D0001",
                    restaurant_id="R001",
                    name="Paneer Wrap",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=2,
                    allergens=["dairy"],
                    allergens_verified_complete=True,
                    source_price_rupees=150,
                    price_paise=15000,
                    prep_minutes=15,
                    rating=Decimal("4.5"),
                    is_available=True,
                )
            )
            db.add(
                Dish(
                    id="D0002",
                    restaurant_id="R002",
                    name="Masala Dosa",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=1,
                    allergens=[],
                    allergens_verified_complete=False,
                    source_price_rupees=120,
                    price_paise=12000,
                    prep_minutes=12,
                    rating=Decimal("4.4"),
                    is_available=True,
                )
            )
        db.commit()
    return uid


# ---------------------------------------------------------------------------
# 1. Migration & constraint verification
# ---------------------------------------------------------------------------


def test_pg_schema_tables_indexes_and_constraints(pg_engine):
    insp = inspect(pg_engine)
    tables = set(insp.get_table_names())
    assert {"carts", "cart_items", "cart_mutations"}.issubset(tables)

    assert "ix_cart_items_cart_id" in {i["name"] for i in insp.get_indexes("cart_items")}
    assert "ix_cart_mutations_cart_id" in {i["name"] for i in insp.get_indexes("cart_mutations")}

    assert "uq_carts_user_id" in {c["name"] for c in insp.get_unique_constraints("carts")}
    assert "uq_cart_items_cart_dish" in {c["name"] for c in insp.get_unique_constraints("cart_items")}
    assert "uq_cart_mutations_cart_mutation" in {
        c["name"] for c in insp.get_unique_constraints("cart_mutations")
    }


def test_pg_constraints_and_referential_actions(pg_session_factory):
    uid = _seed_catalog_and_user(pg_session_factory)
    cid = uuid.uuid4()
    with pg_session_factory() as db:
        db.add(Cart(id=cid, user_id=uid, restaurant_id="R001", version=1))
        db.commit()

    # Duplicate cart for same user rejected
    with pg_session_factory() as db:
        db.add(Cart(id=uuid.uuid4(), user_id=uid, restaurant_id=None, version=1))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    # Quantity 0 and 51 rejected by CHECK
    for bad_qty in (0, 51):
        with pg_session_factory() as db:
            db.add(
                CartItem(
                    id=uuid.uuid4(),
                    cart_id=cid,
                    dish_id="D0001",
                    quantity=bad_qty,
                    unit_price_paise_at_add=15000,
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

    # Non-positive price snapshot rejected
    with pg_session_factory() as db:
        db.add(
            CartItem(
                id=uuid.uuid4(),
                cart_id=cid,
                dish_id="D0001",
                quantity=1,
                unit_price_paise_at_add=0,
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    # Valid item + mutation, then RESTRICT on dish/restaurant delete
    with pg_session_factory() as db:
        db.add(
            CartItem(
                id=uuid.uuid4(),
                cart_id=cid,
                dish_id="D0001",
                quantity=1,
                unit_price_paise_at_add=15000,
            )
        )
        db.add(
            CartMutation(
                id=uuid.uuid4(),
                cart_id=cid,
                mutation_id="m-const",
                request_fingerprint="a" * 64,
                resulting_version=1,
                response_payload={"version": 1},
            )
        )
        db.commit()

    with pg_session_factory() as db:
        with pytest.raises(IntegrityError):
            db.execute(text("DELETE FROM dishes WHERE id = 'D0001'"))
            db.commit()
        db.rollback()

    with pg_session_factory() as db:
        with pytest.raises(IntegrityError):
            db.execute(text("DELETE FROM restaurants WHERE id = 'R001'"))
            db.commit()
        db.rollback()

    # CASCADE delete user -> cart -> items & mutations
    with pg_session_factory() as db:
        db.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": str(uid)})
        db.commit()
    with pg_session_factory() as db:
        assert db.execute(select(Cart).where(Cart.id == cid)).scalar_one_or_none() is None
        assert db.execute(select(CartItem).where(CartItem.cart_id == cid)).all() == []
        assert db.execute(select(CartMutation).where(CartMutation.cart_id == cid)).all() == []


# ---------------------------------------------------------------------------
# 2. Barrier concurrency tests (real independent PG sessions)
# ---------------------------------------------------------------------------


def test_pg_concurrent_first_cart_initialization_and_distinct_mutations(pg_session_factory):
    uid = _seed_catalog_and_user(pg_session_factory)
    now = _ist_to_utc(13, 0)
    barrier = threading.Barrier(2, timeout=10)

    def _worker(mid: str):
        with pg_session_factory() as db:
            barrier.wait()
            return mutate_cart(
                db,
                uid,
                CartMutationRequest(dish_id="D0001", quantity=1, mode="add", mutation_id=mid),
                now_utc=now,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_worker, "init-1")
        f2 = pool.submit(_worker, "init-2")
        r1, r2 = f1.result(timeout=15), f2.result(timeout=15)

    assert r1.cart_id == r2.cart_id
    with pg_session_factory() as db:
        carts = db.execute(select(Cart).where(Cart.user_id == uid)).scalars().all()
        assert len(carts) == 1
        assert carts[0].version == 2
        items = db.execute(select(CartItem).where(CartItem.cart_id == carts[0].id)).scalars().all()
        assert len(items) == 1 and items[0].quantity == 2
        v = view_cart(db, uid, now_utc=now)
        assert v.subtotal_paise == 30000 and v.total_paise == 30000 + DELIVERY_FEE_PAISE


def test_pg_concurrent_identical_mutation_id_executes_once(pg_session_factory):
    uid = _seed_catalog_and_user(pg_session_factory)
    now = _ist_to_utc(13, 0)
    barrier = threading.Barrier(2, timeout=10)

    def _worker():
        with pg_session_factory() as db:
            barrier.wait()
            return mutate_cart(
                db,
                uid,
                CartMutationRequest(
                    dish_id="D0001",
                    quantity=2,
                    mode="add",
                    mutation_id="same-mid",
                    expected_version=0,
                ),
                now_utc=now,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1, f2 = pool.submit(_worker), pool.submit(_worker)
        r1, r2 = f1.result(timeout=15), f2.result(timeout=15)

    assert {r1.idempotent_replay, r2.idempotent_replay} == {False, True}
    with pg_session_factory() as db:
        cart = db.execute(select(Cart).where(Cart.user_id == uid)).scalar_one()
        assert cart.version == 1
        item = db.execute(select(CartItem).where(CartItem.cart_id == cart.id)).scalar_one()
        assert item.quantity == 2
        muts = db.execute(select(CartMutation).where(CartMutation.cart_id == cart.id)).scalars().all()
        assert len(muts) == 1


def test_pg_concurrent_conflicting_mutation_id_returns_idempotency_conflict(pg_session_factory):
    uid = _seed_catalog_and_user(pg_session_factory)
    now = _ist_to_utc(13, 0)
    barrier = threading.Barrier(2, timeout=10)

    def _worker(qty: int):
        with pg_session_factory() as db:
            barrier.wait()
            return mutate_cart(
                db,
                uid,
                CartMutationRequest(dish_id="D0001", quantity=qty, mode="add", mutation_id="conflict-mid"),
                now_utc=now,
            )

    errors: list[CartServiceError] = []
    successes = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for fut in (pool.submit(_worker, 1), pool.submit(_worker, 3)):
            try:
                successes.append(fut.result(timeout=15))
            except CartServiceError as exc:
                errors.append(exc)

    assert len(successes) == 1
    assert len(errors) == 1 and errors[0].code == "IDEMPOTENCY_CONFLICT"


def test_pg_concurrent_expected_version_conflict_and_user_isolation(pg_session_factory):
    ua = _seed_catalog_and_user(pg_session_factory)
    ub = _seed_catalog_and_user(pg_session_factory)
    now = _ist_to_utc(13, 0)

    # Seed ua cart at version 1
    with pg_session_factory() as db:
        mutate_cart(
            db,
            ua,
            CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="seed-a", expected_version=0),
            now_utc=now,
        )

    barrier = threading.Barrier(3, timeout=10)

    def _worker_a(mid: str):
        with pg_session_factory() as db:
            barrier.wait()
            return mutate_cart(
                db,
                ua,
                CartMutationRequest(dish_id="D0001", quantity=1, mutation_id=mid, expected_version=1),
                now_utc=now,
            )

    def _worker_b():
        with pg_session_factory() as db:
            barrier.wait()
            return mutate_cart(
                db,
                ub,
                CartMutationRequest(dish_id="D0001", quantity=4, mutation_id="init-b", expected_version=0),
                now_utc=now,
            )

    a_ok, a_err = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        fa1, fa2, fb = pool.submit(_worker_a, "v-1"), pool.submit(_worker_a, "v-2"), pool.submit(_worker_b)
        for fut in (fa1, fa2):
            try:
                a_ok.append(fut.result(timeout=15))
            except CartServiceError as exc:
                a_err.append(exc)
        rb = fb.result(timeout=15)

    assert len(a_ok) == 1
    assert len(a_err) == 1 and a_err[0].code == "CART_VERSION_CONFLICT"
    assert rb.version == 1 and rb.items[0].quantity == 4

    with pg_session_factory() as db:
        va = view_cart(db, ua, now_utc=now)
        vb = view_cart(db, ub, now_utc=now)
        assert va.cart_id != vb.cart_id
        assert va.items[0].quantity == 2
        assert vb.items[0].quantity == 4
        # Clear ua while ub stays intact
        clear_cart(db, ua, CartClearRequest(mutation_id="clr-a", expected_version=2))
        assert view_cart(db, ua, now_utc=now).items == []
        assert view_cart(db, ub, now_utc=now).items[0].quantity == 4
