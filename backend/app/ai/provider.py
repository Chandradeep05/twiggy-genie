"""Provider-neutral AI runtime interface, canonical tool calls, and safe fallback (Phase 6.2)."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from app.logging import redact_text

_in_telemetry_callback: ContextVar[bool] = ContextVar(
    "twiggy_in_telemetry_callback", default=False
)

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
        "PROVIDER_INVALID_CREDENTIALS",
        "PROVIDER_MODEL_UNAVAILABLE",
    }
)

_CIRCUIT_COOLDOWN_SECONDS: dict[ProviderErrorCode, float] = {
    "PROVIDER_RATE_LIMITED": 60.0,
    "PROVIDER_TIMEOUT": 30.0,
    "PROVIDER_UNAVAILABLE": 30.0,
    "PROVIDER_INVALID_CREDENTIALS": 120.0,
    "PROVIDER_MODEL_UNAVAILABLE": 120.0,
}


def provider_circuit_key(provider: str, model: str | None = None) -> str:
    """Return canonical circuit-breaker key scoped to provider and model."""
    return f"{provider}:{model}" if model else provider


class ProviderCircuitBreaker:
    """Thread-safe per-(provider, model) cooldown circuit breaker with single half-open probe."""

    def __init__(self, *, now_fn: Callable[[], float] = time.monotonic) -> None:
        self._now = now_fn
        self._lock = threading.Lock()
        self._open_until: dict[str, float] = {}
        self._last_error_code: dict[str, ProviderErrorCode] = {}
        self._last_http_status: dict[str, int | None] = {}
        self._probe_in_flight: set[str] = set()

    def _clear_key(self, key: str) -> None:
        self._open_until.pop(key, None)
        self._last_error_code.pop(key, None)
        self._last_http_status.pop(key, None)

    def is_open(self, provider: str, *, model: str | None = None) -> bool:
        key = provider_circuit_key(provider, model)
        with self._lock:
            if key in self._probe_in_flight:
                return True
            until = self._open_until.get(key)
            if until is None:
                return False
            if self._now() >= until:
                self._clear_key(key)
                return False
            return True

    def try_acquire_attempt(
        self, provider: str, *, model: str | None = None
    ) -> tuple[bool, ProviderErrorCode | None, int | None, bool]:
        """Return ``(allowed, tripped_code, tripped_http_status, is_half_open_probe)``."""
        key = provider_circuit_key(provider, model)
        with self._lock:
            if key in self._probe_in_flight:
                return (
                    False,
                    self._last_error_code.get(key) or "PROVIDER_UNAVAILABLE",
                    self._last_http_status.get(key),
                    False,
                )
            until = self._open_until.get(key)
            if until is None:
                return True, None, None, False
            if self._now() < until:
                return (
                    False,
                    self._last_error_code.get(key) or "PROVIDER_UNAVAILABLE",
                    self._last_http_status.get(key),
                    False,
                )
            # Cooldown expired: allow exactly one half-open probe while keeping other callers
            # short-circuited until this probe finishes or is released.
            self._open_until.pop(key, None)
            self._probe_in_flight.add(key)
            return True, None, None, True

    def release_probe(self, provider: str, *, model: str | None = None) -> None:
        key = provider_circuit_key(provider, model)
        with self._lock:
            if key in self._probe_in_flight:
                self._probe_in_flight.discard(key)
                if key not in self._open_until:
                    self._last_error_code.pop(key, None)
                    self._last_http_status.pop(key, None)

    def last_error_code(self, provider: str, *, model: str | None = None) -> ProviderErrorCode | None:
        key = provider_circuit_key(provider, model)
        with self._lock:
            until = self._open_until.get(key)
            if until is not None and self._now() >= until and key not in self._probe_in_flight:
                self._clear_key(key)
                return None
            return self._last_error_code.get(key)

    def remaining_cooldown_seconds(self, provider: str, *, model: str | None = None) -> float:
        key = provider_circuit_key(provider, model)
        with self._lock:
            until = self._open_until.get(key)
            if until is None:
                return 0.0
            rem = until - self._now()
            if rem <= 0:
                if key not in self._probe_in_flight:
                    self._clear_key(key)
                else:
                    self._open_until.pop(key, None)
                return 0.0
            return rem

    def record_success(self, provider: str, *, model: str | None = None) -> None:
        key = provider_circuit_key(provider, model)
        with self._lock:
            self._probe_in_flight.discard(key)
            self._clear_key(key)

    def record_failure(
        self,
        provider: str,
        code: ProviderErrorCode,
        *,
        model: str | None = None,
        http_status: int | None = None,
    ) -> None:
        key = provider_circuit_key(provider, model)
        cooldown = _CIRCUIT_COOLDOWN_SECONDS.get(code)
        with self._lock:
            self._probe_in_flight.discard(key)
            if cooldown is None:
                return
            self._open_until[key] = self._now() + cooldown
            self._last_error_code[key] = code
            self._last_http_status[key] = http_status

    def reset(self) -> None:
        with self._lock:
            self._open_until.clear()
            self._last_error_code.clear()
            self._last_http_status.clear()
            self._probe_in_flight.clear()


_DEFAULT_CIRCUIT_BREAKER = ProviderCircuitBreaker()


def get_default_circuit_breaker() -> ProviderCircuitBreaker:
    """Return process-wide shared provider circuit breaker."""
    return _DEFAULT_CIRCUIT_BREAKER


def reset_default_circuit_breaker() -> None:
    """Clear process-wide provider circuit breaker state (used in tests)."""
    _DEFAULT_CIRCUIT_BREAKER.reset()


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
    thought_signature: bytes | None = None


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


_CONTROL_AND_WS_RE = re.compile(r"[\x00-\x1f\x7f\s]+")
_MAX_PROVIDER_ERROR_DETAIL_CHARS = 180


def _sanitize_provider_error_summary(exc: BaseException, *, max_chars: int = _MAX_PROVIDER_ERROR_DETAIL_CHARS) -> str:
    """Extract a secret-safe, length-bounded diagnostic snippet from SDK HTTP 400 errors.

    Uses structured ``status`` / ``message`` fields when present (e.g. google-genai
    ``APIError``) and never serializes raw request payloads, headers, or ``details``.
    """
    parts: list[str] = []
    err_status = getattr(exc, "status", None)
    if isinstance(err_status, str) and err_status.strip():
        parts.append(err_status.strip())
    err_msg = getattr(exc, "message", None)
    if isinstance(err_msg, str) and err_msg.strip():
        parts.append(err_msg.strip())
    if not parts:
        raw = str(exc).strip()
        if raw:
            parts.append(raw)
    if not parts:
        return ""
    combined = " — ".join(parts)
    scrubbed = redact_text(combined)
    scrubbed = _CONTROL_AND_WS_RE.sub(" ", scrubbed).strip()
    if len(scrubbed) > max_chars:
        return scrubbed[:max_chars] + "..."
    return scrubbed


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
    if status == 400:
        detail = _sanitize_provider_error_summary(exc)
        msg = (
            f"{provider} rejected the request (HTTP 400): {detail}"
            if detail
            else f"{provider} rejected the request (HTTP 400)."
        )
        return ProviderError(
            "PROVIDER_PROTOCOL_ERROR",
            msg,
            provider=provider,
            retryable=False,
            http_status=400,
        )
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


@dataclass(frozen=True)
class ProviderAttemptTelemetry:
    """Secret-safe per-attempt telemetry emitted by ``FallbackAIProvider``."""

    provider: str
    model: str | None
    role: Literal["primary", "fallback"]
    turn_seq: int
    latency_ms: int
    outcome: Literal["completed", "fallback_triggered", "error", "stream_interrupted"]
    error_code: ProviderErrorCode | None = None
    http_status: int | None = None
    fallback_activated: bool = False
    first_chunk_ms: int | None = None
    chunks_received: int = 0
    failure_phase: Literal["before_first_chunk", "after_stream_started"] | None = None
    timeout_seconds: int | None = None


class FallbackAIProvider:
    """Executes primary provider and falls back ONLY before any output or tool event.

    Rules (Phase 6.2):
    - Never fallback after any ``AssistantDeltaEvent``.
    - Never fallback after any ``ToolCallStartEvent``, ``ToolCallDeltaEvent``,
      or ``ToolCallCompleteEvent``.
    - If failure happens after ``AssistantDeltaEvent``, emit terminal
      ``PROVIDER_STREAM_INTERRUPTED`` (``retryable=True``).
    """

    def __init__(
        self,
        primary: AIProvider,
        fallback: AIProvider | None = None,
        *,
        on_telemetry: Callable[[ProviderAttemptTelemetry], None] | None = None,
        circuit_breaker: ProviderCircuitBreaker | None = None,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self._on_telemetry = on_telemetry
        self.circuit_breaker = circuit_breaker

    def _emit_telemetry(self, entry: ProviderAttemptTelemetry) -> None:
        if self._on_telemetry is None or _in_telemetry_callback.get():
            return
        token = _in_telemetry_callback.set(True)
        try:
            self._on_telemetry(entry)
        except Exception:  # noqa: BLE001 — telemetry is best-effort; never disrupt provider or cancel signals
            return
        finally:
            _in_telemetry_callback.reset(token)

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

        candidates: list[tuple[Literal["primary", "fallback"], AIProvider]] = [
            ("primary", self.primary)
        ]
        if self.fallback is not None:
            candidates.append(("fallback", self.fallback))

        fallback_activated = False
        for idx, (role, provider) in enumerate(candidates):
            is_last = idx == len(candidates) - 1
            emitted_text = False
            emitted_tool = False
            first_chunk_ms: int | None = None
            chunks_received = 0
            counted_tool_call_ids: set[str] = set()
            started = time.monotonic()
            prov_name = str(getattr(provider, "name", role))
            prov_model = getattr(provider, "model", None)
            raw_timeout = getattr(provider, "timeout_seconds", getattr(provider, "_timeout", None))
            timeout_seconds = (
                raw_timeout
                if isinstance(raw_timeout, int) and not isinstance(raw_timeout, bool)
                else None
            )

            is_probe = False
            if not is_last and self.circuit_breaker is not None:
                allowed, tripped_code, tripped_http_status, is_probe = (
                    self.circuit_breaker.try_acquire_attempt(prov_name, model=prov_model)
                )
                if not allowed:
                    effective_code: ProviderErrorCode = tripped_code or "PROVIDER_UNAVAILABLE"
                    if effective_code in _FALLBACK_ELIGIBLE_CODES:
                        fallback_activated = True
                        self._emit_telemetry(
                            ProviderAttemptTelemetry(
                                provider=prov_name,
                                model=prov_model,
                                role=role,
                                turn_seq=turn_seq,
                                latency_ms=0,
                                outcome="fallback_triggered",
                                error_code=effective_code,
                                http_status=tripped_http_status,
                                fallback_activated=True,
                                first_chunk_ms=None,
                                chunks_received=0,
                                failure_phase="before_first_chunk",
                                timeout_seconds=timeout_seconds,
                            )
                        )
                        continue

            def _record_chunk(counted: bool = True, *, start_ts: float = started) -> None:
                nonlocal first_chunk_ms, chunks_received
                if first_chunk_ms is None:
                    first_chunk_ms = int((time.monotonic() - start_ts) * 1000)
                if counted:
                    chunks_received += 1

            try:
                async for event in provider.stream_turn(
                    messages, tools, turn_seq=turn_seq, temperature=temperature
                ):
                    if isinstance(event, AssistantDeltaEvent):
                        emitted_text = True
                        _record_chunk(True)
                        yield event
                        continue

                    if isinstance(event, (ToolCallStartEvent, ToolCallDeltaEvent, ToolCallCompleteEvent)):
                        emitted_tool = True
                        if isinstance(event, (ToolCallStartEvent, ToolCallDeltaEvent)):
                            counted_tool_call_ids.add(event.tool_call_id)
                            _record_chunk(True)
                        else:
                            is_new_tool_chunk = event.tool_call.id not in counted_tool_call_ids
                            counted_tool_call_ids.add(event.tool_call.id)
                            _record_chunk(is_new_tool_chunk)
                        yield event
                        continue

                    if isinstance(event, ProviderErrorEvent):
                        latency_ms = int((time.monotonic() - started) * 1000)
                        failure_phase: Literal["before_first_chunk", "after_stream_started"] = (
                            "after_stream_started" if chunks_received > 0 else "before_first_chunk"
                        )
                        can_fallback = (
                            not is_last
                            and not emitted_text
                            and not emitted_tool
                            and event.code in _FALLBACK_ELIGIBLE_CODES
                        )
                        if can_fallback:
                            fallback_activated = True
                            if self.circuit_breaker is not None:
                                self.circuit_breaker.record_failure(
                                    prov_name,
                                    event.code,
                                    model=prov_model,
                                    http_status=event.http_status,
                                )
                            self._emit_telemetry(
                                ProviderAttemptTelemetry(
                                    provider=prov_name,
                                    model=prov_model,
                                    role=role,
                                    turn_seq=turn_seq,
                                    latency_ms=latency_ms,
                                    outcome="fallback_triggered",
                                    error_code=event.code,
                                    http_status=event.http_status,
                                    fallback_activated=True,
                                    first_chunk_ms=first_chunk_ms,
                                    chunks_received=chunks_received,
                                    failure_phase=failure_phase,
                                    timeout_seconds=timeout_seconds,
                                )
                            )
                            # Safe pre-output fallback to next provider.
                            break

                        if emitted_text:
                            if self.circuit_breaker is not None:
                                self.circuit_breaker.record_failure(
                                    prov_name,
                                    event.code,
                                    model=prov_model,
                                    http_status=event.http_status,
                                )
                            self._emit_telemetry(
                                ProviderAttemptTelemetry(
                                    provider=prov_name,
                                    model=prov_model,
                                    role=role,
                                    turn_seq=turn_seq,
                                    latency_ms=latency_ms,
                                    outcome="stream_interrupted",
                                    error_code="PROVIDER_STREAM_INTERRUPTED",
                                    http_status=event.http_status,
                                    fallback_activated=fallback_activated,
                                    first_chunk_ms=first_chunk_ms,
                                    chunks_received=chunks_received,
                                    failure_phase=failure_phase,
                                    timeout_seconds=timeout_seconds,
                                )
                            )
                            yield ProviderErrorEvent(
                                provider=event.provider,
                                code="PROVIDER_STREAM_INTERRUPTED",
                                message="Assistant response stream was interrupted; please retry.",
                                retryable=True,
                                http_status=event.http_status,
                            )
                        else:
                            if self.circuit_breaker is not None:
                                self.circuit_breaker.record_failure(
                                    prov_name,
                                    event.code,
                                    model=prov_model,
                                    http_status=event.http_status,
                                )
                            self._emit_telemetry(
                                ProviderAttemptTelemetry(
                                    provider=prov_name,
                                    model=prov_model,
                                    role=role,
                                    turn_seq=turn_seq,
                                    latency_ms=latency_ms,
                                    outcome="error",
                                    error_code=event.code,
                                    http_status=event.http_status,
                                    fallback_activated=fallback_activated,
                                    first_chunk_ms=first_chunk_ms,
                                    chunks_received=chunks_received,
                                    failure_phase=failure_phase,
                                    timeout_seconds=timeout_seconds,
                                )
                            )
                            yield event
                        return

                    yield event
                else:
                    # Stream completed normally without error event.
                    if self.circuit_breaker is not None:
                        self.circuit_breaker.record_success(prov_name, model=prov_model)
                    latency_ms = int((time.monotonic() - started) * 1000)
                    self._emit_telemetry(
                        ProviderAttemptTelemetry(
                            provider=prov_name,
                            model=prov_model,
                            role=role,
                            turn_seq=turn_seq,
                            latency_ms=latency_ms,
                            outcome="completed",
                            fallback_activated=fallback_activated,
                            first_chunk_ms=first_chunk_ms,
                            chunks_received=chunks_received,
                            failure_phase=None,
                            timeout_seconds=timeout_seconds,
                        )
                    )
                    return
            finally:
                if is_probe and self.circuit_breaker is not None:
                    self.circuit_breaker.release_probe(prov_name, model=prov_model)
