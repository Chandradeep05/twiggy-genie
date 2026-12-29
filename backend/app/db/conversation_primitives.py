"""PostgreSQL fenced turn-lease and client-turn idempotency primitives (Phase 6.1).

Strictly database/model-level primitives matching PHASE6_CONVERSATION_DATA_MODEL.md.
No LLM invocations, tool registry, orchestration loops, or SSE transport live here.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import Conversation, ConversationMessage

INITIAL_LEASE_SECONDS = 90
RENEWAL_LEASE_SECONDS = 60


def _utcnow(now_utc: Optional[datetime]) -> datetime:
    if now_utc is None:
        return datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(timezone.utc)


def hash_turn_content(content: str) -> str:
    """Return canonical SHA-256 hex digest of normalized message content."""
    return hashlib.sha256(content.strip().encode("utf-8")).hexdigest()


class ConversationPrimitiveError(Exception):
    """Base structured error for conversation lease and idempotency primitives."""

    def __init__(self, code: str, message: str, *, http_status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


class ConversationNotFoundError(ConversationPrimitiveError):
    def __init__(self, message: str = "Conversation not found.") -> None:
        super().__init__("CONVERSATION_NOT_FOUND", message, http_status=404)


class ConversationBusyError(ConversationPrimitiveError):
    def __init__(self, message: str = "A turn is already active on this conversation.") -> None:
        super().__init__("CONVERSATION_BUSY", message, http_status=409)


class IdempotencyConflictError(ConversationPrimitiveError):
    def __init__(
        self,
        message: str = "client_turn_id was already used with different message content.",
    ) -> None:
        super().__init__("IDEMPOTENCY_CONFLICT", message, http_status=409)


class LeaseLostError(ConversationPrimitiveError):
    def __init__(self, message: str = "Turn lease expired or was superseded.") -> None:
        super().__init__("LEASE_LOST", message, http_status=409)


LeaseStatus = Literal["acquired", "replay", "recovered"]


@dataclass(frozen=True)
class LeaseAcquisitionResult:
    status: LeaseStatus
    turn_id: uuid.UUID
    user_message: ConversationMessage
    replay_assistant_message: Optional[ConversationMessage] = None
    expires_at: Optional[datetime] = None


def _next_seq(db: Session, conversation_id: uuid.UUID) -> int:
    current = db.execute(
        select(func.coalesce(func.max(ConversationMessage.seq), 0)).where(
            ConversationMessage.conversation_id == conversation_id
        )
    ).scalar_one()
    return int(current) + 1


def acquire_turn_lease(
    db: Session,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    turn_id: uuid.UUID,
    content: str,
    client_turn_id: Optional[str] = None,
    now_utc: Optional[datetime] = None,
) -> LeaseAcquisitionResult:
    """Atomically check client_turn_id idempotency and acquire a 90s fenced lease."""
    now = _utcnow(now_utc)
    normalized_content = content.strip()
    content_hash = hash_turn_content(normalized_content)
    norm_client_id = client_turn_id.strip() if client_turn_id is not None else None

    try:
        conv = db.execute(
            select(Conversation)
            .where(Conversation.id == conversation_id, Conversation.user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if conv is None:
            raise ConversationNotFoundError()

        lease_active = (
            conv.active_turn_id is not None
            and conv.active_turn_expires_at is not None
            and _utcnow(conv.active_turn_expires_at) > now
        )

        if norm_client_id is not None:
            existing_user = db.execute(
                select(ConversationMessage).where(
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.client_turn_id == norm_client_id,
                    ConversationMessage.role == "user",
                )
            ).scalar_one_or_none()

            if existing_user is not None:
                if existing_user.client_turn_hash != content_hash:
                    raise IdempotencyConflictError()

                if lease_active and conv.active_turn_id == existing_user.turn_id:
                    raise ConversationBusyError()

                assistant_msg = db.execute(
                    select(ConversationMessage)
                    .where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.turn_id == existing_user.turn_id,
                        ConversationMessage.role == "assistant",
                    )
                    .order_by(ConversationMessage.seq.desc())
                    .limit(1)
                ).scalar_one_or_none()
                if assistant_msg is not None:
                    db.commit()
                    return LeaseAcquisitionResult(
                        status="replay",
                        turn_id=existing_user.turn_id,
                        user_message=existing_user,
                        replay_assistant_message=assistant_msg,
                    )

                if lease_active:
                    raise ConversationBusyError()

                # Abandoned prior turn with matching client_turn_id/hash: take over lease
                # with a fresh fencing token and atomically re-parent all prior messages
                # of that abandoned turn to the new turn_id so post-recovery replay works.
                old_turn_id = existing_user.turn_id
                expires_at = now + timedelta(seconds=INITIAL_LEASE_SECONDS)
                db.execute(
                    update(ConversationMessage)
                    .where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.turn_id == old_turn_id,
                    )
                    .values(turn_id=turn_id)
                )
                existing_user.turn_id = turn_id
                conv.active_turn_id = turn_id
                conv.active_turn_expires_at = expires_at
                conv.updated_at = now
                db.commit()
                return LeaseAcquisitionResult(
                    status="recovered",
                    turn_id=turn_id,
                    user_message=existing_user,
                    expires_at=expires_at,
                )

        if lease_active:
            raise ConversationBusyError()

        expires_at = now + timedelta(seconds=INITIAL_LEASE_SECONDS)
        conv.active_turn_id = turn_id
        conv.active_turn_expires_at = expires_at
        conv.updated_at = now

        user_msg = ConversationMessage(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            turn_id=turn_id,
            client_turn_id=norm_client_id,
            client_turn_hash=content_hash if norm_client_id is not None else None,
            seq=_next_seq(db, conversation_id),
            role="user",
            content=normalized_content,
            created_at=now,
        )
        db.add(user_msg)
        db.commit()
        return LeaseAcquisitionResult(
            status="acquired",
            turn_id=turn_id,
            user_message=user_msg,
            expires_at=expires_at,
        )
    except Exception:
        db.rollback()
        raise


def renew_turn_lease(
    db: Session,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    *,
    now_utc: Optional[datetime] = None,
) -> bool:
    """Extend lease by +60s iff turn_id still owns active_turn_id."""
    now = _utcnow(now_utc)
    new_expires = now + timedelta(seconds=RENEWAL_LEASE_SECONDS)
    try:
        res = db.execute(
            update(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.active_turn_id == turn_id,
            )
            .values(active_turn_expires_at=new_expires, updated_at=now)
        )
        db.commit()
        return (res.rowcount or 0) == 1
    except Exception:
        db.rollback()
        raise


def append_fenced_message(
    db: Session,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    *,
    role: Literal["assistant", "tool_call", "tool_result"],
    content: Optional[str] = None,
    tool_name: Optional[str] = None,
    tool_call_id: Optional[str] = None,
    tool_payload: Optional[dict[str, Any]] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    now_utc: Optional[datetime] = None,
) -> ConversationMessage:
    """Persist a turn-owned message iff turn_id still matches conversations.active_turn_id."""
    now = _utcnow(now_utc)
    try:
        conv = db.execute(
            select(Conversation)
            .where(Conversation.id == conversation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if conv is None or conv.active_turn_id != turn_id:
            raise LeaseLostError()

        msg = ConversationMessage(
            id=uuid.uuid4(),
            conversation_id=conversation_id,
            turn_id=turn_id,
            seq=_next_seq(db, conversation_id),
            role=role,
            content=content,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            tool_payload=tool_payload,
            provider=provider,
            model=model,
            created_at=now,
        )
        db.add(msg)
        conv.updated_at = now
        db.commit()
        return msg
    except Exception:
        db.rollback()
        raise


def release_turn_lease(
    db: Session,
    conversation_id: uuid.UUID,
    turn_id: uuid.UUID,
    *,
    now_utc: Optional[datetime] = None,
) -> bool:
    """Conditionally clear the lease iff turn_id still matches active_turn_id."""
    now = _utcnow(now_utc)
    try:
        res = db.execute(
            update(Conversation)
            .where(
                Conversation.id == conversation_id,
                Conversation.active_turn_id == turn_id,
            )
            .values(active_turn_id=None, active_turn_expires_at=None, updated_at=now)
        )
        db.commit()
        return (res.rowcount or 0) == 1
    except Exception:
        db.rollback()
        raise
