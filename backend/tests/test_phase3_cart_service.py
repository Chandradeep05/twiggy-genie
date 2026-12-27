"""Phase 3.3 unit tests for transactional CartService.

All tests in this module use mocked SQLAlchemy sessions / in-memory fakes and
do NOT prove real PostgreSQL row locking or barrier concurrency. Live PostgreSQL
integration/concurrency verification requires an isolated ``TEST_DATABASE_URL``
(DEC-07) and is explicitly marked SKIPPED when unconfigured.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.models import Cart, CartItem, CartMutation, Dish, Profile
from app.schemas.cart import CartClearRequest, CartMutationRequest
from app.services.cart_service import (
    DELIVERY_FEE_PAISE,
    CartServiceError,
    clear_cart,
    compute_mutation_fingerprint,
    mutate_cart,
    view_cart,
)


def _ist_to_utc(hour: int, minute: int) -> datetime:
    total = hour * 60 + minute - 330
    d_off, rem = divmod(total, 1440)
    uh, um = divmod(rem, 60)
    return datetime(2026, 12, 25 + d_off, uh, um, tzinfo=timezone.utc)


class _FakeResult:
    def __init__(self, *, rows=None, rowcount: int = 0):
        self._rows = list(rows or [])
        self.rowcount = rowcount

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None

    def scalar_one(self):
        assert len(self._rows) == 1
        return self._rows[0]

    def one_or_none(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _FakeCartDB:
    """Minimal single-user transactional fake strictly for unit testing CartService logic."""

    def __init__(
        self,
        *,
        restaurants: dict[str, SimpleNamespace] | None = None,
        dishes: dict[str, Dish] | None = None,
        profiles: dict[uuid.UUID, Profile] | None = None,
    ):
        self.restaurants = restaurants or {}
        self.dishes = dishes or {}
        self.profiles = profiles or {}
        self.carts: dict[uuid.UUID, Cart] = {}
        self.items: dict[uuid.UUID, CartItem] = {}
        self.mutations: dict[tuple[uuid.UUID, str], CartMutation] = {}
        self.commits = 0
        self.rollbacks = 0
        self._snapshot = None
        self.fail_next_commit_exc: Exception | None = None

    def _save_snapshot(self):
        self._snapshot = (
            {k: (v.id, v.user_id, v.restaurant_id, v.version) for k, v in self.carts.items()},
            {
                k: (v.id, v.cart_id, v.dish_id, v.quantity, v.unit_price_paise_at_add)
                for k, v in self.items.items()
            },
            dict(self.mutations),
        )

    def _restore_snapshot(self):
        if self._snapshot is None:
            return
        c_snap, i_snap, m_snap = self._snapshot
        self.carts = {
            k: Cart(id=v[0], user_id=v[1], restaurant_id=v[2], version=v[3])
            for k, v in c_snap.items()
        }
        self.items = {
            k: CartItem(
                id=v[0],
                cart_id=v[1],
                dish_id=v[2],
                quantity=v[3],
                unit_price_paise_at_add=v[4],
            )
            for k, v in i_snap.items()
        }
        self.mutations = dict(m_snap)

    def add(self, obj):
        if self._snapshot is None:
            self._save_snapshot()
        if isinstance(obj, CartItem):
            self.items[obj.id] = obj
        elif isinstance(obj, CartMutation):
            key = (obj.cart_id, obj.mutation_id)
            if key in self.mutations:
                raise IntegrityError("stmt", {}, Exception("duplicate key"))
            self.mutations[key] = obj

    def delete(self, obj):
        if self._snapshot is None:
            self._save_snapshot()
        if isinstance(obj, CartItem):
            self.items.pop(obj.id, None)

    def flush(self):
        pass

    def commit(self):
        if self.fail_next_commit_exc is not None:
            exc = self.fail_next_commit_exc
            self.fail_next_commit_exc = None
            raise exc
        self.commits += 1
        self._snapshot = None

    def rollback(self):
        self.rollbacks += 1
        self._restore_snapshot()
        self._snapshot = None

    def get(self, model, pk):
        if model is Dish:
            return self.dishes.get(pk)
        if model is Profile:
            return self.profiles.get(pk)
        return None

    def execute(self, stmt):
        sql = str(stmt)
        if sql.startswith("UPDATE order_preview_sessions") or sql.startswith("UPDATE confirmations"):
            return _FakeResult(rowcount=0)
        params = stmt.compile().params
        if "INSERT INTO carts" in sql:
            if self._snapshot is None:
                self._save_snapshot()
            uid = params["user_id"]
            if uid in self.carts:
                return _FakeResult(rows=[], rowcount=0)
            self.carts[uid] = Cart(
                id=params["id"],
                user_id=uid,
                restaurant_id=params.get("restaurant_id"),
                version=params.get("version", 1),
            )
            return _FakeResult(rows=[params["id"]], rowcount=1)
        if "FROM carts" in sql:
            uid = params["user_id_1"]
            c = self.carts.get(uid)
            return _FakeResult(rows=[c] if c else [])
        if "FROM cart_items" in sql:
            cid = params["cart_id_1"]
            found = sorted(
                (i for i in self.items.values() if i.cart_id == cid),
                key=lambda x: x.dish_id,
            )
            return _FakeResult(rows=found)
        if "FROM cart_mutations" in sql:
            cid = params["cart_id_1"]
            mid = params.get("mutation_id_1")
            if mid is None:
                found = [m.id for (mcid, _), m in self.mutations.items() if mcid == cid][:1]
                return _FakeResult(rows=found)
            m = self.mutations.get((cid, mid))
            return _FakeResult(rows=[m] if m else [])
        if "FROM restaurants" in sql:
            rid = params["id_1"]
            r = self.restaurants.get(rid)
            return _FakeResult(rows=[r] if r else [])
        if "FROM dishes" in sql:
            flat_ids: set[str] = set()
            for val in params.values():
                if isinstance(val, (list, tuple, set)):
                    flat_ids.update(val)
                elif isinstance(val, str):
                    flat_ids.add(val)
            matched = [d for did, d in self.dishes.items() if did in flat_ids]
            return _FakeResult(rows=matched)
        raise AssertionError(f"Unhandled SQL in fake DB: {sql} / {params}")


def _make_rest(rid: str = "R001", *, is_open: bool = True):
    return SimpleNamespace(
        id=rid,
        name=f"Rest {rid}",
        city="Bengaluru",
        cuisine="North Indian",
        lat=12.9716,
        lng=77.5946,
        open_hours="10:00-23:00",
        timezone="Asia/Kolkata",
        opens_at_minute=600,
        closes_at_minute=1380,
        is_open=is_open,
    )


def _make_dish(
    did: str = "D0001",
    rid: str = "R001",
    *,
    name: str = "Rava Upma",
    price_paise: int = 15000,
    veg_type: str = "veg",
    jain_friendly: bool = False,
    allergens: list[str] | None = None,
    verified_complete: bool = False,
    is_available: bool = True,
) -> Dish:
    return Dish(
        id=did,
        restaurant_id=rid,
        name=name,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        spice_level=2,
        allergens=[] if allergens is None else list(allergens),
        allergens_verified_complete=verified_complete,
        source_price_rupees=price_paise // 100,
        price_paise=price_paise,
        prep_minutes=15,
        rating=4.4,
        is_available=is_available,
    )


# ---------------------------------------------------------------------------
# 1. Core cart, version, duplicate-name, and restaurant-isolation tests
# ---------------------------------------------------------------------------


def test_view_cart_empty_returns_virtual_version_zero_without_creating_row():
    uid = uuid.uuid4()
    db = _FakeCartDB()
    resp = view_cart(db, uid)  # type: ignore[arg-type]
    assert resp.cart_id is None
    assert resp.version == 0
    assert resp.items == []
    assert resp.total_paise == 0
    assert resp.delivery_fee_paise == 0
    assert uid not in db.carts


def test_add_set_remove_duplicates_and_versioning():
    uid = uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={
            "D0003": _make_dish("D0003", "R001", name="Rava Upma", price_paise=15000),
            "D0004": _make_dish("D0004", "R001", name="Rava Upma", price_paise=17000),
        },
    )
    now = _ist_to_utc(13, 0)

    # First mutation with virtual expected_version=0 -> creates persisted cart at version 1
    r1 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0003", quantity=2, mode="add", mutation_id="m-1", expected_version=0),
        now_utc=now,
    )
    assert r1.version == 1
    assert r1.subtotal_paise == 30000
    assert r1.delivery_fee_paise == DELIVERY_FEE_PAISE
    assert r1.total_paise == 33000

    # Add duplicate-name dish with distinct dish_id -> version 2
    r2 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0004", quantity=1, mode="add", mutation_id="m-2", expected_version=1),
        now_utc=now,
    )
    assert r2.version == 2
    assert {i.dish_id for i in r2.items} == {"D0003", "D0004"}
    assert r2.subtotal_paise == 47000

    # No-op set same quantity -> version stays 2
    r3 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0004", quantity=1, mode="set", mutation_id="m-3", expected_version=2),
        now_utc=now,
    )
    assert r3.version == 2

    # Remove D0003 with set 0 -> version 3
    r4 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0003", quantity=0, mode="set", mutation_id="m-4", expected_version=2),
        now_utc=now,
    )
    assert r4.version == 3
    assert [i.dish_id for i in r4.items] == ["D0004"]


def test_different_restaurant_rejected_and_cart_preserved():
    uid = uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001"), "R002": _make_rest("R002")},
        dishes={
            "D0001": _make_dish("D0001", "R001"),
            "D0002": _make_dish("D0002", "R002"),
        },
    )
    now = _ist_to_utc(13, 0)
    mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-1"),
        now_utc=now,
    )
    with pytest.raises(CartServiceError) as exc:
        mutate_cart(
            db,  # type: ignore[arg-type]
            uid,
            CartMutationRequest(dish_id="D0002", quantity=1, mutation_id="m-2"),
            now_utc=now,
        )
    assert exc.value.code == "DIFFERENT_RESTAURANT"
    assert exc.value.http_status == 409
    assert db.carts[uid].restaurant_id == "R001"
    assert db.carts[uid].version == 1


# ---------------------------------------------------------------------------
# 2. Quantity limits, versioning, and idempotency ordering tests
# ---------------------------------------------------------------------------


def test_quantity_limit_enforced_for_cumulative_add():
    uid = uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001")},
    )
    now = _ist_to_utc(13, 0)
    mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=49, mutation_id="m-1"),
        now_utc=now,
    )
    r_ok = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-2"),
        now_utc=now,
    )
    assert r_ok.items[0].quantity == 50

    with pytest.raises(CartServiceError) as exc:
        mutate_cart(
            db,  # type: ignore[arg-type]
            uid,
            CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-3"),
            now_utc=now,
        )
    assert exc.value.code == "QUANTITY_LIMIT_EXCEEDED"
    assert db.carts[uid].version == 2


def test_idempotency_replay_before_expected_version_and_conflict():
    uid = uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001")},
    )
    now = _ist_to_utc(13, 0)

    r1 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-1", expected_version=0),
        now_utc=now,
    )
    # Advance cart to version 2
    mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-2", expected_version=1),
        now_utc=now,
    )
    # Retry m-1 with original expected_version=0 MUST replay r1 (NOT CART_VERSION_CONFLICT!)
    replay = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-1", expected_version=0),
        now_utc=now,
    )
    assert replay.idempotent_replay is True
    assert replay.version == 1
    assert replay.items[0].quantity == 1
    assert db.carts[uid].version == 2
    assert r1.total_paise == replay.total_paise

    # Reusing m-1 with different payload raises IDEMPOTENCY_CONFLICT
    with pytest.raises(CartServiceError) as exc:
        mutate_cart(
            db,  # type: ignore[arg-type]
            uid,
            CartMutationRequest(dish_id="D0001", quantity=3, mutation_id="m-1", expected_version=0),
            now_utc=now,
        )
    assert exc.value.code == "IDEMPOTENCY_CONFLICT"


def test_version_conflict_rolls_back_and_does_not_persist_cart():
    uid = uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001")},
    )
    with pytest.raises(CartServiceError) as exc:
        mutate_cart(
            db,  # type: ignore[arg-type]
            uid,
            CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-1", expected_version=5),
            now_utc=_ist_to_utc(13, 0),
        )
    assert exc.value.code == "CART_VERSION_CONFLICT"
    assert uid not in db.carts


def test_fingerprint_determinism():
    a = compute_mutation_fingerprint(
        operation="mutate_cart", expected_version=0, dish_id="D0001", quantity=2, mode="add"
    )
    b = compute_mutation_fingerprint(
        operation="mutate_cart", expected_version=0, dish_id="D0001", quantity=2, mode="add"
    )
    c = compute_mutation_fingerprint(
        operation="mutate_cart", expected_version=0, dish_id="D0001", quantity=3, mode="add"
    )
    assert len(a) == 64 and a == b and a != c


# ---------------------------------------------------------------------------
# 3. Price drift, safety, stale removal, clear_cart, and isolation tests
# ---------------------------------------------------------------------------


def test_price_drift_uses_live_price_and_preserves_snapshot():
    uid = uuid.uuid4()
    dish = _make_dish("D0001", "R001", price_paise=15000)
    db = _FakeCartDB(restaurants={"R001": _make_rest("R001")}, dishes={"D0001": dish})
    now = _ist_to_utc(13, 0)

    mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=2, mutation_id="m-1"),
        now_utc=now,
    )
    # Menu price increases after add
    dish.price_paise = 20000
    viewed = view_cart(db, uid, now_utc=now)  # type: ignore[arg-type]
    assert viewed.items[0].unit_price_paise == 20000
    assert viewed.items[0].unit_price_paise_at_add == 15000
    assert viewed.items[0].price_changed is True
    assert viewed.subtotal_paise == 40000
    assert viewed.total_paise == 43000
    assert "PRICE_CHANGED" in viewed.stale_reasons

    # Mutating existing dish quantity preserves original snapshot (never silently approves new price)
    updated = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=3, mode="set", mutation_id="m-2"),
        now_utc=now,
    )
    assert updated.items[0].unit_price_paise == 20000
    assert updated.items[0].unit_price_paise_at_add == 15000
    assert updated.items[0].price_changed is True
    assert updated.subtotal_paise == 60000
    assert updated.total_paise == 63000


def test_safety_rejections_and_stale_item_removal_allowed():
    uid = uuid.uuid4()
    profile = Profile(user_id=uid, diet="veg", allergens=["peanut"])
    rest = _make_rest("R001", is_open=True)
    db = _FakeCartDB(
        restaurants={"R001": rest},
        dishes={
            "D_NONVEG": _make_dish("D_NONVEG", "R001", veg_type="nonveg"),
            "D_UNVERIFIED": _make_dish("D_UNVERIFIED", "R001", allergens=["dairy"], verified_complete=False),
            "D_CONFLICT": _make_dish("D_CONFLICT", "R001", allergens=["peanut"], verified_complete=True),
            "D_OK": _make_dish("D_OK", "R001", allergens=["dairy"], verified_complete=True),
        },
        profiles={uid: profile},
    )
    now = _ist_to_utc(13, 0)

    with pytest.raises(CartServiceError) as e1:
        mutate_cart(db, uid, CartMutationRequest(dish_id="D_NONVEG", quantity=1, mutation_id="s-1"), now_utc=now)  # type: ignore[arg-type]
    assert e1.value.code == "DIETARY_CONFLICT"

    with pytest.raises(CartServiceError) as e2:
        mutate_cart(db, uid, CartMutationRequest(dish_id="D_UNVERIFIED", quantity=1, mutation_id="s-2"), now_utc=now)  # type: ignore[arg-type]
    assert e2.value.code == "UNKNOWN_ALLERGEN_COVERAGE"

    with pytest.raises(CartServiceError) as e3:
        mutate_cart(db, uid, CartMutationRequest(dish_id="D_CONFLICT", quantity=1, mutation_id="s-3"), now_utc=now)  # type: ignore[arg-type]
    assert e3.value.code == "ALLERGEN_CONFLICT"

    # Valid dish added, then restaurant closes -> removal still succeeds!
    mutate_cart(db, uid, CartMutationRequest(dish_id="D_OK", quantity=1, mutation_id="s-4"), now_utc=now)  # type: ignore[arg-type]
    rest.is_open = False
    stale = view_cart(db, uid, now_utc=now)  # type: ignore[arg-type]
    assert stale.has_stale_items is True
    assert "RESTAURANT_CLOSED" in stale.stale_reasons

    removed = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D_OK", quantity=0, mode="set", mutation_id="s-5"),
        now_utc=now,
    )
    assert removed.items == []
    assert removed.restaurant_id is None


def test_clear_cart_idempotent_and_noop_when_empty():
    uid = uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001")},
    )
    now = _ist_to_utc(13, 0)
    mutate_cart(db, uid, CartMutationRequest(dish_id="D0001", quantity=2, mutation_id="m-1"), now_utc=now)  # type: ignore[arg-type]

    c1 = clear_cart(db, uid, CartClearRequest(mutation_id="clr-1", expected_version=1))  # type: ignore[arg-type]
    assert c1.version == 2
    assert c1.items == []
    assert c1.restaurant_id is None

    # Replay returns original cleared result
    c1_replay = clear_cart(db, uid, CartClearRequest(mutation_id="clr-1", expected_version=1))  # type: ignore[arg-type]
    assert c1_replay.idempotent_replay is True
    assert c1_replay.version == 2

    # Clearing already-empty cart with new mutation_id is a no-op (version unchanged)
    c2 = clear_cart(db, uid, CartClearRequest(mutation_id="clr-2", expected_version=2))  # type: ignore[arg-type]
    assert c2.version == 2
    assert c2.items == []


def test_user_isolation():
    ua, ub = uuid.uuid4(), uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001")},
    )
    mutate_cart(db, ua, CartMutationRequest(dish_id="D0001", quantity=2, mutation_id="m-1"), now_utc=_ist_to_utc(13, 0))  # type: ignore[arg-type]
    vb = view_cart(db, ub)  # type: ignore[arg-type]
    assert vb.cart_id is None and vb.version == 0 and vb.items == []


@pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"),
    reason="BLOCKED: isolated TEST_DATABASE_URL not configured (real PG concurrency tests not run).",
)
def test_real_postgresql_cart_concurrency_placeholder():
    """Real PG barrier race: concurrent clear_cart vs mutate_cart serializes cleanly (DEC-07)."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from tests.test_phase3_pg_integration import (
        _assert_isolated_test_database,
        _get_test_db_url,
        _run_alembic,
        _seed_catalog_and_user,
    )

    url = _get_test_db_url()
    assert url is not None
    _assert_isolated_test_database(url)
    _run_alembic("head", "upgrade", url)

    engine = create_engine(url, pool_pre_ping=True, pool_size=5, connect_args={"prepare_threshold": None})
    try:
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE cart_mutations, cart_items, carts, api_tokens, profiles, users, dishes, restaurants CASCADE"
                )
            )
        uid = _seed_catalog_and_user(factory)
        now = _ist_to_utc(13, 0)
        with factory() as db:
            mutate_cart(
                db,
                uid,
                CartMutationRequest(dish_id="D0001", quantity=2, mutation_id="pre-clear", expected_version=0),
                now_utc=now,
            )

        barrier = threading.Barrier(2, timeout=10)

        def _do_clear():
            with factory() as db:
                barrier.wait()
                return clear_cart(db, uid, CartClearRequest(mutation_id="race-clr"))

        def _do_add():
            with factory() as db:
                barrier.wait()
                return mutate_cart(
                    db,
                    uid,
                    CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="race-add"),
                    now_utc=now,
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_clr, f_add = pool.submit(_do_clear), pool.submit(_do_add)
            f_clr.result(timeout=15)
            f_add.result(timeout=15)

        with factory() as db:
            final_view = view_cart(db, uid, now_utc=now)
            assert final_view.version == 3
            assert final_view.items == [] or final_view.items[0].quantity == 1
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# 4. Phase 3.3.1 Remediation tests (F-01 IntegrityError classification & F-02)
# ---------------------------------------------------------------------------


