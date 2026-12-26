"""Provider-neutral AI runtime interface, canonical tool calls, and safe fallback (Phase 6.2)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

ProviderName = Literal["gemini", "groq"]

ProviderErrorCode = Literal[
    "PROVIDER_UNCONFIGURED",
    "PROVIDER_INVALID_CREDENTIALS",
    "PROVIDER_MODEL_UNAVAILABLE",
    "PROVIDER_RATE_LIMITED",
    "PROVIDER_TIMEOUT",
    "PROVIDER_UNAVAILABLE",
    "PROVIDER_STREAM_INTERRUPTED",
    "PROVIDER_PROTOCOL_ERROR",
]

ProviderReadiness = Literal[
    "not_configured",
    "configured_unverified",
    "reachable",
    "invalid_credentials",
    "model_unavailable",
    "rate_limited",
    "timeout",
    "unavailable",
]

_FALLBACK_ELIGIBLE_CODES: frozenset[ProviderErrorCode] = frozenset(
    {
        "PROVIDER_TIMEOUT",
        "PROVIDER_RATE_LIMITED",
        "PROVIDER_UNAVAILABLE",
        "PROVIDER_UNCONFIGURED",
    }
)


class ProviderError(Exception):
    """Structured, secret-safe error raised or yielded by AI provider adapters."""

    def __init__(
        self,
        code: ProviderErrorCode,
        message: str,
        *,
        provider: ProviderName | None = None,
        retryable: bool = False,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.provider = provider
        self.retryable = retryable
        self.http_status = http_status


@dataclass(frozen=True)
class ToolSchema:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class CanonicalToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    order: int
    raw_arguments: str | None = None
    completed: bool = True


@dataclass(frozen=True)
class ToolResultMessage:
    tool_call_id: str
    name: str
    payload: dict[str, Any]
    is_error: bool = False


@dataclass(frozen=True)
class ProviderMessage:
    role: Literal["system", "user", "assistant", "tool_call", "tool_result"]
    content: str | None = None
    tool_calls: tuple[CanonicalToolCall, ...] = field(default_factory=tuple)
    tool_result: ToolResultMessage | None = None


# Discriminated streaming event models
@dataclass(frozen=True)
class AssistantDeltaEvent:
    provider: ProviderName
    delta: str
    type: Literal["assistant_delta"] = "assistant_delta"


@dataclass(frozen=True)
class ToolCallStartEvent:
    provider: ProviderName
    tool_call_id: str
    name: str
    order: int
    type: Literal["tool_call_start"] = "tool_call_start"


@dataclass(frozen=True)
class ToolCallDeltaEvent:
    provider: ProviderName
    tool_call_id: str
    arguments_delta: str
    order: int
    type: Literal["tool_call_delta"] = "tool_call_delta"


@dataclass(frozen=True)
class ToolCallCompleteEvent:
    provider: ProviderName
    tool_call: CanonicalToolCall
    type: Literal["tool_call_complete"] = "tool_call_complete"


@dataclass(frozen=True)
class UsageEvent:
    provider: ProviderName
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    type: Literal["usage"] = "usage"


@dataclass(frozen=True)
class ProviderCompleteEvent:
    provider: ProviderName
    model: str
    finish_reason: str | None = None
    type: Literal["provider_complete"] = "provider_complete"


@dataclass(frozen=True)
class ProviderErrorEvent:
    provider: ProviderName | None
    code: ProviderErrorCode
    message: str
    retryable: bool
    http_status: int | None = None
    type: Literal["provider_error"] = "provider_error"


ProviderEvent = (
    AssistantDeltaEvent
    | ToolCallStartEvent
    | ToolCallDeltaEvent
    | ToolCallCompleteEvent
    | UsageEvent
    | ProviderCompleteEvent
    | ProviderErrorEvent
)


class AIProvider(Protocol):
    """Provider-neutral async streaming adapter interface."""

    name: ProviderName
    model: str | None

    def readiness(self) -> ProviderReadiness: ...

    def stream_turn(
        self,
        messages: Sequence[ProviderMessage],
        tools: Sequence[ToolSchema],
        *,
        turn_seq: int = 1,
        temperature: float = 0.0,
    ) -> AsyncIterator[ProviderEvent]: ...


def validate_message_tool_pairing(messages: Sequence[ProviderMessage]) -> None:
    """Validate canonical tool_call_id uniqueness and tool_result pairing."""
    seen_call_ids: set[str] = set()
    known_call_names: dict[str, str] = {}

    for msg in messages:
        if msg.role == "tool_call":
            for tc in msg.tool_calls:
                if not tc.id or not tc.id.strip():
                    raise ProviderError(
                        "PROVIDER_PROTOCOL_ERROR",
                        "Tool call is missing a canonical tool_call_id.",
                    )
                if tc.id in seen_call_ids:
                    raise ProviderError(
                        "PROVIDER_PROTOCOL_ERROR",
                        f"Duplicate canonical tool_call_id: {tc.id!r}.",
                    )
                seen_call_ids.add(tc.id)
                known_call_names[tc.id] = tc.name
        elif msg.role == "tool_result":
            tr = msg.tool_result
            if tr is None or not tr.tool_call_id or tr.tool_call_id not in known_call_names:
                raise ProviderError(
                    "PROVIDER_PROTOCOL_ERROR",
                    "Tool result references an unknown or missing tool_call_id.",
                )


def _extract_status_code(exc: BaseException) -> int | None:
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    resp = getattr(exc, "response", None)
    if resp is not None:
        sc = getattr(resp, "status_code", None)
        if isinstance(sc, int):
            return sc
    return None


def classify_provider_exception(provider: ProviderName, exc: BaseException) -> ProviderError:
    """Normalize SDK exceptions into secret-safe ProviderError instances."""
    if isinstance(exc, ProviderError):
        return exc

    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return ProviderError(
            "PROVIDER_TIMEOUT",
            f"{provider} request timed out.",
            provider=provider,
            retryable=True,
        )

    exc_name = type(exc).__name__.lower()
    if "timeout" in exc_name:
        return ProviderError(
            "PROVIDER_TIMEOUT",
            f"{provider} request timed out.",
            provider=provider,
            retryable=True,
        )

    status = _extract_status_code(exc)
    if status in (401, 403):
        return ProviderError(
            "PROVIDER_INVALID_CREDENTIALS",
            f"{provider} authentication failed.",
            provider=provider,
            retryable=False,
            http_status=status,
        )
    if status == 404:
        return ProviderError(
            "PROVIDER_MODEL_UNAVAILABLE",
            f"{provider} configured model is unavailable.",
            provider=provider,
            retryable=False,
            http_status=status,
        )
    if status == 429:
        return ProviderError(
            "PROVIDER_RATE_LIMITED",
            f"{provider} rate limit exceeded.",
            provider=provider,
            retryable=True,
            http_status=status,
        )
    if status is not None and 500 <= status <= 599:
        return ProviderError(
            "PROVIDER_UNAVAILABLE",
            f"{provider} returned a server error.",
            provider=provider,
            retryable=True,
            http_status=status,
        )

    # Check textual hints only for well-known non-secret status tokens
    msg_lower = str(exc).lower()
    if "not found" in msg_lower and "model" in msg_lower:
        return ProviderError(
            "PROVIDER_MODEL_UNAVAILABLE",
            f"{provider} configured model is unavailable.",
            provider=provider,
            retryable=False,
            http_status=404,
        )
    if "rate limit" in msg_lower or "quota" in msg_lower:
        return ProviderError(
            "PROVIDER_RATE_LIMITED",
            f"{provider} rate limit exceeded.",
            provider=provider,
            retryable=True,
            http_status=429,
        )

    return ProviderError(
        "PROVIDER_UNAVAILABLE",
        f"{provider} request failed unexpectedly ({type(exc).__name__}).",
        provider=provider,
        retryable=True,
        http_status=status,
    )


class FallbackAIProvider:
    """Executes primary provider and falls back ONLY before any output or tool event.

    Rules (Phase 6.2):
    - Never fallback after any ``AssistantDeltaEvent``.
    - Never fallback after any ``ToolCallStartEvent``, ``ToolCallDeltaEvent``,
      or ``ToolCallCompleteEvent``.
    - If failure happens after ``AssistantDeltaEvent``, emit terminal
      ``PROVIDER_STREAM_INTERRUPTED`` (``retryable=True``).
    """

    def __init__(self, primary: AIProvider, fallback: AIProvider | None = None) -> None:
        self.primary = primary
        self.fallback = fallback

    async def stream_turn(
        self,
        messages: Sequence[ProviderMessage],
        tools: Sequence[ToolSchema],
        *,
        turn_seq: int = 1,
        temperature: float = 0.0,
    ) -> AsyncIterator[ProviderEvent]:
        try:
            validate_message_tool_pairing(messages)
        except ProviderError as err:
            yield ProviderErrorEvent(
                provider=err.provider,
                code=err.code,
                message=err.message,
                retryable=err.retryable,
                http_status=err.http_status,
            )
            return

        candidates: list[AIProvider] = [self.primary]
        if self.fallback is not None:
            candidates.append(self.fallback)

        for idx, provider in enumerate(candidates):
            is_last = idx == len(candidates) - 1
            emitted_text = False
            emitted_tool = False

            async for event in provider.stream_turn(
                messages, tools, turn_seq=turn_seq, temperature=temperature
            ):
                if isinstance(event, AssistantDeltaEvent):
                    emitted_text = True
                    yield event
                    continue

                if isinstance(event, (ToolCallStartEvent, ToolCallDeltaEvent, ToolCallCompleteEvent)):
                    emitted_tool = True
                    yield event
                    continue

                if isinstance(event, ProviderErrorEvent):
                    can_fallback = (
                        not is_last
                        and not emitted_text
                        and not emitted_tool
                        and event.code in _FALLBACK_ELIGIBLE_CODES
                    )
                    if can_fallback:
                        # Safe pre-output fallback to next provider.
                        break

                    if emitted_text:
                        yield ProviderErrorEvent(
                            provider=event.provider,
                            code="PROVIDER_STREAM_INTERRUPTED",
                            message="Assistant response stream was interrupted; please retry.",
                            retryable=True,
                            http_status=event.http_status,
                        )
                    else:
                        yield event
                    return

                yield event
            else:
                # Stream completed normally without error event.
                return
