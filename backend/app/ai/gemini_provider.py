"""Async Gemini adapter using google-genai==3.12.0 (Phase 6.2)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from typing import Any

from google import genai
from google.genai import types as gt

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
    ToolCallStartEvent,
    ToolSchema,
    UsageEvent,
    classify_provider_exception,
    validate_message_tool_pairing,
)
from app.config import Settings


class GeminiProvider:
    """Google Gemini streaming & tool-calling adapter."""

    name: ProviderName = "gemini"

    def __init__(
        self,
        settings: Settings,
        *,
        client: Any | None = None,
    ) -> None:
        self._settings = settings
        self._api_key = (
            settings.gemini_api_key.get_secret_value().strip()
            if settings.gemini_api_key
            else None
        )
        self.model = settings.gemini_model.strip() if settings.gemini_model else None
        self._timeout = settings.ai_request_timeout_seconds
        self._client = client

    def readiness(self) -> ProviderReadiness:
        if not self._settings.is_provider_configured("gemini"):
            return "not_configured"
        return "configured_unverified"

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = genai.Client(api_key=self._api_key)
        return self._client

    @staticmethod
    def build_request_contents(
        messages: Sequence[ProviderMessage],
    ) -> tuple[str | None, list[gt.Content]]:
        system_parts: list[str] = []
        contents: list[gt.Content] = []
        pending_tool_responses: list[gt.Part] = []

        def _flush_tool_responses() -> None:
            if pending_tool_responses:
                contents.append(gt.Content(role="user", parts=list(pending_tool_responses)))
                pending_tool_responses.clear()

        for msg in messages:
            if msg.role == "tool_result" and msg.tool_result is not None:
                tr = msg.tool_result
                pending_tool_responses.append(
                    gt.Part.from_function_response(
                        name=tr.name,
                        response={"result": tr.payload, "is_error": tr.is_error},
                    )
                )
                continue

            _flush_tool_responses()
            if msg.role == "system":
                if msg.content:
                    system_parts.append(msg.content)
            elif msg.role == "user":
                contents.append(
                    gt.Content(role="user", parts=[gt.Part.from_text(text=msg.content or "")])
                )
            elif msg.role == "assistant":
                contents.append(
                    gt.Content(role="model", parts=[gt.Part.from_text(text=msg.content or "")])
                )
            elif msg.role == "tool_call":
                parts = [
                    gt.Part.from_function_call(name=tc.name, args=dict(tc.arguments))
                    for tc in msg.tool_calls
                ]
                if parts:
                    contents.append(gt.Content(role="model", parts=parts))

        _flush_tool_responses()
        system_instruction = "\n\n".join(system_parts) if system_parts else None
        return system_instruction, contents

    @staticmethod
    def build_tools(tools: Sequence[ToolSchema]) -> list[gt.Tool] | None:
        if not tools:
            return None
        declarations = [
            gt.FunctionDeclaration(
                name=t.name,
                description=t.description,
                parameters=t.parameters,
            )
            for t in tools
        ]
        return [gt.Tool(function_declarations=declarations)]

    async def stream_turn(
        self,
        messages: Sequence[ProviderMessage],
        tools: Sequence[ToolSchema],
        *,
        turn_seq: int = 1,
        temperature: float = 0.0,
    ) -> AsyncIterator[ProviderEvent]:
        if not self._settings.is_provider_configured("gemini") or not self.model:
            yield ProviderErrorEvent(
                provider=self.name,
                code="PROVIDER_UNCONFIGURED",
                message="Gemini provider is not configured.",
                retryable=False,
            )
            return

        try:
            validate_message_tool_pairing(messages)
            system_instruction, contents = self.build_request_contents(messages)
            gemini_tools = self.build_tools(tools)
            config = gt.GenerateContentConfig(
                system_instruction=system_instruction,
                tools=gemini_tools,
                temperature=temperature,
            )

            client = self._get_client()
            tc_index = 0
            finish_reason: str | None = None
            last_usage: Any | None = None

            async with asyncio.timeout(self._timeout):
                stream = await client.aio.models.generate_content_stream(
                    model=self.model,
                    contents=contents,
                    config=config,
                )
                async for chunk in stream:
                    usage_meta = getattr(chunk, "usage_metadata", None)
                    if usage_meta is not None:
                        last_usage = usage_meta

                    for cand in getattr(chunk, "candidates", None) or ():
                        fr = getattr(cand, "finish_reason", None)
                        if fr is not None:
                            finish_reason = str(fr)
                        content = getattr(cand, "content", None)
                        for part in getattr(content, "parts", None) or ():
                            fc = getattr(part, "function_call", None)
                            if fc is not None:
                                fc_name = getattr(fc, "name", None)
                                if not fc_name:
                                    yield ProviderErrorEvent(
                                        provider=self.name,
                                        code="PROVIDER_PROTOCOL_ERROR",
                                        message="Gemini emitted a function call without a name.",
                                        retryable=False,
                                    )
                                    return
                                args_raw = getattr(fc, "args", None) or {}
                                if not isinstance(args_raw, dict):
                                    yield ProviderErrorEvent(
                                        provider=self.name,
                                        code="PROVIDER_PROTOCOL_ERROR",
                                        message="Gemini emitted non-object function arguments.",
                                        retryable=False,
                                    )
                                    return
                                canonical_id = f"tc_{turn_seq}_{tc_index}"
                                tc = CanonicalToolCall(
                                    id=canonical_id,
                                    name=fc_name,
                                    arguments=dict(args_raw),
                                    order=tc_index,
                                    completed=True,
                                )
                                yield ToolCallStartEvent(
                                    provider=self.name,
                                    tool_call_id=canonical_id,
                                    name=fc_name,
                                    order=tc_index,
                                )
                                yield ToolCallCompleteEvent(provider=self.name, tool_call=tc)
                                tc_index += 1
                                continue

                            text_val = getattr(part, "text", None)
                            if text_val:
                                yield AssistantDeltaEvent(provider=self.name, delta=text_val)

            if last_usage is not None:
                yield UsageEvent(
                    provider=self.name,
                    input_tokens=getattr(last_usage, "prompt_token_count", None),
                    output_tokens=getattr(last_usage, "candidates_token_count", None),
                    total_tokens=getattr(last_usage, "total_token_count", None),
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
