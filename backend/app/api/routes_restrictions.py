"""Authenticated routes for inspecting and promoting layered safety restrictions."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.dependencies import AuthenticatedUser, get_current_user, get_current_user_jwt_only
from app.db.session import get_db
from app.schemas.restrictions import (
    ClarifyRestrictionsRequest,
    ClarifyRestrictionsResponse,
    ProfileRestrictionsSummary,
    PromoteRestrictionsRequest,
    PromoteRestrictionsResponse,
    RestrictionsSummaryResponse,
)
from app.services.cart_service import (
    CartServiceError,
    get_user_restrictions_summary,
    promote_restrictions_to_profile,
    resolve_safety_clarification,
)
from app.services.safety_service import normalize_user_allergens

router = APIRouter(prefix="/api/restrictions", tags=["restrictions"])


@router.get("", response_model=RestrictionsSummaryResponse)
def read_restrictions(
    conversation_id: Optional[uuid.UUID] = Query(default=None),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RestrictionsSummaryResponse:
    """Return persistent profile, active cart, and optional conversation restriction scopes."""
    try:
        return get_user_restrictions_summary(
            db, user.user_id, conversation_id=conversation_id
        )
    except CartServiceError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_detail().model_dump(mode="json"),
        ) from exc


@router.post("/promote", response_model=PromoteRestrictionsResponse)
def promote_restrictions(
    payload: PromoteRestrictionsRequest,
    user: AuthenticatedUser = Depends(get_current_user_jwt_only),
    db: Session = Depends(get_db),
) -> PromoteRestrictionsResponse:
    """Explicitly promote temporary cart/conversation restrictions to persistent Profile."""
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "EXPLICIT_CONFIRMATION_REQUIRED",
                "message": "Promoting restrictions to your persistent profile requires confirm=true.",
            },
        )
    try:
        updated_profile, summary = promote_restrictions_to_profile(
            db,
            user.user_id,
            promote_diet=payload.promote_diet,
            allergens=payload.allergens,
            conversation_id=payload.conversation_id,
            clear_temporary_after_promote=payload.clear_temporary_after_promote,
        )
    except CartServiceError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_detail().model_dump(mode="json"),
        ) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "VALIDATION_ERROR", "message": str(exc)},
        ) from exc

    norm = normalize_user_allergens(updated_profile.allergens)
    return PromoteRestrictionsResponse(
        profile=ProfileRestrictionsSummary(
            diet=updated_profile.diet,
            allergens=list(updated_profile.allergens or []),
            unsupported_allergens=norm.unsupported,
        ),
        restrictions=summary,
    )


@router.post("/clarify", response_model=ClarifyRestrictionsResponse)
def clarify_restrictions(
    payload: ClarifyRestrictionsRequest,
    user: AuthenticatedUser = Depends(get_current_user_jwt_only),
    db: Session = Depends(get_db),
) -> ClarifyRestrictionsResponse:
    """Explicitly confirm or dismiss a pending ambiguous food-safety clarification (web JWT only)."""
    if not payload.confirm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "EXPLICIT_CONFIRMATION_REQUIRED",
                "message": "Resolving a safety clarification requires confirm=true.",
            },
        )
    try:
        summary = resolve_safety_clarification(
            db,
            user.user_id,
            confirm=payload.confirm,
            action=payload.action,
            applies_to_order=payload.applies_to_order,
            diet=payload.diet,
            allergens=payload.allergens,
            conversation_id=payload.conversation_id,
        )
    except CartServiceError as exc:
        raise HTTPException(
            status_code=exc.http_status,
            detail=exc.to_detail().model_dump(mode="json"),
        ) from exc
    return ClarifyRestrictionsResponse(
        resolved=True,
        action=payload.action,
        restrictions=summary,
    )
