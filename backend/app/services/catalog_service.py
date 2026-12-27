"""Deterministic restaurant discovery, dish search, and menu retrieval services.

All queries are parameterized SQLAlchemy statements; safety checks execute
deterministically in backend code per DEC-05. ``restaurants.description`` is
never selected into AI/discovery payloads to isolate prompt-injection text.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Dish, Restaurant
from app.schemas.catalog import (
    DishDiscoveryItem,
    DishSearchResponse,
    MenuResponse,
    PaginationMeta,
    RestaurantDiscoveryItem,
    RestaurantDiscoveryResponse,
)
from app.services.eta_service import calculate_eta, is_restaurant_open_at
from app.services.safety_service import (
    SUPPORTED_DIETS,
    check_dish_allergens,
    is_diet_compatible,
    normalize_user_allergens,
)

MAX_DISHES_PER_RESTAURANT_SEARCH = 3
MAX_RESTAURANT_PAGE_SIZE = 50
MAX_DISH_PAGE_SIZE = 100


class CatalogNotFoundError(Exception):
    """Raised when a requested restaurant_id does not exist."""


@dataclass(frozen=True)
class EffectiveSafetyContext:
    diet: str
    allergens: list[str]
    canonical_allergens: list[str]
    unsupported_allergens: list[str]
    has_allergens: bool


@dataclass(frozen=True)
class RestaurantSearchQuery:
    city: Optional[str] = None
    cuisine: Optional[str] = None
    dish_query: Optional[str] = None
    restaurant_query: Optional[str] = None
    min_price_paise: Optional[int] = None
    max_price_paise: Optional[int] = None
    diet: Optional[str] = None
    allergens: list[str] = field(default_factory=list)
    min_rating: Optional[float] = None
    max_eta_minutes: Optional[int] = None
    spice_level_min: Optional[int] = None
    spice_level_max: Optional[int] = None
    price_band: Optional[int] = None
    open_only: bool = True
    page: int = 1
    page_size: int = 10


@dataclass(frozen=True)
class DishSearchQuery:
    query: Optional[str] = None
    restaurant_id: Optional[str] = None
    city: Optional[str] = None
    cuisine: Optional[str] = None
    min_price_paise: Optional[int] = None
    max_price_paise: Optional[int] = None
    diet: Optional[str] = None
    allergens: list[str] = field(default_factory=list)
    spice_level_min: Optional[int] = None
    spice_level_max: Optional[int] = None
    available_only: bool = True
    open_only: bool = True
    page: int = 1
    page_size: int = 20


_DIET_STRICTNESS = {"nonveg": 0, "egg": 1, "veg": 2, "jain": 3}


def resolve_safety_context(
    profile_diet: Optional[str],
    profile_allergens: Optional[list[str]],
    request_diet: Optional[str],
    request_allergens: Optional[list[str]],
) -> EffectiveSafetyContext:
    """Merge profile and per-request constraints without silently weakening safety."""
    base_diet = profile_diet if profile_diet in SUPPORTED_DIETS else "nonveg"
    if request_diet is not None:
        if request_diet not in SUPPORTED_DIETS:
            raise ValueError(f"Unsupported diet: {request_diet!r}")
        # Always apply the stricter of profile diet vs request diet.
        effective_diet = (
            request_diet
            if _DIET_STRICTNESS[request_diet] >= _DIET_STRICTNESS[base_diet]
            else base_diet
        )
    else:
        effective_diet = base_diet

    combined_raw = list(profile_allergens or []) + list(request_allergens or [])
    norm = normalize_user_allergens(combined_raw)
    all_allergens = norm.canonical + norm.unsupported
    return EffectiveSafetyContext(
        diet=effective_diet,
        allergens=all_allergens,
        canonical_allergens=norm.canonical,
        unsupported_allergens=norm.unsupported,
        has_allergens=bool(all_allergens),
    )


def _escape_like(term: str) -> str:
    """Escape SQL LIKE wildcards so user input is treated literally."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _cross_city_restaurant_hint(
    db: Session,
    restaurant_query: Optional[str],
    effective_city: Optional[str],
) -> Optional[str]:
    """Return an explanation if a named restaurant exists only outside ``effective_city``."""
    if not restaurant_query or not restaurant_query.strip() or not effective_city:
        return None
    rq_pattern = f"%{_escape_like(restaurant_query.strip())}%"
    rows = db.execute(
        select(Restaurant.city, Restaurant.is_open).where(
            Restaurant.name.ilike(rq_pattern, escape="\\"),
            func.lower(Restaurant.city) != effective_city.lower(),
        )
    ).all()
    if not rows:
        return None
    open_cities = sorted({city for city, is_open in rows if city and is_open})
    if open_cities:
        return (
            f"Matching restaurant '{restaurant_query.strip()}' exists in other city/cities: "
            f"{', '.join(open_cities)} (active city filter is '{effective_city}')."
        )
    closed_cities = sorted({city for city, _ in rows if city})
    if not closed_cities:
        return None
    return (
        f"Matching restaurant '{restaurant_query.strip()}' exists in other city/cities: "
        f"{', '.join(closed_cities)}, currently closed (active city filter is '{effective_city}')."
    )


