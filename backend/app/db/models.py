"""SQLAlchemy 2.0 ORM models for Twiggy Genie.

Phase 1 tables: users, profiles, api_tokens, restaurants, dishes.
Phase 3.1 tables: carts, cart_items, cart_mutations.
Confirmations, orders, and order_items belong to later steps and are deferred.

Cart version semantics (for Step 3.3 implementation):
- No persisted ``carts`` row yet: read-only ``GET /api/cart`` returns an empty
  cart with virtual version ``0`` without creating a row.
- Persisted ``carts`` row: ``version`` starts at ``1`` (``CHECK (version >= 1)``).
- First state-changing mutation creates the persisted cart at version ``1``.

Mutation ledger retention:
- ``cart_mutations`` provides retry-safe idempotency per ``(cart_id, mutation_id)``.
- Deleting a row ends idempotency protection for that ``mutation_id``.
- Cleanup/retention pruning (e.g., TTL policy) is deferred; no cleanup worker exists.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    """Application user identity (web Supabase Auth `sub` or synthetic eval user)."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[Optional[str]] = mapped_column(String(320), unique=True, nullable=True)
    auth_provider: Mapped[str] = mapped_column(String(32), nullable=False, default="supabase")
    is_eval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    profile: Mapped[Optional["Profile"]] = relationship(
        back_populates="user", uselist=False, passive_deletes=True
    )
    api_tokens: Mapped[list["ApiToken"]] = relationship(
        back_populates="user", passive_deletes=True
    )
    cart: Mapped[Optional["Cart"]] = relationship(
        back_populates="user", uselist=False, passive_deletes=True
    )

    __table_args__ = (
        CheckConstraint("auth_provider IN ('supabase', 'eval')", name="ck_users_auth_provider"),
    )


class Profile(Base):
    """User dietary, allergen, budget, and delivery-location preferences."""

    __tablename__ = "profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    diet: Mapped[str] = mapped_column(String(16), nullable=False, default="veg")
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    delivery_address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    lat: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    lng: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    default_budget_paise: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    user: Mapped["User"] = relationship(back_populates="profile")

    __table_args__ = (
        CheckConstraint("diet IN ('veg', 'egg', 'nonveg', 'jain')", name="ck_profiles_diet"),
        CheckConstraint(
            "default_budget_paise IS NULL OR default_budget_paise > 0",
            name="ck_profiles_budget_positive",
        ),
        CheckConstraint(
            "(lat IS NULL AND lng IS NULL) OR (lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180)",
            name="ck_profiles_lat_lng_valid",
        ),
    )


class ApiToken(Base):
    """Opaque MCP/evaluation bearer tokens stored exclusively as HMAC-SHA256 digests."""

    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    label: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    scope: Mapped[str] = mapped_column(String(32), nullable=False, default="mcp")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="api_tokens")

    __table_args__ = (
        CheckConstraint("scope IN ('mcp', 'eval')", name="ck_api_tokens_scope"),
        Index("ix_api_tokens_user_active", "user_id", "revoked_at", "expires_at"),
    )


class Restaurant(Base):
    """Restaurant catalog seeded from dataset `restaurants.json` (IDs R001..R120 preserved)."""

    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    city: Mapped[str] = mapped_column(Text, nullable=False)
    cuisine: Mapped[str] = mapped_column(Text, nullable=False)
    # Stored for audit/display only; MUST be excluded from AI tool payloads.
    description: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float] = mapped_column(Double, nullable=False)
    lng: Mapped[float] = mapped_column(Double, nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(2, 1), nullable=False)
    open_hours: Mapped[str] = mapped_column(Text, nullable=False)
    timezone: Mapped[str] = mapped_column(Text, nullable=False, default="Asia/Kolkata")
    opens_at_minute: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    closes_at_minute: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False)
    price_band: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    dishes: Mapped[list["Dish"]] = relationship(back_populates="restaurant")

    __table_args__ = (
        CheckConstraint("price_band BETWEEN 1 AND 4", name="ck_restaurants_price_band"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="ck_restaurants_rating"),
        CheckConstraint("opens_at_minute BETWEEN 0 AND 1439", name="ck_restaurants_opens_min"),
        CheckConstraint("closes_at_minute BETWEEN 0 AND 1439", name="ck_restaurants_closes_min"),
        Index("ix_restaurants_city_cuisine_open", "city", "cuisine", "is_open"),
    )


