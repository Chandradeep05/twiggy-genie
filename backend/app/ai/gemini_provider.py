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

GEMINI_API_VERSION = "v1beta"
# Documented sentinel for historical/cross-model functionCall parts lacking a real signature.
_UNSIGNED_THOUGHT_SIGNATURE_SENTINEL = b"skip_thought_signature_validator"


def sanitize_schema_for_gemini(
    schema: dict[str, Any],
    *,
    _defs: dict[str, Any] | None = None,
    _visited_refs: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Convert Pydantic Draft 2020-12 JSON Schema into Gemini OpenAPI-subset Schema.

    Strips unsupported JSON Schema fields (``additionalProperties``, ``title``,
    ``default``), resolves local ``#/$defs/...`` refs, uppercases ``type``, and
    flattens nullable ``anyOf: [T, {"type": "null"}]`` unions into ``nullable: True``
    while keeping internal Pydantic models and validation untouched.
    """
    defs = schema.get("$defs") if _defs is None else _defs
    if not isinstance(defs, dict):
        defs = {}

    if "$ref" in schema and isinstance(schema["$ref"], str):
        ref_name = schema["$ref"].rsplit("/", 1)[-1]
        if ref_name in defs and isinstance(defs[ref_name], dict) and ref_name not in _visited_refs:
            return sanitize_schema_for_gemini(
                defs[ref_name],
                _defs=defs,
                _visited_refs=_visited_refs | {ref_name},
            )

    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        non_null = [
            sub
            for sub in schema["anyOf"]
            if isinstance(sub, dict) and str(sub.get("type", "")).lower() != "null"
        ]
        has_null = any(
            isinstance(sub, dict) and str(sub.get("type", "")).lower() == "null"
            for sub in schema["anyOf"]
        )
        if len(non_null) == 1:
            merged = sanitize_schema_for_gemini(
                non_null[0], _defs=defs, _visited_refs=_visited_refs
            )
            if has_null:
                merged["nullable"] = True
            if (
                isinstance(schema.get("description"), str)
                and schema["description"].strip()
                and "description" not in merged
            ):
                merged["description"] = schema["description"]
            return merged
        if non_null:
            out_union: dict[str, Any] = {
                "anyOf": [
                    sanitize_schema_for_gemini(
                        sub, _defs=defs, _visited_refs=_visited_refs
                    )
                    for sub in non_null
                ]
            }
            if has_null:
                out_union["nullable"] = True
            if isinstance(schema.get("description"), str) and schema["description"].strip():
                out_union["description"] = schema["description"]
            return out_union

    out: dict[str, Any] = {}
    raw_type = schema.get("type")
    if isinstance(raw_type, str) and raw_type.strip().lower() != "null":
        out["type"] = raw_type.strip().upper()
    if isinstance(schema.get("description"), str) and schema["description"].strip():
        out["description"] = schema["description"]
    if isinstance(schema.get("enum"), list):
        out["enum"] = list(schema["enum"])
    for num_key in ("minimum", "maximum"):
        val = schema.get(num_key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            out[num_key] = val
    for int_key in ("minLength", "maxLength", "minItems", "maxItems"):
        val = schema.get(int_key)
        if isinstance(val, int) and not isinstance(val, bool):
            out[int_key] = val
    if schema.get("nullable") is True:
        out["nullable"] = True

    props = schema.get("properties")
    if isinstance(props, dict) and props:
        out["properties"] = {
            str(k): sanitize_schema_for_gemini(v, _defs=defs, _visited_refs=_visited_refs)
            for k, v in props.items()
            if isinstance(v, dict)
        }
    req = schema.get("required")
    if isinstance(req, list) and req:
        out["required"] = [str(r) for r in req]
    items = schema.get("items")
    if isinstance(items, dict):
        out["items"] = sanitize_schema_for_gemini(items, _defs=defs, _visited_refs=_visited_refs)
    return out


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

    @property
    def timeout_seconds(self) -> int:
        return self._timeout

    def readiness(self) -> ProviderReadiness:
        if not self._settings.is_provider_configured("gemini"):
            return "not_configured"
        return "configured_unverified"

    @staticmethod
    def build_client_http_options(*, timeout_ms: int | None = None) -> gt.HttpOptions:
        """Build explicit SDK HTTP options so fallback/retry remains owned by FallbackAIProvider."""
        return gt.HttpOptions(
            api_version=GEMINI_API_VERSION,
            retry_options=gt.HttpRetryOptions(attempts=1),
            timeout=timeout_ms,
        )

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = genai.Client(
                api_key=self._api_key,
                http_options=self.build_client_http_options(timeout_ms=self._timeout * 1000),
            )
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
                parts = []
                for idx, tc in enumerate(msg.tool_calls):
                    fc_part = gt.Part.from_function_call(name=tc.name, args=dict(tc.arguments))
                    if tc.thought_signature is not None:
                        fc_part.thought_signature = tc.thought_signature
                    elif idx == 0:
                        fc_part.thought_signature = _UNSIGNED_THOUGHT_SIGNATURE_SENTINEL
                    parts.append(fc_part)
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
                parameters=sanitize_schema_for_gemini(t.parameters),
            )
            for t in tools
        ]
        return [gt.Tool(function_declarations=declarations)]

    @staticmethod
    def build_tool_declarations_payload(
        tools: Sequence[ToolSchema],
    ) -> list[dict[str, Any]] | None:
        """Build camelCase REST ``functionDeclarations`` dicts using public SDK APIs.

        ``google-genai==3.12.0`` dumps nested ``gt.FunctionDeclaration`` models via
        ``model_dump(exclude_none=True)`` without ``by_alias=True``, which leaks
        snake_case keys (``max_length``, ``max_items``, ``any_of``) on the wire.
        Serializing each validated declaration with ``by_alias=True`` and passing
        it via public ``HttpOptions(extra_body=...)`` guarantees canonical camelCase
        JSON for Gemini ``v1beta``.
        """
        if not tools:
            return None
        return [
            gt.FunctionDeclaration(
                name=t.name,
                description=t.description,
                parameters=sanitize_schema_for_gemini(t.parameters),
            ).model_dump(exclude_none=True, by_alias=True, mode="json")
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
            tool_decls = self.build_tool_declarations_payload(tools)
            http_options = (
                gt.HttpOptions(extra_body={"tools": [{"functionDeclarations": tool_decls}]})
                if tool_decls is not None
                else None
            )
            config = gt.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=temperature,
                automatic_continuation=False,
                http_options=http_options,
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
                                raw_sig = getattr(part, "thought_signature", None)
                                thought_sig = raw_sig if isinstance(raw_sig, bytes) else None
                                tc = CanonicalToolCall(
                                    id=canonical_id,
                                    name=fc_name,
                                    arguments=dict(args_raw),
                                    order=tc_index,
                                    completed=True,
                                    thought_signature=thought_sig,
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