def _pg_integrity_error(*, sqlstate: str | None, constraint_name: str | None, message: str = "db error") -> IntegrityError:
    """Build an IntegrityError mimicking psycopg v3 structured diagnostics."""
    diag = SimpleNamespace(constraint_name=constraint_name) if constraint_name is not None else None
    orig = SimpleNamespace(sqlstate=sqlstate, diag=diag)
    orig.__str__ = lambda self=None: message  # type: ignore[method-assign]
    return IntegrityError("INSERT ...", {}, Exception(message)) if sqlstate is None and constraint_name is None else IntegrityError("INSERT ...", {}, orig)  # type: ignore[arg-type]


def test_f01_mutation_unique_collision_replays_identical_and_conflicts_different():
    uid = uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001")},
    )
    now = _ist_to_utc(13, 0)
    req_same = CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="race-1", expected_version=0)
    r1 = mutate_cart(db, uid, req_same, now_utc=now)  # type: ignore[arg-type]
    cart_id = db.carts[uid].id

    # Simulate commit-time unique violation on uq_cart_mutations_cart_mutation
    # by injecting error on a fresh mutation_id where a winning row already exists.
    req_race = CartMutationRequest(dish_id="D0001", quantity=2, mutation_id="race-2", expected_version=1)
    fp_race = compute_mutation_fingerprint(
        operation="mutate_cart",
        expected_version=1,
        dish_id="D0001",
        quantity=2,
        mode="add",
    )
    winner_payload = r1.model_copy(update={"version": 2}).model_dump(mode="json")
    # Pre-seed winning row *only* when rollback runs via subclass hook:
    class _RaceDB(_FakeCartDB):
        def rollback(self):
            super().rollback()
            self.mutations[(cart_id, "race-2")] = CartMutation(
                id=uuid.uuid4(),
                cart_id=cart_id,
                mutation_id="race-2",
                request_fingerprint=fp_race,
                resulting_version=2,
                response_payload=winner_payload,
            )

    rdb = _RaceDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001")},
    )
    rdb.carts = dict(db.carts)
    rdb.items = dict(db.items)
    rdb.mutations = dict(db.mutations)
    rdb.fail_next_commit_exc = _pg_integrity_error(
        sqlstate="23505", constraint_name="uq_cart_mutations_cart_mutation"
    )
    replayed = mutate_cart(rdb, uid, req_race, now_utc=now)  # type: ignore[arg-type]
    assert replayed.idempotent_replay is True
    assert replayed.version == 2
    assert rdb.rollbacks == 1

    # Different fingerprint on the same winning mutation_id raises IDEMPOTENCY_CONFLICT
    rdb.fail_next_commit_exc = _pg_integrity_error(
        sqlstate="23505", constraint_name="uq_cart_mutations_cart_mutation"
    )
    req_diff = CartMutationRequest(dish_id="D0001", quantity=5, mutation_id="race-2", expected_version=1)
    with pytest.raises(CartServiceError) as exc:
        mutate_cart(rdb, uid, req_diff, now_utc=now)  # type: ignore[arg-type]
    assert exc.value.code == "IDEMPOTENCY_CONFLICT"


