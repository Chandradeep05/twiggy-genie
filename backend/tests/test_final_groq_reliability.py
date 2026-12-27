"""Focused regression tests for Groq reliability, tool-calling continuity, and safety gates."""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

from app.ai.groq_provider import GroqProvider
from app.ai.provider import (
    FallbackAIProvider,
    ProviderAttemptTelemetry,
    ProviderErrorEvent,
    ProviderMessage,
    ToolSchema,
)
from app.ai.tool_registry import execute_genie_tool
from app.config import Settings
from app.services.conversation_service import decode_tool_result_payload
from app.services.genie_orchestrator import GenieOrchestrator


def _groq_settings(**overrides) -> Settings:
    overrides.setdefault("ai_request_timeout_seconds", 5)
    overrides.setdefault("ai_max_tool_iterations", 6)
    return Settings(
        _env_file=None,
        gemini_api_key="fake-gemini",
        gemini_model="gemini-helium",
        groq_api_key="fake-groq",
        groq_model="openai/gpt-oss-120b",
        **overrides,
    )


def _chunk(
    *,
    text: str | None = None,
    tool_calls: list | None = None,
    finish_reason: str | None = None,
    usage: object | None = None,
):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                delta=SimpleNamespace(content=text, tool_calls=tool_calls),
            )
        ],
        usage=usage,
    )


async def _aiter(items):
    for item in items:
        yield item


class _ScriptedGroqClient:
    """Mock AsyncGroq returning scripted async chunk generators per call."""

    def __init__(self, call_handlers):
        self._handlers = list(call_handlers)
        self.recorded_kwargs: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs):
        idx = len(self.recorded_kwargs)
        self.recorded_kwargs.append(kwargs)
        handler = self._handlers[idx]
        return await handler(kwargs)


class _InMemoryOrchestrator(GenieOrchestrator):
    """Minimal lease/persistence harness exercising real GroqProvider + tool dispatch."""

    def __init__(self, *, provider, settings, tool_impl):
        super().__init__(
            provider=provider,
            session_factory_provider=lambda: (lambda: None),
            settings=settings,
        )
        self._tool_impl = tool_impl
        self.saved_rows: list[dict] = []
        self.released = False

    def _acquire(self, conversation_id, user_id, turn_id, content, client_turn_id):
        return SimpleNamespace(
            status="acquired",
            turn_id=turn_id,
            user_message=SimpleNamespace(id=uuid.uuid4(), seq=1),
            replay_assistant_message=None,
        )

    def _load_context(self, conversation_id, user_id, content=""):
        return [
            ProviderMessage(role="system", content="INR rules"),
            ProviderMessage(role="user", content=content),
        ]

    def _renew(self, conversation_id, turn_id):
        return True

    def _append_msg(self, conversation_id, turn_id, **kwargs):
        self.saved_rows.append(dict(kwargs))
        return SimpleNamespace(id=uuid.uuid4())

    def _release(self, conversation_id, turn_id):
        self.released = True
        return True

    def _run_tool_sync(self, **kwargs):
        return self._tool_impl(**kwargs)


def test_groq_turn2_timeout_before_first_chunk_releases_lease_without_partial_assistant():
    async def _turn1(_kwargs):
        return _aiter(
            [
                _chunk(
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id="call_search_1",
                            function=SimpleNamespace(
                                name="search_restaurants",
                                arguments='{"city":"Hyderabad","dish_query":"chicken biryani"}',
                            ),
                        )
                    ],
                    finish_reason="tool_calls",
                )
            ]
        )

    async def _turn2_hang(_kwargs):
        await asyncio.sleep(2.0)
        return _aiter([])  # pragma: no cover

    settings = _groq_settings(ai_request_timeout_seconds=1)
    client = _ScriptedGroqClient([_turn1, _turn2_hang])
    groq = GroqProvider(settings, client=client)
    telemetry: list[ProviderAttemptTelemetry] = []
    wrapped = FallbackAIProvider(groq, None, on_telemetry=telemetry.append)

    def _tool_exec(*, tool_call, **kwargs):
        from app.ai.tool_registry import ToolExecutionResult

        return ToolExecutionResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            payload={"items": [{"id": "R1"}]},
            is_error=False,
        )

    orch = _InMemoryOrchestrator(provider=wrapped, settings=settings, tool_impl=_tool_exec)
    out = asyncio.run(
        orch.run_turn(
            conversation_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            content="chicken biryani for two",
            client_turn_id="turn-t2-timeout",
        )
    )

    assert out.status == "error"
    assert out.error_code == "PROVIDER_TIMEOUT"
    assert orch.released is True
    assert not any(r["role"] == "assistant" for r in orch.saved_rows)
    assert len(telemetry) == 2
    assert telemetry[0].outcome == "completed" and telemetry[0].turn_seq == 1
    assert telemetry[1].outcome == "error"
    assert telemetry[1].turn_seq == 2
    assert telemetry[1].error_code == "PROVIDER_TIMEOUT"
    assert telemetry[1].failure_phase == "before_first_chunk"
    assert telemetry[1].first_chunk_ms is None
    assert telemetry[1].chunks_received == 0


