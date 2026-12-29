"""Authoritative Phase 4 Order Engine: preview, acknowledgements, placement, tracking, cancel.

Fixed founder decisions:
    1. Duplicate placement returns HTTP 409 ``CONFIRMATION_ALREADY_USED`` with ``existing_order_id``.
    2. Budget exceedance requires explicit acknowledgement before issuing a usable confirmation.
    3. ``customer_instructions`` supported (max 500 chars), snapshotted into ``orders``.
    4. Preparation-time basis is ``MIN(prep_minutes)`` across cart items.

Lock ordering (compatible with Phase 3):
    ``carts FOR UPDATE -> cart_items ORDER BY dish_id FOR UPDATE -> preview/confirmations``
    ``cancel_order`` locks only ``orders FOR UPDATE``.
"""

from __future__ import annotations

import math
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    Cart,
    CartItem,
    Confirmation,
    Conversation,
    Dish,
    Order,
    OrderItem,
    OrderPreviewSession,
    Profile,
)
from app.schemas.catalog import PaginationMeta
from app.schemas.order import (
    HIGH_VALUE_THRESHOLD_PAISE,
    OrderErrorCode,
    OrderErrorDetail,
    OrderItemResponse,
    OrderListResponse,
    OrderPlaceRequest,
    OrderPreviewAcknowledgeRequest,
    OrderPreviewItemResponse,
    OrderPreviewResponse,
    OrderResponse,
    OrderStatus,
)
from app.services.cart_service import (
    DELIVERY_FEE_PAISE,
    GST_PAISE,
    PLATFORM_FEE_PAISE,
    _effective_profile_safety,
    _fetch_restaurant_safe,
    _lock_cart_items,
    _sync_user_conversation_mirrors_locked,
    invalidate_cart_previews_and_confirmations,
)
from app.services.eta_service import calculate_eta, is_restaurant_open_at
from app.services.profile_service import get_profile_for_user
from app.services.safety_service import (
    check_dish_allergens,
    is_diet_compatible,
    merge_allergens,
    merge_strictest_diet,
)

PREVIEW_TTL_MINUTES = 5
CONFIRMATION_TTL_MINUTES = 5
PLACED_WINDOW_SECONDS = 120.0
ACCEPTED_WINDOW_SECONDS = 300.0
ORDERS_CONFIRMATION_UNIQUE_CONSTRAINT = "uq_orders_confirmation_id"