@pytest.mark.parametrize(
    ("sqlstate", "constraint_name"),
    [
        ("23514", "ck_cart_items_quantity_range"),
        ("23503", "cart_items_dish_id_fkey"),
        ("23505", "uq_carts_user_id"),
        (None, None),
    ],
)
def test_f01_unrelated_integrity_errors_propagate_without_idempotency_conflict(sqlstate, constraint_name):
    uid = uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001")},
    )
    db.fail_next_commit_exc = _pg_integrity_error(sqlstate=sqlstate, constraint_name=constraint_name)
    with pytest.raises(IntegrityError):
        mutate_cart(
            db,  # type: ignore[arg-type]
            uid,
            CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-err"),
            now_utc=_ist_to_utc(13, 0),
        )
    assert db.rollbacks >= 1
    assert uid not in db.carts
    assert len(db.items) == 0
    assert len(db.mutations) == 0


def test_f02_first_time_noop_initializes_persisted_empty_cart_at_version_one():
    uid = uuid.uuid4()
    db = _FakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001")},
    )
    now = _ist_to_utc(13, 0)

    # Read before any mutation -> virtual version 0, no cart row
    assert view_cart(db, uid, now_utc=now).version == 0  # type: ignore[arg-type]
    assert uid not in db.carts

    # First-time no-op set quantity=0 -> persists empty cart at version 1 + ledger entry
    r1 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=0, mode="set", mutation_id="noop-1", expected_version=0),
        now_utc=now,
    )
    assert r1.cart_id is not None
    assert r1.version == 1
    assert r1.items == []
    assert uid in db.carts
    assert len(db.mutations) == 1

    # GET after first no-op returns persisted version 1
    assert view_cart(db, uid, now_utc=now).version == 1  # type: ignore[arg-type]

    # Replay of first no-op returns stored snapshot with idempotent_replay=True
    r1_replay = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=0, mode="set", mutation_id="noop-1", expected_version=0),
        now_utc=now,
    )
    assert r1_replay.idempotent_replay is True
    assert r1_replay.version == 1

    # Subsequent no-op clear_cart keeps version at 1
    r2 = clear_cart(db, uid, CartClearRequest(mutation_id="noop-clr-1", expected_version=1))  # type: ignore[arg-type]
    assert r2.version == 1
    assert r2.items == []


