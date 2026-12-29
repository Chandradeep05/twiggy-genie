"""Typed Pydantic request, response, and error contracts for Phase 3 cart APIs.

Design notes:
- Request schemas use ``extra="forbid"`` so client-supplied authoritative fields
  (``user_id``, ``cart_id``, ``restaurant_id``, prices, totals) are rejected.
- ``quantity`` and ``expected_version`` use ``StrictInt`` so booleans are rejected.
- Pricing calculation, safety evaluation, idempotency execution, and lock/version
  management belong exclusively to ``CartService`` (Step 3.3), never to schemas.
- ``restaurants.description`` is intentionally omitted from all response DTOs.
"""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from app.schemas.catalog import ETABasis
from app.schemas.restrictions import PendingClarificationSummary

MAX_CART_ITEM_QUANTITY = 50
MAX_MUTATION_ID_LENGTH = 128
MAX_DISH_ID_LENGTH = 32

CartMutationMode = Literal["add", "set"]

CartErrorCode = Literal[
    "CART_NOT_FOUND",
    "CONVERSATION_NOT_FOUND",
    "PROFILE_NOT_FOUND",
    "DISH_NOT_FOUND",
    "DIFFERENT_RESTAURANT",
    "CART_VERSION_CONFLICT",
    "IDEMPOTENCY_CONFLICT",
    "QUANTITY_LIMIT_EXCEEDED",
    "RESTAURANT_CLOSED",
    "DISH_UNAVAILABLE",
    "DIETARY_CONFLICT",
    "ALLERGEN_CONFLICT",
    "UNKNOWN_ALLERGEN_COVERAGE",
    "AMBIGUOUS_SAFETY_CUE",
    "PRICE_CHANGED",
    "INVALID_MUTATION",
]


def _strip_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty or whitespace only.")
    return cleaned


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class CartMutationRequest(BaseModel):
    """Request contract for adding, setting, or removing a cart item (by dish_id)."""

    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(
        ...,
        min_length=1,
        max_length=MAX_DISH_ID_LENGTH,
        description="Authoritative dish identifier (never dish name).",
    )
    quantity: StrictInt = Field(
        ...,
        ge=0,
        le=MAX_CART_ITEM_QUANTITY,
        description="Units to add or set. Zero removes the item when mode='set'.",
    )
    mode: CartMutationMode = Field(
        default="add",
        description="'add' increments current quantity; 'set' replaces it (0 removes).",
    )
    mutation_id: str = Field(
        ...,
        min_length=1,
        max_length=MAX_MUTATION_ID_LENGTH,
        description="Client-supplied retry-safe mutation identifier.",
    )
    expected_version: Optional[StrictInt] = Field(
        default=None,
        ge=0,
        description="Optional optimistic concurrency check (0 for unpersisted empty cart).",
    )
    diet: Optional[Literal["veg", "egg", "nonveg", "jain"]] = Field(
        default=None,
        description="Optional stricter dietary restriction to persist across the active cart/session.",
    )
    allergens: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Optional additional allergen restrictions to persist across the active cart/session.",
    )

    @field_validator("dish_id")
    @classmethod
    def _validate_dish_id(cls, value: str) -> str:
        return _strip_non_empty(value, "dish_id")

    @field_validator("mutation_id")
    @classmethod
    def _validate_mutation_id(cls, value: str) -> str:
        return _strip_non_empty(value, "mutation_id")

    @model_validator(mode="after")
    def _validate_add_nonzero(self) -> "CartMutationRequest":
        if self.mode == "add" and self.quantity == 0:
            raise ValueError("quantity must be at least 1 when mode='add'; use mode='set' with 0 to remove.")
        return self


class CartClearRequest(BaseModel):
    """Request contract for clearing the authenticated user's cart."""

    model_config = ConfigDict(extra="forbid")

    mutation_id: str = Field(
        ...,
        min_length=1,
        max_length=MAX_MUTATION_ID_LENGTH,
        description="Client-supplied retry-safe mutation identifier.",
    )
    expected_version: Optional[StrictInt] = Field(
        default=None,
        ge=0,
        description="Optional optimistic concurrency check (0 for unpersisted empty cart).",
    )

    @field_validator("mutation_id")
    @classmethod
    def _validate_mutation_id(cls, value: str) -> str:
        return _strip_non_empty(value, "mutation_id")


# ---------------------------------------------------------------------------
# Structured error contract
# ---------------------------------------------------------------------------


class CartErrorDetail(BaseModel):
    """Machine-readable structured error detail for cart operations."""

    code: CartErrorCode
    message: str
    details: dict[str, str | int | bool | None] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class CartRestaurantSummary(BaseModel):
    """Minimal safe restaurant context for an active cart (no description field)."""

    id: str
    name: str
    city: str
    cuisine: str
    open_hours: str
    timezone: str
    currently_open: bool
    eta_minutes: StrictInt = Field(..., ge=0)
    eta_basis: ETABasis
    eta_assumptions: str


class CartItemResponse(BaseModel):
    """Authoritative line-item view with live price and drift snapshot."""

    cart_item_id: uuid.UUID
    dish_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    quantity: StrictInt = Field(..., ge=1, le=MAX_CART_ITEM_QUANTITY)
    unit_price_paise: StrictInt = Field(
        ..., gt=0, description="Current authoritative live dish price in integer paise."
    )
    unit_price_paise_at_add: StrictInt = Field(
        ..., gt=0, description="Non-authoritative price snapshot captured when first added."
    )
    price_changed: bool
    line_subtotal_paise: StrictInt = Field(..., gt=0)
    is_available: bool
    safety_status: str
    safety_reason: str
    cross_contamination_warning: bool
    stale_reasons: list[CartErrorCode] = Field(default_factory=list)


class CartResponse(BaseModel):
    """Authoritative cart contract (empty unpersisted cart: cart_id=None, version=0)."""

    cart_id: Optional[uuid.UUID] = None
    version: StrictInt = Field(
        ...,
        ge=0,
        description="Virtual version 0 when unpersisted; starts at 1 once persisted.",
    )
    restaurant_id: Optional[str] = None
    restaurant: Optional[CartRestaurantSummary] = None
    items: list[CartItemResponse] = Field(default_factory=list)
    subtotal_paise: StrictInt = Field(..., ge=0)
    delivery_fee_paise: StrictInt = Field(
        ...,
        ge=0,
        description="3000 paise for non-empty cart; 0 for empty cart (simulation policy).",
    )
    platform_fee_paise: StrictInt = Field(..., ge=0, description="0 paise (simulation policy).")
    gst_paise: StrictInt = Field(..., ge=0, description="0 paise (simulation policy).")
    total_paise: StrictInt = Field(..., ge=0)
    is_simulation_policy: bool = True
    has_stale_items: bool = False
    stale_reasons: list[CartErrorCode] = Field(default_factory=list)
    cross_contamination_warning: bool = False
    active_diet: Optional[str] = None
    active_allergens: list[str] = Field(default_factory=list)
    pending_clarification: Optional[PendingClarificationSummary] = None
    warnings: list[str] = Field(default_factory=list)
    idempotent_replay: bool = False