class OrderServiceError(Exception):
    """Structured domain error compatible with ``OrderErrorDetail``."""

    def __init__(
        self,
        code: OrderErrorCode,
        message: str,
        *,
        http_status: int,
        existing_order_id: Optional[uuid.UUID] = None,
        details: Optional[dict[str, str | int | bool | None]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.existing_order_id = existing_order_id
        self.details = details or {}

    def to_detail(self) -> OrderErrorDetail:
        return OrderErrorDetail(
            code=self.code,
            message=self.message,
            existing_order_id=self.existing_order_id,
            details=self.details,
        )


def _utcnow(now_utc: Optional[datetime] = None) -> datetime:
    dt = now_utc or datetime.now(timezone.utc)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _is_order_confirmation_unique_violation(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    if orig is None:
        return False
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None) if diag is not None else None
    return sqlstate == "23505" and constraint_name == ORDERS_CONFIRMATION_UNIQUE_CONSTRAINT


def _generate_order_number(now_utc: datetime) -> str:
    return f"TG-{now_utc.strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}"


def derive_order_status(
    *,
    placed_at: datetime,
    cancelled_at: Optional[datetime],
    prep_minutes: int,
    eta_minutes: int,
    now_utc: Optional[datetime] = None,
) -> OrderStatus:
    """Pure deterministic DEC-04 lifecycle simulator using an injectable UTC clock."""
    if prep_minutes <= 5 or eta_minutes <= prep_minutes:
        raise OrderServiceError(
            "INVALID_ORDER_TIMING",
            f"Invalid order timing snapshot: prep_minutes={prep_minutes}, eta_minutes={eta_minutes}.",
            http_status=500,
        )
    if cancelled_at is not None:
        return "CANCELLED"

    now = _utcnow(now_utc)
    placed = _utcnow(placed_at)
    elapsed_sec = max(0.0, (now - placed).total_seconds())

    if elapsed_sec < PLACED_WINDOW_SECONDS:
        return "PLACED"
    if elapsed_sec < ACCEPTED_WINDOW_SECONDS:
        return "ACCEPTED"
    if elapsed_sec < prep_minutes * 60.0:
        return "PREPARING"
    if elapsed_sec < eta_minutes * 60.0:
        return "OUT_FOR_DELIVERY"
    return "DELIVERED"


def _validate_owned_conversation(
    db: Session,
    user_id: uuid.UUID,
    conversation_id: Optional[uuid.UUID],
) -> None:
    """Validate ownership of optional client-provided ``conversation_id``.

    Checkout safety never depends on ``conversation_id`` (restrictions live
    authoritatively on ``Profile`` + ``Cart``); invalid or foreign IDs are still
    rejected deterministically with ``404 CONVERSATION_NOT_FOUND``.
    """
    if conversation_id is None:
        return
    conv_id = db.execute(
        select(Conversation.id).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    ).scalar_one_or_none()
    if conv_id is None:
        raise OrderServiceError(
            "CONVERSATION_NOT_FOUND",
            "Conversation not found.",
            http_status=404,
        )


def _validate_cart_for_checkout(
    db: Session,
    user_id: uuid.UUID,
    cart: Cart,
    items: list[CartItem],
    profile: Optional[Profile],
    now: datetime,
    *,
    extra_diet: Optional[str] = None,
    extra_allergens: Optional[list[str]] = None,
):
    if not items or cart.restaurant_id is None:
        raise OrderServiceError("CART_EMPTY", "Cart is empty.", http_status=422)

    pending_clar = getattr(cart, "pending_clarification", None)
    if isinstance(pending_clar, dict) and str(pending_clar.get("reason") or "").strip():
        raise OrderServiceError(
            "AMBIGUOUS_SAFETY_CUE",
            (
                str(pending_clar.get("reason"))
                + " Please resolve this safety clarification explicitly before previewing or placing an order."
            ),
            http_status=422,
            details={"clarification_kind": str(pending_clar.get("kind") or "ambiguous_reaction")},
        )

    rest = _fetch_restaurant_safe(db, cart.restaurant_id)
    if rest is None or not is_restaurant_open_at(
        rest.is_open,
        rest.opens_at_minute,
        rest.closes_at_minute,
        now_utc=now,
        tz_name=rest.timezone,
    ):
        raise OrderServiceError(
            "RESTAURANT_CLOSED",
            "Restaurant is currently closed and cannot accept orders.",
            http_status=409,
            details={"restaurant_id": cart.restaurant_id},
        )

    dish_ids = [ci.dish_id for ci in items]
    dishes = {
        d.id: d
        for d in db.execute(select(Dish).where(Dish.id.in_(dish_ids))).scalars().all()
    }
    base_diet, base_allergens, base_has_allergens = _effective_profile_safety(profile, cart)
    user_diet = merge_strictest_diet(base_diet, extra_diet) or base_diet
    user_allergens = merge_allergens(base_allergens, list(extra_allergens or []))
    has_allergens = base_has_allergens or bool(user_allergens)

    preview_items: list[OrderPreviewItemResponse] = []
    subtotal_paise = 0
    price_drift = False
    any_cross_contam = has_allergens
    warnings: list[str] = []

    for ci in items:
        dish = dishes.get(ci.dish_id)
        if dish is None or not dish.is_available:
            raise OrderServiceError(
                "DISH_UNAVAILABLE",
                f"Dish '{ci.dish_id}' is currently unavailable.",
                http_status=409,
                details={"dish_id": ci.dish_id},
            )
        if dish.restaurant_id != cart.restaurant_id:
            raise OrderServiceError(
                "PREVIEW_STALE",
                "Cart contains a dish that does not belong to the cart's restaurant.",
                http_status=409,
                details={"dish_id": ci.dish_id},
            )
        if not is_diet_compatible(dish.veg_type, dish.jain_friendly, user_diet):
            raise OrderServiceError(
                "DIETARY_CONFLICT",
                f"Dish '{dish.name}' violates your '{user_diet}' dietary restriction.",
                http_status=422,
                details={"dish_id": dish.id, "diet": user_diet},
            )
        al_res = check_dish_allergens(
            dish.allergens, dish.allergens_verified_complete, user_allergens
        )
        if not al_res.eligible:
            err_code: OrderErrorCode = (
                "ALLERGEN_CONFLICT"
                if al_res.code == "ALLERGEN_CONFLICT"
                else "UNKNOWN_ALLERGEN_COVERAGE"
            )
            raise OrderServiceError(
                err_code,
                al_res.reason,
                http_status=422,
                details={"dish_id": dish.id},
            )
        if al_res.cross_contamination_warning:
            any_cross_contam = True

        drifted = dish.price_paise != ci.unit_price_paise_at_add
        if drifted:
            price_drift = True
            warnings.append(
                f"Price for '{dish.name}' changed from {ci.unit_price_paise_at_add} to {dish.price_paise} paise."
            )

        line_total = dish.price_paise * ci.quantity
        subtotal_paise += line_total
        preview_items.append(
            OrderPreviewItemResponse(
                dish_id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                quantity=ci.quantity,
                unit_price_paise=dish.price_paise,
                unit_price_paise_at_add=ci.unit_price_paise_at_add,
                price_changed=drifted,
                line_total_paise=line_total,
                prep_minutes=dish.prep_minutes,
            )
        )

    if any_cross_contam:
        warnings.append(
            "Cross-contamination information is unavailable; allergen-free food cannot be guaranteed."
        )

    # Founder decision #4: MIN(prep_minutes) across cart items.
    prep_minutes = min(i.prep_minutes for i in preview_items)
    eta = calculate_eta(
        prep_minutes,
        rest.lat,
        rest.lng,
        user_lat=profile.lat if profile else None,
        user_lng=profile.lng if profile else None,
    )
    total_paise = subtotal_paise + DELIVERY_FEE_PAISE + PLATFORM_FEE_PAISE + GST_PAISE
    return rest, preview_items, subtotal_paise, total_paise, prep_minutes, eta, price_drift, any_cross_contam, warnings


def _build_preview_response(
    *,
    session_row: OrderPreviewSession,
    confirmation_id: Optional[uuid.UUID],
    conversation_id: Optional[uuid.UUID] = None,
    rest_name: str,
    preview_items: list[OrderPreviewItemResponse],
    eta_assumptions: str,
    price_drift: bool,
    cross_contam: bool,
    warnings: list[str],
) -> OrderPreviewResponse:
    required: list[OrderErrorCode] = []
    if session_row.budget_exceeded and not session_row.budget_acknowledged:
        required.append("BUDGET_EXCEEDED")
    if session_row.high_value_required and not session_row.high_value_acknowledged:
        required.append("HIGH_VALUE_CONFIRMATION_REQUIRED")

    return OrderPreviewResponse(
        preview_session_id=session_row.id,
        confirmation_id=confirmation_id,
        conversation_id=conversation_id,
        cart_version=session_row.cart_version,
        restaurant_id=session_row.restaurant_id,
        restaurant_name=rest_name,
        items=preview_items,
        subtotal_paise=session_row.subtotal_paise,
        delivery_fee_paise=session_row.delivery_fee_paise,
        platform_fee_paise=session_row.platform_fee_paise,
        gst_paise=session_row.gst_paise,
        total_paise=session_row.total_paise,
        prep_minutes=session_row.prep_minutes,
        eta_minutes=session_row.eta_minutes,
        eta_basis=session_row.eta_basis,  # type: ignore[arg-type]
        eta_assumptions=eta_assumptions,
        effective_budget_paise=session_row.effective_budget_paise,
        budget_exceeded=session_row.budget_exceeded,
        budget_acknowledged=session_row.budget_acknowledged,
        high_value_required=session_row.high_value_required,
        high_value_acknowledged=session_row.high_value_acknowledged,
        required_acknowledgements=required,
        price_drift_detected=price_drift,
        cross_contamination_warning=cross_contam,
        approval_channel=session_row.approval_channel,
        delivery_address=session_row.delivery_address_snapshot,
        delivery_city=session_row.delivery_city_snapshot,
        warnings=warnings,
        expires_at=session_row.expires_at,
    )


def _issue_confirmation(
    db: Session,
    session_row: OrderPreviewSession,
    now: datetime,
    *,
    approval_channel: str,
    approved_at: Optional[datetime] = None,
) -> Confirmation:
    conf = Confirmation(
        id=uuid.uuid4(),
        preview_session_id=session_row.id,
        user_id=session_row.user_id,
        cart_id=session_row.cart_id,
        restaurant_id=session_row.restaurant_id,
        cart_version=session_row.cart_version,
        subtotal_paise=session_row.subtotal_paise,
        delivery_fee_paise=session_row.delivery_fee_paise,
        platform_fee_paise=session_row.platform_fee_paise,
        gst_paise=session_row.gst_paise,
        total_paise=session_row.total_paise,
        prep_minutes=session_row.prep_minutes,
        eta_minutes=session_row.eta_minutes,
        eta_basis=session_row.eta_basis,
        budget_acknowledged=session_row.budget_acknowledged,
        high_value_acknowledged=session_row.high_value_acknowledged,
        approval_channel=approval_channel,
        approved_at=approved_at,
        delivery_address_snapshot=session_row.delivery_address_snapshot,
        delivery_city_snapshot=session_row.delivery_city_snapshot,
        created_at=now,
        expires_at=now + timedelta(minutes=CONFIRMATION_TTL_MINUTES),
    )
    db.add(conf)
    db.flush()
    return conf


def _to_order_response(order: Order, items: list[OrderItem], now: datetime) -> OrderResponse:
    derived = derive_order_status(
        placed_at=order.placed_at,
        cancelled_at=order.cancelled_at,
        prep_minutes=order.prep_minutes,
        eta_minutes=order.eta_minutes,
        now_utc=now,
    )
    return OrderResponse(
        id=order.id,
        order_number=order.order_number,
        status=derived,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant_name_snapshot,
        items=[
            OrderItemResponse(
                id=oi.id,
                dish_id=oi.dish_id,
                dish_name=oi.dish_name_snapshot,
                veg_type=oi.veg_type_snapshot,
                jain_friendly=oi.jain_friendly_snapshot,
                unit_price_paise=oi.unit_price_paise_snapshot,
                quantity=oi.quantity,
                line_total_paise=oi.line_total_paise,
            )
            for oi in items
        ],
        subtotal_paise=order.subtotal_paise,
        delivery_fee_paise=order.delivery_fee_paise,
        platform_fee_paise=order.platform_fee_paise,
        gst_paise=order.gst_paise,
        total_paise=order.total_paise,
        prep_minutes=order.prep_minutes,
        eta_minutes=order.eta_minutes,
        eta_basis=order.eta_basis,  # type: ignore[arg-type]
        delivery_address=order.delivery_address_snapshot,
        delivery_city=order.delivery_city_snapshot,
        customer_instructions=order.customer_instructions,
        placed_at=order.placed_at,
        cancelled_at=order.cancelled_at,
        is_cancellable=(derived in ("PLACED", "ACCEPTED")),
    )


def _normalized_address(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _invalidate_locked_cart_on_checkout_failure(
    db: Session,
    locked_cart_id: Optional[uuid.UUID],
    exc: OrderServiceError,
    now_utc: datetime,
) -> None:
    """Re-lock the cart and invalidate open previews/confirmations on safety or availability failure."""
    if locked_cart_id is not None and exc.code in (
        "DIETARY_CONFLICT",
        "ALLERGEN_CONFLICT",
        "UNKNOWN_ALLERGEN_COVERAGE",
        "AMBIGUOUS_SAFETY_CUE",
        "DISH_UNAVAILABLE",
        "RESTAURANT_CLOSED",
    ):
        re_locked_cart_id = db.execute(
            select(Cart.id).where(Cart.id == locked_cart_id).with_for_update()
        ).scalar_one_or_none()
        if re_locked_cart_id is not None:
            invalidate_cart_previews_and_confirmations(db, re_locked_cart_id, now_utc=now_utc)
            db.commit()


def preview_order(
    db: Session,
    user_id: uuid.UUID,
    *,
    approval_channel: str,
    now_utc: Optional[datetime] = None,
    is_eval: bool = False,
    conversation_id: Optional[uuid.UUID] = None,
    extra_diet: Optional[str] = None,
    extra_allergens: Optional[list[str]] = None,
) -> OrderPreviewResponse:
    """Validate cart, replace prior previews/confirmations, and issue confirmation if eligible.

    Conversation and ephemeral preview restrictions are enforced without mutating
    or promoting constraints onto ``carts``.
    """
    if not is_eval and approval_channel not in ("web_human", "pending"):
        raise OrderServiceError(
            "HUMAN_APPROVAL_REQUIRED",
            "Real user previews cannot claim evaluation or non-human approval channels.",
            http_status=403,
        )
    now = _utcnow(now_utc)
    req_diet = merge_strictest_diet(extra_diet)
    req_allergens = merge_allergens(extra_allergens)
    locked_cart_id: Optional[uuid.UUID] = None
    try:
        # Lock strictly in carts -> cart_items -> conversations order.
        cart = db.execute(
            select(Cart)
            .where(Cart.user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if cart is not None:
            locked_cart_id = cart.id
            items = _lock_cart_items(db, cart.id)
        else:
            items = []

        _validate_owned_conversation(db, user_id, conversation_id)
        effective_extra_diet = req_diet
        effective_extra_allergens = req_allergens

        if cart is None or cart.restaurant_id is None or not items:
            raise OrderServiceError("CART_EMPTY", "Cart is empty.", http_status=422)

        profile = get_profile_for_user(db, user_id)
        addr = _normalized_address(profile.delivery_address if profile else None)
        city = _normalized_address(profile.city if profile else None)

        # Real human accounts MUST have a saved delivery address before checkout preview.
        if not is_eval and addr is None:
            raise OrderServiceError(
                "DELIVERY_ADDRESS_REQUIRED",
                "A saved delivery address is required before previewing or placing an order.",
                http_status=422,
            )

        (
            rest,
            preview_items,
            subtotal_paise,
            total_paise,
            prep_minutes,
            eta,
            price_drift,
            cross_contam,
            warnings,
        ) = _validate_cart_for_checkout(
            db,
            user_id,
            cart,
            items,
            profile,
            now,
            extra_diet=effective_extra_diet,
            extra_allergens=effective_extra_allergens,
        )

        # Replace any previously outstanding preview sessions / unused confirmations for this cart.
        invalidate_cart_previews_and_confirmations(db, cart.id, now_utc=now)

        effective_budget = profile.default_budget_paise if profile else None
        budget_exceeded = effective_budget is not None and total_paise > effective_budget
        high_value_required = total_paise > HIGH_VALUE_THRESHOLD_PAISE

        session_channel = "eval_mcp" if is_eval else approval_channel
        if session_channel == "pending" and not is_eval:
            warnings.append(
                "Human approval required: open Review & Confirm Order in the Twiggy Genie web app "
                "to approve and place this order."
            )

        session_row = OrderPreviewSession(
            id=uuid.uuid4(),
            user_id=user_id,
            cart_id=cart.id,
            restaurant_id=cart.restaurant_id,
            cart_version=cart.version,
            subtotal_paise=subtotal_paise,
            delivery_fee_paise=DELIVERY_FEE_PAISE,
            platform_fee_paise=PLATFORM_FEE_PAISE,
            gst_paise=GST_PAISE,
            total_paise=total_paise,
            prep_minutes=prep_minutes,
            eta_minutes=eta.eta_minutes,
            eta_basis=eta.eta_basis,
            effective_budget_paise=effective_budget,
            budget_exceeded=budget_exceeded,
            high_value_required=high_value_required,
            budget_acknowledged=False,
            high_value_acknowledged=False,
            approval_channel=session_channel,
            approved_at=now if session_channel in ("web_human", "eval_mcp") else None,
            delivery_address_snapshot=addr,
            delivery_city_snapshot=city,
            created_at=now,
            expires_at=now + timedelta(minutes=PREVIEW_TTL_MINUTES),
        )
        db.add(session_row)
        db.flush()

        confirmation_id: Optional[uuid.UUID] = None
        can_issue = (
            not budget_exceeded
            and not high_value_required
            and (is_eval or session_channel == "web_human")
        )
        if can_issue:
            confirmation_id = _issue_confirmation(
                db,
                session_row,
                now,
                approval_channel=session_channel,
                approved_at=now,
            ).id

        db.commit()
        return _build_preview_response(
            session_row=session_row,
            confirmation_id=confirmation_id,
            conversation_id=conversation_id,
            rest_name=rest.name,
            preview_items=preview_items,
            eta_assumptions=eta.assumptions,
            price_drift=price_drift,
            cross_contam=cross_contam,
            warnings=warnings,
        )
    except OrderServiceError as exc:
        db.rollback()
        _invalidate_locked_cart_on_checkout_failure(db, locked_cart_id, exc, now)
        raise
    except Exception:
        db.rollback()
        raise


def acknowledge_preview(
    db: Session,
    user_id: uuid.UUID,
    preview_session_id: uuid.UUID,
    req: OrderPreviewAcknowledgeRequest,
    *,
    approval_channel: str,
    now_utc: Optional[datetime] = None,
    is_eval: bool = False,
    conversation_id: Optional[uuid.UUID] = None,
) -> OrderPreviewResponse:
    """Record explicit independent acknowledgement(s) on a preview session."""
    if not is_eval and approval_channel != "web_human":
        raise OrderServiceError(
            "HUMAN_APPROVAL_REQUIRED",
            "Real user acknowledgements must be submitted through the authenticated web interface.",
            http_status=403,
        )
    now = _utcnow(now_utc)
    resolved_conv_id = (
        conversation_id
        if conversation_id is not None
        else getattr(req, "conversation_id", None)
    )
    locked_cart_id: Optional[uuid.UUID] = None
    try:
        # Lock order: carts -> cart_items -> order_preview_sessions
        cart = db.execute(
            select(Cart)
            .where(Cart.user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if cart is None:
            _validate_owned_conversation(db, user_id, resolved_conv_id)
            raise OrderServiceError("PREVIEW_NOT_FOUND", "Preview session not found.", http_status=404)

        locked_cart_id = cart.id

        items = _lock_cart_items(db, cart.id)
        session_row = db.execute(
            select(OrderPreviewSession)
            .where(
                OrderPreviewSession.id == preview_session_id,
                OrderPreviewSession.user_id == user_id,
                OrderPreviewSession.cart_id == cart.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        _validate_owned_conversation(db, user_id, resolved_conv_id)

        if session_row is None:
            raise OrderServiceError("PREVIEW_NOT_FOUND", "Preview session not found.", http_status=404)
        if session_row.invalidated_at is not None or session_row.cart_version != cart.version:
            raise OrderServiceError(
                "PREVIEW_STALE",
                "Preview session is stale because the cart changed or was replaced.",
                http_status=409,
            )
        if _utcnow(session_row.expires_at) <= now:
            raise OrderServiceError(
                "PREVIEW_EXPIRED",
                "Preview session has expired. Please request a fresh preview.",
                http_status=409,
            )

        profile = get_profile_for_user(db, user_id)
        addr = _normalized_address(profile.delivery_address if profile else None)
        if not is_eval:
            if addr is None:
                raise OrderServiceError(
                    "DELIVERY_ADDRESS_REQUIRED",
                    "A saved delivery address is required before acknowledging or placing an order.",
                    http_status=422,
                )
            if addr != _normalized_address(session_row.delivery_address_snapshot):
                session_row.invalidated_at = now
                db.commit()
                raise OrderServiceError(
                    "PREVIEW_STALE",
                    "Delivery address changed since preview. Please request a fresh preview.",
                    http_status=409,
                )

        (
            rest,
            preview_items,
            subtotal_paise,
            total_paise,
            prep_minutes,
            eta,
            price_drift,
            cross_contam,
            warnings,
        ) = _validate_cart_for_checkout(
            db,
            user_id,
            cart,
            items,
            profile,
            now,
        )

        if total_paise != session_row.total_paise or cart.restaurant_id != session_row.restaurant_id:
            session_row.invalidated_at = now
            db.commit()
            raise OrderServiceError(
                "PREVIEW_STALE",
                "Menu prices or cart total changed since preview. Please request a fresh preview.",
                http_status=409,
            )

        # Record ONLY the explicitly acknowledged flags (strictly independent).
        if req.acknowledge_budget_exceeded and session_row.budget_exceeded:
            session_row.budget_acknowledged = True
        if req.acknowledge_high_value and session_row.high_value_required:
            session_row.high_value_acknowledged = True
        effective_channel = "eval_mcp" if is_eval else "web_human"
        session_row.approval_channel = effective_channel
        session_row.approved_at = now

        all_satisfied = (
            (not session_row.budget_exceeded or session_row.budget_acknowledged)
            and (not session_row.high_value_required or session_row.high_value_acknowledged)
        )
        confirmation_id: Optional[uuid.UUID] = None
        if all_satisfied:
            existing_conf = db.execute(
                select(Confirmation)
                .where(
                    Confirmation.preview_session_id == session_row.id,
                    Confirmation.used_at.is_(None),
                    Confirmation.invalidated_at.is_(None),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            ).scalar_one_or_none()
            if existing_conf is not None and _utcnow(existing_conf.expires_at) > now:
                confirmation_id = existing_conf.id
            else:
                confirmation_id = _issue_confirmation(
                    db,
                    session_row,
                    now,
                    approval_channel=effective_channel,
                    approved_at=now,
                ).id

        db.commit()
        return _build_preview_response(
            session_row=session_row,
            confirmation_id=confirmation_id,
            conversation_id=resolved_conv_id,
            rest_name=rest.name,
            preview_items=preview_items,
            eta_assumptions=eta.assumptions,
            price_drift=price_drift,
            cross_contam=cross_contam,
            warnings=warnings,
        )
    except OrderServiceError as exc:
        db.rollback()
        _invalidate_locked_cart_on_checkout_failure(db, locked_cart_id, exc, now)
        raise
    except Exception:
        db.rollback()
        raise


def place_order(
    db: Session,
    user_id: uuid.UUID,
    req: OrderPlaceRequest,
    *,
    caller_channel: str,
    now_utc: Optional[datetime] = None,
    is_eval: bool = False,
    conversation_id: Optional[uuid.UUID] = None,
) -> OrderResponse:
    """Atomically place an order locked strictly in carts -> cart_items -> confirmations order."""
    if not is_eval and caller_channel != "web_human":
        raise OrderServiceError(
            "HUMAN_APPROVAL_REQUIRED",
            "Real user orders must be confirmed through the authenticated web interface.",
            http_status=403,
        )
    now = _utcnow(now_utc)
    resolved_conv_id = (
        conversation_id
        if conversation_id is not None
        else getattr(req, "conversation_id", None)
    )
    locked_cart_id: Optional[uuid.UUID] = None
    try:
        # Lock order: carts -> cart_items -> confirmations
        cart = db.execute(
            select(Cart)
            .where(Cart.user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if cart is None:
            _validate_owned_conversation(db, user_id, resolved_conv_id)
            raise OrderServiceError(
                "CONFIRMATION_NOT_FOUND", "Confirmation not found.", http_status=404
            )

        locked_cart_id = cart.id

        items = _lock_cart_items(db, cart.id)
        conf = db.execute(
            select(Confirmation)
            .where(
                Confirmation.id == req.confirmation_id,
                Confirmation.user_id == user_id,
                Confirmation.cart_id == cart.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        _validate_owned_conversation(db, user_id, resolved_conv_id)

        if conf is None:
            raise OrderServiceError(
                "CONFIRMATION_NOT_FOUND", "Confirmation not found.", http_status=404
            )

        # Duplicate placement check (founder decision #1: HTTP 409 + existing_order_id).
        if conf.used_at is not None:
            existing_order = db.execute(
                select(Order.id).where(Order.confirmation_id == conf.id)
            ).scalar_one_or_none()
            raise OrderServiceError(
                "CONFIRMATION_ALREADY_USED",
                "Confirmation has already been used to place an order.",
                http_status=409,
                existing_order_id=existing_order,
            )

        if conf.invalidated_at is not None or conf.cart_version != cart.version:
            raise OrderServiceError(
                "CONFIRMATION_STALE",
                "Confirmation is no longer valid because the cart changed.",
                http_status=409,
            )

        if _utcnow(conf.expires_at) <= now:
            raise OrderServiceError(
                "CONFIRMATION_EXPIRED",
                "Confirmation has expired. Please request a fresh preview.",
                http_status=409,
            )

        profile = get_profile_for_user(db, user_id)
        addr = _normalized_address(profile.delivery_address if profile else None)
        if not is_eval:
            if conf.approval_channel != "web_human" or conf.approved_at is None:
                raise OrderServiceError(
                    "HUMAN_APPROVAL_REQUIRED",
                    "This confirmation has not been approved through the authenticated web interface.",
                    http_status=403,
                )
            if addr is None:
                raise OrderServiceError(
                    "DELIVERY_ADDRESS_REQUIRED",
                    "A saved delivery address is required before placing an order.",
                    http_status=422,
                )
            if addr != _normalized_address(conf.delivery_address_snapshot):
                raise OrderServiceError(
                    "CONFIRMATION_STALE",
                    "Delivery address changed since confirmation. Please request a fresh preview.",
                    http_status=409,
                )

        (
            rest,
            preview_items,
            subtotal_paise,
            total_paise,
            prep_minutes,
            eta,
            _price_drift,
            _cross_contam,
            _warnings,
        ) = _validate_cart_for_checkout(
            db,
            user_id,
            cart,
            items,
            profile,
            now,
        )

        if (
            total_paise != conf.total_paise
            or subtotal_paise != conf.subtotal_paise
            or cart.restaurant_id != conf.restaurant_id
        ):
            raise OrderServiceError(
                "CONFIRMATION_STALE",
                "Prices or cart contents changed since confirmation. Please request a fresh preview.",
                http_status=409,
            )

        effective_budget = profile.default_budget_paise if profile else None
        if (
            effective_budget is not None
            and total_paise > effective_budget
            and not conf.budget_acknowledged
        ):
            raise OrderServiceError(
                "CONFIRMATION_STALE",
                "Order total now exceeds your budget without acknowledgement. Please request a fresh preview.",
                http_status=409,
            )
        if total_paise > HIGH_VALUE_THRESHOLD_PAISE and not conf.high_value_acknowledged:
            raise OrderServiceError(
                "CONFIRMATION_STALE",
                "High-value order requires explicit acknowledgement. Please request a fresh preview.",
                http_status=409,
            )

        order = Order(
            id=uuid.uuid4(),
            order_number=_generate_order_number(now),
            user_id=user_id,
            restaurant_id=conf.restaurant_id,
            restaurant_name_snapshot=rest.name,
            confirmation_id=conf.id,
            status="PLACED",
            subtotal_paise=subtotal_paise,
            delivery_fee_paise=DELIVERY_FEE_PAISE,
            platform_fee_paise=PLATFORM_FEE_PAISE,
            gst_paise=GST_PAISE,
            total_paise=total_paise,
            prep_minutes=prep_minutes,
            eta_minutes=eta.eta_minutes,
            eta_basis=eta.eta_basis,
            delivery_address_snapshot=conf.delivery_address_snapshot if not is_eval else addr,
            delivery_city_snapshot=conf.delivery_city_snapshot if not is_eval else (profile.city if profile else None),
            customer_instructions=req.customer_instructions,
            placed_at=now,
        )
        db.add(order)
        db.flush()

        order_items = [
            OrderItem(
                id=uuid.uuid4(),
                order_id=order.id,
                dish_id=pi.dish_id,
                dish_name_snapshot=pi.name,
                veg_type_snapshot=pi.veg_type,
                jain_friendly_snapshot=pi.jain_friendly,
                unit_price_paise_snapshot=pi.unit_price_paise,
                quantity=pi.quantity,
                line_total_paise=pi.line_total_paise,
            )
            for pi in preview_items
        ]
        db.add_all(order_items)

        # Mark confirmation used, clear cart & temporary cart restrictions, bump version.
        conf.used_at = now
        for ci in items:
            db.delete(ci)
        cart.restaurant_id = None
        cart.active_diet = None
        cart.active_allergens = []
        cart.version = cart.version + 1
        cart.updated_at = now
        invalidate_cart_previews_and_confirmations(db, cart.id, now_utc=now)
        _sync_user_conversation_mirrors_locked(
            db, user_id, clear_diet=True, clear_allergens=True
        )

        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            if _is_order_confirmation_unique_violation(exc):
                existing_order = db.execute(
                    select(Order.id).where(Order.confirmation_id == conf.id)
                ).scalar_one_or_none()
                raise OrderServiceError(
                    "CONFIRMATION_ALREADY_USED",
                    "Confirmation has already been used to place an order.",
                    http_status=409,
                    existing_order_id=existing_order,
                ) from exc
            raise

        return _to_order_response(order, order_items, now)
    except OrderServiceError as exc:
        db.rollback()
        _invalidate_locked_cart_on_checkout_failure(db, locked_cart_id, exc, now)
        raise
    except Exception:
        db.rollback()
        raise


def list_orders(
    db: Session,
    user_id: uuid.UUID,
    *,
    page: int = 1,
    page_size: int = 20,
    now_utc: Optional[datetime] = None,
) -> OrderListResponse:
    now = _utcnow(now_utc)
    p = max(1, page)
    ps = min(50, max(1, page_size))

    total = db.execute(
        select(func.count()).select_from(Order).where(Order.user_id == user_id)
    ).scalar_one()
    orders = list(
        db.execute(
            select(Order)
            .where(Order.user_id == user_id)
            .order_by(Order.placed_at.desc(), Order.id.desc())
            .offset((p - 1) * ps)
            .limit(ps)
        )
        .scalars()
        .all()
    )

    items_by_order: dict[uuid.UUID, list[OrderItem]] = {o.id: [] for o in orders}
    if orders:
        o_ids = [o.id for o in orders]
        for oi in (
            db.execute(select(OrderItem).where(OrderItem.order_id.in_(o_ids))).scalars().all()
        ):
            items_by_order[oi.order_id].append(oi)

    total_pages = math.ceil(total / ps) if total > 0 else 0
    return OrderListResponse(
        items=[_to_order_response(o, items_by_order[o.id], now) for o in orders],
        pagination=PaginationMeta(page=p, page_size=ps, total=total, total_pages=total_pages),
    )


def get_order(
    db: Session,
    user_id: uuid.UUID,
    order_id: uuid.UUID,
    *,
    now_utc: Optional[datetime] = None,
) -> OrderResponse:
    now = _utcnow(now_utc)
    order = db.execute(
        select(Order).where(Order.id == order_id, Order.user_id == user_id)
    ).scalar_one_or_none()
    if order is None:
        raise OrderServiceError("ORDER_NOT_FOUND", "Order not found.", http_status=404)
    items = list(
        db.execute(select(OrderItem).where(OrderItem.order_id == order.id)).scalars().all()
    )
    return _to_order_response(order, items, now)


def cancel_order(
    db: Session,
    user_id: uuid.UUID,
    order_id: uuid.UUID,
    *,
    now_utc: Optional[datetime] = None,
) -> OrderResponse:
    """Cancel an order atomically iff derived status is PLACED or ACCEPTED."""
    now = _utcnow(now_utc)
    try:
        order = db.execute(
            select(Order)
            .where(Order.id == order_id, Order.user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if order is None:
            raise OrderServiceError("ORDER_NOT_FOUND", "Order not found.", http_status=404)

        derived = derive_order_status(
            placed_at=order.placed_at,
            cancelled_at=order.cancelled_at,
            prep_minutes=order.prep_minutes,
            eta_minutes=order.eta_minutes,
            now_utc=now,
        )
        if derived not in ("PLACED", "ACCEPTED"):
            raise OrderServiceError(
                "ORDER_NOT_CANCELLABLE",
                f"Order cannot be cancelled in status '{derived}'.",
                http_status=409,
                details={"status": derived},
            )

        order.status = "CANCELLED"
        order.cancelled_at = now
        order.updated_at = now
        db.commit()

        items = list(
            db.execute(select(OrderItem).where(OrderItem.order_id == order.id)).scalars().all()
        )
        return _to_order_response(order, items, now)
    except OrderServiceError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