def test_f02_first_time_clear_cart_initializes_persisted_empty_cart_at_version_one():
    uid = uuid.uuid4()
    db = _FakeCartDB()
    r1 = clear_cart(db, uid, CartClearRequest(mutation_id="clr-init", expected_version=0))  # type: ignore[arg-type]
    assert r1.cart_id is not None
    assert r1.version == 1
    assert r1.items == []
    assert uid in db.carts
    assert len(db.mutations) == 1
    r1_replay = clear_cart(db, uid, CartClearRequest(mutation_id="clr-init", expected_version=0))  # type: ignore[arg-type]
    assert r1_replay.idempotent_replay is True
    assert r1_replay.version == 1


# ---------------------------------------------------------------------------
# 6. Package C1: Canonical safety fingerprint, persistence ordering & replay
# ---------------------------------------------------------------------------


class _SafetyFakeCartDB(_FakeCartDB):
    """_FakeCartDB extension preserving active_diet and active_allergens across snapshots."""

    def _save_snapshot(self):
        self._snapshot = (
            {
                k: (
                    v.id,
                    v.user_id,
                    v.restaurant_id,
                    v.version,
                    v.active_diet,
                    list(v.active_allergens or []),
                )
                for k, v in self.carts.items()
            },
            {
                k: (v.id, v.cart_id, v.dish_id, v.quantity, v.unit_price_paise_at_add)
                for k, v in self.items.items()
            },
            dict(self.mutations),
        )

    def _restore_snapshot(self):
        if self._snapshot is None:
            return
        c_snap, i_snap, m_snap = self._snapshot
        self.carts = {
            k: Cart(
                id=v[0],
                user_id=v[1],
                restaurant_id=v[2],
                version=v[3],
                active_diet=v[4],
                active_allergens=list(v[5]),
            )
            for k, v in c_snap.items()
        }
        self.items = {
            k: CartItem(
                id=v[0],
                cart_id=v[1],
                dish_id=v[2],
                quantity=v[3],
                unit_price_paise_at_add=v[4],
            )
            for k, v in i_snap.items()
        }
        self.mutations = dict(m_snap)