class Dish(Base):
    """Dish catalog seeded from dataset `dishes.json` (IDs D0001..D3000 preserved)."""

    __tablename__ = "dishes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey("restaurants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Non-unique within a restaurant; NEVER use as identity or deduplication key.
    name: Mapped[str] = mapped_column(Text, nullable=False)
    veg_type: Mapped[str] = mapped_column(Text, nullable=False)
    jain_friendly: Mapped[bool] = mapped_column(Boolean, nullable=False)
    spice_level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    # Defaults to FALSE for twiggy_genie_v1 because completeness is not guaranteed (DEC-05).
    allergens_verified_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    source_price_rupees: Mapped[int] = mapped_column(Integer, nullable=False)
    price_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    prep_minutes: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rating: Mapped[Decimal] = mapped_column(Numeric(2, 1), nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    restaurant: Mapped["Restaurant"] = relationship(back_populates="dishes")

    __table_args__ = (
        CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name="ck_dishes_veg_type"),
        CheckConstraint("spice_level BETWEEN 0 AND 5", name="ck_dishes_spice_level"),
        CheckConstraint("source_price_rupees > 0", name="ck_dishes_source_price_positive"),
        CheckConstraint("price_paise > 0", name="ck_dishes_price_paise_positive"),
        CheckConstraint("price_paise = source_price_rupees * 100", name="ck_dishes_price_parity"),
        CheckConstraint("prep_minutes > 0", name="ck_dishes_prep_minutes_positive"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="ck_dishes_rating"),
        Index("ix_dishes_filter", "restaurant_id", "veg_type", "jain_friendly", "price_paise"),
        Index("ix_dishes_allergens_gin", "allergens", postgresql_using="gin"),
    )


class Cart(Base):
    """Persistent single-restaurant cart per user (Phase 3.1 foundation).

    Note: ``restaurant_id`` is ``Text`` to match ``restaurants.id`` (``R001..R120``).
    An empty persisted cart has ``restaurant_id IS NULL`` and zero ``cart_items``.
    """

    __tablename__ = "carts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    restaurant_id: Mapped[Optional[str]] = mapped_column(
        Text,
        ForeignKey("restaurants.id", ondelete="RESTRICT"),
        nullable=True,
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    user: Mapped["User"] = relationship(back_populates="cart")
    items: Mapped[list["CartItem"]] = relationship(
        back_populates="cart", passive_deletes=True
    )
    mutations: Mapped[list["CartMutation"]] = relationship(
        back_populates="cart", passive_deletes=True
    )

    __table_args__ = (
        UniqueConstraint("user_id", name="uq_carts_user_id"),
        CheckConstraint("version >= 1", name="ck_carts_version_positive"),
    )


class CartItem(Base):
    """Dish line item inside a cart, keyed strictly by ``dish_id`` (Phase 3.1).

    Note: ``dish_id`` is ``Text`` to match ``dishes.id`` (``D0001..D3000``).
    ``unit_price_paise_at_add`` is a reference snapshot for drift detection only;
    live ``dishes.price_paise`` remains authoritative for pricing.
    """

    __tablename__ = "cart_items"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    cart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("carts.id", ondelete="CASCADE"),
        nullable=False,
    )
    dish_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey("dishes.id", ondelete="RESTRICT"),
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_paise_at_add: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=func.now(),
    )

    cart: Mapped["Cart"] = relationship(back_populates="items")

    __table_args__ = (
        UniqueConstraint("cart_id", "dish_id", name="uq_cart_items_cart_dish"),
        CheckConstraint("quantity BETWEEN 1 AND 50", name="ck_cart_items_quantity_range"),
        CheckConstraint("unit_price_paise_at_add > 0", name="ck_cart_items_price_positive"),
        Index("ix_cart_items_cart_id", "cart_id"),
    )


class CartMutation(Base):
    """Retry-safe idempotency ledger for cart mutations (Phase 3.1).

    Do not store bearer tokens, credentials, secrets, or unnecessary personal data
    inside ``response_payload``. Deleting a row removes idempotency protection for
    that ``mutation_id``.
    """

    __tablename__ = "cart_mutations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    cart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("carts.id", ondelete="CASCADE"),
        nullable=False,
    )
    mutation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    resulting_version: Mapped[int] = mapped_column(Integer, nullable=False)
    response_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )

    cart: Mapped["Cart"] = relationship(back_populates="mutations")

    __table_args__ = (
        UniqueConstraint("cart_id", "mutation_id", name="uq_cart_mutations_cart_mutation"),
        CheckConstraint("resulting_version >= 1", name="ck_cart_mutations_version_positive"),
        Index("ix_cart_mutations_cart_id", "cart_id"),
    )
