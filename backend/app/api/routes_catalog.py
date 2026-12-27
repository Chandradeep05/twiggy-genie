"""Authenticated restaurant discovery, dish search, and menu retrieval REST routes."""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.db.session import get_db
from app.schemas.catalog import DishSearchResponse, MenuResponse, RestaurantDiscoveryResponse
from app.services.cart_service import get_effective_safety_constraints
from app.services.catalog_service import (
    CatalogNotFoundError,
    DishSearchQuery,
    RestaurantSearchQuery,
    get_restaurant_menu,
    search_dishes,
    search_restaurants,
)
from app.services.profile_service import get_profile_for_user

router = APIRouter(prefix="/api", tags=["catalog-discovery"])

DietQuery = Literal["veg", "egg", "nonveg", "jain"]


def _split_allergens(raw: Optional[list[str]]) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for entry in raw:
        for part in entry.split(","):
            if part.strip():
                out.append(part.strip())
    return out


def _validate_ranges(
    *,
    min_price_paise: Optional[int],
    max_price_paise: Optional[int],
    spice_level_min: Optional[int],
    spice_level_max: Optional[int],
) -> None:
    if min_price_paise is not None and max_price_paise is not None and min_price_paise > max_price_paise:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "VALIDATION_ERROR",
                "message": "min_price_paise cannot exceed max_price_paise.",
            },
        )
    if spice_level_min is not None and spice_level_max is not None and spice_level_min > spice_level_max:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "VALIDATION_ERROR",
                "message": "spice_level_min cannot exceed spice_level_max.",
            },
        )


@router.get("/restaurants", response_model=RestaurantDiscoveryResponse)
def list_restaurants(
    city: Optional[str] = Query(default=None, max_length=100),
    cuisine: Optional[str] = Query(default=None, max_length=100),
    dish_query: Optional[str] = Query(default=None, max_length=100),
    restaurant_query: Optional[str] = Query(default=None, max_length=100),
    min_price_paise: Optional[int] = Query(default=None, ge=0),
    max_price_paise: Optional[int] = Query(default=None, gt=0),
    diet: Optional[DietQuery] = Query(default=None),
    allergens: Optional[list[str]] = Query(default=None),
    min_rating: Optional[float] = Query(default=None, ge=0, le=5),
    max_eta_minutes: Optional[int] = Query(default=None, gt=0, le=240),
    spice_level_min: Optional[int] = Query(default=None, ge=0, le=5),
    spice_level_max: Optional[int] = Query(default=None, ge=0, le=5),
    price_band: Optional[int] = Query(default=None, ge=1, le=4),
    open_only: bool = Query(default=True),
    conversation_id: Optional[uuid.UUID] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RestaurantDiscoveryResponse:
    """Discover restaurants matching user profile + request filters."""
    _validate_ranges(
        min_price_paise=min_price_paise,
        max_price_paise=max_price_paise,
        spice_level_min=spice_level_min,
        spice_level_max=spice_level_max,
    )
    profile = get_profile_for_user(db, user.user_id)
    eff_diet, eff_allergens = get_effective_safety_constraints(
        db, user.user_id, profile=profile, conversation_id=conversation_id
    )
    try:
        return search_restaurants(
            db,
            RestaurantSearchQuery(
                city=city,
                cuisine=cuisine,
                dish_query=dish_query,
                restaurant_query=restaurant_query,
                min_price_paise=min_price_paise,
                max_price_paise=max_price_paise,
                diet=diet,
                allergens=_split_allergens(allergens),
                min_rating=min_rating,
                max_eta_minutes=max_eta_minutes,
                spice_level_min=spice_level_min,
                spice_level_max=spice_level_max,
                price_band=price_band,
                open_only=open_only,
                page=page,
                page_size=page_size,
            ),
            profile_diet=eff_diet,
            profile_allergens=eff_allergens,
            user_city=profile.city if profile else None,
            user_lat=profile.lat if profile else None,
            user_lng=profile.lng if profile else None,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "VALIDATION_ERROR", "message": str(exc)},
        ) from exc


@router.get("/dishes", response_model=DishSearchResponse)
def list_dishes(
    q: Optional[str] = Query(default=None, max_length=100),
    restaurant_id: Optional[str] = Query(default=None, max_length=32),
    city: Optional[str] = Query(default=None, max_length=100),
    cuisine: Optional[str] = Query(default=None, max_length=100),
    min_price_paise: Optional[int] = Query(default=None, ge=0),
    max_price_paise: Optional[int] = Query(default=None, gt=0),
    diet: Optional[DietQuery] = Query(default=None),
    allergens: Optional[list[str]] = Query(default=None),
    spice_level_min: Optional[int] = Query(default=None, ge=0, le=5),
    spice_level_max: Optional[int] = Query(default=None, ge=0, le=5),
    available_only: bool = Query(default=True),
    open_only: bool = Query(default=True),
    conversation_id: Optional[uuid.UUID] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DishSearchResponse:
    """Search dishes deterministically by dish_id with DEC-05 safety enforcement."""
    _validate_ranges(
        min_price_paise=min_price_paise,
        max_price_paise=max_price_paise,
        spice_level_min=spice_level_min,
        spice_level_max=spice_level_max,
    )
    profile = get_profile_for_user(db, user.user_id)
    eff_diet, eff_allergens = get_effective_safety_constraints(
        db, user.user_id, profile=profile, conversation_id=conversation_id
    )
    try:
        return search_dishes(
            db,
            DishSearchQuery(
                query=q,
                restaurant_id=restaurant_id,
                city=city,
                cuisine=cuisine,
                min_price_paise=min_price_paise,
                max_price_paise=max_price_paise,
                diet=diet,
                allergens=_split_allergens(allergens),
                spice_level_min=spice_level_min,
                spice_level_max=spice_level_max,
                available_only=available_only,
                open_only=open_only,
                page=page,
                page_size=page_size,
            ),
            profile_diet=eff_diet,
            profile_allergens=eff_allergens,
            user_city=profile.city if profile else None,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "VALIDATION_ERROR", "message": str(exc)},
        ) from exc


@router.get("/restaurants/{restaurant_id}/menu", response_model=MenuResponse)
def read_restaurant_menu(
    restaurant_id: str,
    diet: Optional[DietQuery] = Query(default=None),
    allergens: Optional[list[str]] = Query(default=None),
    dish_query: Optional[str] = Query(default=None, max_length=100),
    veg_type: Optional[Literal["veg", "egg", "nonveg"]] = Query(default=None),
    available_only: bool = Query(default=True),
    conversation_id: Optional[uuid.UUID] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: Optional[int] = Query(default=None, ge=1, le=100),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MenuResponse:
    """Retrieve a restaurant's menu filtered deterministically by safety rules."""
    profile = get_profile_for_user(db, user.user_id)
    eff_diet, eff_allergens = get_effective_safety_constraints(
        db, user.user_id, profile=profile, conversation_id=conversation_id
    )
    try:
        return get_restaurant_menu(
            db,
            restaurant_id,
            profile_diet=eff_diet,
            profile_allergens=eff_allergens,
            request_diet=diet,
            request_allergens=_split_allergens(allergens),
            user_lat=profile.lat if profile else None,
            user_lng=profile.lng if profile else None,
            available_only=available_only,
            dish_query=dish_query,
            veg_type=veg_type,
            page=page,
            page_size=page_size,
        )
    except CatalogNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": str(exc)},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "VALIDATION_ERROR", "message": str(exc)},
        ) from exc