def test_c1_fingerprint_normalizes_and_sorts_safety_constraints():
    fp_none = compute_mutation_fingerprint(
        operation="mutate_cart", expected_version=0, dish_id="D1", quantity=1, mode="add", diet=None, allergens=None
    )
    fp_empty = compute_mutation_fingerprint(
        operation="mutate_cart", expected_version=0, dish_id="D1", quantity=1, mode="add", diet=None, allergens=[]
    )
    assert fp_none == fp_empty

    fp_a = compute_mutation_fingerprint(
        operation="mutate_cart",
        expected_version=0,
        dish_id="D1",
        quantity=1,
        mode="add",
        diet="VEG",
        allergens=["Peanut", " dairy ", "peanuts", "MILK"],
    )
    fp_b = compute_mutation_fingerprint(
        operation="mutate_cart",
        expected_version=0,
        dish_id="D1",
        quantity=1,
        mode="add",
        diet="veg",
        allergens=["dairy", "peanut"],
    )
    assert fp_a == fp_b

    # Unsupported allergens remain distinct and sorted
    fp_u1 = compute_mutation_fingerprint(
        operation="mutate_cart", expected_version=0, dish_id="D1", quantity=1, mode="add", allergens=["sesame", " Kiwi "]
    )
    fp_u2 = compute_mutation_fingerprint(
        operation="mutate_cart", expected_version=0, dish_id="D1", quantity=1, mode="add", allergens=["kiwi", "sesame"]
    )
    assert fp_u1 == fp_u2
    assert fp_u1 != fp_none

    # Stricter diet changes fingerprint
    fp_jain = compute_mutation_fingerprint(
        operation="mutate_cart", expected_version=0, dish_id="D1", quantity=1, mode="add", diet="jain", allergens=["dairy", "peanut"]
    )
    assert fp_jain != fp_a

    # clear_cart fingerprint remains independent
    assert (
        compute_mutation_fingerprint(operation="clear_cart", expected_version=1)
        != compute_mutation_fingerprint(operation="mutate_cart", expected_version=1, dish_id="D1", quantity=1, mode="set")
    )


