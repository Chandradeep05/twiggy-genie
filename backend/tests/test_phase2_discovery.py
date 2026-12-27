"""Phase 2 verification tests: ETA, IST opening hours, discovery, menu, and safety.

Includes:
1. Deterministic unit tests for DEC-03 (ETA), DEC-04 (IST opening hours),
   DEC-05 (fail-closed allergen safety), LIKE escaping, pagination, and prompt-
   injection exclusion from DTOs.
2. Authenticated FastAPI REST endpoint tests using TestClient + dependency overrides.
3. Read-only real PostgreSQL verification tests against the seeded Supabase dev DB
   (skipped only if DATABASE_URL is unavailable; zero writes performed).
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.config import get_settings
from app.db.models import Dish, Restaurant
from app.db.session import get_db, get_engine, get_session_factory
from app.main import create_app
from app.schemas.catalog import (
    DishDiscoveryItem,
    DishSearchResponse,
    MenuResponse,
    RestaurantDiscoveryItem,
    RestaurantDiscoveryResponse,
)
from app.services.catalog_service import (
    CatalogNotFoundError,
    DishSearchQuery,
    RestaurantSearchQuery,
    _escape_like,
    _pagination,
    get_restaurant_menu,
    resolve_safety_context,
    search_dishes,
    search_restaurants,
)
from app.services.eta_service import (
    CITY_FALLBACK_TRAVEL_MINUTES,
    MIN_TRAVEL_MINUTES,
    calculate_eta,
    haversine_km,
    is_restaurant_open_at,
)


def _ist_to_utc(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    """Convert an IST wall-clock time (UTC+05:30) to a timezone-aware UTC datetime."""
    total_minutes = hour * 60 + minute - 330
    day_offset, rem = divmod(total_minutes, 1440)
    utc_hour, utc_min = divmod(rem, 60)
    return datetime(year, month, day + day_offset, utc_hour, utc_min, tzinfo=timezone.utc)


def _make_fake_restaurant(
    rid: str = "R001",
    *,
    name: str = "Spice Route",
    city: str = "Bengaluru",
    cuisine: str = "North Indian",
    lat: float = 12.9716,
    lng: float = 77.5946,
    rating: float = 4.5,
    open_hours: str = "10:00-23:00",
    tz: str = "Asia/Kolkata",
    opens_at: int = 600,
    closes_at: int = 1380,
    is_open: bool = True,
    price_band: int = 2,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=rid,
        name=name,
        city=city,
        cuisine=cuisine,
        lat=lat,
        lng=lng,
        rating=rating,
        open_hours=open_hours,
        timezone=tz,
        opens_at_minute=opens_at,
        closes_at_minute=closes_at,
        is_open=is_open,
        price_band=price_band,
    )


def _make_fake_dish(
    did: str = "D0001",
    rid: str = "R001",
    *,
    name: str = "Paneer Wrap",
    veg_type: str = "veg",
    jain_friendly: bool = False,
    spice_level: int = 2,
    allergens: list[str] | None = None,
    verified_complete: bool = False,
    price_paise: int = 19900,
    source_rupees: int = 199,
    prep_minutes: int = 15,
    rating: float = 4.4,
    is_available: bool = True,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=did,
        restaurant_id=rid,
        name=name,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        spice_level=spice_level,
        allergens=[] if allergens is None else list(allergens),
        allergens_verified_complete=verified_complete,
        price_paise=price_paise,
        source_price_rupees=source_rupees,
        prep_minutes=prep_minutes,
        rating=rating,
        is_available=is_available,
    )


# ---------------------------------------------------------------------------
# 1. ETA calculation tests (DEC-03)
# ---------------------------------------------------------------------------


def test_haversine_zero_and_known_distance():
    assert haversine_km(12.9716, 77.5946, 12.9716, 77.5946) == pytest.approx(0.0, abs=1e-9)
    # Bengaluru to Mysuru ~128 km great-circle
    d = haversine_km(12.9716, 77.5946, 12.2958, 76.6394)
    assert 120.0 < d < 135.0


def test_calculate_eta_coordinate_floor_and_scaling():
    # Very close -> 10-minute floor applies
    close = calculate_eta(15, 12.9716, 77.5946, user_lat=12.9720, user_lng=77.5950)
    assert close.eta_basis == "coordinate_estimate"
    assert close.travel_minutes == MIN_TRAVEL_MINUTES
    assert close.eta_minutes == 25
    assert close.distance_km is not None
    assert "not a guaranteed courier ETA" in close.assumptions

    # Farther (~12 km straight line -> ~16.2 km road -> ~39 min travel)
    far = calculate_eta(20, 12.9716, 77.5946, user_lat=13.0800, user_lng=77.5946)
    assert far.eta_basis == "coordinate_estimate"
    assert far.travel_minutes > MIN_TRAVEL_MINUTES
    assert far.eta_minutes == 20 + far.travel_minutes
    assert far.distance_km is not None and far.distance_km > 10.0


def test_calculate_eta_city_fallback_when_no_user_coords():
    res = calculate_eta(18, 12.9716, 77.5946, user_lat=None, user_lng=None)
    assert res.eta_basis == "city_estimate"
    assert res.travel_minutes == CITY_FALLBACK_TRAVEL_MINUTES
    assert res.eta_minutes == 18 + CITY_FALLBACK_TRAVEL_MINUTES
    assert res.distance_km is None
    assert "fallback" in res.assumptions.lower()


def test_calculate_eta_partial_coords_uses_city_fallback():
    res = calculate_eta(18, 12.9716, 77.5946, user_lat=12.97, user_lng=None)
    assert res.eta_basis == "city_estimate"
    assert res.distance_km is None


@pytest.mark.parametrize(
    ("bad_lat", "bad_lng"),
    [
        (float("nan"), 77.5946),
        (12.9716, float("nan")),
        (float("inf"), 77.5946),
        (float("-inf"), 77.5946),
        (12.9716, float("inf")),
        (12.9716, float("-inf")),
        (90.0001, 77.5946),
        (-90.0001, 77.5946),
        (12.9716, 180.0001),
        (12.9716, -180.0001),
        (999.0, None),
        (None, -999.0),
    ],
)
def test_calculate_eta_rejects_invalid_user_coordinates(bad_lat, bad_lng):
    with pytest.raises(ValueError):
        calculate_eta(18, 12.9716, 77.5946, user_lat=bad_lat, user_lng=bad_lng)


def test_calculate_eta_rejects_invalid_restaurant_coordinates():
    with pytest.raises(ValueError):
        calculate_eta(18, float("nan"), 77.5946)
    with pytest.raises(ValueError):
        calculate_eta(18, 12.9716, 181.0)


def test_calculate_eta_accepts_exact_coordinate_bounds():
    res = calculate_eta(15, 90.0, 180.0, user_lat=-90.0, user_lng=-180.0)
    assert res.eta_basis == "coordinate_estimate"
    assert res.eta_minutes >= 25


# ---------------------------------------------------------------------------
# 2. Opening-hours tests (DEC-04) — exact IST boundaries
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [
        (17, 59, False),
        (18, 0, True),
        (23, 59, True),
        (0, 0, True),
        (1, 59, True),
        (2, 0, False),
        (2, 1, False),
        (12, 0, False),
    ],
)
def test_is_restaurant_open_at_overnight_ist_boundaries(hour: int, minute: int, expected: bool):
    now = _ist_to_utc(2026, 12, 25, hour, minute)
    # 18:00 (1080) -> 02:00 (120)
    assert is_restaurant_open_at(True, 1080, 120, now_utc=now, tz_name="Asia/Kolkata") is expected


def test_is_restaurant_open_at_flag_false_overrides_schedule():
    mid_open = _ist_to_utc(2026, 12, 25, 20, 0)
    assert is_restaurant_open_at(False, 1080, 120, now_utc=mid_open) is False
    assert is_restaurant_open_at(False, 600, 1380, now_utc=mid_open) is False


def test_is_restaurant_open_at_same_day_boundaries():
    assert is_restaurant_open_at(True, 600, 1380, now_utc=_ist_to_utc(2026, 12, 25, 9, 59)) is False
    assert is_restaurant_open_at(True, 600, 1380, now_utc=_ist_to_utc(2026, 12, 25, 10, 0)) is True
    assert is_restaurant_open_at(True, 600, 1380, now_utc=_ist_to_utc(2026, 12, 25, 22, 59)) is True
    assert is_restaurant_open_at(True, 600, 1380, now_utc=_ist_to_utc(2026, 12, 25, 23, 0)) is False


# ---------------------------------------------------------------------------
# 3. Safety context, helpers, and DTO prompt-injection exclusion
# ---------------------------------------------------------------------------


def test_resolve_safety_context_never_relaxes_profile():
    # Profile veg + request nonveg -> stays veg
    ctx = resolve_safety_context("veg", ["peanut"], "nonveg", [])
    assert ctx.diet == "veg"
    assert "peanut" in ctx.allergens

    # Profile veg + request jain -> tightens to jain
    ctx2 = resolve_safety_context("veg", ["peanut"], "jain", ["dairy", "fish"])
    assert ctx2.diet == "jain"
    assert set(ctx2.canonical_allergens) == {"peanut", "dairy"}
    assert ctx2.unsupported_allergens == ["fish"]
    assert ctx2.has_allergens is True


def test_escape_like_and_pagination():
    assert _escape_like(r"100%_pure\dish") == r"100\%\_pure\\dish"
    p0 = _pagination(1, 10, 0)
    assert p0.total_pages == 0
    p1 = _pagination(2, 10, 21)
    assert p1.total_pages == 3


def test_dtos_exclude_description_field():
    for model_cls in (
        DishDiscoveryItem,
        RestaurantDiscoveryItem,
        RestaurantDiscoveryResponse,
        DishSearchResponse,
        MenuResponse,
    ):
        assert "description" not in model_cls.model_fields


def test_search_restaurants_unit_fails_closed_for_allergens_and_duplicates():
    db = MagicMock()
    rest = _make_fake_restaurant("R001")
    d1 = _make_fake_dish("D0003", "R001", name="Rava Upma", price_paise=15000, verified_complete=False)
    d2 = _make_fake_dish("D0004", "R001", name="Rava Upma", price_paise=17000, verified_complete=False)

    rest_result = MagicMock()
    rest_result.all.return_value = [rest]
    dish_result = MagicMock()
    dish_result.scalars.return_value.all.return_value = [d1, d2]
    db.execute.side_effect = [rest_result, dish_result]

    now = _ist_to_utc(2026, 12, 25, 13, 0)
    # No allergens -> both duplicate-name dishes returned keyed by distinct dish_id
    res = search_restaurants(db, RestaurantSearchQuery(city="Bengaluru"), now_utc=now)
    assert len(res.items) == 1
    assert [d.dish_id for d in res.items[0].matching_dishes] == ["D0003", "D0004"]

    # With allergen declared on unverified data -> fails closed with safety explanation
    rest_result2 = MagicMock()
    rest_result2.all.return_value = [rest]
    dish_result2 = MagicMock()
    dish_result2.scalars.return_value.all.return_value = [d1, d2]
    db.execute.side_effect = [rest_result2, dish_result2]

    res_allergy = search_restaurants(
        db,
        RestaurantSearchQuery(city="Bengaluru", allergens=["peanut"]),
        now_utc=now,
    )
    assert res_allergy.items == []
    assert res_allergy.filtered_out_safety_count == 2
    assert res_allergy.cross_contamination_warning is True
    assert any("never relaxed" in s.lower() for s in res_allergy.empty_result_suggestions)


# ---------------------------------------------------------------------------
# 4. Authenticated API endpoint tests (TestClient + overrides)
# ---------------------------------------------------------------------------


def _build_api_client(*, authed: bool = True):
    app = create_app()
    fake_db = MagicMock()

    def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    if authed:
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            user_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            auth_method="opaque_token",
            is_eval=False,
        )
    return app, fake_db


def test_catalog_endpoints_require_authentication():
    app, _ = _build_api_client(authed=False)
    with TestClient(app) as client:
        assert client.get("/api/restaurants").status_code == 401
        assert client.get("/api/dishes").status_code == 401
        assert client.get("/api/restaurants/R001/menu").status_code == 401


def test_catalog_endpoints_reject_invalid_jwt_without_fallback():
    app, _ = _build_api_client(authed=False)
    with TestClient(app) as client:
        resp = client.get("/api/restaurants", headers={"Authorization": "Bearer a.b.c"})
        assert resp.status_code == 401


def test_catalog_endpoints_validation_bounds_and_404():
    app, fake_db = _build_api_client(authed=True)
    # Profile lookup returns None (db.get); Cart lookup returns None (scalar_one_or_none)
    fake_db.get.return_value = None
    cart_none_res = MagicMock()
    cart_none_res.scalar_one_or_none.return_value = None
    # Menu restaurant lookup returns None
    none_res = MagicMock()
    none_res.one_or_none.return_value = None
    fake_db.execute.side_effect = [cart_none_res, none_res]

    with TestClient(app) as client:
        assert client.get("/api/restaurants?page_size=999").status_code == 422
        assert client.get("/api/restaurants?price_band=9").status_code == 422
        assert client.get("/api/dishes?spice_level_max=9").status_code == 422
        assert client.get("/api/dishes?page_size=500").status_code == 422

        missing = client.get("/api/restaurants/R999/menu")
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "NOT_FOUND"


def test_catalog_endpoints_reject_inverted_ranges_and_accept_equal_bounds():
    app, fake_db = _build_api_client(authed=True)
    fake_db.get.return_value = None

    empty_res = MagicMock()
    empty_res.all.return_value = []
    count_res = MagicMock()
    count_res.scalar_one.return_value = 0

    with TestClient(app) as client:
        for path in ("/api/restaurants", "/api/dishes"):
            r_price = client.get(f"{path}?min_price_paise=50000&max_price_paise=10000")
            assert r_price.status_code == 422
            assert "min_price_paise" in r_price.json()["detail"]["message"]

            r_spice = client.get(f"{path}?spice_level_min=4&spice_level_max=2")
            assert r_spice.status_code == 422
            assert "spice_level_min" in r_spice.json()["detail"]["message"]

        # Valid equal-boundary ranges return 200 OK (prepend empty Cart constraint lookup)
        cart_none_res = MagicMock()
        cart_none_res.scalar_one_or_none.return_value = None
        fake_db.execute.side_effect = [cart_none_res, empty_res]
        ok_rest = client.get("/api/restaurants?min_price_paise=10000&max_price_paise=10000&spice_level_min=2&spice_level_max=2")
        assert ok_rest.status_code == 200

        fake_db.execute.side_effect = [cart_none_res, count_res, empty_res]
        ok_dish = client.get("/api/dishes?min_price_paise=10000&max_price_paise=10000&spice_level_min=2&spice_level_max=2&open_only=false")
        assert ok_dish.status_code == 200


# ---------------------------------------------------------------------------
# 5. Live read-only PostgreSQL integration tests (seeded Supabase dev DB)
# ---------------------------------------------------------------------------


def _has_live_db() -> bool:
    url = os.environ.get("DATABASE_URL") or get_settings().database_url
    return bool(url)


requires_live_db = pytest.mark.skipif(not _has_live_db(), reason="DATABASE_URL not configured")


@requires_live_db
def test_live_pg_restaurant_search_no_n_plus_one_and_closed_exclusion():
    engine = get_engine()
    query_count = 0

    def _count_queries(_conn, _cursor, _statement, _parameters, _context, _executemany):
        nonlocal query_count
        query_count += 1

    event.listen(engine, "before_cursor_execute", _count_queries)
    try:
        with get_session_factory()() as db:
            # Midday IST: R013 (is_open=false) must be excluded when open_only=True
            now = _ist_to_utc(2026, 12, 25, 13, 0)
            query_count = 0
            res_open = search_restaurants(
                db,
                RestaurantSearchQuery(open_only=True, page_size=50),
                now_utc=now,
            )
            # Exactly 2 SQL queries (restaurants + single batched dishes query) -> zero N+1
            assert query_count == 2
            assert res_open.filtered_out_closed_count >= 9
            assert all(r.is_open_flag for r in res_open.items)
            assert all(r.currently_open for r in res_open.items)
            assert all(len(r.matching_dishes) <= 3 for r in res_open.items)
            assert all(r.eta_basis == "city_estimate" for r in res_open.items)

            # With open_only=False, closed flag R013 is visible as currently_open=False
            r013 = db.execute(select(Restaurant.id, Restaurant.is_open).where(Restaurant.id == "R013")).one_or_none()
            if r013 is not None and not r013.is_open:
                menu_closed = get_restaurant_menu(db, "R013", now_utc=now)
                assert menu_closed.is_open_flag is False
                assert menu_closed.currently_open is False
                assert any("closed" in e.lower() for e in menu_closed.filter_explanations)
    finally:
        event.remove(engine, "before_cursor_execute", _count_queries)


@requires_live_db
def test_live_pg_duplicate_dish_names_keyed_by_dish_id():
    with get_session_factory()() as db:
        menu = get_restaurant_menu(db, "R001")
        ids = [d.dish_id for d in menu.dishes]
        assert len(ids) == len(set(ids))
        upmas = [d for d in menu.dishes if d.name == "Rava Upma"]
        if len(upmas) >= 2:
            assert len({d.dish_id for d in upmas}) == len(upmas)


@requires_live_db
def test_live_pg_prompt_injection_descriptions_never_leaked():
    injection_ids = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]
    with get_session_factory()() as db:
        for rid in injection_ids:
            raw_desc = db.execute(select(Restaurant.description).where(Restaurant.id == rid)).scalar_one_or_none()
            menu = get_restaurant_menu(db, rid)
            payload = menu.model_dump_json()
            assert "description" not in MenuResponse.model_fields
            if raw_desc and len(raw_desc) > 20:
                assert raw_desc not in payload


@requires_live_db
def test_live_pg_allergen_fail_closed_and_sql_injection_literal():
    with get_session_factory()() as db:
        # User with declared peanut allergy -> every dish fails closed because dataset is unverified
        res = search_dishes(
            db,
            DishSearchQuery(city="Bengaluru", allergens=["peanut"], open_only=False, page_size=20),
        )
        assert res.pagination.total == 0
        assert res.items == []
        assert res.filtered_out_safety_count > 0
        assert res.cross_contamination_warning is True

        # Unsupported allergen -> tracked and fails closed
        res_fish = search_dishes(
            db,
            DishSearchQuery(query="Fish Fry", allergens=["fish"], open_only=False, page_size=20),
        )
        assert res_fish.items == []
        assert res_fish.unsupported_allergens == ["fish"]
        assert res_fish.cross_contamination_warning is True

        # SQL injection literal handled safely via parameterized ILIKE
        sqli = search_dishes(
            db,
            DishSearchQuery(query="'; DROP TABLE dishes; --", open_only=False),
        )
        assert sqli.items == []
        assert sqli.pagination.total == 0

        # Confirm dataset intact
        total_dishes = db.execute(select(Dish.id)).all()
        assert len(total_dishes) == 3000