def test_groq_mid_stream_disconnect_emits_interrupted_and_never_falls_back():
    async def _partial_then_fail(_kwargs):
        async def _gen():
            yield _chunk(text="Here are options: ")
            raise RuntimeError("socket reset")

        return _gen()

    settings = _groq_settings(ai_request_timeout_seconds=2)
    groq = GroqProvider(settings, client=_ScriptedGroqClient([_partial_then_fail]))
    fallback_called = False

    class _NoCallFallback:
        name = "gemini"
        model = "gemini-helium"

        def readiness(self):
            return "configured_unverified"

        async def stream_turn(self, *args, **kwargs):
            nonlocal fallback_called
            fallback_called = True
            yield  # pragma: no cover

    telemetry: list[ProviderAttemptTelemetry] = []
    wrapped = FallbackAIProvider(groq, _NoCallFallback(), on_telemetry=telemetry.append)

    async def _collect():
        return [
            ev
            async for ev in wrapped.stream_turn(
                [ProviderMessage(role="user", content="veg dinner")],
                [ToolSchema(name="search_restaurants", description="s", parameters={"type": "object"})],
            )
        ]

    evs = asyncio.run(_collect())
    assert fallback_called is False
    assert isinstance(evs[-1], ProviderErrorEvent)
    assert evs[-1].code == "PROVIDER_STREAM_INTERRUPTED"
    assert telemetry[0].outcome == "stream_interrupted"
    assert telemetry[0].failure_phase == "after_stream_started"


