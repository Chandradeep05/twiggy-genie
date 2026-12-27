"""Phase 6.2 mocked unit tests for Gemini/Groq adapters, tool-call normalization & fallback."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.ai.gemini_provider import GeminiProvider
from app.ai.groq_provider import GroqProvider
from app.ai.provider import (
    AssistantDeltaEvent,
    CanonicalToolCall,
    FallbackAIProvider,
    ProviderCompleteEvent,
    ProviderError,
    ProviderErrorEvent,
    ProviderMessage,
    ToolCallCompleteEvent,
    ToolCallDeltaEvent,
    ToolCallStartEvent,
    ToolResultMessage,
    ToolSchema,
    UsageEvent,
    classify_provider_exception,
    validate_message_tool_pairing,
)
from app.config import Settings

SEARCH_TOOL = ToolSchema(
    name="search_restaurants",
    description="Search restaurants",
    parameters={
        "type": "object",
        "properties": {"city": {"type": "string"}, "max_price_paise": {"type": "integer"}},
        "required": ["city"],
    },
)


def _both_settings(**overrides) -> Settings:
    overrides.setdefault("ai_request_timeout_seconds", 5)
    return Settings(
        gemini_api_key="fake-gemini-key",
        gemini_model="gemini-helium",
        groq_api_key="fake-groq-key",
        groq_model="openai/gpt-oss-120b",
        **overrides,
    )


async def _aiter(items):
    for item in items:
        yield item


async def _collect(agen):
    return [ev async for ev in agen]


class _FakeGeminiClient:
    def __init__(self, chunks=None, exc=None):
        self._chunks = chunks or []
        self._exc = exc
        self.last_call = None
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content_stream=self._gen))

    async def _gen(self, **kwargs):
        self.last_call = kwargs
        if self._exc is not None:
            raise self._exc
        return _aiter(self._chunks)


class _FakeGroqClient:
    def __init__(self, chunks=None, exc=None):
        self._chunks = chunks or []
        self._exc = exc
        self.last_call = None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        self.last_call = kwargs
        if self._exc is not None:
            raise self._exc
        return _aiter(self._chunks)


class _StubProvider:
    def __init__(self, name, events):
        self.name = name
        self.model = f"{name}-model"
        self._events = events
        self.calls = 0

    def readiness(self):
        return "configured_unverified"

    async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
        self.calls += 1
        for ev in self._events:
            yield ev


def test_readiness_states():
    assert GeminiProvider(Settings(gemini_api_key=None, gemini_model=None)).readiness() == "not_configured"
    assert GroqProvider(Settings(groq_api_key=None, groq_model=None)).readiness() == "not_configured"
    assert GeminiProvider(Settings(gemini_api_key="CHANGE_ME", gemini_model="UNVERIFIED")).readiness() == "not_configured"
    assert GeminiProvider(_both_settings()).readiness() == "configured_unverified"
    assert GroqProvider(_both_settings()).readiness() == "configured_unverified"


def test_gemini_request_conversion_streaming_tools_and_usage():
    tc = CanonicalToolCall(id="tc_1_0", name="search_restaurants", arguments={"city": "Bengaluru"}, order=0)
    messages = [
        ProviderMessage(role="system", content="You are Twiggy Genie."),
        ProviderMessage(role="user", content="Find veg food"),
        ProviderMessage(role="tool_call", tool_calls=(tc,)),
        ProviderMessage(
            role="tool_result",
            tool_result=ToolResultMessage(tool_call_id="tc_1_0", name="search_restaurants", payload={"items": []}),
        ),
    ]
    sys_inst, contents = GeminiProvider.build_request_contents(messages)
    assert sys_inst == "You are Twiggy Genie."
    assert len(contents) == 3
    assert contents[1].role == "model" and contents[1].parts[0].function_call.name == "search_restaurants"
    assert contents[2].role == "user" and contents[2].parts[0].function_response.name == "search_restaurants"

    chunks = [
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    finish_reason=None,
                    content=SimpleNamespace(
                        parts=[SimpleNamespace(function_call=SimpleNamespace(name="search_restaurants", args={"city": "Delhi"}), text=None)]
                    ),
                )
            ],
            usage_metadata=None,
        ),
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    finish_reason="STOP",
                    content=SimpleNamespace(parts=[SimpleNamespace(function_call=None, text="Found options.")]),
                )
            ],
            usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=5, total_token_count=15),
        ),
    ]
    fake = _FakeGeminiClient(chunks=chunks)
    provider = GeminiProvider(_both_settings(), client=fake)
    events = asyncio.run(_collect(provider.stream_turn(messages, [SEARCH_TOOL], turn_seq=3)))

    assert any(isinstance(e, ToolCallStartEvent) and e.tool_call_id == "tc_3_0" for e in events)
    assert any(isinstance(e, ToolCallCompleteEvent) and e.tool_call.arguments == {"city": "Delhi"} for e in events)
    assert any(isinstance(e, AssistantDeltaEvent) and e.delta == "Found options." for e in events)
    assert any(isinstance(e, UsageEvent) and e.total_tokens == 15 for e in events)
    assert isinstance(events[-1], ProviderCompleteEvent) and events[-1].finish_reason == "STOP"


def test_gemini_protocol_and_sdk_error_normalization():
    bad_fc_chunks = [
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    finish_reason=None,
                    content=SimpleNamespace(parts=[SimpleNamespace(function_call=SimpleNamespace(name=None, args={}), text=None)]),
                )
            ],
            usage_metadata=None,
        )
    ]
    p1 = GeminiProvider(_both_settings(), client=_FakeGeminiClient(chunks=bad_fc_chunks))
    evs1 = asyncio.run(_collect(p1.stream_turn([ProviderMessage(role="user", content="hi")], [SEARCH_TOOL])))
    assert isinstance(evs1[-1], ProviderErrorEvent) and evs1[-1].code == "PROVIDER_PROTOCOL_ERROR"

    class _StatusErr(Exception):
        def __init__(self, code):
            self.status_code = code

    for code, expected in ((401, "PROVIDER_INVALID_CREDENTIALS"), (404, "PROVIDER_MODEL_UNAVAILABLE"), (429, "PROVIDER_RATE_LIMITED"), (503, "PROVIDER_UNAVAILABLE")):
        p = GeminiProvider(_both_settings(), client=_FakeGeminiClient(exc=_StatusErr(code)))
        evs = asyncio.run(_collect(p.stream_turn([ProviderMessage(role="user", content="hi")], [])))
        assert isinstance(evs[-1], ProviderErrorEvent) and evs[-1].code == expected

    pt = GeminiProvider(_both_settings(), client=_FakeGeminiClient(exc=TimeoutError()))
    evst = asyncio.run(_collect(pt.stream_turn([ProviderMessage(role="user", content="hi")], [])))
    assert isinstance(evst[-1], ProviderErrorEvent) and evst[-1].code == "PROVIDER_TIMEOUT"


def test_groq_incremental_tool_call_assembly_and_ordering():
    chunks = [
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason=None,
                    delta=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(index=0, id="call_a", function=SimpleNamespace(name="search_restaurants", arguments='{"city":')),
                            SimpleNamespace(index=1, id="call_b", function=SimpleNamespace(name="view_cart", arguments="{}")),
                        ],
                    ),
                )
            ],
            usage=None,
        ),
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="tool_calls",
                    delta=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(index=0, id=None, function=SimpleNamespace(name=None, arguments='"Pune"}')),
                        ],
                    ),
                )
            ],
            usage=SimpleNamespace(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        ),
    ]
    provider = GroqProvider(_both_settings(), client=_FakeGroqClient(chunks=chunks))
    events = asyncio.run(_collect(provider.stream_turn([ProviderMessage(role="user", content="go")], [SEARCH_TOOL], turn_seq=2)))

    completes = [e for e in events if isinstance(e, ToolCallCompleteEvent)]
    assert len(completes) == 2
    assert completes[0].tool_call.id == "tc_2_0" and completes[0].tool_call.arguments == {"city": "Pune"}
    assert completes[1].tool_call.id == "tc_2_1" and completes[1].tool_call.name == "view_cart"
    assert any(isinstance(e, ToolCallDeltaEvent) for e in events)
    assert any(isinstance(e, UsageEvent) and e.total_tokens == 30 for e in events)
    assert isinstance(events[-1], ProviderCompleteEvent)


def test_groq_malformed_json_and_duplicate_provider_id_rejected():
    bad_json_chunks = [
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="tool_calls",
                    delta=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(index=0, id="c1", function=SimpleNamespace(name="search_restaurants", arguments="{bad")),
                        ],
                    ),
                )
            ],
            usage=None,
        )
    ]
    p1 = GroqProvider(_both_settings(), client=_FakeGroqClient(chunks=bad_json_chunks))
    evs1 = asyncio.run(_collect(p1.stream_turn([ProviderMessage(role="user", content="hi")], [SEARCH_TOOL])))
    assert not any(isinstance(e, ToolCallCompleteEvent) for e in evs1)
    assert isinstance(evs1[-1], ProviderErrorEvent) and evs1[-1].code == "PROVIDER_PROTOCOL_ERROR"

    dup_id_chunks = [
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason=None,
                    delta=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(index=0, id="same", function=SimpleNamespace(name="a", arguments="{}")),
                            SimpleNamespace(index=1, id="same", function=SimpleNamespace(name="b", arguments="{}")),
                        ],
                    ),
                )
            ],
            usage=None,
        )
    ]
    p2 = GroqProvider(_both_settings(), client=_FakeGroqClient(chunks=dup_id_chunks))
    evs2 = asyncio.run(_collect(p2.stream_turn([ProviderMessage(role="user", content="hi")], [])))
    assert isinstance(evs2[-1], ProviderErrorEvent) and evs2[-1].code == "PROVIDER_PROTOCOL_ERROR"


def test_canonical_tool_pairing_validation():
    # Unmatched tool_result
    with pytest.raises(ProviderError) as exc1:
        validate_message_tool_pairing(
            [
                ProviderMessage(
                    role="tool_result",
                    tool_result=ToolResultMessage(tool_call_id="tc_missing", name="view_cart", payload={}),
                )
            ]
        )
    assert exc1.value.code == "PROVIDER_PROTOCOL_ERROR"

    # Duplicate canonical tool_call_id
    tc = CanonicalToolCall(id="tc_1_0", name="view_cart", arguments={}, order=0)
    with pytest.raises(ProviderError) as exc2:
        validate_message_tool_pairing([ProviderMessage(role="tool_call", tool_calls=(tc, tc))])
    assert exc2.value.code == "PROVIDER_PROTOCOL_ERROR"


def test_fallback_policy_matrix():
    # 1. Pre-output primary failure -> fallback succeeds
    p1 = _StubProvider("gemini", [ProviderErrorEvent("gemini", "PROVIDER_TIMEOUT", "timeout", True)])
    f1 = _StubProvider("groq", [AssistantDeltaEvent("groq", "Hello"), ProviderCompleteEvent("groq", "m")])
    evs1 = asyncio.run(_collect(FallbackAIProvider(p1, f1).stream_turn([], [])))
    assert f1.calls == 1
    assert [e.delta for e in evs1 if isinstance(e, AssistantDeltaEvent)] == ["Hello"]

    # 2. Pre-output primary & fallback both fail
    f2 = _StubProvider("groq", [ProviderErrorEvent("groq", "PROVIDER_RATE_LIMITED", "429", True)])
    evs2 = asyncio.run(_collect(FallbackAIProvider(p1, f2).stream_turn([], [])))
    assert isinstance(evs2[-1], ProviderErrorEvent) and evs2[-1].code == "PROVIDER_RATE_LIMITED"

    # 3. Partial assistant text then fail -> NO fallback, PROVIDER_STREAM_INTERRUPTED
    p3 = _StubProvider(
        "gemini",
        [
            AssistantDeltaEvent("gemini", "Part 1 "),
            ProviderErrorEvent("gemini", "PROVIDER_UNAVAILABLE", "boom", True),
        ],
    )
    f3 = _StubProvider("groq", [AssistantDeltaEvent("groq", "Should not run")])
    evs3 = asyncio.run(_collect(FallbackAIProvider(p3, f3).stream_turn([], [])))
    assert f3.calls == 0
    assert isinstance(evs3[-1], ProviderErrorEvent) and evs3[-1].code == "PROVIDER_STREAM_INTERRUPTED"
    assert [e.delta for e in evs3 if isinstance(e, AssistantDeltaEvent)] == ["Part 1 "]

    # 4. Partial tool call then fail -> NO fallback
    p4 = _StubProvider(
        "gemini",
        [
            ToolCallStartEvent("gemini", "tc_1_0", "add_to_cart", 0),
            ProviderErrorEvent("gemini", "PROVIDER_TIMEOUT", "timeout", True),
        ],
    )
    f4 = _StubProvider("groq", [AssistantDeltaEvent("groq", "nope")])
    evs4 = asyncio.run(_collect(FallbackAIProvider(p4, f4).stream_turn([], [])))
    assert f4.calls == 0
    assert not any(isinstance(e, ToolCallCompleteEvent) for e in evs4)
    assert isinstance(evs4[-1], ProviderErrorEvent)

    # 5. Completed tool call then fail -> NO fallback
    tc = CanonicalToolCall(id="tc_1_0", name="add_to_cart", arguments={"dish_id": "D1"}, order=0)
    p5 = _StubProvider(
        "gemini",
        [
            ToolCallCompleteEvent("gemini", tc),
            ProviderErrorEvent("gemini", "PROVIDER_TIMEOUT", "timeout", True),
        ],
    )
    f5 = _StubProvider("groq", [AssistantDeltaEvent("groq", "nope")])
    evs5 = asyncio.run(_collect(FallbackAIProvider(p5, f5).stream_turn([], [])))
    assert f5.calls == 0
    assert isinstance(evs5[-1], ProviderErrorEvent)


def test_unconfigured_provider_and_secret_safe_error():
    unconf_g = GeminiProvider(Settings(gemini_api_key=None, gemini_model=None))
    evs = asyncio.run(_collect(unconf_g.stream_turn([ProviderMessage(role="user", content="hi")], [])))
    assert isinstance(evs[-1], ProviderErrorEvent) and evs[-1].code == "PROVIDER_UNCONFIGURED"

    err = classify_provider_exception("groq", RuntimeError("secret-token-should-not-leak"))
    assert "secret-token-should-not-leak" not in err.message


def test_groq_missing_provider_id_rejected():
    missing_id_chunks = [
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="tool_calls",
                    delta=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(index=0, id=None, function=SimpleNamespace(name="view_cart", arguments="{}")),
                        ],
                    ),
                )
            ],
            usage=None,
        )
    ]
    p = GroqProvider(_both_settings(), client=_FakeGroqClient(chunks=missing_id_chunks))
    evs = asyncio.run(_collect(p.stream_turn([ProviderMessage(role="user", content="cart")], [])))
    assert not any(isinstance(e, ToolCallCompleteEvent) for e in evs)
    assert isinstance(evs[-1], ProviderErrorEvent) and evs[-1].code == "PROVIDER_PROTOCOL_ERROR"


def test_empty_streaming_responses_complete_cleanly():
    pg = GeminiProvider(_both_settings(), client=_FakeGeminiClient(chunks=[]))
    eg = asyncio.run(_collect(pg.stream_turn([ProviderMessage(role="user", content="hi")], [])))
    assert len(eg) == 1 and isinstance(eg[0], ProviderCompleteEvent)

    pq = GroqProvider(_both_settings(), client=_FakeGroqClient(chunks=[]))
    eq = asyncio.run(_collect(pq.stream_turn([ProviderMessage(role="user", content="hi")], [])))
    assert len(eq) == 1 and isinstance(eq[0], ProviderCompleteEvent)


def test_fallback_emits_partial_output_then_fails():
    primary = _StubProvider("gemini", [ProviderErrorEvent("gemini", "PROVIDER_TIMEOUT", "timeout", True)])
    fallback = _StubProvider(
        "groq",
        [
            AssistantDeltaEvent("groq", "Partial "),
            ProviderErrorEvent("groq", "PROVIDER_UNAVAILABLE", "down", True),
        ],
    )
    evs = asyncio.run(_collect(FallbackAIProvider(primary, fallback).stream_turn([], [])))
    assert primary.calls == 1 and fallback.calls == 1
    assert [e.delta for e in evs if isinstance(e, AssistantDeltaEvent)] == ["Partial "]
    assert isinstance(evs[-1], ProviderErrorEvent)
    assert evs[-1].code == "PROVIDER_STREAM_INTERRUPTED"
    assert evs[-1].retryable is True


def test_groq_error_normalization():
    class _StatusErr(Exception):
        def __init__(self, code):
            self.status_code = code

    expected_map = (
        (401, "PROVIDER_INVALID_CREDENTIALS", False),
        (404, "PROVIDER_MODEL_UNAVAILABLE", False),
        (429, "PROVIDER_RATE_LIMITED", True),
        (503, "PROVIDER_UNAVAILABLE", True),
    )
    for status_code, exp_code, exp_retry in expected_map:
        p = GroqProvider(_both_settings(), client=_FakeGroqClient(exc=_StatusErr(status_code)))
        evs = asyncio.run(_collect(p.stream_turn([ProviderMessage(role="user", content="hi")], [])))
        assert isinstance(evs[-1], ProviderErrorEvent)
        assert evs[-1].code == exp_code
        assert evs[-1].retryable is exp_retry

    pt = GroqProvider(_both_settings(), client=_FakeGroqClient(exc=TimeoutError()))
    evst = asyncio.run(_collect(pt.stream_turn([ProviderMessage(role="user", content="hi")], [])))
    assert isinstance(evst[-1], ProviderErrorEvent)
    assert evst[-1].code == "PROVIDER_TIMEOUT"
    assert evst[-1].retryable is True


def test_gemini_groups_consecutive_tool_results_without_merging_user_messages():
    tc0 = CanonicalToolCall(id="tc_1_0", name="search_restaurants", arguments={"city": "Delhi"}, order=0)
    tc1 = CanonicalToolCall(id="tc_1_1", name="view_cart", arguments={}, order=1)
    tc2 = CanonicalToolCall(id="tc_1_2", name="get_menu", arguments={"restaurant_id": "R001"}, order=2)
    messages = [
        ProviderMessage(role="user", content="First turn"),
        ProviderMessage(role="tool_call", tool_calls=(tc0, tc1, tc2)),
        ProviderMessage(
            role="tool_result",
            tool_result=ToolResultMessage(tool_call_id="tc_1_0", name="search_restaurants", payload={"n": 1}),
        ),
        ProviderMessage(
            role="tool_result",
            tool_result=ToolResultMessage(tool_call_id="tc_1_1", name="view_cart", payload={"n": 2}),
        ),
        ProviderMessage(
            role="tool_result",
            tool_result=ToolResultMessage(tool_call_id="tc_1_2", name="get_menu", payload={"n": 3}),
        ),
        ProviderMessage(role="user", content="Follow-up user message"),
    ]
    _, contents = GeminiProvider.build_request_contents(messages)
    # Expected: [user("First turn"), model(3 function_calls), user(3 grouped function_responses), user("Follow-up")]
    assert len(contents) == 4
    assert contents[2].role == "user"
    assert len(contents[2].parts) == 3
    assert [p.function_response.name for p in contents[2].parts] == [
        "search_restaurants",
        "view_cart",
        "get_menu",
    ]
    assert [p.function_response.response["result"] for p in contents[2].parts] == [
        {"n": 1},
        {"n": 2},
        {"n": 3},
    ]
    assert contents[3].role == "user" and contents[3].parts[0].text == "Follow-up user message"


# ---------------------------------------------------------------------------
# WP-D2-R5 tests: v1beta endpoint, serialized wire JSON, HTTP 400 & fallback
# ---------------------------------------------------------------------------


def test_gemini_v1beta_endpoint_and_serialized_tool_schemas_via_mock_transport():
    import json

    import httpx
    from google import genai
    from google.genai import types as gt

    from app.ai.gemini_provider import GEMINI_API_VERSION, sanitize_schema_for_gemini
    from app.ai.tool_registry import GENIE_TOOL_SCHEMAS

    assert GEMINI_API_VERSION == "v1beta"

    captured: dict = {}

    async def _handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        sse = (
            'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"OK"}]},'
            '"finishReason":"STOP"}]}\n\n'
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse.encode("utf-8"),
        )

    async def _run():
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        try:
            sdk_client = genai.Client(
                api_key="DUMMY_NOT_USED",
                http_options=gt.HttpOptions(
                    api_version=GEMINI_API_VERSION,
                    httpx_async_client=http_client,
                ),
            )
            provider = GeminiProvider(_both_settings(), client=sdk_client)
            events = await _collect(
                provider.stream_turn(
                    [
                        ProviderMessage(role="system", content="You are Genie."),
                        ProviderMessage(role="user", content="Find veg food"),
                    ],
                    GENIE_TOOL_SCHEMAS,
                )
            )
            return events
        finally:
            await http_client.aclose()

    events = asyncio.run(_run())
    assert isinstance(events[-1], ProviderCompleteEvent)
    assert captured["method"] == "POST"
    assert (
        captured["url"]
        == "https://generativelanguage.googleapis.com/v1beta/models/gemini-helium:streamGenerateContent?alt=sse"
    )
    assert "systemInstruction" in captured["body"]
    decls = captured["body"]["tools"][0]["functionDeclarations"]
    assert len(decls) == 7
    assert [d["name"] for d in decls] == [t.name for t in GENIE_TOOL_SCHEMAS]

    # Inspect actual serialized wire JSON for forbidden snake_case/unsupported fields
    wire_tools_str = json.dumps(decls)
    for forbidden in (
        '"any_of"',
        '"anyOf"',
        '"additional_properties"',
        '"additionalProperties"',
        '"max_length"',
        '"min_length"',
        '"max_items"',
        '"min_items"',
        '"NULL"',
        '"null"',
        '"$defs"',
        '"$ref"',
    ):
        assert forbidden not in wire_tools_str, f"Unsupported schema key/value found: {forbidden}"

    by_name = {d["name"]: d for d in decls}
    assert by_name["search_restaurants"]["parameters"]["properties"]["city"]["nullable"] is True
    assert by_name["search_restaurants"]["parameters"]["properties"]["city"]["maxLength"] == 100
    assert by_name["get_menu"]["parameters"]["required"] == ["restaurant_id"]
    assert by_name["add_to_cart"]["parameters"]["required"] == ["dish_id", "quantity"]
    assert by_name["cancel_order"]["parameters"]["required"] == ["order_id"]
    assert by_name["view_cart"]["parameters"] == {"type": "OBJECT"}
    assert "dish name" in by_name["search_restaurants"]["parameters"]["properties"]["dish_query"]["description"].lower()

    # Nested object + $defs/$ref + description + numeric bounds preserved
    nested_raw = {
        "$defs": {
            "PriceFilter": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "min_val": {"type": "integer", "minimum": 0},
                    "label": {"anyOf": [{"type": "string", "minLength": 1}, {"type": "null"}]},
                },
                "required": ["min_val"],
            }
        },
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "filter": {"$ref": "#/$defs/PriceFilter"},
            "tags": {"type": "array", "maxItems": 5, "items": {"type": "string"}},
        },
    }
    sanitized = sanitize_schema_for_gemini(nested_raw)
    assert sanitized["properties"]["filter"]["type"] == "OBJECT"
    assert sanitized["properties"]["filter"]["required"] == ["min_val"]
    assert sanitized["properties"]["filter"]["properties"]["label"]["nullable"] is True
    assert sanitized["properties"]["filter"]["properties"]["label"]["minLength"] == 1
    assert sanitized["properties"]["tags"]["maxItems"] == 5
    assert "additionalProperties" not in sanitized


def test_gemini_default_client_uses_v1beta_and_explicit_single_attempt_retry():
    from google.genai import types as gt

    provider = GeminiProvider(_both_settings())
    client = provider._get_client()
    http_opts = client._api_client._http_options
    assert http_opts.api_version == "v1beta"
    assert http_opts.retry_options == gt.HttpRetryOptions(attempts=1)
    assert client._api_client._async_retry.stop.max_attempt_number == 1
    assert provider.model == "gemini-helium"
    assert provider.timeout_seconds == 5


def test_gemini_sdk_503_makes_single_wire_request_without_hidden_retries():
    import httpx
    from google import genai
    from google.genai import types as gt

    wire_calls = 0

    async def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(
            503,
            json={"error": {"code": 503, "message": "Service unavailable", "status": "UNAVAILABLE"}},
        )

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as async_http:
            base_opts = GeminiProvider.build_client_http_options()
            client = genai.Client(
                api_key="AIzaSyFakeKeyForMockTransportOnly123456",
                http_options=gt.HttpOptions(
                    api_version=base_opts.api_version,
                    retry_options=base_opts.retry_options,
                    httpx_async_client=async_http,
                ),
            )
            provider = GeminiProvider(_both_settings(), client=client)
            fb = _StubProvider(
                "groq",
                [AssistantDeltaEvent("groq", "recovered"), ProviderCompleteEvent("groq", "groq-model")],
            )
            recorded = []
            events = await _collect(
                FallbackAIProvider(provider, fb, on_telemetry=recorded.append).stream_turn(
                    [ProviderMessage(role="user", content="hi")], [SEARCH_TOOL], turn_seq=1
                )
            )
            return events, recorded, fb.calls

    events, recorded, fb_calls = asyncio.run(_run())
    assert wire_calls == 1
    assert fb_calls == 1
    assert any(isinstance(e, AssistantDeltaEvent) and e.delta == "recovered" for e in events)
    assert len(recorded) == 2
    assert recorded[0].outcome == "fallback_triggered"
    assert recorded[0].error_code == "PROVIDER_UNAVAILABLE"
    assert recorded[0].http_status == 503
    assert recorded[0].failure_phase == "before_first_chunk"
    assert recorded[0].chunks_received == 0
    assert recorded[0].first_chunk_ms is None
    assert recorded[0].timeout_seconds == 5


def test_http_400_classification_sanitization_and_no_fallback():
    import httpx

    class _Gemini400Error(Exception):
        def __init__(self, code, status, message):
            super().__init__(message)
            self.code = code
            self.status = status
            self.message = message

    long_secret = (
        "Unknown name 'bad_field' with key=AIzaSyDummyKey1234567890123456789012345 "
        "and Bearer secret_tok_abc123 " + ("x" * 260)
    )
    err400 = _Gemini400Error(400, "INVALID_ARGUMENT", long_secret)
    pe = classify_provider_exception("gemini", err400)
    assert pe.code == "PROVIDER_PROTOCOL_ERROR"
    assert pe.retryable is False
    assert pe.http_status == 400
    assert "INVALID_ARGUMENT" in pe.message
    assert "AIzaSyDummyKey" not in pe.message
    assert "secret_tok_abc123" not in pe.message
    assert len(pe.message) < 260

    # HTTP 400 MUST NOT trigger Groq fallback
    p400 = _StubProvider(
        "gemini",
        [ProviderErrorEvent("gemini", pe.code, pe.message, pe.retryable, pe.http_status)],
    )
    fb = _StubProvider("groq", [AssistantDeltaEvent("groq", "should not run")])
    evs = asyncio.run(_collect(FallbackAIProvider(p400, fb).stream_turn([], [])))
    assert fb.calls == 0
    assert isinstance(evs[-1], ProviderErrorEvent)
    assert evs[-1].code == "PROVIDER_PROTOCOL_ERROR"
    assert evs[-1].retryable is False
    assert evs[-1].http_status == 400

    # 429, 500, 503, connection failure, timeout remain retryable / properly classified
    class _StatusErr(Exception):
        def __init__(self, code):
            self.status_code = code

    for exc, exp_code, exp_retry in (
        (_StatusErr(429), "PROVIDER_RATE_LIMITED", True),
        (_StatusErr(500), "PROVIDER_UNAVAILABLE", True),
        (_StatusErr(503), "PROVIDER_UNAVAILABLE", True),
        (httpx.ConnectError("connection refused"), "PROVIDER_UNAVAILABLE", True),
        (TimeoutError(), "PROVIDER_TIMEOUT", True),
    ):
        res = classify_provider_exception("gemini", exc)
        assert res.code == exp_code
        assert res.retryable is exp_retry


def test_gemini_thought_signature_roundtrip_and_cross_model_sentinel():
    # Signed tool call echoes exact thought_signature bytes
    real_sig = b"\x01\x02\x03signed-bytes"
    signed_tc = CanonicalToolCall(
        id="tc_1_0",
        name="search_restaurants",
        arguments={"city": "Bengaluru"},
        order=0,
        thought_signature=real_sig,
    )
    _, contents_signed = GeminiProvider.build_request_contents(
        [
            ProviderMessage(role="user", content="hi"),
            ProviderMessage(role="tool_call", tool_calls=(signed_tc,)),
            ProviderMessage(
                role="tool_result",
                tool_result=ToolResultMessage("tc_1_0", "search_restaurants", {"items": []}),
            ),
        ]
    )
    assert contents_signed[1].parts[0].thought_signature == real_sig

    # Unsigned historical/cross-model tool call attaches documented sentinel on first part only
    unsigned_0 = CanonicalToolCall(id="tc_1_0", name="search_restaurants", arguments={}, order=0)
    unsigned_1 = CanonicalToolCall(id="tc_1_1", name="view_cart", arguments={}, order=1)
    _, contents_unsigned = GeminiProvider.build_request_contents(
        [
            ProviderMessage(role="user", content="hi"),
            ProviderMessage(role="tool_call", tool_calls=(unsigned_0, unsigned_1)),
            ProviderMessage(
                role="tool_result",
                tool_result=ToolResultMessage("tc_1_0", "search_restaurants", {"items": []}),
            ),
            ProviderMessage(
                role="tool_result",
                tool_result=ToolResultMessage("tc_1_1", "view_cart", {"items": []}),
            ),
        ]
    )
    assert contents_unsigned[1].parts[0].thought_signature == b"skip_thought_signature_validator"
    assert contents_unsigned[1].parts[1].thought_signature is None

    # Incoming chunk preserves part.thought_signature onto CanonicalToolCall
    chunks = [
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    finish_reason="STOP",
                    content=SimpleNamespace(
                        parts=[
                            SimpleNamespace(
                                function_call=SimpleNamespace(name="view_cart", args={}),
                                thought_signature=real_sig,
                                text=None,
                            )
                        ]
                    ),
                )
            ],
            usage_metadata=None,
        )
    ]
    provider = GeminiProvider(_both_settings(), client=_FakeGeminiClient(chunks=chunks))
    evs = asyncio.run(_collect(provider.stream_turn([ProviderMessage(role="user", content="cart")], [])))
    tcs = [e.tool_call for e in evs if isinstance(e, ToolCallCompleteEvent)]
    assert len(tcs) == 1 and tcs[0].thought_signature == real_sig


def test_timing_observability_timeout_before_first_chunk_and_fallback():
    from dataclasses import asdict

    from app.ai.provider import ProviderAttemptTelemetry

    class _SlowBeforeFirstChunkClient:
        def __init__(self):
            self.aio = SimpleNamespace(models=SimpleNamespace(generate_content_stream=self._gen))

        async def _gen(self, **kwargs):
            async def _hang():
                await asyncio.sleep(2.0)
                yield SimpleNamespace(candidates=[], usage_metadata=None)  # pragma: no cover

            return _hang()

    settings = _both_settings(ai_request_timeout_seconds=1)
    gemini = GeminiProvider(settings, client=_SlowBeforeFirstChunkClient())
    groq = _StubProvider(
        "groq",
        [
            AssistantDeltaEvent("groq", "hello "),
            AssistantDeltaEvent("groq", "world"),
            ProviderCompleteEvent("groq", "groq-model"),
        ],
    )
    groq.timeout_seconds = settings.ai_request_timeout_seconds
    recorded: list[ProviderAttemptTelemetry] = []
    wrapped = FallbackAIProvider(gemini, groq, on_telemetry=recorded.append)

    msgs = [
        ProviderMessage(role="system", content="SECRET_SYSTEM_PROMPT_DO_NOT_LOG"),
        ProviderMessage(role="user", content="SECRET_USER_PROMPT_ADDRESS_123_MAIN_ST"),
    ]
    events = asyncio.run(_collect(wrapped.stream_turn(msgs, [SEARCH_TOOL], turn_seq=1)))

    assert groq.calls == 1
    assert isinstance(events[-1], ProviderCompleteEvent) and events[-1].provider == "groq"
    assert len(recorded) == 2

    t_primary, t_fallback = recorded
    assert t_primary.outcome == "fallback_triggered"
    assert t_primary.error_code == "PROVIDER_TIMEOUT"
    assert t_primary.failure_phase == "before_first_chunk"
    assert t_primary.first_chunk_ms is None
    assert t_primary.chunks_received == 0
    assert t_primary.timeout_seconds == 1
    assert t_primary.latency_ms >= 900
    assert t_primary.fallback_activated is True

    assert t_fallback.outcome == "completed"
    assert t_fallback.failure_phase is None
    assert t_fallback.chunks_received == 2
    assert t_fallback.first_chunk_ms is not None
    assert 0 <= t_fallback.first_chunk_ms <= t_fallback.latency_ms
    assert t_fallback.timeout_seconds == 1

    # Verify telemetry contains zero secrets, prompts, bodies, or thought signatures
    serialized = repr([asdict(t) for t in recorded])
    for forbidden in (
        "fake-gemini-key",
        "fake-groq-key",
        "SECRET_SYSTEM_PROMPT",
        "SECRET_USER_PROMPT",
        "hello world",
        "skip_thought_signature",
        "Bearer",
    ):
        assert forbidden not in serialized


def test_timing_observability_failure_after_chunk_blocks_fallback():
    from app.ai.provider import ProviderAttemptTelemetry

    # Case 1: Text chunk arrives, then stream times out -> no fallback, PROVIDER_STREAM_INTERRUPTED
    class _FailAfterTextChunkClient:
        def __init__(self):
            self.aio = SimpleNamespace(models=SimpleNamespace(generate_content_stream=self._gen))

        async def _gen(self, **kwargs):
            async def _stream():
                yield SimpleNamespace(
                    candidates=[
                        SimpleNamespace(
                            finish_reason=None,
                            content=SimpleNamespace(
                                parts=[SimpleNamespace(function_call=None, text="Partial answer")]
                            ),
                        )
                    ],
                    usage_metadata=None,
                )
                await asyncio.sleep(2.0)

            return _stream()

    settings = _both_settings(ai_request_timeout_seconds=1)
    p_text = GeminiProvider(settings, client=_FailAfterTextChunkClient())
    fb = _StubProvider("groq", [AssistantDeltaEvent("groq", "should never execute")])
    recorded_text: list[ProviderAttemptTelemetry] = []
    evs_text = asyncio.run(
        _collect(
            FallbackAIProvider(p_text, fb, on_telemetry=recorded_text.append).stream_turn(
                [ProviderMessage(role="user", content="hi")], []
            )
        )
    )
    assert fb.calls == 0
    assert isinstance(evs_text[-1], ProviderErrorEvent)
    assert evs_text[-1].code == "PROVIDER_STREAM_INTERRUPTED"
    assert len(recorded_text) == 1
    assert recorded_text[0].outcome == "stream_interrupted"
    assert recorded_text[0].failure_phase == "after_stream_started"
    assert recorded_text[0].chunks_received == 1
    assert recorded_text[0].first_chunk_ms is not None
    assert recorded_text[0].first_chunk_ms <= recorded_text[0].latency_ms
    assert recorded_text[0].timeout_seconds == 1

    # Case 2: Tool call chunk arrives (with thought_signature), then stream fails -> no fallback
    class _FailAfterToolChunkClient:
        def __init__(self):
            self.aio = SimpleNamespace(models=SimpleNamespace(generate_content_stream=self._gen))

        async def _gen(self, **kwargs):
            async def _stream():
                yield SimpleNamespace(
                    candidates=[
                        SimpleNamespace(
                            finish_reason=None,
                            content=SimpleNamespace(
                                parts=[
                                    SimpleNamespace(
                                        function_call=SimpleNamespace(
                                            name="search_restaurants", args={"city": "Mumbai"}
                                        ),
                                        thought_signature=b"SECRET_SIG_BYTES",
                                        text=None,
                                    )
                                ]
                            ),
                        )
                    ],
                    usage_metadata=None,
                )
                raise RuntimeError("mid-stream disconnect")

            return _stream()

    p_tool = GeminiProvider(_both_settings(), client=_FailAfterToolChunkClient())
    recorded_tool: list[ProviderAttemptTelemetry] = []
    evs_tool = asyncio.run(
        _collect(
            FallbackAIProvider(p_tool, fb, on_telemetry=recorded_tool.append).stream_turn(
                [ProviderMessage(role="user", content="hi")], [SEARCH_TOOL]
            )
        )
    )
    assert fb.calls == 0
    assert isinstance(evs_tool[-1], ProviderErrorEvent)
    assert evs_tool[-1].code == "PROVIDER_UNAVAILABLE"
    assert len(recorded_tool) == 1
    assert recorded_tool[0].outcome == "error"
    assert recorded_tool[0].failure_phase == "after_stream_started"
    assert recorded_tool[0].chunks_received == 1
    assert recorded_tool[0].first_chunk_ms is not None
    assert recorded_tool[0].timeout_seconds == 5
    assert "SECRET_SIG_BYTES" not in repr(recorded_tool[0])
