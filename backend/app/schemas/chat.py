"""Typed Pydantic request and response contracts for Phase 6.4 chat & SSE APIs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.cart import CartResponse
from app.schemas.catalog import PaginationMeta

MAX_CHAT_CONTENT_LENGTH = 4000
MAX_CLIENT_TURN_ID_LENGTH = 128
MAX_CONVERSATION_TITLE_LENGTH = 120

ConversationRole = Literal["user", "assistant", "tool_call", "tool_result"]


class ConversationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=MAX_CONVERSATION_TITLE_LENGTH)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ChatMessageRequest(BaseModel):
    """Input payload for POST /api/conversations/{conversation_id}/messages."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, max_length=MAX_CHAT_CONTENT_LENGTH)
    client_turn_id: str = Field(..., min_length=1, max_length=MAX_CLIENT_TURN_ID_LENGTH)

    @field_validator("content")
    @classmethod
    def _validate_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("content must not be empty or whitespace only.")
        return cleaned

    @field_validator("client_turn_id")
    @classmethod
    def _validate_client_turn_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("client_turn_id must not be empty or whitespace only.")
        return cleaned


class ConversationResponse(BaseModel):
    id: uuid.UUID
    title: str | None
    active_turn_id: uuid.UUID | None
    constraint_diet: str | None = None
    constraint_allergens: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ConversationMessageResponse(BaseModel):
    id: uuid.UUID
    turn_id: uuid.UUID
    seq: int
    role: ConversationRole
    content: str | None
    tool_name: str | None
    tool_call_id: str | None
    tool_payload: dict[str, Any] | None
    is_error: bool = False
    provider: str | None
    model: str | None
    created_at: datetime


class ConversationListResponse(BaseModel):
    items: list[ConversationResponse]
    pagination: PaginationMeta


class ConversationDetailResponse(BaseModel):
    conversation: ConversationResponse
    messages: list[ConversationMessageResponse]
    cart: CartResponse