def test_groq_multi_tool_sequence_tracking_cancel_and_place_order_boundary(monkeypatch):
    import app.ai.tool_registry as tr_mod

    monkeypatch.setattr(tr_mod, "get_effective_safety_constraints", lambda db, uid, **kw: (None, []))
    monkeypatch.setattr(tr_mod, "get_conversation_safety_constraints", lambda db, uid, cid: (None, []))
    monkeypatch.setattr(tr_mod, "get_profile_for_user", lambda db, uid: None)
    monkeypatch.setattr(
        tr_mod,
        "catalog_search_restaurants",
        lambda db, q, **kw: SimpleNamespace(
            model_dump=lambda mode="json": {
                "items": [{"id": "R1", "matching_dishes": [{"dish_id": "D1", "price_paise": 25000}]}],
                "applied_diet": "veg",
                "applied_allergens": [],
                "filtered_out_safety_count": 0,
                "confirmed_conflict_count": 0,
                "unverified_partial_count": 0,
                "unverified_empty_count": 0,
            }
        ),
    )
    monkeypatch.setattr(
        tr_mod,
        "mutate_cart",
        lambda db, uid, req: SimpleNamespace(
            model_dump=lambda mode="json": {"version": 1, "total_paise": 28000, "items": [{"dish_id": req.dish_id, "quantity": req.quantity}]}
        ),
    )
    monkeypatch.setattr(
        tr_mod,
        "order_preview_order",
        lambda db, uid, **kw: SimpleNamespace(
            model_dump=lambda mode="json": {
                "preview_session_id": str(uuid.uuid4()),
                "confirmation_id": None,
                "approval_channel": "pending",
                "total_paise": 28000,
                "required_acknowledgements": [],
            }
        ),
    )
    oid = uuid.uuid4()
    monkeypatch.setattr(
        tr_mod,
        "get_order",
        lambda db, uid, target_oid: SimpleNamespace(
            model_dump=lambda mode="json": {"id": str(target_oid), "status": "PLACED"}
        ),
    )
    monkeypatch.setattr(
        tr_mod,
        "order_cancel_order",
        lambda db, uid, target_oid: SimpleNamespace(
            model_dump=lambda mode="json": {"id": str(target_oid), "status": "CANCELLED"}
        ),
    )

    # Turn 1: Groq calls search_restaurants (₹300 -> 30000) + add_to_cart;
    # Turn 2: Groq calls preview_order + forbidden place_order + track_order + cancel_order;
    # Turn 3: Groq returns final summary text.
    async def _step1(_kwargs):
        return _aiter(
            [
                _chunk(
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id="call_s",
                            function=SimpleNamespace(
                                name="search_restaurants",
                                arguments='{"city":"Bengaluru","max_price_paise":30000}',
                            ),
                        ),
                        SimpleNamespace(
                            index=1,
                            id="call_a",
                            function=SimpleNamespace(
                                name="add_to_cart",
                                arguments='{"dish_id":"D1","quantity":1}',
                            ),
                        ),
                    ],
                    finish_reason="tool_calls",
                )
            ]
        )

    async def _step2(kwargs):
        # Verify messages sent to Groq contain paired assistant tool_calls + tool responses
        msgs = kwargs["messages"]
        assert msgs[2]["role"] == "assistant"
        assert msgs[2]["tool_calls"][0]["id"].endswith("_0")
        assert msgs[3]["role"] == "tool" and msgs[3]["name"] == "search_restaurants"
        assert msgs[3]["tool_call_id"] == msgs[2]["tool_calls"][0]["id"]
        assert msgs[4]["role"] == "assistant"
        assert msgs[4]["tool_calls"][0]["id"].endswith("_1")
        assert msgs[5]["role"] == "tool" and msgs[5]["name"] == "add_to_cart"
        assert msgs[5]["tool_call_id"] == msgs[4]["tool_calls"][0]["id"]
        return _aiter(
            [
                _chunk(
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id="call_p",
                            function=SimpleNamespace(name="preview_order", arguments="{}"),
                        ),
                        SimpleNamespace(
                            index=1,
                            id="call_bad_place",
                            function=SimpleNamespace(
                                name="place_order",
                                arguments=json.dumps({"confirmation_id": str(uuid.uuid4())}),
                            ),
                        ),
                        SimpleNamespace(
                            index=2,
                            id="call_tr",
                            function=SimpleNamespace(
                                name="track_order",
                                arguments=json.dumps({"order_id": str(oid)}),
                            ),
                        ),
                        SimpleNamespace(
                            index=3,
                            id="call_cn",
                            function=SimpleNamespace(
                                name="cancel_order",
                                arguments=json.dumps({"order_id": str(oid)}),
                            ),
                        ),
                    ],
                    finish_reason="tool_calls",
                )
            ]
        )

    async def _step3(kwargs):
        # Confirm TOOL_NOT_ALLOWED for place_order and approval_channel='pending' reached Groq history
        serialized = json.dumps(kwargs["messages"])
        assert "TOOL_NOT_ALLOWED" in serialized
        assert "pending" in serialized
        assert "CANCELLED" in serialized
        return _aiter([_chunk(text="Please confirm via Review & Confirm Order.", finish_reason="stop")])

    settings = _groq_settings()
    client = _ScriptedGroqClient([_step1, _step2, _step3])
    groq = GroqProvider(settings, client=client)

    def _real_dispatch(**kwargs):
        tc = kwargs["tool_call"]
        return execute_genie_tool(
            None,  # type: ignore[arg-type]
            user_id=kwargs["user_id"],
            conversation_id=kwargs["conversation_id"],
            turn_id=kwargs["turn_id"],
            tool_call_index=kwargs["tool_call_index"],
            tool_call_id=tc.id,
            tool_name=tc.name,
            arguments=tc.arguments,
            client_turn_id=kwargs["client_turn_id"],
        )

    orch = _InMemoryOrchestrator(provider=groq, settings=settings, tool_impl=_real_dispatch)
    out = asyncio.run(
        orch.run_turn(
            conversation_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            content="Order under 300, preview, track and cancel test",
            client_turn_id="groq-multi-1",
        )
    )

    assert out.status == "completed"
    assert out.provider == "groq"
    assert out.tool_calls_executed == 6
    assert out.assistant_content == "Please confirm via Review & Confirm Order."
    assert orch.released is True

    # Verify place_order was blocked by execute_genie_tool while valid tools succeeded
    tool_results = [r for r in orch.saved_rows if r["role"] == "tool_result"]
    assert len(tool_results) == 6
    by_name = {r["tool_name"]: decode_tool_result_payload(r["tool_payload"]) for r in tool_results}
    assert by_name["place_order"][1] is True
    assert by_name["place_order"][0]["code"] == "TOOL_NOT_ALLOWED"
    assert by_name["preview_order"][1] is False
    assert by_name["preview_order"][0]["approval_channel"] == "pending"
    assert by_name["preview_order"][0]["confirmation_id"] is None
    assert by_name["track_order"] == ({"id": str(oid), "status": "PLACED"}, False)
    assert by_name["cancel_order"] == ({"id": str(oid), "status": "CANCELLED"}, False)


