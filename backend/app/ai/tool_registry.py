"""Authoritative 7-tool allowlist and execution dispatcher for Genie (Phase 6.3).

Security boundary (DEC-11):
    ``place_order`` is EXPLICITLY EXCLUDED from the web Genie agent allowlist.
    Web order placement occurs exclusively via ``POST /api/orders/confirm``.
    External MCP's 8-tool contract remains untouched in ``backend/app/mcp/``.
"""

from __future__ import annotations

import hashlib
import inspect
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
    get_conversation_safety_constraints,
    get_effective_safety_constraints,
    mutate_cart,
    record_conversation_safety_constraints,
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
from app.services.safety_service import merge_allergens, merge_strictest_diet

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
        description="Canonical cuisine: South Indian, North Indian, Chinese, Biryani, Street Food, Healthy, Seafood, Desserts.",
    )
    dish_query: str | None = Field(
        default=None,
        max_length=100,
        description="Specific dish name only (e.g., 'chicken biryani'). Leave null for meal times ('lunch') or adjectives ('light', 'spicy').",
    )
    restaurant_query: str | None = Field(
        default=None,
        max_length=100,
        description="Optional restaurant name substring when user names a restaurant.",
    )
    min_price_paise: int | None = Field(
        default=None,
        ge=0,
        description="Min price in integer paise (1 INR = 100 paise).",
    )
    max_price_paise: int | None = Field(
        default=None,
        ge=0,
        description="Max price in integer paise (1 INR = 100 paise; e.g., ₹300 = 30000, ₹350 = 35000, ₹150 = 15000).",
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
    dish_query: str | None = Field(default=None, max_length=100)
    veg_type: Literal["veg", "egg", "nonveg"] | None = None
    diet: DietLiteral | None = None
    allergens: list[str] = Field(default_factory=list, max_length=20)
    available_only: bool = True
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=12, ge=1, le=25)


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
        description=(
            "Add, update, or remove (mode='set', quantity=0) a dish in the cart by dish_id. "
            "Use quantity >= 1 when mode='add'."
        ),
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
        parameters=_schema_for(_PreviewOrderArgs),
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


def _slim_dish_for_model(dish: dict[str, Any], *, aggressive: bool = False) -> dict[str, Any]:
    """Drop redundant parent/boilerplate fields from per-dish AI tool items."""
    drop_keys = {
        "restaurant_id",
        "restaurant_name",
        "city",
        "cuisine",
        "source_price_rupees",
    }
    if aggressive:
        drop_keys.update({"rating", "spice_level", "prep_minutes", "safety_code", "cross_contamination_warning"})
    out = {k: v for k, v in dish.items() if k not in drop_keys}
    if out.get("safety_reason") == "No user allergens declared.":
        out.pop("safety_reason", None)
    elif aggressive and isinstance(out.get("safety_reason"), str) and len(out["safety_reason"]) > 80:
        out["safety_reason"] = out["safety_reason"][:77] + "..."
    return out


def _apply_list_truncation(compacted: dict[str, Any], max_items: int) -> None:
    """Slice oversized list keys to ``max_items`` while updating pagination guidance cleanly."""
    for key in ("dishes", "items"):
        val = compacted.get(key)
        if isinstance(val, list) and len(val) > max_items:
            orig_len = len(val)
            if f"{key}_total_available" not in compacted:
                compacted[f"{key}_total_available"] = orig_len
            kept = val[:max_items]
            compacted[key] = kept
            compacted[f"{key}_truncated"] = True
            if isinstance(compacted.get("pagination"), dict):
                compacted["pagination"] = {
                    **compacted["pagination"],
                    "returned_count": len(kept),
                }
            compacted["pagination_note"] = (
                f"Only the first {len(kept)} of {orig_len} items fit in this response; "
                f"re-query with page_size={len(kept)} and page=2 (or narrow filters) "
                f"so items {len(kept) + 1}..{orig_len} are not skipped."
            )


