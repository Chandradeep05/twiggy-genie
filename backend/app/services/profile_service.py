"""User profile domain service with ownership enforcement.

Transaction ownership:
    ``upsert_profile_for_user`` flushes changes without committing so callers
    (such as atomic eval-token creation) own the transaction boundary.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from app.db.models import Profile
from app.services.safety_service import SUPPORTED_DIETS, normalize_user_allergens


@dataclass(frozen=True)
class ProfileUpdateData:
    diet: str
    allergens: list[str]
    city: Optional[str] = None
    delivery_address: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    default_budget_paise: Optional[int] = None


def validate_profile_update(data: ProfileUpdateData) -> ProfileUpdateData:
    """Validate dietary enum, coordinates, budget, and allergen normalization."""
    if data.diet not in SUPPORTED_DIETS:
        raise ValueError(f"Unsupported diet: {data.diet!r}. Allowed: {sorted(SUPPORTED_DIETS)}")
    if (data.lat is None) != (data.lng is None):
        raise ValueError("Both lat and lng must be provided together, or both omitted.")
    if data.lat is not None and not (-90 <= data.lat <= 90):
        raise ValueError("Latitude must be between -90 and 90.")
    if data.lng is not None and not (-180 <= data.lng <= 180):
        raise ValueError("Longitude must be between -180 and 180.")
    if data.default_budget_paise is not None and data.default_budget_paise <= 0:
        raise ValueError("default_budget_paise must be a positive integer.")

    norm = normalize_user_allergens(data.allergens)
    # Keep normalized canonical + unsupported tokens so safety engine fails closed (DEC-05).
    combined_allergens = norm.canonical + norm.unsupported
    return ProfileUpdateData(
        diet=data.diet,
        allergens=combined_allergens,
        city=data.city.strip() if data.city else None,
        delivery_address=data.delivery_address.strip() if data.delivery_address else None,
        lat=data.lat,
        lng=data.lng,
        default_budget_paise=data.default_budget_paise,
    )


def get_profile_for_user(session: Session, user_id: uuid.UUID) -> Optional[Profile]:
    """Retrieve the profile belonging strictly to ``user_id``."""
    return session.get(Profile, user_id)


def upsert_profile_for_user(
    session: Session,
    user_id: uuid.UUID,
    data: ProfileUpdateData,
) -> Profile:
    """Create or update ``user_id``'s profile inside the caller's transaction (flush only)."""
    clean = validate_profile_update(data)
    profile = session.get(Profile, user_id)
    if profile is None:
        profile = Profile(
            user_id=user_id,
            diet=clean.diet,
            allergens=clean.allergens,
            city=clean.city,
            delivery_address=clean.delivery_address,
            lat=clean.lat,
            lng=clean.lng,
            default_budget_paise=clean.default_budget_paise,
        )
        session.add(profile)
    else:
        profile.diet = clean.diet
        profile.allergens = clean.allergens
        profile.city = clean.city
        profile.delivery_address = clean.delivery_address
        profile.lat = clean.lat
        profile.lng = clean.lng
        profile.default_budget_paise = clean.default_budget_paise
    session.flush()
    return profile
