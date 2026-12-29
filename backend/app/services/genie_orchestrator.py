"""Backend AI turn orchestrator connecting Phase 6.1 leases, 6.2 providers, and 7 tools (Phase 6.3).

Does NOT implement SSE/HTTP endpoints, frontend UI, or a second fallback mechanism.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal

import anyio
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.ai.provider import (
    _FALLBACK_ELIGIBLE_CODES,
    AIProvider,
    AssistantDeltaEvent,
    CanonicalToolCall,
    FallbackAIProvider,
    ProviderAttemptTelemetry,
    ProviderCompleteEvent,
    ProviderErrorEvent,
    ProviderMessage,
    ToolCallCompleteEvent,
    ToolResultMessage,
)
from app.ai.tool_registry import GENIE_TOOL_SCHEMAS, execute_genie_tool
from app.auth.dependencies import AuthMethod
from app.config import Settings
from app.db.conversation_primitives import (
    ConversationBusyError,
    ConversationNotFoundError,
    IdempotencyConflictError,
    LeaseLostError,
    acquire_turn_lease,
    append_fenced_message,
    release_turn_lease,
    renew_turn_lease,
)
from app.db.models import Cart, Conversation, ConversationMessage, User
from app.services.cart_service import (
    apply_partial_safety_clarification_update,
    record_conversation_safety_constraints,
    record_pending_safety_clarification,
    resolve_safety_clarification,
    view_cart,
)
from app.services.conversation_service import (
    build_system_prompt,
    decode_tool_result_payload,
    encode_tool_result_payload,
    get_conversation_owned,
    load_turn_trimmed_history,
)
from app.services.profile_service import get_profile_for_user
from app.services.safety_service import (
    evaluate_clarification_resolution,
    parse_constraints_from_text,
)

MAX_TOOL_CALLS_PER_TURN = 12
TOOL_TIMEOUT_SECONDS = 10.0

logger = logging.getLogger("twiggy.genie.orchestrator")


def user_facing_provider_error_message(code: str, raw_message: str) -> str:
    """Convert internal provider error strings into clear, actionable user-facing messages."""
    if code == "PROVIDER_RATE_LIMITED":
        return (
            "Genie's AI service is temporarily at its usage limit. "
            "Your cart and conversation are safe — please retry in a moment."
        )
    if code == "PROVIDER_TIMEOUT":
        return (
            "Genie's AI service timed out while generating a response. "
            "Your cart and conversation are safe — please retry in a moment."
        )
    if code in ("PROVIDER_UNAVAILABLE", "PROVIDER_UNCONFIGURED"):
        return (
            "Genie's AI service is temporarily unavailable. "
            "Your cart and conversation are safe — please try again shortly."
        )
    if code == "PROVIDER_STREAM_INTERRUPTED":
        return "Assistant response stream was interrupted; please retry."
    if code == "PROVIDER_INVALID_CREDENTIALS":
        return "Genie's AI provider credentials could not be verified. Please contact support."
    if code == "PROVIDER_MODEL_UNAVAILABLE":
        return "Genie's configured AI model is temporarily unavailable. Please try again later."
    if code == "PROVIDER_PROTOCOL_ERROR":
        return "Genie could not complete that request due to a formatting error. Please rephrase and try again."
    return "Genie encountered an AI service error. Please try again."


@dataclass(frozen=True)
class TurnStartedEvent:
    conversation_id: uuid.UUID
    turn_id: uuid.UUID
    user_message_id: uuid.UUID
    seq: int
    type: Literal["message_started"] = "message_started"


@dataclass(frozen=True)
class ToolStartedEvent:
    tool_call_id: str
    tool_name: str
    arguments: dict[str, Any]
    type: Literal["tool_call_started"] = "tool_call_started"


@dataclass(frozen=True)
class ToolFinishedEvent:
    tool_call_id: str
    tool_name: str
    payload: dict[str, Any]
    is_error: bool
    error_code: str | None = None
    type: Literal["tool_call_finished"] = "tool_call_finished"


@dataclass(frozen=True)
class AssistantTextDeltaEvent:
    delta: str
    type: Literal["assistant_delta"] = "assistant_delta"


@dataclass(frozen=True)
class TurnCompletedEvent:
    turn_id: uuid.UUID
    assistant_message_id: uuid.UUID
    content: str
    provider: str | None
    model: str | None
    replayed: bool = False
    type: Literal["message_completed"] = "message_completed"


@dataclass(frozen=True)
class TurnErrorEvent:
    code: str
    message: str
    retryable: bool
    type: Literal["error"] = "error"


OrchestratorEvent = (
    TurnStartedEvent
    | ToolStartedEvent
    | ToolFinishedEvent
    | AssistantTextDeltaEvent
    | TurnCompletedEvent
    | TurnErrorEvent
)


@dataclass
class TurnOutcome:
    status: Literal["completed", "replayed", "error"]
    turn_id: uuid.UUID
    assistant_content: str = ""
    assistant_message_id: uuid.UUID | None = None
    provider: str | None = None
    model: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    tool_calls_executed: int = 0
    events: list[OrchestratorEvent] = field(default_factory=list)


class GenieOrchestrator:
    """Runs one authenticated, lease-fenced conversation turn."""

    def __init__(
        self,
        *,
        provider: AIProvider,
        session_factory_provider: Callable[[], Any],
        settings: Settings,
        tool_timeout_seconds: float = TOOL_TIMEOUT_SECONDS,
        max_tool_calls_per_turn: int = MAX_TOOL_CALLS_PER_TURN,
        caller_auth_method: AuthMethod = "supabase_jwt",
        caller_is_eval: bool = False,
    ) -> None:
        self._provider = provider
        self._session_factory_provider = session_factory_provider
        self._settings = settings
        self._tool_timeout_seconds = tool_timeout_seconds
        self._max_tool_calls_per_turn = max_tool_calls_per_turn
        self._caller_auth_method = caller_auth_method
        self._caller_is_eval = caller_is_eval

    def _can_resolve_clarifications_in_chat(self, db: Session, user_id: uuid.UUID) -> bool:
        """Never allow non-eval opaque MCP callers (or mismatched eval claims) to resolve human clarifications."""
        if self._caller_auth_method == "supabase_jwt" and not self._caller_is_eval:
            if isinstance(db, Session):
                db_user = db.get(User, user_id)
                return db_user is None or not db_user.is_eval
            return True
        if self._caller_auth_method == "opaque_token" and self._caller_is_eval:
            if isinstance(db, Session):
                db_user = db.get(User, user_id)
                return db_user is not None and bool(db_user.is_eval)
            return False
        return False

    def _acquire(
        self,
        conversation_id: uuid.UUID,
        user_id: uuid.UUID,
        turn_id: uuid.UUID,
        content: str,
        client_turn_id: str | None,
    ):
        db: Session = self._session_factory_provider()()
        try:
            return acquire_turn_lease(
                db,
                conversation_id,
                user_id,
                turn_id=turn_id,
                content=content,
                client_turn_id=client_turn_id,
            )
        finally:
            db.close()

    def _load_context(
        self,
        conversation_id: uuid.UUID,
        user_id: uuid.UUID,
        content: str = "",
    ) -> list[ProviderMessage]:
        db: Session = self._session_factory_provider()()
        try:
            parsed_safety = parse_constraints_from_text(content) if content else None
            existing_cart_row = (
                db.execute(select(Cart).where(Cart.user_id == user_id)).scalar_one_or_none()
                if isinstance(db, Session)
                else None
            )
            existing_pending = (
                existing_cart_row.pending_clarification
                if existing_cart_row is not None
                and isinstance(existing_cart_row.pending_clarification, dict)
                else None
            )

            if content and parsed_safety is not None:
                can_resolve_chat = self._can_resolve_clarifications_in_chat(db, user_id)
                if existing_pending is not None and can_resolve_chat and not parsed_safety.needs_clarification:
                    decision = evaluate_clarification_resolution(
                        content, parsed_safety, existing_pending
                    )
                    if decision.action == "confirm_restriction":
                        resolve_safety_clarification(
                            db,
                            user_id,
                            confirm=True,
                            action="confirm_restriction",
                            applies_to_order=(
                                True if existing_pending.get("kind") == "third_party_scope" else None
                            ),
                            diet=decision.diet,
                            allergens=list(decision.allergens),
                            conversation_id=conversation_id,
                        )
                    elif decision.action == "dismiss":
                        resolve_safety_clarification(
                            db,
                            user_id,
                            confirm=True,
                            action="dismiss_not_allergic",
                            applies_to_order=(
                                False if existing_pending.get("kind") == "third_party_scope" else None
                            ),
                            conversation_id=conversation_id,
                        )
                        if decision.diet is not None or decision.allergens:
                            record_conversation_safety_constraints(
                                db,
                                user_id,
                                conversation_id,
                                diet=decision.diet,
                                allergens=list(decision.allergens),
                            )
                    elif decision.action == "partial_update":
                        apply_partial_safety_clarification_update(
                            db,
                            user_id,
                            diet=decision.diet,
                            confirmed_allergens=list(decision.allergens),
                            remaining_candidates=list(decision.remaining_candidates),
                            conversation_id=conversation_id,
                        )
                    elif decision.diet is not None or decision.allergens:
                        record_conversation_safety_constraints(
                            db,
                            user_id,
                            conversation_id,
                            diet=decision.diet,
                            allergens=list(decision.allergens),
                        )
                else:
                    if parsed_safety.diet is not None or parsed_safety.all_allergens:
                        record_conversation_safety_constraints(
                            db,
                            user_id,
                            conversation_id,
                            diet=parsed_safety.diet,
                            allergens=parsed_safety.all_allergens,
                        )
                    if parsed_safety.needs_clarification and (existing_pending is None or can_resolve_chat):
                        record_pending_safety_clarification(
                            db,
                            user_id,
                            kind=parsed_safety.clarification_kind or "ambiguous_reaction",
                            reason=parsed_safety.clarification_reason
                            or "Ambiguous safety concern detected.",
                            candidate_allergens=list(parsed_safety.clarification_candidates),
                        )

            profile = get_profile_for_user(db, user_id)
            cart = view_cart(db, user_id)
            conv: Conversation | None = get_conversation_owned(db, conversation_id, user_id)
            sys_prompt = build_system_prompt(profile, cart, conv)
            active_pending = getattr(cart, "pending_clarification", None)
            clar_reason = (
                active_pending.reason
                if active_pending is not None
                else (
                    parsed_safety.clarification_reason
                    if parsed_safety is not None and parsed_safety.needs_clarification
                    else None
                )
            )
            if clar_reason is not None:
                sys_prompt = (
                    sys_prompt
                    + "\n\nSAFETY CLARIFICATION REQUIRED: "
                    + clar_reason
                    + " Ask the user to clarify exact allergens or dietary restrictions BEFORE "
                    + "recommending dishes, adding to cart, or previewing an order."
                )
            history = load_turn_trimmed_history(db, conversation_id)
            return [ProviderMessage(role="system", content=sys_prompt), *history]
        finally:
            db.close()

    def _get_pending_clarification_reason(self, user_id: uuid.UUID) -> str | None:
        factory = self._session_factory_provider()
        if factory is None:
            return None
        db: Session | None = factory()
        if db is None:
            return None
        try:
            if not isinstance(db, Session):
                return None
            cart = db.execute(select(Cart).where(Cart.user_id == user_id)).scalar_one_or_none()
            if cart is not None and isinstance(cart.pending_clarification, dict):
                reason = str(cart.pending_clarification.get("reason") or "").strip()
                return reason or "Pending safety clarification requires confirmation."
            return None
        finally:
            if hasattr(db, "close"):
                db.close()

    def _renew(self, conversation_id: uuid.UUID, turn_id: uuid.UUID) -> bool:
        db: Session = self._session_factory_provider()()
        try:
            return renew_turn_lease(db, conversation_id, turn_id)
        finally:
            db.close()

    def _append_msg(self, conversation_id: uuid.UUID, turn_id: uuid.UUID, **kwargs: Any):
        db: Session = self._session_factory_provider()()
        try:
            return append_fenced_message(db, conversation_id, turn_id, **kwargs)
        finally:
            db.close()

    def _release(self, conversation_id: uuid.UUID, turn_id: uuid.UUID) -> bool:
        db: Session = self._session_factory_provider()()
        try:
            return release_turn_lease(db, conversation_id, turn_id)
        finally:
            db.close()

    def _inspect_prior_turn_tools(
        self, conversation_id: uuid.UUID, turn_id: uuid.UUID
    ) -> tuple[int, set[tuple[str, int, str]]]:
        """Return ``(prior_tool_call_count, succeeded_add_to_cart_keys)`` for a recovered turn.

        Prevents a recovered turn retry from reusing earlier ``mutation_id`` index
        slots or silently repeating an already-committed ``add_to_cart(mode='add')``.
        """
        db: Session = self._session_factory_provider()()
        try:
            rows = list(
                db.execute(
                    select(ConversationMessage)
                    .where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.turn_id == turn_id,
                        ConversationMessage.role.in_(("tool_call", "tool_result")),
                    )
                    .order_by(ConversationMessage.seq.asc())
                )
                .scalars()
                .all()
            )
            calls_by_id: dict[str, dict[str, Any]] = {}
            call_count = 0
            completed_adds: set[tuple[str, int, str]] = set()
            for row in rows:
                if row.role == "tool_call" and row.tool_call_id:
                    call_count += 1
                    if row.tool_name == "add_to_cart" and isinstance(row.tool_payload, dict):
                        calls_by_id[row.tool_call_id] = dict(row.tool_payload)
                elif row.role == "tool_result" and row.tool_call_id in calls_by_id:
                    _, is_err = decode_tool_result_payload(row.tool_payload)
                    if not is_err:
                        args = calls_by_id[row.tool_call_id]
                        dish_id = str(args.get("dish_id", "")).strip()
                        qty = args.get("quantity")
                        mode = str(args.get("mode", "add")).strip().lower()
                        if dish_id and isinstance(qty, int) and not isinstance(qty, bool) and mode == "add":
                            completed_adds.add((dish_id, qty, mode))
            return call_count, completed_adds
        finally:
            db.close()

    def _run_tool_sync(
        self,
        *,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        turn_id: uuid.UUID,
        tool_call_index: int,
        tool_call: CanonicalToolCall,
        client_turn_id: str | None = None,
    ):
        db: Session = self._session_factory_provider()()
        try:
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                db.execute(text("SET LOCAL statement_timeout = '10000'"))
                db.execute(text("SET LOCAL lock_timeout = '5000'"))
            return execute_genie_tool(
                db,
                user_id=user_id,
                conversation_id=conversation_id,
                turn_id=turn_id,
                tool_call_index=tool_call_index,
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                arguments=tool_call.arguments,
                client_turn_id=client_turn_id,
            )
        finally:
            db.close()

    async def _stream_provider_once(
        self,
        provider: AIProvider,
        messages: list[ProviderMessage],
        *,
        turn_seq: int,
        emit: Callable[[OrchestratorEvent], None],
    ) -> tuple[list[str], list[CanonicalToolCall], str | None, str | None, ProviderErrorEvent | None]:
        """Collect one streaming attempt from ``provider``, emitting text deltas live."""
        text_parts: list[str] = []
        tool_calls: list[CanonicalToolCall] = []
        used_provider: str | None = None
        used_model: str | None = None
        provider_error: ProviderErrorEvent | None = None

        async for ev in provider.stream_turn(
            messages,
            GENIE_TOOL_SCHEMAS,
            turn_seq=turn_seq,
        ):
            if isinstance(ev, AssistantDeltaEvent):
                text_parts.append(ev.delta)
                emit(AssistantTextDeltaEvent(delta=ev.delta))
            elif isinstance(ev, ToolCallCompleteEvent):
                tool_calls.append(ev.tool_call)
            elif isinstance(ev, ProviderCompleteEvent):
                used_provider = ev.provider
                used_model = ev.model
            elif isinstance(ev, ProviderErrorEvent):
                if text_parts and ev.code != "PROVIDER_STREAM_INTERRUPTED":
                    provider_error = ProviderErrorEvent(
                        provider=ev.provider,
                        code="PROVIDER_STREAM_INTERRUPTED",
                        message="Assistant response stream was interrupted; please retry.",
                        retryable=True,
                        http_status=ev.http_status,
                    )
                else:
                    provider_error = ev
                break

        return text_parts, tool_calls, used_provider, used_model, provider_error

    async def run_turn(
        self,
        *,
        conversation_id: uuid.UUID,
        user_id: uuid.UUID,
        content: str,
        client_turn_id: str | None = None,
        on_event: Callable[[OrchestratorEvent], Any] | None = None,
    ) -> TurnOutcome:
        proposed_turn_id = uuid.uuid4()
        events: list[OrchestratorEvent] = []

        def _emit(ev: OrchestratorEvent) -> None:
            events.append(ev)
            if on_event is not None:
                on_event(ev)

        try:
            acq = await anyio.to_thread.run_sync(
                self._acquire,
                conversation_id,
                user_id,
                proposed_turn_id,
                content,
                client_turn_id,
            )
        except (ConversationNotFoundError, ConversationBusyError, IdempotencyConflictError) as exc:
            err_ev = TurnErrorEvent(code=exc.code, message=exc.message, retryable=False)
            _emit(err_ev)
            return TurnOutcome(
                status="error",
                turn_id=proposed_turn_id,
                error_code=exc.code,
                error_message=exc.message,
                events=events,
            )

        turn_id = acq.turn_id
        _emit(
            TurnStartedEvent(
                conversation_id=conversation_id,
                turn_id=turn_id,
                user_message_id=acq.user_message.id,
                seq=acq.user_message.seq,
            )
        )

        if acq.status == "replay" and acq.replay_assistant_message is not None:
            replay_msg = acq.replay_assistant_message
            replay_text = replay_msg.content or ""
            if replay_text:
                _emit(AssistantTextDeltaEvent(delta=replay_text))
            _emit(
                TurnCompletedEvent(
                    turn_id=turn_id,
                    assistant_message_id=replay_msg.id,
                    content=replay_text,
                    provider=replay_msg.provider,
                    model=replay_msg.model,
                    replayed=True,
                )
            )
            return TurnOutcome(
                status="replayed",
                turn_id=turn_id,
                assistant_content=replay_text,
                assistant_message_id=replay_msg.id,
                provider=replay_msg.provider,
                model=replay_msg.model,
                events=events,
            )

        total_tools_executed = 0
        prior_completed_adds: set[tuple[str, int, str]] = set()
        parsed_turn_safety = parse_constraints_from_text(content) if content else None
        pending_safety_clarification: str | None = None
        try:
            if acq.status == "recovered":
                total_tools_executed, prior_completed_adds = await anyio.to_thread.run_sync(
                    partial(self._inspect_prior_turn_tools, conversation_id, turn_id)
                )
            messages = await anyio.to_thread.run_sync(
                partial(self._load_context, conversation_id, user_id, content)
            )
            db_pending_reason = await anyio.to_thread.run_sync(
                self._get_pending_clarification_reason, user_id
            )
            if db_pending_reason is not None:
                pending_safety_clarification = db_pending_reason
            elif messages and messages[0].role == "system" and "SAFETY CLARIFICATION REQUIRED:" in (messages[0].content or ""):
                pending_safety_clarification = (
                    (parsed_turn_safety.clarification_reason if parsed_turn_safety else None)
                    or "Ambiguous safety concern requires clarification."
                )
            elif parsed_turn_safety is not None and parsed_turn_safety.needs_clarification:
                pending_safety_clarification = (
                    parsed_turn_safety.clarification_reason
                    or "Ambiguous safety concern requires clarification."
                )
            max_iters = self._settings.ai_max_tool_iterations

            for iteration in range(1, max_iters + 1):
                renewed = await anyio.to_thread.run_sync(self._renew, conversation_id, turn_id)
                if not renewed:
                    err_ev = TurnErrorEvent(
                        code="LEASE_LOST",
                        message="Turn lease expired or was superseded.",
                        retryable=True,
                    )
                    _emit(err_ev)
                    return TurnOutcome(
                        status="error",
                        turn_id=turn_id,
                        error_code="LEASE_LOST",
                        error_message=err_ev.message,
                        tool_calls_executed=total_tools_executed,
                        events=events,
                    )

                text_parts, tool_calls, used_provider, used_model, provider_error = (
                    await self._stream_provider_once(
                        self._provider,
                        messages,
                        turn_seq=iteration,
                        emit=_emit,
                    )
                )

                if (
                    provider_error is not None
                    and not text_parts
                    and isinstance(self._provider, FallbackAIProvider)
                    and self._provider.fallback is not None
                    and provider_error.code in _FALLBACK_ELIGIBLE_CODES
                    and provider_error.provider != getattr(self._provider.fallback, "name", None)
                ):
                    # Primary failed after yielding unexecuted tool chunks (before ProviderCompleteEvent
                    # or any streamed prose): safely discard buffered tool calls and recover on fallback.
                    # FallbackAIProvider already emitted telemetry for the primary attempt.
                    primary_model = getattr(self._provider.primary, "model", None) or used_model
                    if self._provider.circuit_breaker is not None and provider_error.provider:
                        self._provider.circuit_breaker.record_failure(
                            provider_error.provider,
                            provider_error.code,
                            model=primary_model,
                            http_status=provider_error.http_status,
                        )
                    fb = self._provider.fallback
                    fb_started = time.monotonic()
                    text_parts, tool_calls, used_provider, used_model, provider_error = (
                        await self._stream_provider_once(
                            fb,
                            messages,
                            turn_seq=iteration,
                            emit=_emit,
                        )
                    )
                    fb_latency_ms = int((time.monotonic() - fb_started) * 1000)
                    fb_name = getattr(fb, "name", None) or used_provider or "fallback"
                    fb_model = getattr(fb, "model", None) or used_model
                    if self._provider.circuit_breaker is not None:
                        if provider_error is None:
                            self._provider.circuit_breaker.record_success(fb_name, model=fb_model)
                        else:
                            self._provider.circuit_breaker.record_failure(
                                fb_name,
                                provider_error.code,
                                model=fb_model,
                                http_status=provider_error.http_status,
                            )
                    self._provider._emit_telemetry(
                        ProviderAttemptTelemetry(
                            provider=fb_name,
                            model=fb_model,
                            role="fallback",
                            turn_seq=iteration,
                            latency_ms=fb_latency_ms,
                            outcome="completed" if provider_error is None else "error",
                            error_code=provider_error.code if provider_error is not None else None,
                            http_status=provider_error.http_status if provider_error is not None else None,
                            fallback_activated=True,
                            first_chunk_ms=None,
                            chunks_received=len(text_parts) + len(tool_calls),
                            failure_phase=None if provider_error is None else "after_stream_started",
                            timeout_seconds=self._settings.ai_request_timeout_seconds,
                        )
                    )

                if provider_error is not None:
                    friendly_msg = user_facing_provider_error_message(
                        provider_error.code, provider_error.message
                    )
                    _emit(
                        TurnErrorEvent(
                            code=provider_error.code,
                            message=friendly_msg,
                            retryable=provider_error.retryable,
                        )
                    )
                    return TurnOutcome(
                        status="error",
                        turn_id=turn_id,
                        error_code=provider_error.code,
                        error_message=friendly_msg,
                        tool_calls_executed=total_tools_executed,
                        events=events,
                    )

                if not tool_calls:
                    final_text = "".join(text_parts)
                    saved = await anyio.to_thread.run_sync(
                        partial(
                            self._append_msg,
                            conversation_id,
                            turn_id,
                            role="assistant",
                            content=final_text,
                            provider=used_provider,
                            model=used_model,
                        )
                    )
                    _emit(
                        TurnCompletedEvent(
                            turn_id=turn_id,
                            assistant_message_id=saved.id,
                            content=final_text,
                            provider=used_provider,
                            model=used_model,
                            replayed=False,
                        )
                    )
                    return TurnOutcome(
                        status="completed",
                        turn_id=turn_id,
                        assistant_content=final_text,
                        assistant_message_id=saved.id,
                        provider=used_provider,
                        model=used_model,
                        tool_calls_executed=total_tools_executed,
                        events=events,
                    )

                # Execute requested tool calls in canonical order with unique per-turn IDs
                ordered_calls = sorted(tool_calls, key=lambda c: c.order)
                for tc in ordered_calls:
                    if total_tools_executed >= self._max_tool_calls_per_turn:
                        limit_msg = (
                            "I reached the maximum number of tool calls for this turn. "
                            "Please review your current cart or send a follow-up request."
                        )
                        saved = await anyio.to_thread.run_sync(
                            partial(
                                self._append_msg,
                                conversation_id,
                                turn_id,
                                role="assistant",
                                content=limit_msg,
                                provider=used_provider,
                                model=used_model,
                            )
                        )
                        _emit(AssistantTextDeltaEvent(delta=limit_msg))
                        _emit(
                            TurnCompletedEvent(
                                turn_id=turn_id,
                                assistant_message_id=saved.id,
                                content=limit_msg,
                                provider=used_provider,
                                model=used_model,
                            )
                        )
                        return TurnOutcome(
                            status="completed",
                            turn_id=turn_id,
                            assistant_content=limit_msg,
                            assistant_message_id=saved.id,
                            provider=used_provider,
                            model=used_model,
                            tool_calls_executed=total_tools_executed,
                            events=events,
                        )

                    call_index = total_tools_executed
                    total_tools_executed += 1
                    scoped_id = f"tc_{turn_id.hex[:8]}_{iteration}_{call_index}"
                    scoped_tc = CanonicalToolCall(
                        id=scoped_id,
                        name=tc.name,
                        arguments=tc.arguments,
                        order=call_index,
                        raw_arguments=tc.raw_arguments,
                        completed=True,
                        thought_signature=tc.thought_signature,
                    )

                    await anyio.to_thread.run_sync(
                        partial(
                            self._append_msg,
                            conversation_id,
                            turn_id,
                            role="tool_call",
                            tool_name=scoped_tc.name,
                            tool_call_id=scoped_tc.id,
                            tool_payload=scoped_tc.arguments,
                            provider=used_provider,
                            model=used_model,
                        )
                    )
                    _emit(
                        ToolStartedEvent(
                            tool_call_id=scoped_tc.id,
                            tool_name=scoped_tc.name,
                            arguments=scoped_tc.arguments,
                        )
                    )

                    dup_add_key: tuple[str, int, str] | None = None
                    is_cart_removal = False
                    if scoped_tc.name == "add_to_cart":
                        raw_dish = str(scoped_tc.arguments.get("dish_id", "")).strip()
                        raw_qty = scoped_tc.arguments.get("quantity")
                        raw_mode = str(scoped_tc.arguments.get("mode", "add")).strip().lower()
                        is_cart_removal = raw_mode == "set" and raw_qty == 0
                        if raw_dish and isinstance(raw_qty, int) and not isinstance(raw_qty, bool) and raw_mode == "add":
                            dup_add_key = (raw_dish, raw_qty, raw_mode)

                    if (
                        pending_safety_clarification is not None
                        and (scoped_tc.name == "preview_order" or (scoped_tc.name == "add_to_cart" and not is_cart_removal))
                    ):
                        from app.ai.tool_registry import ToolExecutionResult

                        tool_res = ToolExecutionResult(
                            tool_call_id=scoped_tc.id,
                            tool_name=scoped_tc.name,
                            payload={
                                "code": "AMBIGUOUS_SAFETY_CUE",
                                "message": (
                                    pending_safety_clarification
                                    + " Ask the user to clarify exact allergens or dietary restrictions first."
                                ),
                                "details": {},
                            },
                            is_error=True,
                            error_code="AMBIGUOUS_SAFETY_CUE",
                        )
                    elif dup_add_key is not None and dup_add_key in prior_completed_adds:
                        from app.ai.tool_registry import ToolExecutionResult

                        tool_res = ToolExecutionResult(
                            tool_call_id=scoped_tc.id,
                            tool_name=scoped_tc.name,
                            payload={
                                "code": "DUPLICATE_MUTATION_BLOCKED",
                                "message": (
                                    "This add_to_cart mutation already succeeded earlier in this turn. "
                                    "Check view_cart before modifying quantities."
                                ),
                                "details": {"dish_id": dup_add_key[0], "quantity": dup_add_key[1]},
                            },
                            is_error=True,
                            error_code="DUPLICATE_MUTATION_BLOCKED",
                        )
                    else:
                        try:
                            async with asyncio.timeout(self._tool_timeout_seconds):
                                tool_res = await anyio.to_thread.run_sync(
                                    partial(
                                        self._run_tool_sync,
                                        user_id=user_id,
                                        conversation_id=conversation_id,
                                        turn_id=turn_id,
                                        tool_call_index=call_index,
                                        tool_call=scoped_tc,
                                        client_turn_id=client_turn_id,
                                    )
                                )
                        except TimeoutError:
                            from app.ai.tool_registry import ToolExecutionResult

                            tool_res = ToolExecutionResult(
                                tool_call_id=scoped_tc.id,
                                tool_name=scoped_tc.name,
                                payload={
                                    "code": "TOOL_TIMEOUT",
                                    "message": f"Tool '{scoped_tc.name}' timed out.",
                                    "details": {},
                                },
                                is_error=True,
                                error_code="TOOL_TIMEOUT",
                            )
                        if dup_add_key is not None and not tool_res.is_error:
                            prior_completed_adds.add(dup_add_key)

                    await anyio.to_thread.run_sync(
                        partial(
                            self._append_msg,
                            conversation_id,
                            turn_id,
                            role="tool_result",
                            tool_name=tool_res.tool_name,
                            tool_call_id=tool_res.tool_call_id,
                            tool_payload=encode_tool_result_payload(
                                tool_res.payload, is_error=tool_res.is_error
                            ),
                        )
                    )
                    _emit(
                        ToolFinishedEvent(
                            tool_call_id=tool_res.tool_call_id,
                            tool_name=tool_res.tool_name,
                            payload=tool_res.payload,
                            is_error=tool_res.is_error,
                            error_code=tool_res.error_code,
                        )
                    )

                    messages.append(ProviderMessage(role="tool_call", tool_calls=(scoped_tc,)))
                    messages.append(
                        ProviderMessage(
                            role="tool_result",
                            tool_result=ToolResultMessage(
                                tool_call_id=tool_res.tool_call_id,
                                name=tool_res.tool_name,
                                payload=tool_res.payload,
                                is_error=tool_res.is_error,
                            ),
                        )
                    )

            # Iteration budget exhausted
            exhausted_msg = (
                "I reached the maximum reasoning steps for this request. "
                "Please check your cart or continue with a simpler request."
            )
            saved = await anyio.to_thread.run_sync(
                lambda: self._append_msg(
                    conversation_id,
                    turn_id,
                    role="assistant",
                    content=exhausted_msg,
                )
            )
            _emit(AssistantTextDeltaEvent(delta=exhausted_msg))
            _emit(
                TurnCompletedEvent(
                    turn_id=turn_id,
                    assistant_message_id=saved.id,
                    content=exhausted_msg,
                    provider=None,
                    model=None,
                )
            )
            return TurnOutcome(
                status="completed",
                turn_id=turn_id,
                assistant_content=exhausted_msg,
                assistant_message_id=saved.id,
                tool_calls_executed=total_tools_executed,
                events=events,
            )
        except LeaseLostError as exc:
            err_ev = TurnErrorEvent(code=exc.code, message=exc.message, retryable=True)
            _emit(err_ev)
            return TurnOutcome(
                status="error",
                turn_id=turn_id,
                error_code=exc.code,
                error_message=exc.message,
                tool_calls_executed=total_tools_executed,
                events=events,
            )
        finally:
            try:
                await anyio.to_thread.run_sync(self._release, conversation_id, turn_id)
            except Exception as exc:  # noqa: BLE001 — never mask cancellation or original error during lease release
                logger.warning("genie_lease_release_failed error_type=%s", type(exc).__name__)