def compact_tool_payload(
    payload: dict[str, Any],
    *,
    max_bytes: int = MAX_TOOL_PAYLOAD_BYTES,
    max_list_items: int = MAX_COMPACT_LIST_ITEMS,
) -> dict[str, Any]:
    """Bound and slim serialized tool payloads so pages fit cleanly without silently skipping rows."""
    compacted = dict(payload)
    if isinstance(compacted.get("items"), list):
        slim_items: list[Any] = []
        for idx, item in enumerate(compacted["items"]):
            if not isinstance(item, dict):
                slim_items.append(item)
                continue
            item_copy = dict(item)
            if idx > 0 and "eta_assumptions" in item_copy:
                item_copy.pop("eta_assumptions", None)
            if isinstance(item_copy.get("matching_dishes"), list):
                item_copy["matching_dishes"] = [
                    _slim_dish_for_model(d) if isinstance(d, dict) else d
                    for d in item_copy["matching_dishes"]
                ]
            slim_items.append(item_copy)
        compacted["items"] = slim_items

    if isinstance(compacted.get("dishes"), list):
        compacted["dishes"] = [
            _slim_dish_for_model(d) if isinstance(d, dict) else d
            for d in compacted["dishes"]
        ]

    encoded = json.dumps(compacted)
    if len(encoded.encode("utf-8")) <= max_bytes:
        return compacted

    # Pass 2 (P2-3): compact repeated/secondary fields & cap matching_dishes per restaurant
    # BEFORE dropping any restaurant/dish rows from the current page. Preserve honest
    # truncation metadata so callers know to invoke get_menu(restaurant_id=...) for the rest.
    if isinstance(compacted.get("items"), list):
        compact_items: list[Any] = []
        any_md_truncated = False
        for item in compacted["items"]:
            if not isinstance(item, dict):
                compact_items.append(item)
                continue
            c = {
                k: v
                for k, v in item.items()
                if k not in ("timezone", "open_hours", "eta_basis", "eta_assumptions")
            }
            if isinstance(c.get("matching_dishes"), list):
                orig_md = c["matching_dishes"]
                if len(orig_md) > 1:
                    c["matching_dishes_total"] = len(orig_md)
                    c["matching_dishes_truncated"] = True
                    any_md_truncated = True
                c["matching_dishes"] = [
                    _slim_dish_for_model(d, aggressive=True) if isinstance(d, dict) else d
                    for d in orig_md[:1]
                ]
            compact_items.append(c)
        compacted["items"] = compact_items
        if any_md_truncated:
            compacted["matching_dishes_note"] = (
                "Additional matching dishes exist for one or more restaurants "
                "(see matching_dishes_total); call get_menu(restaurant_id=..., "
                "dish_query=..., page=1) to inspect all matching dishes."
            )
        if len(json.dumps(compacted).encode("utf-8")) <= max_bytes:
            return compacted

    if isinstance(compacted.get("dishes"), list):
        compacted["dishes"] = [
            _slim_dish_for_model(d, aggressive=True) if isinstance(d, dict) else d
            for d in compacted["dishes"]
        ]
        if len(json.dumps(compacted).encode("utf-8")) <= max_bytes:
            return compacted

    # Pass 3: list item cap with explicit next-page continuation hint.
    _apply_list_truncation(compacted, max_list_items)
    if len(json.dumps(compacted).encode("utf-8")) <= max_bytes:
        return compacted

    # Pass 4: hard fallback trim if items themselves remain oversized.
    _apply_list_truncation(compacted, 5)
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
            profile = get_profile_for_user(db, user_id)
            effective_diet, effective_allergens = get_effective_safety_constraints(
                db,
                user_id,
                profile=profile,
                conversation_id=conversation_id,
            )
            effective_cuisine, effective_dish_query = normalize_search_filters(
                args.cuisine, args.dish_query
            )
            res = catalog_search_restaurants(
                db,
                RestaurantSearchQuery(
                    city=args.city,
                    cuisine=effective_cuisine,
                    dish_query=effective_dish_query,
                    restaurant_query=args.restaurant_query,
                    min_price_paise=args.min_price_paise,
                    max_price_paise=args.max_price_paise,
                    diet=args.diet,
                    allergens=list(args.allergens),
                    min_rating=args.min_rating,
                    max_eta_minutes=args.max_eta_minutes,
                    spice_level_min=args.spice_level_min,
                    spice_level_max=args.spice_level_max,
                    price_band=args.price_band,
                    open_only=args.open_only,
                    page=args.page,
                    page_size=args.page_size,
                ),
                profile_diet=effective_diet,
                profile_allergens=effective_allergens,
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
            profile = get_profile_for_user(db, user_id)
            effective_diet, effective_allergens = get_effective_safety_constraints(
                db,
                user_id,
                profile=profile,
                conversation_id=conversation_id,
            )
            res = get_restaurant_menu(
                db,
                args.restaurant_id.strip(),
                profile_diet=effective_diet,
                profile_allergens=effective_allergens,
                request_diet=args.diet,
                request_allergens=list(args.allergens),
                user_lat=profile.lat if profile else None,
                user_lng=profile.lng if profile else None,
                available_only=args.available_only,
                dish_query=args.dish_query,
                veg_type=args.veg_type,
                page=args.page,
                page_size=args.page_size,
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
            conv_diet, conv_allergens = get_conversation_safety_constraints(
                db, user_id, conversation_id
            )
            merged_diet = merge_strictest_diet(conv_diet, args.diet)
            merged_allergens = merge_allergens(conv_allergens, list(args.allergens))
            mut_req = CartMutationRequest(
                dish_id=args.dish_id,
                quantity=args.quantity,
                mode=args.mode,
                mutation_id=deterministic_mutation_id(conversation_id, turn_key, tool_call_index),
                expected_version=args.expected_version,
                diet=merged_diet,
                allergens=merged_allergens,
            )
            mut_kwargs: dict[str, Any] = {}
            if "persist_session_constraints_on_error" in inspect.signature(mutate_cart).parameters:
                mut_kwargs["persist_session_constraints_on_error"] = False
            try:
                res = mutate_cart(db, user_id, mut_req, **mut_kwargs)
            except CartServiceError:
                if args.diet is not None or args.allergens:
                    record_conversation_safety_constraints(
                        db,
                        user_id,
                        conversation_id,
                        diet=args.diet,
                        allergens=list(args.allergens),
                    )
                raise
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
                conversation_id=conversation_id,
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