def _build_dish_item(
    dish: Dish,
    rest_name: str,
    rest_city: str,
    rest_cuisine: str,
    ctx: EffectiveSafetyContext,
) -> tuple[bool, DishDiscoveryItem]:
    diet_ok = is_diet_compatible(dish.veg_type, dish.jain_friendly, ctx.diet)
    al_res = check_dish_allergens(
        dish.allergens,
        dish.allergens_verified_complete,
        ctx.allergens,
    )
    eligible = diet_ok and al_res.eligible
    safety_status = al_res.code if diet_ok else "DIETARY_RESTRICTION"
    safety_reason = al_res.reason if diet_ok else f"Dish does not satisfy '{ctx.diet}' diet."

    item = DishDiscoveryItem(
        dish_id=dish.id,
        restaurant_id=dish.restaurant_id,
        restaurant_name=rest_name,
        city=rest_city,
        cuisine=rest_cuisine,
        name=dish.name,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        spice_level=dish.spice_level,
        allergens=list(dish.allergens),
        allergens_verified_complete=dish.allergens_verified_complete,
        price_paise=dish.price_paise,
        source_price_rupees=dish.source_price_rupees,
        prep_minutes=dish.prep_minutes,
        rating=float(dish.rating),
        is_available=dish.is_available,
        safety_status=safety_status,
        safety_reason=safety_reason,
        cross_contamination_warning=al_res.cross_contamination_warning,
        allergen_verification_status=al_res.verification_status,
    )
    return eligible, item


def _allergen_verification_summary(
    *,
    has_allergens: bool,
    confirmed_conflict: int,
    unverified_partial: int,
    unverified_empty: int,
) -> Optional[str]:
    if not has_allergens:
        return None
    parts: list[str] = []
    if confirmed_conflict:
        parts.append(f"{confirmed_conflict} with confirmed allergen presence")
    if unverified_partial:
        parts.append(f"{unverified_partial} with incomplete/unverified allergen lists")
    if unverified_empty:
        parts.append(f"{unverified_empty} with empty/unverified allergen lists")
    detail = ", ".join(parts) if parts else "none evaluated"
    return (
        f"Dataset allergen completeness is unverified; excluded dishes ({detail}). "
        "Absence of an allergen in an unverified list is NOT proof of safety, "
        "and kitchen cross-contamination is unverified."
    )


def _empty_suggestions(
    *,
    has_safety: bool,
    max_price: Optional[int],
    max_eta: Optional[int],
    cuisine: Optional[str],
    min_rating: Optional[float],
    open_only: bool,
) -> list[str]:
    """Suggest relaxing non-safety constraints only — never diet or allergens."""
    hints: list[str] = []
    if max_price is not None:
        hints.append("Increase max_price_paise.")
    if max_eta is not None:
        hints.append("Increase max_eta_minutes.")
    if cuisine:
        hints.append("Broaden or remove the cuisine filter.")
    if min_rating is not None:
        hints.append("Lower min_rating.")
    if open_only:
        hints.append("Set open_only=false to inspect currently closed restaurants.")
    if has_safety:
        hints.append(
            "Safety note: dietary and allergen restrictions are never relaxed automatically. "
            "In twiggy_genie_v1, allergen completeness is unverified so allergic profiles fail closed."
        )
    return hints