def test_c1_reordered_normalized_allergens_replay_idempotently():
    uid = uuid.uuid4()
    db = _SafetyFakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001", allergens=["soy"], verified_complete=True)},
    )
    now = _ist_to_utc(13, 0)

    r1 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(
            dish_id="D0001",
            quantity=1,
            mutation_id="c1-eq",
            expected_version=0,
            diet="veg",
            allergens=["Peanut", " dairy ", "peanuts"],
        ),
        now_utc=now,
    )
    assert r1.version == 1
    assert r1.idempotent_replay is False

    r2 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(
            dish_id="D0001",
            quantity=1,
            mutation_id="c1-eq",
            expected_version=0,
            diet="veg",
            allergens=["dairy", "PEANUT"],
        ),
        now_utc=now,
    )
    assert r2.idempotent_replay is True
    assert r2.version == 1
    assert r2.items[0].quantity == 1
    assert r2.active_diet == "veg"
    assert set(r2.active_allergens) == {"peanut", "dairy"}


def test_c1_same_mutation_id_with_new_allergen_or_stricter_diet_conflicts_and_persists():
    uid = uuid.uuid4()
    db = _SafetyFakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D_PEANUT": _make_dish("D_PEANUT", "R001", allergens=["peanut"], verified_complete=True)},
    )
    now = _ist_to_utc(13, 0)

    r1 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D_PEANUT", quantity=1, mutation_id="c1-tight", expected_version=0),
        now_utc=now,
    )
    assert r1.version == 1
    assert r1.has_stale_items is False

    # Retry with same mutation_id + newly added peanut allergy -> 409 IDEMPOTENCY_CONFLICT AND persisted!
    with pytest.raises(CartServiceError) as exc_al:
        mutate_cart(
            db,  # type: ignore[arg-type]
            uid,
            CartMutationRequest(
                dish_id="D_PEANUT",
                quantity=1,
                mutation_id="c1-tight",
                expected_version=0,
                allergens=["peanut"],
            ),
            now_utc=now,
        )
    assert exc_al.value.code == "IDEMPOTENCY_CONFLICT"
    assert exc_al.value.http_status == 409
    assert db.carts[uid].version == 1  # version NOT bumped by safety-only persist
    assert "peanut" in db.carts[uid].active_allergens

    # Retry with same mutation_id + stricter diet="jain" -> 409 IDEMPOTENCY_CONFLICT AND persisted!
    with pytest.raises(CartServiceError) as exc_d:
        mutate_cart(
            db,  # type: ignore[arg-type]
            uid,
            CartMutationRequest(
                dish_id="D_PEANUT",
                quantity=1,
                mutation_id="c1-tight",
                expected_version=0,
                diet="jain",
            ),
            now_utc=now,
        )
    assert exc_d.value.code == "IDEMPOTENCY_CONFLICT"
    assert db.carts[uid].active_diet == "jain"
    assert "peanut" in db.carts[uid].active_allergens
    assert db.carts[uid].version == 1


