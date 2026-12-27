"""Authoritative transactional cart service for Twiggy Genie (Phase 3.3).

Transaction ownership:
    ``mutate_cart`` and ``clear_cart`` OWN the database transaction on the
    supplied ``Session``: they commit on success and roll back on any failure
    before re-raising. ``view_cart`` is strictly read-only and never creates a
    cart row or mutates version/ledger state.

Lock ordering (deadlock-free):
    1. ``carts`` row (``SELECT ... FOR UPDATE``)
    2. ``cart_items`` rows (``SELECT ... ORDER BY dish_id FOR UPDATE``)
    3. ``cart_mutations`` lookup / insert (unique ``(cart_id, mutation_id)``)

Version semantics:
    - Unpersisted cart: virtual version ``0`` (``cart_id=None``).
    - First state-changing mutation creates the persisted cart at version ``1``.
    - Subsequent state-changing mutations increment ``version`` by 1.
    - No-op mutations, idempotent replays, and failed mutations do not increment.

Pricing policy (DEC-02A/B/C, integer paise only):
    - Live ``dishes.price_paise`` is authoritative; ``unit_price_paise_at_add``
      is a reference snapshot for drift detection only and is NEVER silently
      overwritten on reads or ordinary mutations to an existing dish line.
    - Empty cart: all fees and totals are ``0``.
    - Non-empty cart: ``delivery_fee_paise = 3000``, ``platform_fee_paise = 0``,
      ``gst_paise = 0``, ``total_paise = subtotal_paise + 3000``.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    Cart,
    CartItem,
    CartMutation,
    Confirmation,
    Conversation,
    Dish,
    OrderPreviewSession,
    Profile,
    Restaurant,
)
from app.schemas.cart import (
    MAX_CART_ITEM_QUANTITY,
    CartClearRequest,
    CartErrorCode,
    CartErrorDetail,
    CartItemResponse,
    CartMutationRequest,
    CartResponse,
    CartRestaurantSummary,
)
from app.services.eta_service import calculate_eta, is_restaurant_open_at
from app.services.profile_service import get_profile_for_user
from app.services.safety_service import (
    check_dish_allergens,
    is_diet_compatible,
    merge_allergens,
    merge_strictest_diet,
)

DELIVERY_FEE_PAISE = 3000
PLATFORM_FEE_PAISE = 0
GST_PAISE = 0
MUTATION_UNIQUE_CONSTRAINT = "uq_cart_mutations_cart_mutation"
PG_UNIQUE_VIOLATION_SQLSTATE = "23505"


def _is_mutation_id_unique_violation(exc: IntegrityError) -> bool:
    """Return True iff ``exc`` is specifically a unique violation on cart_mutations.

    Uses structured driver diagnostics (psycopg v3 ``sqlstate`` and
    ``diag.constraint_name``). Never treats missing/unknown constraint metadata
    or unrelated constraints as an idempotency collision.
    """
    orig = getattr(exc, "orig", None)
    if orig is None:
        return False
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None) if diag is not None else None
    return sqlstate == PG_UNIQUE_VIOLATION_SQLSTATE and constraint_name == MUTATION_UNIQUE_CONSTRAINT


class CartServiceError(Exception):
    """Structured domain error compatible with ``CartErrorDetail``."""

    def __init__(
        self,
        code: CartErrorCode,
        message: str,
        *,
        http_status: int,
        details: Optional[dict[str, str | int | bool | None]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}

    def to_detail(self) -> CartErrorDetail:
        return CartErrorDetail(code=self.code, message=self.message, details=self.details)


def compute_mutation_fingerprint(
    *,
    operation: str,
    expected_version: Optional[int],
    dish_id: Optional[str] = None,
    quantity: Optional[int] = None,
    mode: Optional[str] = None,
    diet: Optional[str] = None,
    allergens: Optional[list[str]] = None,
) -> str:
    """Compute a deterministic 64-char SHA-256 hex digest of a canonical cart request."""
    payload: dict[str, str | int | list[str] | None] = {
        "op": operation,
        "expected_version": expected_version,
    }
    if operation == "mutate_cart":
        diet_clean = diet.strip().lower() if isinstance(diet, str) else None
        payload["dish_id"] = dish_id
        payload["quantity"] = quantity
        payload["mode"] = mode
        payload["diet"] = merge_strictest_diet(diet_clean)
        payload["allergens"] = sorted(merge_allergens(allergens))
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _empty_cart_response(
    *,
    cart_id: Optional[uuid.UUID] = None,
    version: int = 0,
    active_diet: Optional[str] = None,
    active_allergens: Optional[list[str]] = None,
    idempotent_replay: bool = False,
) -> CartResponse:
    return CartResponse(
        cart_id=cart_id,
        version=version,
        restaurant_id=None,
        restaurant=None,
        items=[],
        subtotal_paise=0,
        delivery_fee_paise=0,
        platform_fee_paise=0,
        gst_paise=0,
        total_paise=0,
        is_simulation_policy=True,
        has_stale_items=False,
        stale_reasons=[],
        cross_contamination_warning=bool(active_allergens),
        active_diet=active_diet,
        active_allergens=list(active_allergens or []),
        warnings=[],
        idempotent_replay=idempotent_replay,
    )


def _fetch_restaurant_safe(db: Session, restaurant_id: str):
    """Select non-description columns only so untrusted text never loads."""
    return db.execute(
        select(
            Restaurant.id,
            Restaurant.name,
            Restaurant.city,
            Restaurant.cuisine,
            Restaurant.lat,
            Restaurant.lng,
            Restaurant.open_hours,
            Restaurant.timezone,
            Restaurant.opens_at_minute,
            Restaurant.closes_at_minute,
            Restaurant.is_open,
        ).where(Restaurant.id == restaurant_id)
    ).one_or_none()


def _effective_profile_safety(
    profile: Optional[Profile],
    cart: Optional[Cart] = None,
    *,
    extra_diet: Optional[str] = None,
    extra_allergens: Optional[list[str]] = None,
) -> tuple[str, list[str], bool]:
    """Merge profile + persisted cart/session + per-request constraints monotonically."""
    merged_diet = merge_strictest_diet(
        profile.diet if profile else "nonveg",
        cart.active_diet if cart is not None else None,
        extra_diet,
    ) or "nonveg"
    combined = merge_allergens(
        list(profile.allergens or []) if profile else [],
        list(cart.active_allergens or []) if cart is not None else [],
        list(extra_allergens or []),
    )
    return merged_diet, combined, bool(combined)


def record_session_safety_constraints(
    db: Session,
    user_id: uuid.UUID,
    *,
    diet: Optional[str] = None,
    allergens: Optional[list[str]] = None,
    conversation_id: Optional[uuid.UUID] = None,
) -> tuple[Optional[str], list[str]]:
    """Persist strictest diet and union of allergens onto cart (and conversation if provided).

    Strictly monotonic: never removes or weakens previously declared constraints,
    and avoids creating a cart row when the incoming values do not tighten
    beyond the user's existing profile and cart constraints.
    """
    norm_diet = merge_strictest_diet(diet)
    norm_allergens = merge_allergens(allergens)
    existing_cart = db.execute(select(Cart).where(Cart.user_id == user_id)).scalar_one_or_none()
    profile = get_profile_for_user(db, user_id)

    current_diet = merge_strictest_diet(
        profile.diet if profile else None,
        existing_cart.active_diet if existing_cart is not None else None,
    )
    current_allergens = merge_allergens(
        list(profile.allergens or []) if profile else [],
        list(existing_cart.active_allergens or []) if existing_cart is not None else [],
    )
    proposed_diet = merge_strictest_diet(current_diet, norm_diet)
    proposed_allergens = merge_allergens(current_allergens, norm_allergens)
    tightens = (proposed_diet != current_diet) or (
        set(proposed_allergens) != set(current_allergens)
    )

    conv_changed = False
    if conversation_id is not None and (norm_diet is not None or norm_allergens):
        conv = db.execute(
            select(Conversation)
            .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
            .with_for_update()
        ).scalar_one_or_none()
        if conv is not None:
            new_cd = merge_strictest_diet(conv.constraint_diet, norm_diet)
            new_ca = merge_allergens(list(conv.constraint_allergens or []), norm_allergens)
            if new_cd != conv.constraint_diet or set(new_ca) != set(conv.constraint_allergens or []):
                conv.constraint_diet = new_cd
                conv.constraint_allergens = new_ca
                conv_changed = True

    if not tightens:
        if conv_changed:
            db.commit()
        return current_diet, current_allergens

    cart, _ = _acquire_and_lock_cart(db, user_id)
    new_diet = merge_strictest_diet(cart.active_diet, norm_diet)
    new_allergens = merge_allergens(list(cart.active_allergens or []), norm_allergens)
    changed = (new_diet != cart.active_diet) or (
        set(new_allergens) != set(cart.active_allergens or [])
    )
    if changed:
        cart.active_diet = new_diet
        cart.active_allergens = new_allergens
        cart.updated_at = func.now()
        # Any tightened constraint invalidates outstanding previews/confirmations.
        invalidate_cart_previews_and_confirmations(db, cart.id)

    db.commit()
    return merge_strictest_diet(profile.diet if profile else None, new_diet), merge_allergens(
        list(profile.allergens or []) if profile else [], new_allergens
    )


def _has_any_mutation(db: Session, cart_id: uuid.UUID) -> bool:
    return (
        db.execute(
            select(CartMutation.id).where(CartMutation.cart_id == cart_id).limit(1)
        ).scalar_one_or_none()
        is not None
    )


def _is_constraint_only_cart(
    db: Session,
    cart: Cart,
    *,
    created_now: bool,
    items: list[CartItem],
) -> bool:
    """Return True if a cart row exists solely to hold safety constraints prior to any cart mutation."""
    return (
        (not created_now)
        and cart.version == 1
        and cart.restaurant_id is None
        and not items
        and not _has_any_mutation(db, cart.id)
    )


def get_effective_safety_constraints(
    db: Session,
    user_id: uuid.UUID,
    profile: Optional[Profile] = None,
) -> tuple[Optional[str], list[str]]:
    """Strictly read-only helper merging profile and persisted cart/session constraints."""
    resolved_profile = profile if profile is not None else get_profile_for_user(db, user_id)
    cart = db.execute(select(Cart).where(Cart.user_id == user_id)).scalar_one_or_none()
    merged_diet = merge_strictest_diet(
        resolved_profile.diet if resolved_profile else None,
        cart.active_diet if cart is not None else None,
    )
    merged_allergens = merge_allergens(
        list(resolved_profile.allergens or []) if resolved_profile else [],
        list(cart.active_allergens or []) if cart is not None else [],
    )
    return merged_diet, merged_allergens


def _build_cart_response(
    db: Session,
    cart: Cart,
    items: list[CartItem],
    profile: Optional[Profile],
    *,
    now_utc: Optional[datetime] = None,
    idempotent_replay: bool = False,
    virtual_empty: bool = False,
) -> CartResponse:
    if not items or cart.restaurant_id is None:
        return _empty_cart_response(
            cart_id=None if virtual_empty else cart.id,
            version=0 if virtual_empty else cart.version,
            active_diet=cart.active_diet,
            active_allergens=list(cart.active_allergens or []),
            idempotent_replay=idempotent_replay,
        )

    rest = _fetch_restaurant_safe(db, cart.restaurant_id)
    dish_ids = [i.dish_id for i in items]
    dishes = {
        d.id: d
        for d in db.execute(select(Dish).where(Dish.id.in_(dish_ids))).scalars().all()
    }

    user_diet, user_allergens, has_allergens = _effective_profile_safety(profile, cart)
    user_lat = profile.lat if profile else None
    user_lng = profile.lng if profile else None

    is_open_now = False
    rest_summary: Optional[CartRestaurantSummary] = None
    cart_stale_reasons: list[CartErrorCode] = []
    warnings: list[str] = []

    if rest is not None:
        is_open_now = is_restaurant_open_at(
            rest.is_open,
            rest.opens_at_minute,
            rest.closes_at_minute,
            now_utc=now_utc,
            tz_name=rest.timezone,
        )
        if not is_open_now:
            cart_stale_reasons.append("RESTAURANT_CLOSED")
            warnings.append("Restaurant is currently closed.")
        min_prep = min(
            (dishes[i.dish_id].prep_minutes for i in items if i.dish_id in dishes),
            default=15,
        )
        eta = calculate_eta(min_prep, rest.lat, rest.lng, user_lat=user_lat, user_lng=user_lng)
        rest_summary = CartRestaurantSummary(
            id=rest.id,
            name=rest.name,
            city=rest.city,
            cuisine=rest.cuisine,
            open_hours=rest.open_hours,
            timezone=rest.timezone,
            currently_open=is_open_now,
            eta_minutes=eta.eta_minutes,
            eta_basis=eta.eta_basis,
            eta_assumptions=eta.assumptions,
        )

    item_views: list[CartItemResponse] = []
    subtotal_paise = 0
    any_cross_contam = has_allergens
    has_stale = not is_open_now
    seen_cart_reasons: set[CartErrorCode] = set(cart_stale_reasons)

    for ci in items:
        dish = dishes.get(ci.dish_id)
        item_reasons: list[CartErrorCode] = []
        if dish is None:
            item_reasons.append("DISH_UNAVAILABLE")
            live_price = ci.unit_price_paise_at_add
            name = ci.dish_id
            veg_type = "unknown"
            jain_friendly = False
            is_avail = False
            safety_status = "UNKNOWN_ALLERGEN_COVERAGE"
            safety_reason = "Dish record is no longer available."
            cross_contam = True
        else:
            live_price = dish.price_paise
            name = dish.name
            veg_type = dish.veg_type
            jain_friendly = dish.jain_friendly
            is_avail = dish.is_available
            if not dish.is_available:
                item_reasons.append("DISH_UNAVAILABLE")
            diet_ok = is_diet_compatible(dish.veg_type, dish.jain_friendly, user_diet)
            if not diet_ok:
                item_reasons.append("DIETARY_CONFLICT")
            al_res = check_dish_allergens(
                dish.allergens, dish.allergens_verified_complete, user_allergens
            )
            cross_contam = al_res.cross_contamination_warning
            if not al_res.eligible:
                item_reasons.append(
                    "ALLERGEN_CONFLICT" if al_res.code == "ALLERGEN_CONFLICT" else "UNKNOWN_ALLERGEN_COVERAGE"
                )
            safety_status = al_res.code if diet_ok else "DIETARY_CONFLICT"
            safety_reason = (
                al_res.reason if diet_ok else f"Dish does not satisfy '{user_diet}' diet."
            )

        price_changed = live_price != ci.unit_price_paise_at_add
        if price_changed:
            item_reasons.append("PRICE_CHANGED")
            warnings.append(
                f"Price for '{name}' changed from {ci.unit_price_paise_at_add} to {live_price} paise."
            )

        if item_reasons:
            has_stale = True
            for code in item_reasons:
                if code not in seen_cart_reasons:
                    cart_stale_reasons.append(code)
                    seen_cart_reasons.add(code)

        if cross_contam:
            any_cross_contam = True

        line_subtotal = live_price * ci.quantity
        subtotal_paise += line_subtotal

        item_views.append(
            CartItemResponse(
                cart_item_id=ci.id,
                dish_id=ci.dish_id,
                name=name,
                veg_type=veg_type,
                jain_friendly=jain_friendly,
                quantity=ci.quantity,
                unit_price_paise=live_price,
                unit_price_paise_at_add=ci.unit_price_paise_at_add,
                price_changed=price_changed,
                line_subtotal_paise=line_subtotal,
                is_available=is_avail,
                safety_status=safety_status,
                safety_reason=safety_reason,
                cross_contamination_warning=cross_contam,
                stale_reasons=item_reasons,
            )
        )

    if any_cross_contam:
        warnings.append("Cross-contamination information is unavailable; allergen-free food cannot be guaranteed.")

    total_paise = subtotal_paise + DELIVERY_FEE_PAISE + PLATFORM_FEE_PAISE + GST_PAISE
    return CartResponse(
        cart_id=cart.id,
        version=cart.version,
        restaurant_id=cart.restaurant_id,
        restaurant=rest_summary,
        items=item_views,
        subtotal_paise=subtotal_paise,
        delivery_fee_paise=DELIVERY_FEE_PAISE,
        platform_fee_paise=PLATFORM_FEE_PAISE,
        gst_paise=GST_PAISE,
        total_paise=total_paise,
        is_simulation_policy=True,
        has_stale_items=has_stale,
        stale_reasons=cart_stale_reasons,
        cross_contamination_warning=any_cross_contam,
        active_diet=cart.active_diet,
        active_allergens=list(cart.active_allergens or []),
        warnings=warnings,
        idempotent_replay=idempotent_replay,
    )


def _acquire_and_lock_cart(db: Session, user_id: uuid.UUID) -> tuple[Cart, bool]:
    """Race-safe cart initialization followed immediately by ``SELECT ... FOR UPDATE``.

    Returns ``(cart, created_now)``. When ``created_now`` is ``True``, the
    logical pre-mutation version is virtual ``0`` so ``expected_version=0`` matches.
    """
    insert_stmt = (
        pg_insert(Cart)
        .values(id=uuid.uuid4(), user_id=user_id, restaurant_id=None, version=1)
        .on_conflict_do_nothing(index_elements=["user_id"])
        .returning(Cart.id)
    )
    created_now = db.execute(insert_stmt).scalar_one_or_none() is not None
    cart = db.execute(
        select(Cart).where(Cart.user_id == user_id).with_for_update()
    ).scalar_one()
    return cart, created_now


def _lock_cart_items(db: Session, cart_id: uuid.UUID) -> list[CartItem]:
    """Lock cart item rows in deterministic ``dish_id`` order."""
    return list(
        db.execute(
            select(CartItem)
            .where(CartItem.cart_id == cart_id)
            .order_by(CartItem.dish_id.asc())
            .with_for_update()
        )
        .scalars()
        .all()
    )


def _check_idempotency(
    db: Session, cart_id: uuid.UUID, mutation_id: str, fingerprint: str
) -> Optional[CartResponse]:
    """Check ``cart_mutations`` BEFORE ``expected_version`` per Step 3.3 §7."""
    existing = db.execute(
        select(CartMutation).where(
            CartMutation.cart_id == cart_id,
            CartMutation.mutation_id == mutation_id,
        )
    ).scalar_one_or_none()
    if existing is None:
        return None
    if existing.request_fingerprint != fingerprint:
        raise CartServiceError(
            "IDEMPOTENCY_CONFLICT",
            "mutation_id was already used with a different request payload.",
            http_status=409,
            details={"mutation_id": mutation_id},
        )
    replayed = CartResponse.model_validate(existing.response_payload)
    return replayed.model_copy(update={"idempotent_replay": True})


def _persist_mutation_and_commit(
    db: Session,
    *,
    cart_id: uuid.UUID,
    mutation_id: str,
    fingerprint: str,
    resulting_version: int,
    response: CartResponse,
) -> CartResponse:
    db.add(
        CartMutation(
            id=uuid.uuid4(),
            cart_id=cart_id,
            mutation_id=mutation_id,
            request_fingerprint=fingerprint,
            resulting_version=resulting_version,
            response_payload=response.model_dump(mode="json"),
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_mutation_id_unique_violation(exc):
            replayed = _check_idempotency(db, cart_id, mutation_id, fingerprint)
            if replayed is not None:
                return replayed
        raise
    return response


def invalidate_cart_previews_and_confirmations(
    db: Session,
    cart_id: uuid.UUID,
    *,
    now_utc: Optional[datetime] = None,
) -> None:
    """Invalidate active preview sessions & unused confirmations for a cart.

    Caller MUST already hold ``SELECT ... FOR UPDATE`` on ``carts`` (and
    ``cart_items`` when mutating) to preserve deadlock-free lock ordering:
    ``carts -> cart_items -> preview/confirmations``.
    """
    ts = now_utc or func.now()
    db.execute(
        update(OrderPreviewSession)
        .where(
            OrderPreviewSession.cart_id == cart_id,
            OrderPreviewSession.invalidated_at.is_(None),
        )
        .values(invalidated_at=ts)
    )
    db.execute(
        update(Confirmation)
        .where(
            Confirmation.cart_id == cart_id,
            Confirmation.used_at.is_(None),
            Confirmation.invalidated_at.is_(None),
        )
        .values(invalidated_at=ts)
    )


def view_cart(
    db: Session,
    user_id: uuid.UUID,
    *,
    now_utc: Optional[datetime] = None,
) -> CartResponse:
    """Strictly read-only cart retrieval. Never creates a cart row or mutates state."""
    cart = db.execute(select(Cart).where(Cart.user_id == user_id)).scalar_one_or_none()
    if cart is None:
        return _empty_cart_response(cart_id=None, version=0)

    items = list(
        db.execute(
            select(CartItem)
            .where(CartItem.cart_id == cart.id)
            .order_by(CartItem.dish_id.asc())
        )
        .scalars()
        .all()
    )
    profile = get_profile_for_user(db, user_id)
    constraint_only = _is_constraint_only_cart(db, cart, created_now=False, items=items)
    return _build_cart_response(
        db, cart, items, profile, now_utc=now_utc, virtual_empty=constraint_only
    )


def _tightens_constraints(
    profile: Optional[Profile],
    cart: Optional[Cart],
    req_diet: Optional[str],
    req_allergens: list[str],
) -> bool:
    """Return True iff incoming request constraints tighten effective (profile + cart) safety."""
    if req_diet is None and not req_allergens:
        return False
    cur_diet = merge_strictest_diet(
        profile.diet if profile else None,
        cart.active_diet if cart is not None else None,
    )
    cur_allergens = merge_allergens(
        list(profile.allergens or []) if profile else [],
        list(cart.active_allergens or []) if cart is not None else [],
    )
    prop_diet = merge_strictest_diet(cur_diet, req_diet)
    prop_allergens = merge_allergens(cur_allergens, req_allergens)
    return (prop_diet != cur_diet) or (set(prop_allergens) != set(cur_allergens))


def _refresh_replay_safety_response(
    db: Session,
    user_id: uuid.UUID,
    replayed: CartResponse,
) -> CartResponse:
    """Overlay live cart/profile safety state onto a replayed CartResponse without mutating history.

    Preserves the stored ``CartMutation.response_payload`` untouched in PostgreSQL
    while preventing callers/LLMs from seeing falsely "safe" stale safety fields.
    """
    cart = db.execute(select(Cart).where(Cart.user_id == user_id)).scalar_one_or_none()
    profile = get_profile_for_user(db, user_id)
    live_diet, live_allergens, has_allergens = _effective_profile_safety(profile, cart)
    active_diet = cart.active_diet if cart is not None else None
    active_allergens = list(cart.active_allergens or []) if cart is not None else []

    if not replayed.items:
        return replayed.model_copy(
            update={
                "active_diet": active_diet,
                "active_allergens": active_allergens,
                "cross_contamination_warning": has_allergens or replayed.cross_contamination_warning,
            }
        )

    dish_ids = [item.dish_id for item in replayed.items]
    dishes = {
        d.id: d
        for d in db.execute(select(Dish).where(Dish.id.in_(dish_ids))).scalars().all()
    }
    _SAFETY_CODES: set[CartErrorCode] = {
        "DIETARY_CONFLICT",
        "ALLERGEN_CONFLICT",
        "UNKNOWN_ALLERGEN_COVERAGE",
    }

    updated_items: list[CartItemResponse] = []
    merged_cart_reasons: list[CartErrorCode] = [
        r for r in replayed.stale_reasons if r not in _SAFETY_CODES
    ]
    seen_reasons: set[CartErrorCode] = set(merged_cart_reasons)
    any_cross_contam = has_allergens

    for item in replayed.items:
        non_safety_reasons = [r for r in item.stale_reasons if r not in _SAFETY_CODES]
        dish = dishes.get(item.dish_id)
        if dish is None:
            item_reasons = list(non_safety_reasons)
            safety_status = item.safety_status
            safety_reason = item.safety_reason
            cross_contam = item.cross_contamination_warning
        else:
            item_reasons = list(non_safety_reasons)
            diet_ok = is_diet_compatible(dish.veg_type, dish.jain_friendly, live_diet)
            if not diet_ok:
                item_reasons.append("DIETARY_CONFLICT")
            al_res = check_dish_allergens(
                dish.allergens, dish.allergens_verified_complete, live_allergens
            )
            cross_contam = al_res.cross_contamination_warning
            if not al_res.eligible:
                item_reasons.append(
                    "ALLERGEN_CONFLICT"
                    if al_res.code == "ALLERGEN_CONFLICT"
                    else "UNKNOWN_ALLERGEN_COVERAGE"
                )
            safety_status = al_res.code if diet_ok else "DIETARY_CONFLICT"
            safety_reason = (
                al_res.reason if diet_ok else f"Dish does not satisfy '{live_diet}' diet."
            )

        if cross_contam:
            any_cross_contam = True
        for code in item_reasons:
            if code not in seen_reasons:
                merged_cart_reasons.append(code)
                seen_reasons.add(code)

        updated_items.append(
            item.model_copy(
                update={
                    "safety_status": safety_status,
                    "safety_reason": safety_reason,
                    "cross_contamination_warning": cross_contam,
                    "stale_reasons": item_reasons,
                }
            )
        )

    return replayed.model_copy(
        update={
            "items": updated_items,
            "active_diet": active_diet,
            "active_allergens": active_allergens,
            "cross_contamination_warning": any_cross_contam,
            "has_stale_items": bool(merged_cart_reasons),
            "stale_reasons": merged_cart_reasons,
        }
    )


def mutate_cart(
    db: Session,
    user_id: uuid.UUID,
    request: CartMutationRequest,
    *,
    now_utc: Optional[datetime] = None,
) -> CartResponse:
    """Atomically add, set, or remove a cart item with idempotency and safety checks."""
    req_diet = merge_strictest_diet(getattr(request, "diet", None))
    req_allergens = merge_allergens(getattr(request, "allergens", None))
    fingerprint = compute_mutation_fingerprint(
        operation="mutate_cart",
        expected_version=request.expected_version,
        dish_id=request.dish_id,
        quantity=request.quantity,
        mode=request.mode,
        diet=req_diet,
        allergens=req_allergens,
    )
    constraints_tightened = False
    try:
        cart, created_now = _acquire_and_lock_cart(db, user_id)
        items = _lock_cart_items(db, cart.id)
        profile = get_profile_for_user(db, user_id)
        constraints_tightened = _tightens_constraints(profile, cart, req_diet, req_allergens)

        # Mandatory §7 ordering: check idempotency BEFORE expected_version.
        replayed = _check_idempotency(db, cart.id, request.mutation_id, fingerprint)
        if replayed is not None:
            db.rollback()
            if constraints_tightened:
                record_session_safety_constraints(
                    db, user_id, diet=req_diet, allergens=req_allergens
                )
            return _refresh_replay_safety_response(db, user_id, replayed)

        constraint_only = _is_constraint_only_cart(
            db, cart, created_now=created_now, items=items
        )
        logical_version = 0 if (created_now or constraint_only) else cart.version
        if request.expected_version is not None and request.expected_version != logical_version:
            raise CartServiceError(
                "CART_VERSION_CONFLICT",
                f"Expected cart version {request.expected_version}, but current version is {logical_version}.",
                http_status=409,
                details={
                    "expected_version": request.expected_version,
                    "current_version": logical_version,
                },
            )

        items_by_dish = {ci.dish_id: ci for ci in items}
        existing_item = items_by_dish.get(request.dish_id)
        state_changed = False

        # Persist any stricter per-request dietary/allergen constraints monotonically.
        if req_diet is not None or req_allergens:
            new_diet = merge_strictest_diet(cart.active_diet, req_diet)
            new_allergens = merge_allergens(list(cart.active_allergens or []), req_allergens)
            if new_diet != cart.active_diet or set(new_allergens) != set(cart.active_allergens or []):
                cart.active_diet = new_diet
                cart.active_allergens = new_allergens
                cart.updated_at = func.now()
                invalidate_cart_previews_and_confirmations(db, cart.id, now_utc=now_utc)
                constraints_tightened = True
                db.flush()

        # Removal path (mode='set', quantity=0): bypasses closed/unavailable/safety checks
        # so users can always clean up stale or unsafe items.
        if request.mode == "set" and request.quantity == 0:
            if existing_item is not None:
                db.delete(existing_item)
                items = [ci for ci in items if ci.dish_id != request.dish_id]
                if not items:
                    cart.restaurant_id = None
                state_changed = True
        else:
            dish = db.get(Dish, request.dish_id)
            if dish is None:
                raise CartServiceError(
                    "DISH_NOT_FOUND",
                    f"Dish '{request.dish_id}' does not exist.",
                    http_status=404,
                    details={"dish_id": request.dish_id},
                )

            if cart.restaurant_id is not None and cart.restaurant_id != dish.restaurant_id:
                raise CartServiceError(
                    "DIFFERENT_RESTAURANT",
                    "Cart already contains items from another restaurant. Clear the cart explicitly before switching.",
                    http_status=409,
                    details={
                        "current_restaurant_id": cart.restaurant_id,
                        "requested_restaurant_id": dish.restaurant_id,
                    },
                )

            rest = _fetch_restaurant_safe(db, dish.restaurant_id)
            if rest is None or not is_restaurant_open_at(
                rest.is_open,
                rest.opens_at_minute,
                rest.closes_at_minute,
                now_utc=now_utc,
                tz_name=rest.timezone,
            ):
                raise CartServiceError(
                    "RESTAURANT_CLOSED",
                    "Restaurant is currently closed and cannot accept cart additions.",
                    http_status=422,
                    details={"restaurant_id": dish.restaurant_id},
                )

            if not dish.is_available:
                raise CartServiceError(
                    "DISH_UNAVAILABLE",
                    f"Dish '{dish.name}' is currently unavailable.",
                    http_status=422,
                    details={"dish_id": dish.id},
                )

            user_diet, user_allergens, _ = _effective_profile_safety(profile, cart)
            if not is_diet_compatible(dish.veg_type, dish.jain_friendly, user_diet):
                raise CartServiceError(
                    "DIETARY_CONFLICT",
                    f"Dish '{dish.name}' does not satisfy your '{user_diet}' dietary restriction.",
                    http_status=422,
                    details={"dish_id": dish.id, "diet": user_diet},
                )

            al_res = check_dish_allergens(
                dish.allergens, dish.allergens_verified_complete, user_allergens
            )
            if not al_res.eligible:
                code: CartErrorCode = (
                    "ALLERGEN_CONFLICT"
                    if al_res.code == "ALLERGEN_CONFLICT"
                    else "UNKNOWN_ALLERGEN_COVERAGE"
                )
                raise CartServiceError(
                    code,
                    al_res.reason,
                    http_status=422,
                    details={"dish_id": dish.id},
                )

            if request.mode == "add":
                base_qty = existing_item.quantity if existing_item is not None else 0
                new_qty = base_qty + request.quantity
            else:
                new_qty = request.quantity

            if new_qty > MAX_CART_ITEM_QUANTITY:
                raise CartServiceError(
                    "QUANTITY_LIMIT_EXCEEDED",
                    f"Quantity for dish '{dish.id}' cannot exceed {MAX_CART_ITEM_QUANTITY} (requested total: {new_qty}).",
                    http_status=422,
                    details={
                        "dish_id": dish.id,
                        "max_quantity": MAX_CART_ITEM_QUANTITY,
                        "resulting_quantity": new_qty,
                    },
                )

            if existing_item is None:
                new_item = CartItem(
                    id=uuid.uuid4(),
                    cart_id=cart.id,
                    dish_id=dish.id,
                    quantity=new_qty,
                    unit_price_paise_at_add=dish.price_paise,
                )
                db.add(new_item)
                items.append(new_item)
                cart.restaurant_id = dish.restaurant_id
                state_changed = True
            elif existing_item.quantity != new_qty:
                # Preserve unit_price_paise_at_add so price drift remains visible.
                existing_item.quantity = new_qty
                state_changed = True

        if state_changed:
            if not (created_now or constraint_only):
                cart.version = cart.version + 1
                invalidate_cart_previews_and_confirmations(db, cart.id, now_utc=now_utc)
            cart.updated_at = func.now()
            db.flush()

        response = _build_cart_response(db, cart, items, profile, now_utc=now_utc)
        result = _persist_mutation_and_commit(
            db,
            cart_id=cart.id,
            mutation_id=request.mutation_id,
            fingerprint=fingerprint,
            resulting_version=cart.version,
            response=response,
        )
        if result.idempotent_replay:
            if constraints_tightened:
                record_session_safety_constraints(
                    db, user_id, diet=req_diet, allergens=req_allergens
                )
            return _refresh_replay_safety_response(db, user_id, result)
        return result
    except CartServiceError:
        db.rollback()
        # Preserve newly declared safety constraints even when the dish mutation is rejected.
        if constraints_tightened:
            record_session_safety_constraints(
                db, user_id, diet=req_diet, allergens=req_allergens
            )
        raise
    except Exception:
        db.rollback()
        raise


def clear_cart(
    db: Session,
    user_id: uuid.UUID,
    request: CartClearRequest,
) -> CartResponse:
    """Atomically clear all items and restaurant association while preserving the cart row."""
    fingerprint = compute_mutation_fingerprint(
        operation="clear_cart",
        expected_version=request.expected_version,
    )
    try:
        cart, created_now = _acquire_and_lock_cart(db, user_id)
        items = _lock_cart_items(db, cart.id)

        replayed = _check_idempotency(db, cart.id, request.mutation_id, fingerprint)
        if replayed is not None:
            db.rollback()
            return _refresh_replay_safety_response(db, user_id, replayed)

        constraint_only = _is_constraint_only_cart(
            db, cart, created_now=created_now, items=items
        )
        logical_version = 0 if (created_now or constraint_only) else cart.version
        if request.expected_version is not None and request.expected_version != logical_version:
            raise CartServiceError(
                "CART_VERSION_CONFLICT",
                f"Expected cart version {request.expected_version}, but current version is {logical_version}.",
                http_status=409,
                details={
                    "expected_version": request.expected_version,
                    "current_version": logical_version,
                },
            )

        state_changed = bool(items) or cart.restaurant_id is not None
        if state_changed:
            for ci in items:
                db.delete(ci)
            cart.restaurant_id = None
            if not (created_now or constraint_only):
                cart.version = cart.version + 1
                invalidate_cart_previews_and_confirmations(db, cart.id)
            cart.updated_at = func.now()
            db.flush()

        response = _empty_cart_response(
            cart_id=cart.id,
            version=cart.version,
            active_diet=cart.active_diet,
            active_allergens=list(cart.active_allergens or []),
        )
        return _persist_mutation_and_commit(
            db,
            cart_id=cart.id,
            mutation_id=request.mutation_id,
            fingerprint=fingerprint,
            resulting_version=cart.version,
            response=response,
        )
    except CartServiceError:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