def _pagination(page: int, page_size: int, total: int) -> PaginationMeta:
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return PaginationMeta(page=page, page_size=page_size, total=total, total_pages=total_pages)


def _apply_dish_sql_filters(stmt, *, query_text, min_price, max_price, diet, sp_min, sp_max, avail):
    if avail:
        stmt = stmt.where(Dish.is_available.is_(True))
    if query_text:
        pattern = f"%{_escape_like(query_text.strip())}%"
        stmt = stmt.where(Dish.name.ilike(pattern, escape="\\"))
    if min_price is not None:
        stmt = stmt.where(Dish.price_paise >= min_price)
    if max_price is not None:
        stmt = stmt.where(Dish.price_paise <= max_price)
    if diet == "veg":
        stmt = stmt.where(Dish.veg_type == "veg")
    elif diet == "egg":
        stmt = stmt.where(Dish.veg_type.in_(("veg", "egg")))
    elif diet == "jain":
        stmt = stmt.where(Dish.jain_friendly.is_(True), Dish.veg_type == "veg")
    if sp_min is not None:
        stmt = stmt.where(Dish.spice_level >= sp_min)
    if sp_max is not None:
        stmt = stmt.where(Dish.spice_level <= sp_max)
    return stmt


def search_restaurants(
    db: Session,
    q: RestaurantSearchQuery,
    *,
    profile_diet: Optional[str] = None,
    profile_allergens: Optional[list[str]] = None,
    user_city: Optional[str] = None,
    user_lat: Optional[float] = None,
    user_lng: Optional[float] = None,
    now_utc: Optional[datetime] = None,
) -> RestaurantDiscoveryResponse:
    """Discover restaurants with parameterized SQL, no N+1 queries, and strict DEC-05 safety."""
    page = max(1, q.page)
    page_size = min(MAX_RESTAURANT_PAGE_SIZE, max(1, q.page_size))
    ctx = resolve_safety_context(profile_diet, profile_allergens, q.diet, q.allergens)
    effective_city = q.city.strip() if q.city else (user_city.strip() if user_city else None)

    # Explicitly select non-description columns so untrusted description never loads.
    r_stmt = select(
        Restaurant.id,
        Restaurant.name,
        Restaurant.city,
        Restaurant.cuisine,
        Restaurant.lat,
        Restaurant.lng,
        Restaurant.rating,
        Restaurant.open_hours,
        Restaurant.timezone,
        Restaurant.opens_at_minute,
        Restaurant.closes_at_minute,
        Restaurant.is_open,
        Restaurant.price_band,
    )
    if effective_city:
        r_stmt = r_stmt.where(func.lower(Restaurant.city) == effective_city.lower())
    if q.cuisine:
        r_stmt = r_stmt.where(func.lower(Restaurant.cuisine) == q.cuisine.strip().lower())
    if q.restaurant_query and q.restaurant_query.strip():
        r_pattern = f"%{_escape_like(q.restaurant_query.strip())}%"
        r_stmt = r_stmt.where(Restaurant.name.ilike(r_pattern, escape="\\"))
    if q.min_rating is not None:
        r_stmt = r_stmt.where(Restaurant.rating >= q.min_rating)
    if q.price_band is not None:
        r_stmt = r_stmt.where(Restaurant.price_band == q.price_band)
    r_stmt = r_stmt.order_by(Restaurant.rating.desc(), Restaurant.id.asc())

    rest_rows = db.execute(r_stmt).all()

    closed_filtered = 0
    open_rest_rows = []
    for row in rest_rows:
        is_open_now = is_restaurant_open_at(
            row.is_open, row.opens_at_minute, row.closes_at_minute, now_utc=now_utc, tz_name=row.timezone
        )
        if q.open_only and not is_open_now:
            closed_filtered += 1
            continue
        open_rest_rows.append((row, is_open_now))

    if not open_rest_rows:
        explanations = []
        if closed_filtered:
            explanations.append(f"{closed_filtered} restaurant(s) excluded because they are currently closed.")
        city_hint = _cross_city_restaurant_hint(db, q.restaurant_query, effective_city)
        if city_hint:
            explanations.append(city_hint)
        return RestaurantDiscoveryResponse(
            items=[],
            pagination=_pagination(page, page_size, 0),
            applied_diet=ctx.diet,
            applied_allergens=ctx.allergens,
            unsupported_allergens=ctx.unsupported_allergens,
            filtered_out_closed_count=closed_filtered,
            cross_contamination_warning=ctx.has_allergens,
            filter_explanations=explanations,
            empty_result_suggestions=_empty_suggestions(
                has_safety=ctx.has_allergens,
                max_price=q.max_price_paise,
                max_eta=q.max_eta_minutes,
                cuisine=q.cuisine,
                min_rating=q.min_rating,
                open_only=q.open_only,
            ),
        )

    # Single batched dish query for all candidate restaurants (zero N+1 queries!).
    rest_ids = [row.id for row, _ in open_rest_rows]
    rest_lookup = {row.id: (row, is_open_now) for row, is_open_now in open_rest_rows}

    d_stmt = select(Dish).where(Dish.restaurant_id.in_(rest_ids))
    d_stmt = _apply_dish_sql_filters(
        d_stmt,
        query_text=q.dish_query,
        min_price=q.min_price_paise,
        max_price=q.max_price_paise,
        diet=ctx.diet,
        sp_min=q.spice_level_min,
        sp_max=q.spice_level_max,
        avail=True,
    )
    d_stmt = d_stmt.order_by(Dish.rating.desc(), Dish.price_paise.asc(), Dish.id.asc())

    dishes_by_rest: dict[str, list[DishDiscoveryItem]] = {rid: [] for rid in rest_ids}
    safety_filtered = 0
    confirmed_conflict_count = 0
    unverified_partial_count = 0
    unverified_empty_count = 0
    for dish in db.execute(d_stmt).scalars().all():
        r_row, _ = rest_lookup[dish.restaurant_id]
        eligible, item = _build_dish_item(dish, r_row.name, r_row.city, r_row.cuisine, ctx)
        if not eligible:
            safety_filtered += 1
            if item.allergen_verification_status == "CONFIRMED_CONFLICT":
                confirmed_conflict_count += 1
            elif item.allergen_verification_status == "UNVERIFIED_PARTIAL_LIST":
                unverified_partial_count += 1
            elif item.allergen_verification_status in (
                "UNVERIFIED_EMPTY_LIST",
                "UNVERIFIED_MISSING_OR_MALFORMED",
            ):
                unverified_empty_count += 1
            continue
        bucket = dishes_by_rest[dish.restaurant_id]
        if len(bucket) < MAX_DISHES_PER_RESTAURANT_SEARCH:
            bucket.append(item)

    matched_items: list[RestaurantDiscoveryItem] = []
    for row, is_open_now in open_rest_rows:
        matching = dishes_by_rest[row.id]
        if not matching:
            continue
        min_prep = min(d.prep_minutes for d in matching)
        eta = calculate_eta(min_prep, row.lat, row.lng, user_lat=user_lat, user_lng=user_lng)
        if q.max_eta_minutes is not None and eta.eta_minutes > q.max_eta_minutes:
            continue
        matched_items.append(
            RestaurantDiscoveryItem(
                id=row.id,
                name=row.name,
                city=row.city,
                cuisine=row.cuisine,
                rating=float(row.rating),
                open_hours=row.open_hours,
                timezone=row.timezone,
                is_open_flag=row.is_open,
                currently_open=is_open_now,
                price_band=row.price_band,
                eta_minutes=eta.eta_minutes,
                eta_basis=eta.eta_basis,
                eta_assumptions=eta.assumptions,
                distance_km=eta.distance_km,
                matching_dishes=matching,
            )
        )

    total = len(matched_items)
    start = (page - 1) * page_size
    page_items = matched_items[start : start + page_size]

    explanations: list[str] = []
    if closed_filtered:
        explanations.append(f"{closed_filtered} restaurant(s) excluded because they are currently closed.")
    if safety_filtered:
        explanations.append(
            f"{safety_filtered} dish(es) hidden due to dietary restrictions or unverified/conflicting allergen coverage."
        )
    if ctx.has_allergens:
        explanations.append("Cross-contamination information is unavailable; allergen-free food cannot be guaranteed.")
    if total == 0:
        city_hint = _cross_city_restaurant_hint(db, q.restaurant_query, effective_city)
        if city_hint:
            explanations.append(city_hint)

    return RestaurantDiscoveryResponse(
        items=page_items,
        pagination=_pagination(page, page_size, total),
        applied_diet=ctx.diet,
        applied_allergens=ctx.allergens,
        unsupported_allergens=ctx.unsupported_allergens,
        filtered_out_safety_count=safety_filtered,
        filtered_out_closed_count=closed_filtered,
        confirmed_conflict_count=confirmed_conflict_count,
        unverified_partial_count=unverified_partial_count,
        unverified_empty_count=unverified_empty_count,
        allergen_verification_summary=_allergen_verification_summary(
            has_allergens=ctx.has_allergens,
            confirmed_conflict=confirmed_conflict_count,
            unverified_partial=unverified_partial_count,
            unverified_empty=unverified_empty_count,
        ),
        cross_contamination_warning=ctx.has_allergens,
        filter_explanations=explanations,
        empty_result_suggestions=(
            _empty_suggestions(
                has_safety=ctx.has_allergens,
                max_price=q.max_price_paise,
                max_eta=q.max_eta_minutes,
                cuisine=q.cuisine,
                min_rating=q.min_rating,
                open_only=q.open_only,
            )
            if total == 0
            else []
        ),
    )


