"""Async Groq adapter using groq==1.7.0 (Phase 6.2)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

from groq import AsyncGroq

from app.ai.provider import (
    AssistantDeltaEvent,
    CanonicalToolCall,
    ProviderCompleteEvent,
    ProviderErrorEvent,
    ProviderEvent,
    ProviderMessage,
    ProviderName,
    ProviderReadiness,
    ToolCallCompleteEvent,
    ToolCallDeltaEvent,
    ToolCallStartEvent,
    ToolSchema,
    UsageEvent,
    classify_provider_exception,
    validate_message_tool_pairing,
)
from app.config import Settings


class GroqProvider:
    """Groq streaming & tool-calling adapter with safe incremental arg assembly."""

    name: ProviderName = "groq"

    def __init__(
        self,
        settings: Settings,
        *,
        client: Any | None = None,
    ) -> None:
        self._settings = settings
        self._api_key = (
            settings.groq_api_key.get_secret_value().strip()
            if settings.groq_api_key
            else None
        )
        self.model = settings.groq_model.strip() if settings.groq_model else None
        self._timeout = settings.ai_request_timeout_seconds
        self._client = client

    @property
    def timeout_seconds(self) -> int:
        return self._timeout

    def readiness(self) -> ProviderReadiness:
        if not self._settings.is_provider_configured("groq"):
            return "not_configured"
        return "configured_unverified"

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = AsyncGroq(
                api_key=self._api_key,
                max_retries=0,
                timeout=float(self._timeout),
            )
        return self._client

    @staticmethod
    def build_request_messages(messages: Sequence[ProviderMessage]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for msg in messages:
            if msg.role in ("system", "user", "assistant"):
                out.append({"role": msg.role, "content": msg.content or ""})
            elif msg.role == "tool_call":
                out.append(
                    {
                        "role": "assistant",
                        "content": msg.content or "",
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments),
                                },
                            }
                            for tc in msg.tool_calls
                        ],
                    }
                )
            elif msg.role == "tool_result" and msg.tool_result is not None:
                tr = msg.tool_result
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": tr.tool_call_id,
                        "name": tr.name,
                        "content": json.dumps({"result": tr.payload, "is_error": tr.is_error}),
                    }
                )
        return out

    @staticmethod
    def build_tools(tools: Sequence[ToolSchema]) -> list[dict[str, Any]] | None:
        if not tools:
            return None
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in tools
        ]

    async def stream_turn(
        self,
        messages: Sequence[ProviderMessage],
        tools: Sequence[ToolSchema],
        *,
        turn_seq: int = 1,
        temperature: float = 0.0,
    ) -> AsyncIterator[ProviderEvent]:
        if not self._settings.is_provider_configured("groq") or not self.model:
            yield ProviderErrorEvent(
                provider=self.name,
                code="PROVIDER_UNCONFIGURED",
                message="Groq provider is not configured.",
                retryable=False,
            )
            return

        try:
            validate_message_tool_pairing(messages)
            req_messages = self.build_request_messages(messages)
            req_tools = self.build_tools(tools)

            client = self._get_client()
            kwargs: dict[str, Any] = {
                "model": self.model,
                "messages": req_messages,
                "stream": True,
                "temperature": temperature,
            }
            if req_tools is not None:
                kwargs["tools"] = req_tools
                kwargs["tool_choice"] = "auto"

            # Accumulators keyed by Groq tool_call index
            builders: dict[int, dict[str, Any]] = {}
            seen_provider_ids: set[str] = set()
            finish_reason: str | None = None
            last_usage: Any | None = None

            async with asyncio.timeout(self._timeout):
                stream = await client.chat.completions.create(**kwargs)
                async for chunk in stream:
                    usage_obj = getattr(chunk, "usage", None)
                    if usage_obj is None:
                        xg = getattr(chunk, "x_groq", None)
                        usage_obj = getattr(xg, "usage", None) if xg is not None else None
                    if usage_obj is not None:
                        last_usage = usage_obj

                    choices = getattr(chunk, "choices", None) or ()
                    if not choices:
                        continue
                    choice = choices[0]
                    fr = getattr(choice, "finish_reason", None)
                    if fr is not None:
                        finish_reason = str(fr)

                    delta = getattr(choice, "delta", None)
                    if delta is None:
                        continue

                    text_val = getattr(delta, "content", None)
                    if text_val:
                        yield AssistantDeltaEvent(provider=self.name, delta=text_val)

                    delta_tcs = getattr(delta, "tool_calls", None) or ()
                    for dtc in delta_tcs:
                        idx = getattr(dtc, "index", None)
                        if idx is None or not isinstance(idx, int):
                            yield ProviderErrorEvent(
                                provider=self.name,
                                code="PROVIDER_PROTOCOL_ERROR",
                                message="Groq streamed a tool call without a valid index.",
                                retryable=False,
                            )
                            return

                        prov_id = getattr(dtc, "id", None)
                        fn = getattr(dtc, "function", None)
                        fn_name = getattr(fn, "name", None) if fn is not None else None
                        fn_args_part = getattr(fn, "arguments", None) if fn is not None else None

                        if idx not in builders:
                            if prov_id and prov_id in seen_provider_ids:
                                yield ProviderErrorEvent(
                                    provider=self.name,
                                    code="PROVIDER_PROTOCOL_ERROR",
                                    message=f"Groq emitted duplicate tool_call_id: {prov_id!r}.",
                                    retryable=False,
                                )
                                return
                            if prov_id:
                                seen_provider_ids.add(prov_id)
                            canonical_id = f"tc_{turn_seq}_{idx}"
                            builders[idx] = {
                                "canonical_id": canonical_id,
                                "provider_id": prov_id,
                                "name": fn_name or "",
                                "args_parts": [],
                                "started": False,
                            }
                        else:
                            if prov_id and not builders[idx]["provider_id"]:
                                if prov_id in seen_provider_ids:
                                    yield ProviderErrorEvent(
                                        provider=self.name,
                                        code="PROVIDER_PROTOCOL_ERROR",
                                        message=f"Groq emitted duplicate tool_call_id: {prov_id!r}.",
                                        retryable=False,
                                    )
                                    return
                                seen_provider_ids.add(prov_id)
                                builders[idx]["provider_id"] = prov_id
                            if fn_name and not builders[idx]["name"]:
                                builders[idx]["name"] = fn_name

                        b = builders[idx]
                        if not b["started"] and b["name"]:
                            b["started"] = True
                            yield ToolCallStartEvent(
                                provider=self.name,
                                tool_call_id=b["canonical_id"],
                                name=b["name"],
                                order=idx,
                            )

                        if fn_args_part:
                            b["args_parts"].append(fn_args_part)
                            yield ToolCallDeltaEvent(
                                provider=self.name,
                                tool_call_id=b["canonical_id"],
                                arguments_delta=fn_args_part,
                                order=idx,
                            )

            # Finalize and validate assembled tool calls in deterministic order
            for idx in sorted(builders):
                b = builders[idx]
                if not b["provider_id"] or not str(b["provider_id"]).strip():
                    yield ProviderErrorEvent(
                        provider=self.name,
                        code="PROVIDER_PROTOCOL_ERROR",
                        message="Groq completed a tool call without a provider tool_call_id.",
                        retryable=False,
                    )
                    return
                if not b["name"]:
                    yield ProviderErrorEvent(
                        provider=self.name,
                        code="PROVIDER_PROTOCOL_ERROR",
                        message="Groq completed a tool call without a function name.",
                        retryable=False,
                    )
                    return
                raw_args = "".join(b["args_parts"]).strip() or "{}"
                try:
                    parsed = json.loads(raw_args)
                except json.JSONDecodeError:
                    yield ProviderErrorEvent(
                        provider=self.name,
                        code="PROVIDER_PROTOCOL_ERROR",
                        message=f"Groq returned malformed JSON arguments for '{b['name']}'.",
                        retryable=False,
                    )
                    return
                if not isinstance(parsed, dict):
                    yield ProviderErrorEvent(
                        provider=self.name,
                        code="PROVIDER_PROTOCOL_ERROR",
                        message=f"Groq returned non-object arguments for '{b['name']}'.",
                        retryable=False,
                    )
                    return
                tc = CanonicalToolCall(
                    id=b["canonical_id"],
                    name=b["name"],
                    arguments=parsed,
                    order=idx,
                    raw_arguments=raw_args,
                    completed=True,
                )
                yield ToolCallCompleteEvent(provider=self.name, tool_call=tc)

            if last_usage is not None:
                yield UsageEvent(
                    provider=self.name,
                    input_tokens=getattr(last_usage, "prompt_tokens", None),
                    output_tokens=getattr(last_usage, "completion_tokens", None),
                    total_tokens=getattr(last_usage, "total_tokens", None),
                )

            yield ProviderCompleteEvent(
                provider=self.name,
                model=self.model,
                finish_reason=finish_reason,
            )
        except Exception as exc:  # noqa: BLE001 — normalize all SDK exceptions to secret-safe ProviderErrorEvent
            err = classify_provider_exception(self.name, exc)
            yield ProviderErrorEvent(
                provider=err.provider,
                code=err.code,
                message=err.message,
                retryable=err.retryable,
                http_status=err.http_status,
            )
