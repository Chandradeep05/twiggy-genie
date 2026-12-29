"""Authenticated cart REST routes for Twiggy Genie (Phase 3.4).

Delegates all commerce, pricing, safety, idempotency, versioning, and
transaction ownership strictly to ``app.services.cart_service``.
"""

from __future__ import annotations

import logging

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.dependencies import AuthenticatedUser, get_current_user, get_current_user_jwt_only
from app.db.session import get_db
from app.schemas.cart import (
    CartClearRequest,
    CartErrorCode,
    CartErrorDetail,
    CartMutationRequest,
    CartResponse,
)
from app.services.cart_service import (
    CartServiceError,
    clear_cart,
    clear_cart_safety_constraints,
    mutate_cart,
    view_cart,
)

logger = logging.getLogger("twiggy.cart")

router = APIRouter(prefix="/api", tags=["cart"])

_CART_ERROR_STATUS_MAP: dict[CartErrorCode, int] = {
    "CART_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "DISH_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "DIFFERENT_RESTAURANT": status.HTTP_409_CONFLICT,
    "CART_VERSION_CONFLICT": status.HTTP_409_CONFLICT,
    "IDEMPOTENCY_CONFLICT": status.HTTP_409_CONFLICT,
    "PRICE_CHANGED": status.HTTP_409_CONFLICT,
    "RESTAURANT_CLOSED": status.HTTP_409_CONFLICT,
    "DISH_UNAVAILABLE": status.HTTP_409_CONFLICT,
    "QUANTITY_LIMIT_EXCEEDED": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "DIETARY_CONFLICT": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "ALLERGEN_CONFLICT": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "UNKNOWN_ALLERGEN_COVERAGE": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "AMBIGUOUS_SAFETY_CUE": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "INVALID_MUTATION": status.HTTP_422_UNPROCESSABLE_CONTENT,
}

_ERROR_RESPONSES = {
    401: {"description": "Missing or invalid authentication credentials."},
    404: {"model": CartErrorDetail, "description": "Cart or dish not found."},
    409: {
        "model": CartErrorDetail,
        "description": "Restaurant, version, idempotency, price, or availability conflict.",
    },
    422: {"description": "Request validation, quantity, or dietary/allergen safety error."},
    500: {"description": "Unexpected internal error (no sensitive details exposed)."},
}


def _map_cart_error(exc: CartServiceError) -> HTTPException:
    """Centralized domain-error to HTTP status/detail mapping."""
    http_status = _CART_ERROR_STATUS_MAP.get(exc.code, exc.http_status)
    return HTTPException(
        status_code=http_status,
        detail=exc.to_detail().model_dump(mode="json"),
    )


def _internal_cart_error(exc: Exception) -> HTTPException:
    """Log safely without exposing SQL, credentials, or stack traces to callers."""
    logger.error("cart_route_unexpected_error error_type=%s", type(exc).__name__)
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail={
            "code": "INTERNAL_ERROR",
            "message": "An unexpected error occurred while processing the cart request.",
        },
    )


@router.get("/cart", response_model=CartResponse, responses=_ERROR_RESPONSES)
def get_cart(
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    """Return the authenticated user's authoritative cart (read-only; virtual version 0 if absent)."""
    try:
        return view_cart(db, user.user_id)
    except CartServiceError as exc:
        raise _map_cart_error(exc) from exc
    except Exception as exc:
        raise _internal_cart_error(exc) from exc


@router.post("/cart/items", response_model=CartResponse, responses=_ERROR_RESPONSES)
def update_cart_item(
    payload: CartMutationRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    """Add, set, or remove (mode='set', quantity=0) a dish line in the authenticated user's cart."""
    try:
        return mutate_cart(db, user.user_id, payload)
    except CartServiceError as exc:
        raise _map_cart_error(exc) from exc
    except Exception as exc:
        raise _internal_cart_error(exc) from exc


@router.delete("/cart", response_model=CartResponse, responses=_ERROR_RESPONSES)
def delete_cart(
    payload: CartClearRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartResponse:
    """Clear all items and restaurant association from the authenticated user's cart."""
    try:
        preserve_safety = (user.auth_method != "supabase_jwt") or user.is_eval
        if preserve_safety:
            return clear_cart(
                db,
                user.user_id,
                payload,
                preserve_safety_constraints=True,
            )
        return clear_cart(db, user.user_id, payload)
    except CartServiceError as exc:
        raise _map_cart_error(exc) from exc
    except Exception as exc:
        raise _internal_cart_error(exc) from exc


@router.delete("/cart/restrictions", response_model=CartResponse, responses=_ERROR_RESPONSES)
def delete_cart_restrictions(
    clear_diet: bool = Query(default=True),
    clear_allergens: bool = Query(default=True),
    allergen: Optional[list[str]] = Query(default=None),
    user: AuthenticatedUser = Depends(get_current_user_jwt_only),
    db: Session = Depends(get_db),
) -> CartResponse:
    """Explicitly retract temporary cart-scoped diet and/or allergen restrictions."""
    try:
        return clear_cart_safety_constraints(
            db,
            user.user_id,
            clear_diet=clear_diet,
            clear_allergens=clear_allergens,
            remove_allergens=allergen,
        )
    except CartServiceError as exc:
        raise _map_cart_error(exc) from exc
    except Exception as exc:
        raise _internal_cart_error(exc) from exc