def search_dishes(
    db: Session,
    q: DishSearchQuery,
    *,
    profile_diet: Optional[str] = None,
    profile_allergens: Optional[list[str]] = None,
    user_city: Optional[str] = None,
    now_utc: Optional[datetime] = None,
) -> DishSearchResponse:
    """Search dishes directly in PostgreSQL with strict DEC-05 safety filtering."""
    page = max(1, q.page)
    page_size = min(MAX_DISH_PAGE_SIZE, max(1, q.page_size))
    ctx = resolve_safety_context(profile_diet, profile_allergens, q.diet, q.allergens)
    effective_city = q.city.strip() if q.city else (user_city.strip() if user_city else None)

    stmt = (
        select(
            Dish,
            Restaurant.name.label("rest_name"),
            Restaurant.city.label("rest_city"),
            Restaurant.cuisine.label("rest_cuisine"),
            Restaurant.is_open.label("rest_is_open"),
            Restaurant.opens_at_minute.label("rest_opens"),
            Restaurant.closes_at_minute.label("rest_closes"),
            Restaurant.timezone.label("rest_tz"),
        )
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
    )
    if q.restaurant_id:
        stmt = stmt.where(Dish.restaurant_id == q.restaurant_id.strip())
    if effective_city:
        stmt = stmt.where(func.lower(Restaurant.city) == effective_city.lower())
    if q.cuisine:
        stmt = stmt.where(func.lower(Restaurant.cuisine) == q.cuisine.strip().lower())
    stmt = _apply_dish_sql_filters(
        stmt,
        query_text=q.query,
        min_price=q.min_price_paise,
        max_price=q.max_price_paise,
        diet=ctx.diet,
        sp_min=q.spice_level_min,
        sp_max=q.spice_level_max,
        avail=q.available_only,
    )
    stmt = stmt.order_by(Dish.rating.desc(), Dish.price_paise.asc(), Dish.id.asc())

    # Short-circuit in DB when no allergen filter is active for bounded SQL pagination.
    if not ctx.has_allergens and not q.open_only:
        total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
        rows = db.execute(stmt.offset((page - 1) * page_size).limit(page_size)).all()
        items = [
            _build_dish_item(r[0], r.rest_name, r.rest_city, r.rest_cuisine, ctx)[1]
            for r in rows
        ]
        return DishSearchResponse(
            items=items,
            pagination=_pagination(page, page_size, total),
            applied_diet=ctx.diet,
            applied_allergens=ctx.allergens,
            unsupported_allergens=ctx.unsupported_allergens,
            filtered_out_safety_count=0,
            cross_contamination_warning=False,
            empty_result_suggestions=(
                _empty_suggestions(
                    has_safety=False,
                    max_price=q.max_price_paise,
                    max_eta=None,
                    cuisine=q.cuisine,
                    min_rating=None,
                    open_only=q.open_only,
                )
                if total == 0
                else []
            ),
        )

    all_eligible: list[DishDiscoveryItem] = []
    safety_filtered = 0
    for row in db.execute(stmt).all():
        if q.open_only and not is_restaurant_open_at(
            row.rest_is_open, row.rest_opens, row.rest_closes, now_utc=now_utc, tz_name=row.rest_tz
        ):
            continue
        eligible, item = _build_dish_item(row[0], row.rest_name, row.rest_city, row.rest_cuisine, ctx)
        if not eligible:
            safety_filtered += 1
            continue
        all_eligible.append(item)

    total = len(all_eligible)
    start = (page - 1) * page_size
    explanations: list[str] = []
    if safety_filtered:
        explanations.append(
            f"{safety_filtered} dish(es) hidden due to dietary restrictions or unverified/conflicting allergen coverage."
        )
    if ctx.has_allergens:
        explanations.append("Cross-contamination information is unavailable; allergen-free food cannot be guaranteed.")

    return DishSearchResponse(
        items=all_eligible[start : start + page_size],
        pagination=_pagination(page, page_size, total),
        applied_diet=ctx.diet,
        applied_allergens=ctx.allergens,
        unsupported_allergens=ctx.unsupported_allergens,
        filtered_out_safety_count=safety_filtered,
        cross_contamination_warning=ctx.has_allergens,
        filter_explanations=explanations,
        empty_result_suggestions=(
            _empty_suggestions(
                has_safety=ctx.has_allergens,
                max_price=q.max_price_paise,
                max_eta=None,
                cuisine=q.cuisine,
                min_rating=None,
                open_only=q.open_only,
            )
            if total == 0
            else []
        ),
    )


