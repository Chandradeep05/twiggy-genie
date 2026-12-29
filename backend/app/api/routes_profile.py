"""Authenticated user identity and profile REST routes."""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.dependencies import AuthenticatedUser, get_current_user, get_current_user_jwt_only
from app.db.session import get_db
from app.services.cart_service import sync_safety_mirrors_after_profile_update
from app.services.profile_service import (
    ProfileUpdateData,
    get_profile_for_user,
    upsert_profile_for_user,
)
from app.services.safety_service import normalize_user_allergens

router = APIRouter(prefix="/api", tags=["auth-profile"])

DietType = Literal["veg", "egg", "nonveg", "jain"]


class CurrentUserResponse(BaseModel):
    user_id: uuid.UUID
    auth_method: str
    is_eval: bool


class ProfilePayload(BaseModel):
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: Optional[str] = Field(default=None, max_length=100)
    delivery_address: Optional[str] = Field(default=None, max_length=500)
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lng: Optional[float] = Field(default=None, ge=-180, le=180)
    default_budget_paise: Optional[int] = Field(default=None, gt=0)


class ProfileResponse(BaseModel):
    user_id: uuid.UUID
    diet: str
    allergens: list[str]
    unsupported_allergens: list[str]
    city: Optional[str]
    delivery_address: Optional[str]
    lat: Optional[float]
    lng: Optional[float]
    default_budget_paise: Optional[int]


@router.get("/auth/me", response_model=CurrentUserResponse)
def auth_me(user: AuthenticatedUser = Depends(get_current_user)) -> CurrentUserResponse:
    """Return the authenticated user's identity derived solely from verified auth."""
    return CurrentUserResponse(
        user_id=user.user_id,
        auth_method=user.auth_method,
        is_eval=user.is_eval,
    )


@router.get("/profile", response_model=ProfileResponse)
def read_profile(
    user: AuthenticatedUser = Depends(get_current_user_jwt_only),
    db: Session = Depends(get_db),
) -> ProfileResponse:
    """Return the authenticated web user's profile (no caller-supplied user_id)."""
    profile = get_profile_for_user(db, user.user_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NOT_FOUND", "message": "Profile not yet created."},
        )
    norm = normalize_user_allergens(profile.allergens)
    return ProfileResponse(
        user_id=profile.user_id,
        diet=profile.diet,
        allergens=profile.allergens,
        unsupported_allergens=norm.unsupported,
        city=profile.city,
        delivery_address=profile.delivery_address,
        lat=profile.lat,
        lng=profile.lng,
        default_budget_paise=profile.default_budget_paise,
    )


@router.put("/profile", response_model=ProfileResponse)
def update_profile(
    payload: ProfilePayload,
    user: AuthenticatedUser = Depends(get_current_user_jwt_only),
    db: Session = Depends(get_db),
) -> ProfileResponse:
    """Create or update the authenticated web user's profile."""
    try:
        profile = upsert_profile_for_user(
            db,
            user.user_id,
            ProfileUpdateData(
                diet=payload.diet,
                allergens=payload.allergens,
                city=payload.city,
                delivery_address=payload.delivery_address,
                lat=payload.lat,
                lng=payload.lng,
                default_budget_paise=payload.default_budget_paise,
            ),
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "VALIDATION_ERROR", "message": str(exc)},
        ) from exc

    sync_safety_mirrors_after_profile_update(db, user.user_id)
    db.commit()
    db.refresh(profile)
    norm = normalize_user_allergens(profile.allergens)
    return ProfileResponse(
        user_id=profile.user_id,
        diet=profile.diet,
        allergens=profile.allergens,
        unsupported_allergens=norm.unsupported,
        city=profile.city,
        delivery_address=profile.delivery_address,
        lat=profile.lat,
        lng=profile.lng,
        default_budget_paise=profile.default_budget_paise,
    )