def test_gemini_fallback_to_groq_does_not_duplicate_add_to_cart(monkeypatch):
    import app.ai.tool_registry as tr_mod

    monkeypatch.setattr(tr_mod, "get_profile_for_user", lambda db, uid: None)
    mut_ids: list[str] = []

    def _fake_mut(db, uid, req):
        mut_ids.append(req.mutation_id)
        return SimpleNamespace(
            model_dump=lambda mode="json": {
                "version": len(mut_ids),
                "total_paise": 28000,
                "items": [{"dish_id": req.dish_id, "quantity": req.quantity}],
            }
        )

    monkeypatch.setattr(tr_mod, "mutate_cart", _fake_mut)

    class _FailingGemini:
        name = "gemini"
        model = "gemini-helium"

        def readiness(self):
            return "configured_unverified"

        async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
            yield ProviderErrorEvent(
                provider="gemini",
                code="PROVIDER_RATE_LIMITED",
                message="gemini rate limit exceeded.",
                retryable=True,
                http_status=429,
            )

    async def _groq_t1(_kwargs):
        return _aiter(
            [
                _chunk(
                    tool_calls=[
                        SimpleNamespace(
                            index=0,
                            id="call_add_1",
                            function=SimpleNamespace(
                                name="add_to_cart",
                                arguments='{"dish_id":"D1","quantity":2}',
                            ),
                        )
                    ],
                    finish_reason="tool_calls",
                )
            ]
        )

    async def _groq_t2(_kwargs):
        return _aiter([_chunk(text="Added via Groq fallback.", finish_reason="stop")])

    settings = _groq_settings()
    groq = GroqProvider(settings, client=_ScriptedGroqClient([_groq_t1, _groq_t2]))
    wrapped = FallbackAIProvider(_FailingGemini(), groq)

    def _real_dispatch(**kwargs):
        tc = kwargs["tool_call"]
        return execute_genie_tool(
            None,  # type: ignore[arg-type]
            user_id=kwargs["user_id"],
            conversation_id=kwargs["conversation_id"],
            turn_id=kwargs["turn_id"],
            tool_call_index=kwargs["tool_call_index"],
            tool_call_id=tc.id,
            tool_name=tc.name,
            arguments=tc.arguments,
            client_turn_id=kwargs["client_turn_id"],
        )

    orch = _InMemoryOrchestrator(provider=wrapped, settings=settings, tool_impl=_real_dispatch)
    out = asyncio.run(
        orch.run_turn(
            conversation_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            content="Add D1 qty 2",
            client_turn_id="fb-turn-1",
        )
    )

    assert out.status == "completed"
    assert out.provider == "groq"
    assert len(mut_ids) == 1
    assert out.tool_calls_executed == 1