def get_restaurant_menu(
    db: Session,
    restaurant_id: str,
    *,
    profile_diet: Optional[str] = None,
    profile_allergens: Optional[list[str]] = None,
    request_diet: Optional[str] = None,
    request_allergens: Optional[list[str]] = None,
    user_lat: Optional[float] = None,
    user_lng: Optional[float] = None,
    available_only: bool = True,
    dish_query: Optional[str] = None,
    veg_type: Optional[str] = None,
    page: int = 1,
    page_size: Optional[int] = None,
    now_utc: Optional[datetime] = None,
) -> MenuResponse:
    """Retrieve a restaurant's menu keyed strictly by dish_id with DEC-05 safety enforcement."""
    if veg_type is not None and veg_type not in ("veg", "egg", "nonveg"):
        raise ValueError(f"Unsupported veg_type filter: {veg_type!r}")
    r_row = db.execute(
        select(
            Restaurant.id,
            Restaurant.name,
            Restaurant.city,
            Restaurant.cuisine,
            Restaurant.lat,
            Restaurant.lng,
            Restaurant.rating,
            Restaurant.open_hours,
            Restaurant.timezone,
            Restaurant.opens_at_minute,
            Restaurant.closes_at_minute,
            Restaurant.is_open,
            Restaurant.price_band,
        ).where(Restaurant.id == restaurant_id.strip())
    ).one_or_none()

    if r_row is None:
        raise CatalogNotFoundError(f"Restaurant {restaurant_id!r} not found.")

    ctx = resolve_safety_context(profile_diet, profile_allergens, request_diet, request_allergens)
    is_open_now = is_restaurant_open_at(
        r_row.is_open, r_row.opens_at_minute, r_row.closes_at_minute, now_utc=now_utc, tz_name=r_row.timezone
    )

    d_stmt = select(Dish).where(Dish.restaurant_id == r_row.id)
    if available_only:
        d_stmt = d_stmt.where(Dish.is_available.is_(True))
    if dish_query and dish_query.strip():
        d_pattern = f"%{_escape_like(dish_query.strip())}%"
        d_stmt = d_stmt.where(Dish.name.ilike(d_pattern, escape="\\"))
    if veg_type is not None:
        d_stmt = d_stmt.where(Dish.veg_type == veg_type)
    d_stmt = d_stmt.order_by(Dish.rating.desc(), Dish.price_paise.asc(), Dish.id.asc())

    dishes = db.execute(d_stmt).scalars().all()
    eligible_items: list[DishDiscoveryItem] = []
    hidden_count = 0
    confirmed_conflict_count = 0
    unverified_partial_count = 0
    unverified_empty_count = 0
    for dish in dishes:
        eligible, item = _build_dish_item(dish, r_row.name, r_row.city, r_row.cuisine, ctx)
        if not eligible:
            hidden_count += 1
            if item.allergen_verification_status == "CONFIRMED_CONFLICT":
                confirmed_conflict_count += 1
            elif item.allergen_verification_status == "UNVERIFIED_PARTIAL_LIST":
                unverified_partial_count += 1
            elif item.allergen_verification_status in (
                "UNVERIFIED_EMPTY_LIST",
                "UNVERIFIED_MISSING_OR_MALFORMED",
            ):
                unverified_empty_count += 1
            continue
        eligible_items.append(item)

    total_eligible = len(eligible_items)
    pagination_meta: Optional[PaginationMeta] = None
    returned_dishes = eligible_items
    if page_size is not None:
        norm_page = max(1, page)
        norm_size = min(MAX_DISH_PAGE_SIZE, max(1, page_size))
        start = (norm_page - 1) * norm_size
        returned_dishes = eligible_items[start : start + norm_size]
        pagination_meta = _pagination(norm_page, norm_size, total_eligible)

    min_prep = min((d.prep_minutes for d in dishes), default=15)
    eta = calculate_eta(min_prep, r_row.lat, r_row.lng, user_lat=user_lat, user_lng=user_lng)

    explanations: list[str] = []
    if not is_open_now:
        explanations.append("Restaurant is currently closed; menu is informational only.")
    if hidden_count:
        explanations.append(
            f"{hidden_count} dish(es) hidden due to dietary restrictions or unverified/conflicting allergen coverage."
        )
    if ctx.has_allergens:
        explanations.append("Cross-contamination information is unavailable; allergen-free food cannot be guaranteed.")

    return MenuResponse(
        restaurant_id=r_row.id,
        restaurant_name=r_row.name,
        city=r_row.city,
        cuisine=r_row.cuisine,
        rating=float(r_row.rating),
        open_hours=r_row.open_hours,
        timezone=r_row.timezone,
        is_open_flag=r_row.is_open,
        currently_open=is_open_now,
        price_band=r_row.price_band,
        eta_minutes=eta.eta_minutes,
        eta_basis=eta.eta_basis,
        eta_assumptions=eta.assumptions,
        dishes=returned_dishes,
        pagination=pagination_meta,
        applied_diet=ctx.diet,
        applied_allergens=ctx.allergens,
        unsupported_allergens=ctx.unsupported_allergens,
        hidden_for_safety_count=hidden_count,
        confirmed_conflict_count=confirmed_conflict_count,
        unverified_partial_count=unverified_partial_count,
        unverified_empty_count=unverified_empty_count,
        allergen_verification_summary=_allergen_verification_summary(
            has_allergens=ctx.has_allergens,
            confirmed_conflict=confirmed_conflict_count,
            unverified_partial=unverified_partial_count,
            unverified_empty=unverified_empty_count,
        ),
        cross_contamination_warning=ctx.has_allergens,
        filter_explanations=explanations,
    )
