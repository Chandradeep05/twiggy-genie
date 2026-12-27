"""Authenticated Phase 4 order REST routes (thin adapters over OrderService)."""

from __future__ import annotations

import logging
import uuid

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.db.session import get_db
from app.schemas.order import (
    OrderErrorDetail,
    OrderListResponse,
    OrderPlaceRequest,
    OrderPreviewAcknowledgeRequest,
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderResponse,
)
from app.services.order_service import (
    OrderServiceError,
    acknowledge_preview,
    cancel_order,
    get_order,
    list_orders,
    place_order,
    preview_order,
)

logger = logging.getLogger("twiggy.orders")

router = APIRouter(prefix="/api/orders", tags=["orders"])

_ERROR_RESPONSES = {
    401: {"description": "Missing or invalid authentication credentials."},
    404: {"model": OrderErrorDetail, "description": "Order, preview, or confirmation not found."},
    409: {"model": OrderErrorDetail, "description": "State, version, expiry, duplicate, or cancellation conflict."},
    422: {"description": "Validation, empty cart, or dietary/allergen safety error."},
    500: {"description": "Unexpected internal error."},
}


def _map_order_error(exc: OrderServiceError) -> HTTPException:
    return HTTPException(
        status_code=exc.http_status,
        detail=exc.to_detail().model_dump(mode="json"),
    )


def _internal_order_error(exc: Exception) -> HTTPException:
    logger.error("order_route_unexpected_error error_type=%s", type(exc).__name__)
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail={
            "code": "INTERNAL_ERROR",
            "message": "An unexpected error occurred while processing the order request.",
        },
    )


@router.post("/preview", response_model=OrderPreviewResponse, responses=_ERROR_RESPONSES)
def post_order_preview(
    payload: Optional[OrderPreviewRequest] = None,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderPreviewResponse:
    is_eval = user.auth_method == "opaque_token" and user.is_eval
    channel = "eval_mcp" if is_eval else ("web_human" if user.auth_method == "supabase_jwt" else "pending")
    conversation_id = payload.conversation_id if payload is not None else None
    try:
        return preview_order(
            db,
            user.user_id,
            is_eval=is_eval,
            approval_channel=channel,
            conversation_id=conversation_id,
        )
    except OrderServiceError as exc:
        raise _map_order_error(exc) from exc
    except Exception as exc:
        raise _internal_order_error(exc) from exc


@router.post(
    "/preview/{preview_session_id}/acknowledge",
    response_model=OrderPreviewResponse,
    responses=_ERROR_RESPONSES,
)
def post_order_preview_acknowledge(
    preview_session_id: uuid.UUID,
    payload: OrderPreviewAcknowledgeRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderPreviewResponse:
    is_eval = user.auth_method == "opaque_token" and user.is_eval
    channel = "eval_mcp" if is_eval else ("web_human" if user.auth_method == "supabase_jwt" else "mcp")
    try:
        return acknowledge_preview(
            db,
            user.user_id,
            preview_session_id,
            payload,
            is_eval=is_eval,
            approval_channel=channel,
            conversation_id=payload.conversation_id,
        )
    except OrderServiceError as exc:
        raise _map_order_error(exc) from exc
    except Exception as exc:
        raise _internal_order_error(exc) from exc


@router.post("/confirm", response_model=OrderResponse, responses=_ERROR_RESPONSES)
def post_order_confirm(
    payload: OrderPlaceRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderResponse:
    is_eval = user.auth_method == "opaque_token" and user.is_eval
    channel = "eval_mcp" if is_eval else ("web_human" if user.auth_method == "supabase_jwt" else "mcp")
    try:
        return place_order(
            db,
            user.user_id,
            payload,
            is_eval=is_eval,
            caller_channel=channel,
            conversation_id=payload.conversation_id,
        )
    except OrderServiceError as exc:
        raise _map_order_error(exc) from exc
    except Exception as exc:
        raise _internal_order_error(exc) from exc


@router.get("", response_model=OrderListResponse, responses=_ERROR_RESPONSES)
def get_orders(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderListResponse:
    try:
        return list_orders(db, user.user_id, page=page, page_size=page_size)
    except OrderServiceError as exc:
        raise _map_order_error(exc) from exc
    except Exception as exc:
        raise _internal_order_error(exc) from exc


@router.get("/{order_id}", response_model=OrderResponse, responses=_ERROR_RESPONSES)
def get_order_by_id(
    order_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderResponse:
    try:
        return get_order(db, user.user_id, order_id)
    except OrderServiceError as exc:
        raise _map_order_error(exc) from exc
    except Exception as exc:
        raise _internal_order_error(exc) from exc


@router.post("/{order_id}/cancel", response_model=OrderResponse, responses=_ERROR_RESPONSES)
def post_order_cancel(
    order_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderResponse:
    try:
        return cancel_order(db, user.user_id, order_id)
    except OrderServiceError as exc:
        raise _map_order_error(exc) from exc
    except Exception as exc:
        raise _internal_order_error(exc) from exc
