"""Schemas for inspecting, retracting, and promoting layered safety restrictions."""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

ScopeKind = Literal["account", "cart", "conversation"]


class ProfileRestrictionsSummary(BaseModel):
    scope: Literal["account"] = "account"
    diet: str
    allergens: list[str] = Field(default_factory=list)
    unsupported_allergens: list[str] = Field(default_factory=list)


class CartRestrictionsSummary(BaseModel):
    scope: Literal["cart"] = "cart"
    active_diet: Optional[str] = None
    active_allergens: list[str] = Field(default_factory=list)
    unsupported_allergens: list[str] = Field(default_factory=list)
    has_items: bool = False


class ConversationRestrictionsSummary(BaseModel):
    scope: Literal["conversation"] = "conversation"
    conversation_id: uuid.UUID
    constraint_diet: Optional[str] = None
    constraint_allergens: list[str] = Field(default_factory=list)
    unsupported_allergens: list[str] = Field(default_factory=list)


class EffectiveRestrictionsSummary(BaseModel):
    diet: str
    allergens: list[str] = Field(default_factory=list)
    unsupported_allergens: list[str] = Field(default_factory=list)


class RestrictionsSummaryResponse(BaseModel):
    """Layered view separating persistent account profile from temporary cart/conversation scopes."""

    profile: ProfileRestrictionsSummary
    cart: CartRestrictionsSummary
    conversation: Optional[ConversationRestrictionsSummary] = None
    effective: EffectiveRestrictionsSummary


class PromoteRestrictionsRequest(BaseModel):
    """Explicit authenticated confirmation to save temporary restrictions into persistent Profile."""

    model_config = ConfigDict(extra="forbid")

    confirm: bool = Field(
        default=False,
        description="Must be explicitly True to promote temporary restrictions into persistent Profile.",
    )
    promote_diet: bool = False
    allergens: Optional[list[str]] = Field(default=None, max_length=20)
    conversation_id: Optional[uuid.UUID] = None
    clear_temporary_after_promote: bool = False


class PromoteRestrictionsResponse(BaseModel):
    profile: ProfileRestrictionsSummary
    restrictions: RestrictionsSummaryResponse
