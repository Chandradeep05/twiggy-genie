"""Phase 3.2 unit tests for typed Pydantic cart request/response/error schemas.

Pure schema validation and serialization tests — zero database dependency.
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.schemas.cart import (
    MAX_CART_ITEM_QUANTITY,
    MAX_MUTATION_ID_LENGTH,
    CartClearRequest,
    CartErrorDetail,
    CartItemResponse,
    CartMutationRequest,
    CartResponse,
    CartRestaurantSummary,
)


# ---------------------------------------------------------------------------
# CartMutationRequest tests
# ---------------------------------------------------------------------------


def test_mutation_request_valid_add_set_and_remove():
    r_add = CartMutationRequest(dish_id="D0001", quantity=2, mutation_id="m-1")
    assert r_add.mode == "add"
    assert r_add.quantity == 2
    assert r_add.expected_version is None

    r_set = CartMutationRequest(
        dish_id="D0001", quantity=50, mode="set", mutation_id="m-2", expected_version=0
    )
    assert r_set.mode == "set"
    assert r_set.quantity == MAX_CART_ITEM_QUANTITY
    assert r_set.expected_version == 0

    r_rm = CartMutationRequest(dish_id="D0001", quantity=0, mode="set", mutation_id="m-3")
    assert r_rm.quantity == 0
    assert r_rm.mode == "set"


def test_mutation_request_rejects_add_zero_and_invalid_quantities():
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=0, mode="add", mutation_id="m-1")
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=-1, mode="set", mutation_id="m-1")
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=51, mode="add", mutation_id="m-1")
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=True, mode="add", mutation_id="m-1")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=False, mode="set", mutation_id="m-1")  # type: ignore[arg-type]


def test_mutation_request_rejects_invalid_mutation_id_mode_and_version():
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="")
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="   ")
    with pytest.raises(ValidationError):
        CartMutationRequest(
            dish_id="D0001", quantity=1, mutation_id="x" * (MAX_MUTATION_ID_LENGTH + 1)
        )
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=1, mode="replace", mutation_id="m-1")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-1", expected_version=-1)
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-1", expected_version=True)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "extra_field",
    [
        {"user_id": str(uuid.uuid4())},
        {"cart_id": str(uuid.uuid4())},
        {"restaurant_id": "R001"},
        {"price_paise": 100},
        {"subtotal_paise": 100},
        {"total_paise": 100},
    ],
)
def test_mutation_request_forbids_client_authoritative_fields(extra_field):
    with pytest.raises(ValidationError):
        CartMutationRequest(dish_id="D0001", quantity=1, mutation_id="m-1", **extra_field)


# ---------------------------------------------------------------------------
# CartClearRequest tests
# ---------------------------------------------------------------------------


def test_clear_request_validation():
    ok = CartClearRequest(mutation_id="clr-1", expected_version=0)
    assert ok.expected_version == 0

    with pytest.raises(ValidationError):
        CartClearRequest()  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        CartClearRequest(mutation_id="")
    with pytest.raises(ValidationError):
        CartClearRequest(mutation_id="   ")
    with pytest.raises(ValidationError):
        CartClearRequest(mutation_id="clr-1", expected_version=-1)
    with pytest.raises(ValidationError):
        CartClearRequest(mutation_id="clr-1", user_id=str(uuid.uuid4()))  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# Response & error schema tests
# ---------------------------------------------------------------------------


def test_empty_cart_virtual_version_zero_response():
    empty = CartResponse(
        cart_id=None,
        version=0,
        restaurant_id=None,
        restaurant=None,
        items=[],
        subtotal_paise=0,
        delivery_fee_paise=0,
        platform_fee_paise=0,
        gst_paise=0,
        total_paise=0,
    )
    dumped = empty.model_dump(mode="json")
    assert dumped["cart_id"] is None
    assert dumped["version"] == 0
    assert dumped["restaurant"] is None
    assert dumped["total_paise"] == 0
    assert dumped["delivery_fee_paise"] == 0


def test_persisted_cart_response_with_price_drift_and_stale_reasons():
    cart_id = uuid.uuid4()
    item_id = uuid.uuid4()
    rest = CartRestaurantSummary(
        id="R001",
        name="Spice Route",
        city="Bengaluru",
        cuisine="North Indian",
        open_hours="10:00-23:00",
        timezone="Asia/Kolkata",
        currently_open=True,
        eta_minutes=35,
        eta_basis="city_estimate",
        eta_assumptions="City-level 20-min fallback + prep time.",
    )
    assert "description" not in CartRestaurantSummary.model_fields

    item = CartItemResponse(
        cart_item_id=item_id,
        dish_id="D0001",
        name="Paneer Wrap",
        veg_type="veg",
        jain_friendly=False,
        quantity=2,
        unit_price_paise=22000,
        unit_price_paise_at_add=20000,
        price_changed=True,
        line_subtotal_paise=44000,
        is_available=True,
        safety_status="UNKNOWN_ALLERGEN_COVERAGE",
        safety_reason="Dish allergen list is not verified complete.",
        cross_contamination_warning=True,
        stale_reasons=["PRICE_CHANGED", "UNKNOWN_ALLERGEN_COVERAGE"],
    )
    cart = CartResponse(
        cart_id=cart_id,
        version=1,
        restaurant_id="R001",
        restaurant=rest,
        items=[item],
        subtotal_paise=44000,
        delivery_fee_paise=3000,
        platform_fee_paise=0,
        gst_paise=0,
        total_paise=47000,
        has_stale_items=True,
        stale_reasons=["PRICE_CHANGED", "UNKNOWN_ALLERGEN_COVERAGE"],
        cross_contamination_warning=True,
        warnings=["Menu price changed since item was added."],
    )
    dumped = cart.model_dump(mode="json")
    assert dumped["version"] == 1
    assert dumped["total_paise"] == 47000
    assert dumped["items"][0]["price_changed"] is True
    assert dumped["items"][0]["stale_reasons"] == ["PRICE_CHANGED", "UNKNOWN_ALLERGEN_COVERAGE"]

    err = CartErrorDetail(
        code="DIFFERENT_RESTAURANT",
        message="Cart already contains items from R001.",
        details={"current_restaurant_id": "R001", "requested_restaurant_id": "R002"},
    )
    assert err.model_dump()["code"] == "DIFFERENT_RESTAURANT"
