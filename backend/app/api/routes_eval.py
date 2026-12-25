"""Evaluation token provisioning endpoint (atomic DB tx, IP rate limit, HMAC-SHA256)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.rate_limit import eval_token_rate_limiter, extract_client_ip
from app.auth.token_auth import issue_api_token
from app.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db
from app.services.profile_service import ProfileUpdateData, upsert_profile_for_user
from app.services.safety_service import normalize_user_allergens

router = APIRouter(prefix="/api/eval", tags=["evaluation"])

DietType = Literal["veg", "egg", "nonveg", "jain"]


class EvalTokenRequest(BaseModel):
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: Optional[str] = Field(default=None, max_length=100)
    # Budget in integer INR rupees per PRD §5 M1 example (`"budget": 500`); stored as paise.
    budget: Optional[int] = Field(default=None, gt=0)


class EvalTokenResponse(BaseModel):
    token: str
    token_type: Literal["bearer"] = "bearer"
    user_id: uuid.UUID
    expires_at: datetime
    diet: str
    allergens: list[str]
    unsupported_allergens: list[str]
    city: Optional[str]
    default_budget_paise: Optional[int]


@router.post("/token", response_model=EvalTokenResponse, status_code=status.HTTP_201_CREATED)
def create_eval_token(
    payload: EvalTokenRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> EvalTokenResponse:
    """Atomically provision an isolated eval user, profile, and hashed opaque bearer token.

    - Checks required configuration (`TOKEN_PEPPER`) BEFORE consuming rate-limit quota.
    - Extracts client IP safely (`X-Forwarded-For` trusted only when `trusted_proxy_hops > 0`).
    - Owns a single atomic DB transaction: rollback ensures zero orphaned users/profiles.
    """
    if not settings.token_pepper or not settings.token_pepper.get_secret_value().strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "AUTH_UNCONFIGURED", "message": "Token pepper is not configured."},
        )

    client_ip = extract_client_ip(request, trusted_proxy_hops=settings.trusted_proxy_hops)
    if not eval_token_rate_limiter.allow(client_ip, settings.eval_token_rate_limit_per_min):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"code": "RATE_LIMITED", "message": "Too many evaluation token requests."},
        )

    try:
        eval_user = User(
            id=uuid.uuid4(),
            email=None,
            auth_provider="eval",
            is_eval=True,
        )
        db.add(eval_user)
        db.flush()

        budget_paise = payload.budget * 100 if payload.budget is not None else None
        profile = upsert_profile_for_user(
            db,
            eval_user.id,
            ProfileUpdateData(
                diet=payload.diet,
                allergens=payload.allergens,
                city=payload.city,
                default_budget_paise=budget_paise,
            ),
        )

        issued = issue_api_token(
            db,
            eval_user.id,
            settings,
            scope="eval",
            label="eval-token",
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    norm = normalize_user_allergens(profile.allergens)
    return EvalTokenResponse(
        token=issued.plaintext_token,
        user_id=eval_user.id,
        expires_at=issued.expires_at,
        diet=profile.diet,
        allergens=profile.allergens,
        unsupported_allergens=norm.unsupported,
        city=profile.city,
        default_budget_paise=profile.default_budget_paise,
    )
