"""Authenticated Phase 6.4 conversation REST & SSE streaming routes."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.gemini_provider import GeminiProvider
from app.ai.groq_provider import GroqProvider
from app.ai.provider import AIProvider, FallbackAIProvider, get_default_circuit_breaker
from app.auth.dependencies import (
    AuthenticatedUser,
    get_current_user,
    get_current_user_jwt_only,
    get_current_user_short_lived,
)
from app.config import Settings, get_settings
from app.db.conversation_primitives import hash_turn_content
from app.db.models import Conversation, ConversationMessage
from app.db.session import get_db, get_session_factory_dep
from app.schemas.catalog import PaginationMeta
from app.schemas.chat import (
    ChatMessageRequest,
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationMessageResponse,
    ConversationResponse,
)
from app.services.cart_service import clear_conversation_safety_constraints, view_cart
from app.services.conversation_service import (
    create_conversation,
    decode_tool_result_payload,
    delete_conversation_owned,
    get_conversation_owned,
    list_conversations,
)
from app.services.genie_orchestrator import (
    AssistantTextDeltaEvent,
    GenieOrchestrator,
    OrchestratorEvent,
    ToolFinishedEvent,
    ToolStartedEvent,
    TurnCompletedEvent,
    TurnErrorEvent,
    TurnStartedEvent,
)

logger = logging.getLogger("twiggy.chat")

router = APIRouter(prefix="/api/conversations", tags=["conversations"])

SSE_KEEPALIVE_SECONDS = 15.0


def _build_provider(name: str, settings: Settings) -> AIProvider:
    if name == "gemini":
        return GeminiProvider(settings)
    return GroqProvider(settings)


def get_genie_provider(settings: Settings = Depends(get_settings)) -> AIProvider:
    """Dependency returning configured primary -> fallback AIProvider (overridable in tests)."""
    primary = _build_provider(settings.ai_primary_provider, settings)
    fallback = (
        _build_provider(settings.ai_fallback_provider, settings)
        if settings.ai_fallback_provider is not None
        else None
    )
    return FallbackAIProvider(
        primary,
        fallback,
        circuit_breaker=get_default_circuit_breaker(),
    )


def _to_conv_response(conv: Conversation) -> ConversationResponse:
    return ConversationResponse(
        id=conv.id,
        title=conv.title,
        active_turn_id=conv.active_turn_id,
        constraint_diet=conv.constraint_diet,
        constraint_allergens=list(conv.constraint_allergens or []),
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


def _to_msg_response(row: ConversationMessage) -> ConversationMessageResponse:
    payload = row.tool_payload
    is_err = False
    if row.role == "tool_result":
        payload, is_err = decode_tool_result_payload(row.tool_payload)
    return ConversationMessageResponse(
        id=row.id,
        turn_id=row.turn_id,
        seq=row.seq,
        role=row.role,  # type: ignore[arg-type]
        content=row.content,
        tool_name=row.tool_name,
        tool_call_id=row.tool_call_id,
        tool_payload=payload,
        is_error=is_err,
        provider=row.provider,
        model=row.model,
        created_at=row.created_at,
    )


def _format_sse(event_name: str, data: dict[str, Any], *, event_id: str) -> str:
    return f"id: {event_id}\nevent: {event_name}\ndata: {json.dumps(data)}\n\n"


def _precheck_conversation_turn(
    db: Session,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    req: ChatMessageRequest,
) -> None:
    """Return proper HTTP 404/409 statuses before committing to a 200 SSE stream.

    This check runs in a short-lived read-only session without ``FOR UPDATE`` so
    no database connection or lock is held across the SSE stream. If two
    requests race between this precheck and stream start, the orchestrator's
    authoritative ``acquire_turn_lease`` (``FOR UPDATE``) allows only one turn
    and rejects the loser cleanly via SSE ``event: error`` (``CONVERSATION_BUSY``).
    """
    conv = get_conversation_owned(db, conversation_id, user_id)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "CONVERSATION_NOT_FOUND", "message": "Conversation not found."},
        )

    now = datetime.now(UTC)
    lease_active = (
        conv.active_turn_id is not None
        and conv.active_turn_expires_at is not None
        and conv.active_turn_expires_at.astimezone(UTC) > now
    )
    content_hash = hash_turn_content(req.content)
    existing_user = db.execute(
        select(ConversationMessage).where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.client_turn_id == req.client_turn_id,
            ConversationMessage.role == "user",
        )
    ).scalar_one_or_none()

    if existing_user is not None:
        if existing_user.client_turn_hash != content_hash:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "IDEMPOTENCY_CONFLICT",
                    "message": "client_turn_id was already used with different message content.",
                },
            )
        if lease_active and conv.active_turn_id == existing_user.turn_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "CONVERSATION_BUSY",
                    "message": "A turn is already active on this conversation.",
                },
            )
        has_asst = (
            db.execute(
                select(ConversationMessage.id)
                .where(
                    ConversationMessage.conversation_id == conversation_id,
                    ConversationMessage.turn_id == existing_user.turn_id,
                    ConversationMessage.role == "assistant",
                )
                .limit(1)
            ).scalar_one_or_none()
            is not None
        )
        if has_asst:
            return

    if lease_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CONVERSATION_BUSY",
                "message": "A turn is already active on this conversation.",
            },
        )


def _require_web_jwt_for_chat(user: AuthenticatedUser) -> None:
    """Enforce Supabase web-JWT human authority on chat mutations and restriction deletions."""
    if user.auth_method != "supabase_jwt" or user.is_eval:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "HUMAN_APPROVAL_REQUIRED",
                "message": "Web chat conversations and safety controls require an authenticated Supabase user session.",
            },
        )


@router.post("", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
def post_create_conversation(
    payload: ConversationCreateRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationResponse:
    _require_web_jwt_for_chat(user)
    conv = create_conversation(db, user.user_id, title=payload.title)
    return _to_conv_response(conv)


@router.get("", response_model=ConversationListResponse)
def get_list_conversations(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationListResponse:
    rows, total = list_conversations(db, user.user_id, page=page, page_size=page_size)
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return ConversationListResponse(
        items=[_to_conv_response(r) for r in rows],
        pagination=PaginationMeta(
            page=page, page_size=page_size, total=total, total_pages=total_pages
        ),
    )


@router.get("/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation_detail(
    conversation_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    conv = get_conversation_owned(db, conversation_id, user.user_id)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "CONVERSATION_NOT_FOUND", "message": "Conversation not found."},
        )
    msgs = list(
        db.execute(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id)
            .order_by(ConversationMessage.seq.asc())
        )
        .scalars()
        .all()
    )
    cart = view_cart(db, user.user_id)
    return ConversationDetailResponse(
        conversation=_to_conv_response(conv),
        messages=[_to_msg_response(m) for m in msgs],
        cart=cart,
    )


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: uuid.UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    _require_web_jwt_for_chat(user)
    deleted = delete_conversation_owned(db, conversation_id, user.user_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "CONVERSATION_NOT_FOUND", "message": "Conversation not found."},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{conversation_id}/restrictions", response_model=ConversationResponse)
def delete_conversation_restrictions(
    conversation_id: uuid.UUID,
    clear_diet: bool = Query(default=True),
    clear_allergens: bool = Query(default=True),
    allergen: list[str] | None = Query(default=None),
    user: AuthenticatedUser = Depends(get_current_user_jwt_only),
    db: Session = Depends(get_db),
) -> ConversationResponse:
    """Explicitly retract temporary restrictions stored on the owned conversation."""
    conv = clear_conversation_safety_constraints(
        db,
        user.user_id,
        conversation_id,
        clear_diet=clear_diet,
        clear_allergens=clear_allergens,
        remove_allergens=allergen,
    )
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "CONVERSATION_NOT_FOUND", "message": "Conversation not found."},
        )
    return _to_conv_response(conv)


@router.post("/{conversation_id}/messages")
async def post_conversation_message(
    conversation_id: uuid.UUID,
    payload: ChatMessageRequest,
    request: Request,
    user: AuthenticatedUser = Depends(get_current_user_short_lived),
    settings: Settings = Depends(get_settings),
    provider: AIProvider = Depends(get_genie_provider),
    session_factory: Any = Depends(get_session_factory_dep),
) -> StreamingResponse:
    _require_web_jwt_for_chat(user)

    def _run_precheck() -> None:
        with session_factory() as precheck_db:
            _precheck_conversation_turn(precheck_db, conversation_id, user.user_id, payload)

    await anyio.to_thread.run_sync(_run_precheck)

    orchestrator = GenieOrchestrator(
        provider=provider,
        session_factory_provider=lambda: session_factory,
        settings=settings,
        caller_auth_method=user.auth_method,
        caller_is_eval=user.is_eval,
    )

    async def _event_stream() -> AsyncIterator[str]:
        queue: asyncio.Queue[OrchestratorEvent | None] = asyncio.Queue()
        seq = 0
        current_turn_id = "pending"

        def _on_event(ev: OrchestratorEvent) -> None:
            queue.put_nowait(ev)

        async def _runner() -> None:
            try:
                await orchestrator.run_turn(
                    conversation_id=conversation_id,
                    user_id=user.user_id,
                    content=payload.content,
                    client_turn_id=payload.client_turn_id,
                    on_event=_on_event,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — surface safe terminal SSE error
                logger.error("chat_stream_runner_error error_type=%s", type(exc).__name__)
                queue.put_nowait(
                    TurnErrorEvent(
                        code="INTERNAL_ERROR",
                        message="An unexpected error occurred while processing the message.",
                        retryable=True,
                    )
                )
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(_runner())
        try:
            while True:
                if await request.is_disconnected():
                    task.cancel()
                    break

                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=SSE_KEEPALIVE_SECONDS)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue

                if ev is None:
                    break

                seq += 1
                if isinstance(ev, TurnStartedEvent):
                    current_turn_id = str(ev.turn_id)
                    yield _format_sse(
                        "message_started",
                        {
                            "conversation_id": str(ev.conversation_id),
                            "turn_id": current_turn_id,
                            "user_message_id": str(ev.user_message_id),
                            "seq": ev.seq,
                        },
                        event_id=f"{current_turn_id}:{seq}",
                    )
                elif isinstance(ev, ToolStartedEvent):
                    yield _format_sse(
                        "tool_call_started",
                        {
                            "tool_call_id": ev.tool_call_id,
                            "tool_name": ev.tool_name,
                            "arguments_summary": ev.arguments,
                        },
                        event_id=f"{current_turn_id}:{seq}",
                    )
                elif isinstance(ev, ToolFinishedEvent):
                    if ev.is_error:
                        yield _format_sse(
                            "tool_call_failed",
                            {
                                "tool_call_id": ev.tool_call_id,
                                "tool_name": ev.tool_name,
                                "code": ev.error_code or ev.payload.get("code", "TOOL_ERROR"),
                                "message": ev.payload.get("message", "Tool execution failed."),
                            },
                            event_id=f"{current_turn_id}:{seq}",
                        )
                    else:
                        yield _format_sse(
                            "tool_call_completed",
                            {
                                "tool_call_id": ev.tool_call_id,
                                "tool_name": ev.tool_name,
                                "summary": f"{ev.tool_name} completed.",
                                "data": ev.payload,
                            },
                            event_id=f"{current_turn_id}:{seq}",
                        )
                        if ev.tool_name in ("add_to_cart", "view_cart"):
                            seq += 1
                            yield _format_sse(
                                "cart_updated",
                                ev.payload,
                                event_id=f"{current_turn_id}:{seq}",
                            )
                        elif ev.tool_name == "preview_order":
                            seq += 1
                            yield _format_sse(
                                "order_preview_ready",
                                ev.payload,
                                event_id=f"{current_turn_id}:{seq}",
                            )
                            req_acks = ev.payload.get("required_acknowledgements") or []
                            if (
                                req_acks
                                or ev.payload.get("confirmation_id")
                                or ev.payload.get("approval_channel") == "pending"
                            ):
                                seq += 1
                                yield _format_sse(
                                    "confirmation_required",
                                    {
                                        "preview_session_id": ev.payload.get("preview_session_id"),
                                        "required_acknowledgements": req_acks,
                                        "total_paise": ev.payload.get("total_paise"),
                                    },
                                    event_id=f"{current_turn_id}:{seq}",
                                )
                elif isinstance(ev, AssistantTextDeltaEvent):
                    yield _format_sse(
                        "assistant_delta",
                        {"turn_id": current_turn_id, "delta": ev.delta},
                        event_id=f"{current_turn_id}:{seq}",
                    )
                elif isinstance(ev, TurnCompletedEvent):
                    yield _format_sse(
                        "message_completed",
                        {
                            "turn_id": str(ev.turn_id),
                            "assistant_message_id": str(ev.assistant_message_id),
                            "provider": ev.provider,
                            "model": ev.model,
                            "state": "replayed" if ev.replayed else "completed",
                        },
                        event_id=f"{current_turn_id}:{seq}",
                    )
                elif isinstance(ev, TurnErrorEvent):
                    yield _format_sse(
                        "error",
                        {
                            "code": ev.code,
                            "message": ev.message,
                            "retryable": ev.retryable,
                        },
                        event_id=f"{current_turn_id}:{seq}",
                    )
        finally:
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
