"""Typed Pydantic request, response, and error contracts for Phase 4 order APIs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.schemas.catalog import ETABasis, PaginationMeta

MAX_CUSTOMER_INSTRUCTIONS_LENGTH = 500
HIGH_VALUE_THRESHOLD_PAISE = 200_000

OrderStatus = Literal[
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
]

OrderErrorCode = Literal[
    "CART_EMPTY",
    "RESTAURANT_CLOSED",
    "DISH_UNAVAILABLE",
    "DIETARY_CONFLICT",
    "ALLERGEN_CONFLICT",
    "UNKNOWN_ALLERGEN_COVERAGE",
    "AMBIGUOUS_SAFETY_CUE",
    "PRICE_CHANGED",
    "BUDGET_EXCEEDED",
    "HIGH_VALUE_CONFIRMATION_REQUIRED",
    "PREVIEW_NOT_FOUND",
    "PREVIEW_EXPIRED",
    "PREVIEW_STALE",
    "CONFIRMATION_NOT_FOUND",
    "CONFIRMATION_EXPIRED",
    "CONFIRMATION_STALE",
    "CONFIRMATION_ALREADY_USED",
    "ORDER_NOT_FOUND",
    "ORDER_NOT_CANCELLABLE",
    "INVALID_ORDER_TIMING",
    "DELIVERY_ADDRESS_REQUIRED",
    "HUMAN_APPROVAL_REQUIRED",
    "CONVERSATION_NOT_FOUND",
    "FORBIDDEN",
]


class OrderErrorDetail(BaseModel):
    """Machine-readable structured error detail for order operations."""

    code: OrderErrorCode
    message: str
    existing_order_id: Optional[uuid.UUID] = None
    details: dict[str, str | int | bool | None] = Field(default_factory=dict)


class OrderPreviewRequest(BaseModel):
    """Optional checkout preview context binding an active owned conversation."""

    model_config = ConfigDict(extra="forbid")

    conversation_id: Optional[uuid.UUID] = None


class OrderPreviewAcknowledgeRequest(BaseModel):
    """Independent acknowledgement flags for a specific preview session."""

    model_config = ConfigDict(extra="forbid")

    acknowledge_budget_exceeded: bool = False
    acknowledge_high_value: bool = False
    conversation_id: Optional[uuid.UUID] = None


class OrderPlaceRequest(BaseModel):
    """Atomic placement request bound to a single-use confirmation ID."""

    model_config = ConfigDict(extra="forbid")

    confirmation_id: uuid.UUID
    conversation_id: Optional[uuid.UUID] = None
    customer_instructions: Optional[str] = Field(
        default=None,
        max_length=MAX_CUSTOMER_INSTRUCTIONS_LENGTH,
    )

    @field_validator("customer_instructions")
    @classmethod
    def _normalize_instructions(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class OrderPreviewItemResponse(BaseModel):
    dish_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    quantity: StrictInt = Field(..., ge=1, le=50)
    unit_price_paise: StrictInt = Field(..., gt=0)
    unit_price_paise_at_add: StrictInt = Field(..., gt=0)
    price_changed: bool
    line_total_paise: StrictInt = Field(..., gt=0)
    prep_minutes: StrictInt = Field(..., gt=0)


class OrderPreviewResponse(BaseModel):
    """Preview snapshot; confirmation_id is issued ONLY when all acknowledgements pass."""

    preview_session_id: uuid.UUID
    confirmation_id: Optional[uuid.UUID] = None
    conversation_id: Optional[uuid.UUID] = None
    cart_version: StrictInt = Field(..., ge=1)
    restaurant_id: str
    restaurant_name: str
    items: list[OrderPreviewItemResponse]
    subtotal_paise: StrictInt = Field(..., gt=0)
    delivery_fee_paise: StrictInt = Field(..., ge=0)
    platform_fee_paise: StrictInt = Field(..., ge=0)
    gst_paise: StrictInt = Field(..., ge=0)
    total_paise: StrictInt = Field(..., gt=0)
    prep_minutes: StrictInt = Field(..., gt=0)
    eta_minutes: StrictInt = Field(..., gt=0)
    eta_basis: ETABasis
    eta_assumptions: str
    effective_budget_paise: Optional[StrictInt] = None
    budget_exceeded: bool = False
    budget_acknowledged: bool = False
    high_value_required: bool = False
    high_value_acknowledged: bool = False
    required_acknowledgements: list[OrderErrorCode] = Field(default_factory=list)
    price_drift_detected: bool = False
    cross_contamination_warning: bool = False
    approval_channel: str = "pending"
    delivery_address: Optional[str] = None
    delivery_city: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)
    expires_at: datetime


class OrderItemResponse(BaseModel):
    id: uuid.UUID
    dish_id: str
    dish_name: str
    veg_type: str
    jain_friendly: bool
    unit_price_paise: StrictInt = Field(..., gt=0)
    quantity: StrictInt = Field(..., ge=1, le=50)
    line_total_paise: StrictInt = Field(..., gt=0)


class OrderResponse(BaseModel):
    id: uuid.UUID
    order_number: str
    status: OrderStatus
    restaurant_id: str
    restaurant_name: str
    items: list[OrderItemResponse]
    subtotal_paise: StrictInt = Field(..., gt=0)
    delivery_fee_paise: StrictInt = Field(..., ge=0)
    platform_fee_paise: StrictInt = Field(..., ge=0)
    gst_paise: StrictInt = Field(..., ge=0)
    total_paise: StrictInt = Field(..., gt=0)
    prep_minutes: StrictInt = Field(..., gt=0)
    eta_minutes: StrictInt = Field(..., gt=0)
    eta_basis: ETABasis
    delivery_address: Optional[str] = None
    delivery_city: Optional[str] = None
    customer_instructions: Optional[str] = None
    placed_at: datetime
    cancelled_at: Optional[datetime] = None
    is_cancellable: bool


class OrderListResponse(BaseModel):
    items: list[OrderResponse]
    pagination: PaginationMeta
