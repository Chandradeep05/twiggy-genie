"""Schemas for inspecting, retracting, and promoting layered safety restrictions."""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

ScopeKind = Literal["account", "cart", "conversation"]


class PendingClarificationSummary(BaseModel):
    """Unresolved safety ambiguity blocking cart additions and checkout until clarified."""

    kind: str
    reason: str
    candidate_allergens: list[str] = Field(default_factory=list)
    created_at: Optional[str] = None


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
    pending_clarification: Optional[PendingClarificationSummary] = None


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
    pending_clarification: Optional[PendingClarificationSummary] = None


class PromoteRestrictionsRequest(BaseModel):
    """Explicit authenticated confirmation to save temporary restrictions into persistent Profile."""

    model_config = ConfigDict(extra="forbid")

    confirm: bool = Field(
        default=False,
        description="Must be explicitly True to promote temporary restrictions into persistent Profile.",
    )
    promote_diet: bool = False
    allergens: list[str] = Field(default_factory=list, max_length=20)
    conversation_id: Optional[uuid.UUID] = None
    clear_temporary_after_promote: bool = False


class PromoteRestrictionsResponse(BaseModel):
    profile: ProfileRestrictionsSummary
    restrictions: RestrictionsSummaryResponse


class ClarifyRestrictionsRequest(BaseModel):
    """Explicit authenticated user resolution for a pending safety clarification."""

    model_config = ConfigDict(extra="forbid")

    confirm: bool = Field(
        default=False,
        description="Must be explicitly True to resolve a pending safety clarification.",
    )
    action: Literal["confirm_restriction", "dismiss_not_allergic"]
    applies_to_order: Optional[bool] = Field(
        default=None,
        description="Required for third_party_scope clarifications: True applies to this order, False does not.",
    )
    diet: Optional[Literal["veg", "egg", "nonveg", "jain"]] = None
    allergens: list[str] = Field(default_factory=list, max_length=20)
    conversation_id: Optional[uuid.UUID] = None


class ClarifyRestrictionsResponse(BaseModel):
    resolved: bool = True
    action: Literal["confirm_restriction", "dismiss_not_allergic"]
    restrictions: RestrictionsSummaryResponse