def test_c1_stale_expected_version_still_persists_new_safety_constraint():
    uid = uuid.uuid4()
    db = _SafetyFakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D0001": _make_dish("D0001", "R001", allergens=["soy"], verified_complete=True)},
    )
    now = _ist_to_utc(13, 0)

    r1 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="c1-v1", expected_version=0),
        now_utc=now,
    )
    assert r1.version == 1

    with pytest.raises(CartServiceError) as exc:
        mutate_cart(
            db,  # type: ignore[arg-type]
            uid,
            CartMutationRequest(
                dish_id="D0001",
                quantity=1,
                mutation_id="c1-stale-v0",
                expected_version=0,
                diet="jain",
                allergens=["sesame"],
            ),
            now_utc=now,
        )
    assert exc.value.code == "CART_VERSION_CONFLICT"
    assert db.carts[uid].version == 1
    assert db.carts[uid].active_diet == "jain"
    assert "sesame" in db.carts[uid].active_allergens
    # No phantom CartMutation row created for the rejected mutation
    assert (db.carts[uid].id, "c1-stale-v0") not in db.mutations


def test_c1_replay_after_external_safety_tightening_reflects_live_state_without_mutating_history():
    from app.services.cart_service import record_session_safety_constraints

    uid = uuid.uuid4()
    db = _SafetyFakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D_PEANUT": _make_dish("D_PEANUT", "R001", veg_type="veg", jain_friendly=False, allergens=["peanut"], verified_complete=True)},
    )
    now = _ist_to_utc(13, 0)

    r1 = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D_PEANUT", quantity=1, mutation_id="c1-hist", expected_version=0),
        now_utc=now,
    )
    assert r1.has_stale_items is False
    assert r1.active_allergens == []

    # External safety tightening (e.g. chat message) records jain + peanut allergy
    record_session_safety_constraints(db, uid, diet="jain", allergens=["peanut"])  # type: ignore[arg-type]
    assert db.carts[uid].version == 1

    # Replaying the exact original mutation_id MUST reflect live stale/unsafe state
    replayed = mutate_cart(
        db,  # type: ignore[arg-type]
        uid,
        CartMutationRequest(dish_id="D_PEANUT", quantity=1, mutation_id="c1-hist", expected_version=0),
        now_utc=now,
    )
    assert replayed.idempotent_replay is True
    assert replayed.active_diet == "jain"
    assert "peanut" in replayed.active_allergens
    assert replayed.has_stale_items is True
    assert "DIETARY_CONFLICT" in replayed.stale_reasons
    assert "ALLERGEN_CONFLICT" in replayed.stale_reasons
    assert replayed.items[0].safety_status == "DIETARY_CONFLICT"
    assert "ALLERGEN_CONFLICT" in replayed.items[0].stale_reasons

    # Original stored historical CartMutation.response_payload was NOT rewritten
    stored = db.mutations[(db.carts[uid].id, "c1-hist")].response_payload
    assert stored["active_diet"] is None
    assert stored["active_allergens"] == []
    assert stored["has_stale_items"] is False


