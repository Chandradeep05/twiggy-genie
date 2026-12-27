"""Authoritative 7-tool allowlist and execution dispatcher for Genie (Phase 6.3).

Security boundary (DEC-11):
    ``place_order`` is EXPLICITLY EXCLUDED from the web Genie agent allowlist.
    Web order placement occurs exclusively via ``POST /api/orders/confirm``.
    External MCP's 8-tool contract remains untouched in ``backend/app/mcp/``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from app.ai.provider import ToolSchema
from app.schemas.cart import CartMutationMode, CartMutationRequest
from app.services.cart_service import (
    CartServiceError,
    mutate_cart,
    record_session_safety_constraints,
    view_cart,
)
from app.services.catalog_service import (
    CatalogNotFoundError,
    RestaurantSearchQuery,
    get_restaurant_menu,
)
from app.services.catalog_service import (
    search_restaurants as catalog_search_restaurants,
)
from app.services.order_service import (
    OrderServiceError,
    get_order,
    list_orders,
)
from app.services.order_service import cancel_order as order_cancel_order
from app.services.order_service import preview_order as order_preview_order
from app.services.profile_service import get_profile_for_user

logger = logging.getLogger("twiggy.genie.tools")

GENIE_ALLOWED_TOOLS: tuple[str, ...] = (
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "track_order",
    "cancel_order",
)
_ALLOWED_TOOL_SET: frozenset[str] = frozenset(GENIE_ALLOWED_TOOLS)

MAX_TOOL_PAYLOAD_BYTES = 12_000
MAX_COMPACT_LIST_ITEMS = 15

DietLiteral = Literal["veg", "egg", "nonveg", "jain"]


# ---------------------------------------------------------------------------
# Strict Pydantic input schemas (extra="forbid")
# ---------------------------------------------------------------------------


CANONICAL_CUISINES: tuple[str, ...] = (
    "South Indian",
    "North Indian",
    "Chinese",
    "Biryani",
    "Street Food",
    "Healthy",
    "Seafood",
    "Desserts",
)

GENERIC_MEAL_QUERY_TERMS: frozenset[str] = frozenset(
    {
        "dinner",
        "lunch",
        "breakfast",
        "brunch",
        "meal",
        "meals",
        "food",
        "snack",
        "snacks",
    }
)

GENERIC_DESCRIPTOR_QUERY_TERMS: frozenset[str] = frozenset(
    {
        "light",
        "heavy",
        "spicy",
        "mild",
        "healthy",
        "fresh",
        "quick",
        "cheap",
        "tasty",
        "nice",
        "good",
        "something",
    }
)

_NON_DISH_QUERY_TERMS: frozenset[str] = GENERIC_MEAL_QUERY_TERMS | GENERIC_DESCRIPTOR_QUERY_TERMS

DESSERT_CATEGORY_ALIASES: frozenset[str] = frozenset(
    {"dessert", "desserts", "sweet", "sweets"}
)


def normalize_dish_query(dish_query: str | None) -> str | None:
    """Drop bare generic meal-time words and descriptors so they never act as dish filters."""
    if dish_query is None:
        return None
    stripped = dish_query.strip()
    if not stripped:
        return None
    if stripped.lower() in _NON_DISH_QUERY_TERMS:
        return None
    return stripped


def normalize_search_filters(
    cuisine: str | None,
    dish_query: str | None,
) -> tuple[str | None, str | None]:
    """Normalize search cuisine/dish_query consistently across Genie and MCP."""
    norm_cuisine = cuisine.strip() if isinstance(cuisine, str) and cuisine.strip() else None
    raw_dish = dish_query.strip() if isinstance(dish_query, str) and dish_query.strip() else None
    if raw_dish is not None and raw_dish.lower() in DESSERT_CATEGORY_ALIASES:
        if norm_cuisine is None:
            return "Desserts", None
        return norm_cuisine, None
    return norm_cuisine, normalize_dish_query(raw_dish)


class _SearchRestaurantsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: str | None = Field(default=None, max_length=100)
    cuisine: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "Optional canonical cuisine filter. Supported values: "
            "'South Indian', 'North Indian', 'Chinese', 'Biryani', "
            "'Street Food', 'Healthy', 'Seafood', 'Desserts'."
        ),
    )
    dish_query: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "Specific dish name or meaningful dish substring only (e.g., 'chicken biryani', "
            "'prawn curry', 'masala dosa', 'fried rice'). Leave null for meal-time words "
            "('lunch', 'dinner', 'breakfast'), generic adjectives ('light', 'spicy', "
            "'healthy'), category words ('dessert' — use cuisine='Desserts'), or restaurant names."
        ),
    )
    min_price_paise: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Optional minimum dish price in integer paise (1 INR = 100 paise; e.g., "
            "₹150 = 15000 paise). Convert user-stated INR rupee amounts by multiplying by 100."
        ),
    )
    max_price_paise: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Optional maximum dish price in integer paise (1 INR = 100 paise; e.g., "
            "₹300 = 30000 paise, ₹350 = 35000 paise, ₹150 = 15000 paise). Convert user-stated "
            "INR rupee amounts by multiplying by 100; do not multiply values already in paise."
        ),
    )
    diet: DietLiteral | None = None
    allergens: list[str] = Field(default_factory=list, max_length=20)
    min_rating: float | None = Field(default=None, ge=0.0, le=5.0)
    max_eta_minutes: int | None = Field(default=None, ge=1)
    spice_level_min: int | None = Field(default=None, ge=0, le=5)
    spice_level_max: int | None = Field(default=None, ge=0, le=5)
    price_band: int | None = Field(default=None, ge=1, le=4)
    open_only: bool = True
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=20)


class _GetMenuArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restaurant_id: str = Field(..., min_length=1, max_length=32)
    diet: DietLiteral | None = None
    allergens: list[str] = Field(default_factory=list, max_length=20)
    available_only: bool = True


class _AddToCartArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(..., min_length=1, max_length=32)
    quantity: int = Field(..., ge=0, le=50)
    mode: CartMutationMode = "add"
    expected_version: int | None = Field(default=None, ge=0)
    diet: DietLiteral | None = None
    allergens: list[str] = Field(default_factory=list, max_length=20)


class _PreviewOrderArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diet: DietLiteral | None = None
    allergens: list[str] = Field(default_factory=list, max_length=20)


class _EmptyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _TrackOrderArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str | None = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=20)


class _CancelOrderArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(..., min_length=1, max_length=64)


def _schema_for(model: type[BaseModel]) -> dict[str, Any]:
    raw = model.model_json_schema()
    raw.pop("title", None)
    return raw


GENIE_TOOL_SCHEMAS: tuple[ToolSchema, ...] = (
    ToolSchema(
        name="search_restaurants",
        description="Discover restaurants and up to 3 matching safe dishes per restaurant.",
        parameters=_schema_for(_SearchRestaurantsArgs),
    ),
    ToolSchema(
        name="get_menu",
        description="Retrieve a restaurant's menu keyed strictly by dish_id with safety filtering.",
        parameters=_schema_for(_GetMenuArgs),
    ),
    ToolSchema(
        name="add_to_cart",
        description="Add, update, or remove (mode='set', quantity=0) a dish in the cart by dish_id.",
        parameters=_schema_for(_AddToCartArgs),
    ),
    ToolSchema(
        name="view_cart",
        description="Return the authenticated user's authoritative cart state and live totals.",
        parameters=_schema_for(_EmptyArgs),
    ),
    ToolSchema(
        name="preview_order",
        description=(
            "Create a 5-minute itemized order preview. Does NOT place the order; "
            "if required_acknowledgements is non-empty, instruct the user to complete "
            "acknowledgements and confirm via the Review & Confirm Order UI."
        ),
        parameters=_schema_for(_EmptyArgs),
    ),
    ToolSchema(
        name="track_order",
        description="Track a specific order by order_id, or list recent orders when omitted.",
        parameters=_schema_for(_TrackOrderArgs),
    ),
    ToolSchema(
        name="cancel_order",
        description="Cancel an owned order if its current status is PLACED or ACCEPTED.",
        parameters=_schema_for(_CancelOrderArgs),
    ),
)


def deterministic_mutation_id(
    conversation_id: uuid.UUID,
    turn_key: uuid.UUID | str,
    tool_call_index: int,
) -> str:
    """Derive a retry-safe, <=128-char mutation_id unique per tool call within a turn."""
    digest = hashlib.sha256(
        f"{conversation_id}:{turn_key}:{tool_call_index}".encode()
    ).hexdigest()[:32]
    return f"genie-{digest}-{tool_call_index}"


def compact_tool_payload(
    payload: dict[str, Any],
    *,
    max_bytes: int = MAX_TOOL_PAYLOAD_BYTES,
    max_list_items: int = MAX_COMPACT_LIST_ITEMS,
) -> dict[str, Any]:
    """Bound serialized tool payloads so large menus never blow model context."""
    encoded = json.dumps(payload)
    if len(encoded.encode("utf-8")) <= max_bytes:
        return payload

    compacted = dict(payload)
    for key in ("dishes", "items"):
        val = compacted.get(key)
        if isinstance(val, list) and len(val) > max_list_items:
            compacted[key] = val[:max_list_items]
            compacted[f"{key}_truncated"] = True
            compacted[f"{key}_total_available"] = len(val)

    encoded2 = json.dumps(compacted)
    if len(encoded2.encode("utf-8")) <= max_bytes:
        return compacted

    # Hard fallback trim if items themselves are unusually large
    for key in ("dishes", "items"):
        val = compacted.get(key)
        if isinstance(val, list) and len(val) > 5:
            compacted[key] = val[:5]
            compacted[f"{key}_truncated"] = True
    return compacted


@dataclass(frozen=True)
class ToolExecutionResult:
    tool_call_id: str
    tool_name: str
    payload: dict[str, Any]
    is_error: bool = False
    error_code: str | None = None


def _err_result(
    tool_call_id: str,
    tool_name: str,
    code: str,
    message: str,
    *,
    details: dict[str, Any] | None = None,
) -> ToolExecutionResult:
    return ToolExecutionResult(
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        payload={"code": code, "message": message, "details": details or {}},
        is_error=True,
        error_code=code,
    )


def execute_genie_tool(
    db: Session,
    *,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    tool_call_index: int,
    tool_call_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    client_turn_id: str | None = None,
) -> ToolExecutionResult:
    """Validate and execute one allowlisted Genie tool directly against domain services."""
    if tool_name not in _ALLOWED_TOOL_SET:
        logger.warning("genie_tool_blocked tool_name=%s", tool_name)
        return _err_result(
            tool_call_id,
            tool_name,
            "TOOL_NOT_ALLOWED",
            f"Tool '{tool_name}' is not permitted for Genie.",
        )

    if not isinstance(arguments, dict):
        return _err_result(
            tool_call_id, tool_name, "VALIDATION_ERROR", "Tool arguments must be an object."
        )

    try:
        if tool_name == "search_restaurants":
            args = _SearchRestaurantsArgs.model_validate(arguments)
            if (
                args.min_price_paise is not None
                and args.max_price_paise is not None
                and args.min_price_paise > args.max_price_paise
            ):
                return _err_result(
                    tool_call_id,
                    tool_name,
                    "VALIDATION_ERROR",
                    "min_price_paise cannot exceed max_price_paise.",
                )
            if (
                args.spice_level_min is not None
                and args.spice_level_max is not None
                and args.spice_level_min > args.spice_level_max
            ):
                return _err_result(
                    tool_call_id,
                    tool_name,
                    "VALIDATION_ERROR",
                    "spice_level_min cannot exceed spice_level_max.",
                )
            persisted_diet, persisted_allergens = record_session_safety_constraints(
                db,
                user_id,
                diet=args.diet,
                allergens=list(args.allergens),
                conversation_id=conversation_id,
            )
            profile = get_profile_for_user(db, user_id)
            effective_cuisine, effective_dish_query = normalize_search_filters(
                args.cuisine, args.dish_query
            )
            res = catalog_search_restaurants(
                db,
                RestaurantSearchQuery(
                    city=args.city,
                    cuisine=effective_cuisine,
                    dish_query=effective_dish_query,
                    min_price_paise=args.min_price_paise,
                    max_price_paise=args.max_price_paise,
                    diet=persisted_diet or args.diet,
                    allergens=persisted_allergens or list(args.allergens),
                    min_rating=args.min_rating,
                    max_eta_minutes=args.max_eta_minutes,
                    spice_level_min=args.spice_level_min,
                    spice_level_max=args.spice_level_max,
                    price_band=args.price_band,
                    open_only=args.open_only,
                    page=args.page,
                    page_size=args.page_size,
                ),
                profile_diet=profile.diet if profile else None,
                profile_allergens=profile.allergens if profile else None,
                user_city=profile.city if profile else None,
                user_lat=profile.lat if profile else None,
                user_lng=profile.lng if profile else None,
            )
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                payload=compact_tool_payload(res.model_dump(mode="json")),
            )

        if tool_name == "get_menu":
            args = _GetMenuArgs.model_validate(arguments)
            persisted_diet, persisted_allergens = record_session_safety_constraints(
                db,
                user_id,
                diet=args.diet,
                allergens=list(args.allergens),
                conversation_id=conversation_id,
            )
            profile = get_profile_for_user(db, user_id)
            res = get_restaurant_menu(
                db,
                args.restaurant_id.strip(),
                profile_diet=profile.diet if profile else None,
                profile_allergens=profile.allergens if profile else None,
                request_diet=persisted_diet or args.diet,
                request_allergens=persisted_allergens or list(args.allergens),
                user_lat=profile.lat if profile else None,
                user_lng=profile.lng if profile else None,
                available_only=args.available_only,
            )
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                payload=compact_tool_payload(res.model_dump(mode="json")),
            )

        if tool_name == "add_to_cart":
            args = _AddToCartArgs.model_validate(arguments)
            turn_key = (
                client_turn_id.strip()
                if client_turn_id is not None and client_turn_id.strip()
                else str(turn_id)
            )
            if args.diet is not None or args.allergens:
                record_session_safety_constraints(
                    db,
                    user_id,
                    diet=args.diet,
                    allergens=list(args.allergens),
                    conversation_id=conversation_id,
                )
            mut_req = CartMutationRequest(
                dish_id=args.dish_id,
                quantity=args.quantity,
                mode=args.mode,
                mutation_id=deterministic_mutation_id(conversation_id, turn_key, tool_call_index),
                expected_version=args.expected_version,
                diet=args.diet,
                allergens=list(args.allergens),
            )
            res = mutate_cart(db, user_id, mut_req)
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                payload=compact_tool_payload(res.model_dump(mode="json")),
            )

        if tool_name == "view_cart":
            _EmptyArgs.model_validate(arguments)
            res = view_cart(db, user_id)
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                payload=compact_tool_payload(res.model_dump(mode="json")),
            )

        if tool_name == "preview_order":
            args = _PreviewOrderArgs.model_validate(arguments)
            res = order_preview_order(
                db,
                user_id,
                is_eval=False,
                approval_channel="pending",
                extra_diet=args.diet,
                extra_allergens=list(args.allergens),
            )
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                payload=compact_tool_payload(res.model_dump(mode="json")),
            )

        if tool_name == "track_order":
            args = _TrackOrderArgs.model_validate(arguments)
            if args.order_id is None:
                res = list_orders(db, user_id, page=args.page, page_size=args.page_size)
                return ToolExecutionResult(
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    payload=compact_tool_payload(res.model_dump(mode="json")),
                )
            try:
                oid = uuid.UUID(args.order_id.strip())
            except ValueError:
                return _err_result(
                    tool_call_id, tool_name, "VALIDATION_ERROR", "Invalid UUID for 'order_id'."
                )
            res = get_order(db, user_id, oid)
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                payload=compact_tool_payload(res.model_dump(mode="json")),
            )

        if tool_name == "cancel_order":
            args = _CancelOrderArgs.model_validate(arguments)
            try:
                oid = uuid.UUID(args.order_id.strip())
            except ValueError:
                return _err_result(
                    tool_call_id, tool_name, "VALIDATION_ERROR", "Invalid UUID for 'order_id'."
                )
            res = order_cancel_order(db, user_id, oid)
            return ToolExecutionResult(
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                payload=compact_tool_payload(res.model_dump(mode="json")),
            )

    except ValidationError as exc:
        msg = exc.errors()[0]["msg"] if exc.errors() else "Invalid arguments."
        return _err_result(tool_call_id, tool_name, "VALIDATION_ERROR", msg)
    except CatalogNotFoundError as exc:
        return _err_result(tool_call_id, tool_name, "RESTAURANT_NOT_FOUND", str(exc))
    except CartServiceError as exc:
        return _err_result(tool_call_id, tool_name, exc.code, exc.message, details=exc.details)
    except OrderServiceError as exc:
        return _err_result(tool_call_id, tool_name, exc.code, exc.message, details=exc.details)
    except ValueError as exc:
        return _err_result(tool_call_id, tool_name, "VALIDATION_ERROR", str(exc))
    except Exception as exc:  # noqa: BLE001 — return safe error without leaking internals
        logger.error("genie_tool_unexpected_error tool=%s error_type=%s", tool_name, type(exc).__name__)
        return _err_result(
            tool_call_id,
            tool_name,
            "TOOL_EXECUTION_FAILED",
            f"Tool '{tool_name}' failed unexpectedly.",
        )

    return _err_result(tool_call_id, tool_name, "TOOL_NOT_ALLOWED", "Unsupported tool.")