def test_c1_cross_user_isolation_and_rejected_safety_mutation_preserves_constraint():
    u1, u2 = uuid.uuid4(), uuid.uuid4()
    db = _SafetyFakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D_PEANUT": _make_dish("D_PEANUT", "R001", allergens=["peanut"], verified_complete=True)},
    )
    now = _ist_to_utc(13, 0)

    # Rejected safety mutation persists peanut for u1 only, creates no CartMutation
    with pytest.raises(CartServiceError) as exc:
        mutate_cart(
            db,  # type: ignore[arg-type]
            u1,
            CartMutationRequest(
                dish_id="D_PEANUT",
                quantity=1,
                mutation_id="shared-mid",
                expected_version=0,
                allergens=["peanut"],
            ),
            now_utc=now,
        )
    assert exc.value.code == "ALLERGEN_CONFLICT"
    assert "peanut" in db.carts[u1].active_allergens
    assert (db.carts[u1].id, "shared-mid") not in db.mutations

    # u2 can use the exact same mutation_id completely unaffected by u1's allergy
    r_u2 = mutate_cart(
        db,  # type: ignore[arg-type]
        u2,
        CartMutationRequest(
            dish_id="D_PEANUT",
            quantity=1,
            mutation_id="shared-mid",
            expected_version=0,
        ),
        now_utc=now,
    )
    assert r_u2.version == 1
    assert r_u2.has_stale_items is False
    assert r_u2.active_allergens == []

    # Same mutation_id on u2 with different dish_id/quantity still triggers IDEMPOTENCY_CONFLICT
    with pytest.raises(CartServiceError) as exc_diff:
        mutate_cart(
            db,  # type: ignore[arg-type]
            u2,
            CartMutationRequest(
                dish_id="D_PEANUT",
                quantity=2,
                mutation_id="shared-mid",
                expected_version=0,
            ),
            now_utc=now,
        )
    assert exc_diff.value.code == "IDEMPOTENCY_CONFLICT"

    # Discovery call never bumps version
    assert view_cart(db, u1, now_utc=now).version == 0  # type: ignore[arg-type]
    assert view_cart(db, u2, now_utc=now).version == 1  # type: ignore[arg-type]


def test_c1_rest_mcp_and_genie_share_conflict_and_persistence_semantics():
    from unittest.mock import patch

    from app.ai.tool_registry import execute_genie_tool
    from app.api import routes_cart
    from app.auth.dependencies import AuthenticatedUser

    uid = uuid.uuid4()
    db = _SafetyFakeCartDB(
        restaurants={"R001": _make_rest("R001")},
        dishes={"D_PEANUT": _make_dish("D_PEANUT", "R001", allergens=["peanut"], verified_complete=True)},
    )

    # REST adds D_PEANUT with mutation_id="chan-1"
    with patch("app.services.cart_service.is_restaurant_open_at", return_value=True):
        r_rest = routes_cart.update_cart_item(
            CartMutationRequest(dish_id="D_PEANUT", quantity=1, mutation_id="chan-1", expected_version=0),
            user=AuthenticatedUser(uid, "supabase_jwt", is_eval=False),
            db=db,  # type: ignore[arg-type]
        )
        assert r_rest.version == 1

        # REST retry with same mutation_id + new peanut allergy raises HTTP 409 AND persists allergy
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_http:
            routes_cart.update_cart_item(
                CartMutationRequest(
                    dish_id="D_PEANUT",
                    quantity=1,
                    mutation_id="chan-1",
                    expected_version=0,
                    allergens=["peanut"],
                ),
                user=AuthenticatedUser(uid, "supabase_jwt", is_eval=False),
                db=db,  # type: ignore[arg-type]
            )
        assert exc_http.value.status_code == 409
        assert exc_http.value.detail["code"] == "IDEMPOTENCY_CONFLICT"
        assert "peanut" in db.carts[uid].active_allergens

        # Genie add_to_cart with same user is blocked by the persisted peanut allergy
        g_res = execute_genie_tool(
            db,  # type: ignore[arg-type]
            user_id=uid,
            conversation_id=uuid.uuid4(),
            turn_id=uuid.uuid4(),
            tool_call_index=0,
            tool_call_id="tc_c1",
            tool_name="add_to_cart",
            arguments={"dish_id": "D_PEANUT", "quantity": 1},
        )
        assert g_res.is_error is True
        assert g_res.error_code == "ALLERGEN_CONFLICT"
