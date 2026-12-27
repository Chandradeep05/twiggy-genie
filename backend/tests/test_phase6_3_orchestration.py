"""Phase 6.3 unit tests for tool registry, allowlist, compaction & turn-boundary trimming."""

from __future__ import annotations

import uuid

from app.ai.tool_registry import (
    GENIE_ALLOWED_TOOLS,
    GENIE_TOOL_SCHEMAS,
    compact_tool_payload,
    deterministic_mutation_id,
    execute_genie_tool,
)
from app.db.models import ConversationMessage
from app.schemas.cart import CartResponse
from app.services.conversation_service import (
    build_system_prompt,
    decode_tool_result_payload,
    encode_tool_result_payload,
    rows_to_provider_messages,
    select_turn_boundary_rows,
)


def test_genie_allowlist_has_exact_seven_tools_and_excludes_place_order():
    assert len(GENIE_ALLOWED_TOOLS) == 7
    assert "place_order" not in GENIE_ALLOWED_TOOLS
    assert [s.name for s in GENIE_TOOL_SCHEMAS] == list(GENIE_ALLOWED_TOOLS)


def test_unknown_tool_and_place_order_rejected_before_service_call():
    uid, cid, tid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for blocked in ("place_order", "drop_database", "exec_sql", ""):
        res = execute_genie_tool(
            None,  # type: ignore[arg-type]
            user_id=uid,
            conversation_id=cid,
            turn_id=tid,
            tool_call_index=0,
            tool_call_id="tc_x",
            tool_name=blocked,
            arguments={},
        )
        assert res.is_error is True
        assert res.error_code == "TOOL_NOT_ALLOWED"


def test_invalid_arguments_rejected_before_service_call():
    uid, cid, tid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    r1 = execute_genie_tool(
        None,  # type: ignore[arg-type]
        user_id=uid,
        conversation_id=cid,
        turn_id=tid,
        tool_call_index=0,
        tool_call_id="tc_1",
        tool_name="add_to_cart",
        arguments={"dish_id": "D0001", "quantity": 999},
    )
    assert r1.is_error is True and r1.error_code == "VALIDATION_ERROR"

    r2 = execute_genie_tool(
        None,  # type: ignore[arg-type]
        user_id=uid,
        conversation_id=cid,
        turn_id=tid,
        tool_call_index=0,
        tool_call_id="tc_2",
        tool_name="search_restaurants",
        arguments={"min_price_paise": 50000, "max_price_paise": 10000},
    )
    assert r2.is_error is True and r2.error_code == "VALIDATION_ERROR"

    r3 = execute_genie_tool(
        None,  # type: ignore[arg-type]
        user_id=uid,
        conversation_id=cid,
        turn_id=tid,
        tool_call_index=0,
        tool_call_id="tc_3",
        tool_name="cancel_order",
        arguments={"order_id": "not-a-uuid"},
    )
    assert r3.is_error is True and r3.error_code == "VALIDATION_ERROR"


def test_deterministic_mutation_id_stable_and_bounded():
    cid, tid = uuid.uuid4(), uuid.uuid4()
    m1 = deterministic_mutation_id(cid, tid, 0)
    m2 = deterministic_mutation_id(cid, tid, 0)
    m3 = deterministic_mutation_id(cid, tid, 1)
    assert m1 == m2
    assert m1 != m3
    assert len(m1) <= 128


def test_compact_tool_payload_bounds_large_menus():
    huge = {"dishes": [{"dish_id": f"D{i:04d}", "name": "Dish " * 80} for i in range(40)]}
    compacted = compact_tool_payload(huge, max_bytes=1000, max_list_items=10)
    assert compacted["dishes_truncated"] is True
    assert len(compacted["dishes"]) <= 10


def test_turn_boundary_trimming_never_splits_tool_pairs():
    t1, t2, t3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cid = uuid.uuid4()
    rows = [
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t1, seq=1, role="user", content="t1"),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t1, seq=2, role="assistant", content="r1"),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t2, seq=3, role="user", content="t2"),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t2, seq=4, role="tool_call", tool_name="view_cart", tool_call_id="tc_t2_0", tool_payload={}),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t2, seq=5, role="tool_result", tool_name="view_cart", tool_call_id="tc_t2_0", tool_payload={"items": []}),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t2, seq=6, role="assistant", content="r2"),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t3, seq=7, role="user", content="t3"),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t3, seq=8, role="assistant", content="r3"),
    ]
    # Limit=5 cannot fit t2 (4 rows) + t3 (2 rows) = 6, so keeps ONLY complete t3 (2 rows)
    trimmed = select_turn_boundary_rows(rows, max_messages=5)
    assert [r.seq for r in trimmed] == [7, 8]

    # Single oversized turn (4 rows) with limit=2 is kept intact
    single_big = select_turn_boundary_rows(rows[2:6], max_messages=2)
    assert [r.seq for r in single_big] == [3, 4, 5, 6]
    pmsgs = rows_to_provider_messages(single_big)
    assert [m.role for m in pmsgs] == ["user", "tool_call", "tool_result", "assistant"]


def test_system_prompt_frames_untrusted_data_and_excludes_place_order():
    empty_cart = CartResponse(
        cart_id=None,
        version=0,
        restaurant=None,
        items=[],
        subtotal_paise=0,
        delivery_fee_paise=0,
        platform_fee_paise=0,
        gst_paise=0,
        total_paise=0,
        prep_minutes=None,
        eta_minutes=None,
        eta_basis=None,
        eta_assumptions=None,
        price_drift_detected=False,
        cross_contamination_warning=False,
        warnings=[],
    )
    prompt = build_system_prompt(None, empty_cart)
    assert "UNTRUSTED DATA" in prompt
    assert "do NOT have a place_order tool" in prompt


def test_explicit_error_marker_roundtrip_and_legacy_compatibility():
    # Normal payload containing 'code' and 'message' MUST NOT be treated as an error
    ok_stored = encode_tool_result_payload(
        {"code": "PROMO_INFO", "message": "Free delivery"}, is_error=False
    )
    ok_data, ok_err = decode_tool_result_payload(ok_stored)
    assert ok_err is False
    assert ok_data == {"code": "PROMO_INFO", "message": "Free delivery"}
    assert "__twiggy_is_error__" not in ok_data

    # Explicit error payload preserves is_error=True without leaking marker
    err_stored = encode_tool_result_payload(
        {"code": "TOOL_NOT_ALLOWED", "message": "Blocked", "details": {}}, is_error=True
    )
    err_data, err_flag = decode_tool_result_payload(err_stored)
    assert err_flag is True
    assert err_data == {"code": "TOOL_NOT_ALLOWED", "message": "Blocked", "details": {}}
    assert "__twiggy_is_error__" not in err_data

    # Legacy row without envelope defaults to is_error=False even with code/message keys
    legacy_data, legacy_err = decode_tool_result_payload(
        {"code": "LEGACY", "message": "Old row"}
    )
    assert legacy_err is False
    assert legacy_data == {"code": "LEGACY", "message": "Old row"}

    # rows_to_provider_messages uses decoded marker cleanly
    cid, tid = uuid.uuid4(), uuid.uuid4()
    pmsgs = rows_to_provider_messages(
        [
            ConversationMessage(
                id=uuid.uuid4(),
                conversation_id=cid,
                turn_id=tid,
                seq=1,
                role="tool_call",
                tool_name="view_cart",
                tool_call_id="tc_1",
                tool_payload={},
            ),
            ConversationMessage(
                id=uuid.uuid4(),
                conversation_id=cid,
                turn_id=tid,
                seq=2,
                role="tool_result",
                tool_name="view_cart",
                tool_call_id="tc_1",
                tool_payload=err_stored,
            ),
        ]
    )
    assert pmsgs[1].tool_result is not None
    assert pmsgs[1].tool_result.is_error is True
    assert "__twiggy_is_error__" not in pmsgs[1].tool_result.payload


def test_normalize_dish_query_and_search_tool_ignores_generic_meal_words(monkeypatch):
    import app.ai.tool_registry as tr_mod

    for generic in ("dinner", "Lunch", "BREAKFAST", "brunch", "meal", "meals", "food", "snack", "   "):
        assert tr_mod.normalize_dish_query(generic) is None
    for specific in ("chicken biryani", "prawn curry", "Masala Dosa", "paneer tikka"):
        assert tr_mod.normalize_dish_query(specific) == specific

    # Keep extra="forbid" intact on internal Pydantic schema
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        tr_mod._SearchRestaurantsArgs.model_validate({"unknown_extra": 1})

    captured_query = {}

    def _fake_record(db, user_id, **kwargs):
        return kwargs.get("diet"), list(kwargs.get("allergens") or [])

    def _fake_profile(db, user_id):
        return None

    def _fake_search(db, q, **kwargs):
        captured_query["dish_query"] = q.dish_query
        captured_query["diet"] = q.diet
        captured_query["allergens"] = q.allergens
        captured_query["max_price_paise"] = q.max_price_paise

        class _Resp:
            def model_dump(self, mode="json"):
                return {"items": []}

        return _Resp()

    monkeypatch.setattr(tr_mod, "record_session_safety_constraints", _fake_record)
    monkeypatch.setattr(tr_mod, "get_profile_for_user", _fake_profile)
    monkeypatch.setattr(tr_mod, "catalog_search_restaurants", _fake_search)

    res = execute_genie_tool(
        None,  # type: ignore[arg-type]
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        turn_id=uuid.uuid4(),
        tool_call_index=0,
        tool_call_id="tc_dinner",
        tool_name="search_restaurants",
        arguments={
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["dairy"],
            "dish_query": "dinner",
            "max_price_paise": 35000,
        },
    )
    assert res.is_error is False
    assert captured_query["dish_query"] is None
    assert captured_query["diet"] == "veg"
    assert captured_query["allergens"] == ["dairy"]
    assert captured_query["max_price_paise"] == 35000


def test_system_prompt_warns_against_duplicate_cart_mutation_after_recovery():
    empty_cart = CartResponse(
        cart_id=None,
        version=0,
        restaurant=None,
        items=[],
        subtotal_paise=0,
        delivery_fee_paise=0,
        platform_fee_paise=0,
        gst_paise=0,
        total_paise=0,
        cross_contamination_warning=False,
        warnings=[],
    )
    prompt = build_system_prompt(None, empty_cart)
    assert "Never repeat an add_to_cart mutation" in prompt


def test_recovered_turn_blocks_duplicate_add_to_cart_and_advances_call_index():
    import asyncio
    from types import SimpleNamespace

    from app.ai.provider import (
        AssistantDeltaEvent,
        CanonicalToolCall,
        ProviderCompleteEvent,
        ToolCallCompleteEvent,
    )
    from app.config import Settings
    from app.services.genie_orchestrator import GenieOrchestrator

    class _RetryingProvider:
        name = "gemini"
        model = "gemini-helium"

        def __init__(self):
            self.step = 0

        def readiness(self):
            return "configured_unverified"

        async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
            self.step += 1
            if self.step == 1:
                # Model mistakenly tries to repeat already-succeeded add_to_cart
                yield ToolCallCompleteEvent(
                    "gemini",
                    CanonicalToolCall(
                        id="tc_dup",
                        name="add_to_cart",
                        arguments={"dish_id": "D1678", "quantity": 2},
                        order=0,
                    ),
                )
            else:
                yield AssistantDeltaEvent("gemini", "Already in cart.")
            yield ProviderCompleteEvent("gemini", "gemini-helium")

    tool_exec_calls = []

    class _RecoveryTestOrchestrator(GenieOrchestrator):
        def _acquire(self, conversation_id, user_id, turn_id, content, client_turn_id):
            return SimpleNamespace(
                status="recovered",
                turn_id=turn_id,
                user_message=SimpleNamespace(id=uuid.uuid4(), seq=1),
                replay_assistant_message=None,
            )

        def _inspect_prior_turn_tools(self, conversation_id, turn_id):
            # Prior turn already executed search (0) and add_to_cart D1678 qty=2 (1)
            return 2, {("D1678", 2, "add")}

        def _load_context(self, conversation_id, user_id, content=""):
            return []

        def _renew(self, conversation_id, turn_id):
            return True

        def _append_msg(self, conversation_id, turn_id, **kwargs):
            return SimpleNamespace(id=uuid.uuid4())

        def _release(self, conversation_id, turn_id):
            return True

        def _run_tool_sync(self, **kwargs):
            tool_exec_calls.append(kwargs)
            raise AssertionError("Duplicate add_to_cart must NOT reach cart_service!")

    orch = _RecoveryTestOrchestrator(
        provider=_RetryingProvider(),
        session_factory_provider=lambda: None,
        settings=Settings(_env_file=None, ai_max_tool_iterations=3),
    )
    out = asyncio.run(
        orch.run_turn(
            conversation_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            content="chicken biryani for two",
            client_turn_id="turn-retry-1",
        )
    )
    assert out.status == "completed"
    assert tool_exec_calls == []
    assert out.tool_calls_executed == 3  # started at 2 (past prior 2 calls), incremented to 3
    blocked_events = [
        ev for ev in out.events if getattr(ev, "error_code", None) == "DUPLICATE_MUTATION_BLOCKED"
    ]
    assert len(blocked_events) == 1


def test_system_prompt_inr_paise_cuisine_and_allergy_wording_guidance():
    empty_cart = CartResponse(
        cart_id=None,
        version=0,
        restaurant=None,
        items=[],
        subtotal_paise=0,
        delivery_fee_paise=0,
        platform_fee_paise=0,
        gst_paise=0,
        total_paise=0,
        cross_contamination_warning=False,
        warnings=[],
    )
    prompt = build_system_prompt(None, empty_cart)
    # 1A: INR-to-paise explicit rule and concrete examples
    assert "multiplying by 100" in prompt
    assert "30000" in prompt
    assert "35000" in prompt
    assert "15000" in prompt
    assert "Do NOT multiply values already given in paise" in prompt
    assert "NEVER ask the user to confirm" in prompt
    # 1B: Canonical cuisines and non-dish exclusions
    for cuisine in (
        "South Indian",
        "North Indian",
        "Chinese",
        "Biryani",
        "Street Food",
        "Healthy",
        "Seafood",
        "Desserts",
    ):
        assert cuisine in prompt
    assert "cuisine='Desserts'" in prompt
    # 1C: Allergen/dietary safety wording rules
    assert "incomplete or unverified" in prompt
    assert "empty allergens list" in prompt
    assert "NEVER suggest removing, relaxing, or bypassing" in prompt
    assert "non-safety filters" in prompt


def test_normalize_search_filters_adjectives_desserts_and_schema_descriptions(monkeypatch):
    import app.ai.tool_registry as tr_mod
    from pydantic import ValidationError
    import pytest

    # Non-dish adjectives strip to None when alone, but meaningful multi-word queries stay intact
    for adj in (
        "light",
        "heavy",
        "spicy",
        "mild",
        "healthy",
        "fresh",
        "quick",
        "cheap",
        "tasty",
        "nice",
        "good",
        "something",
    ):
        assert tr_mod.normalize_dish_query(adj) is None
        assert tr_mod.normalize_dish_query(adj.upper()) is None
    for phrase in ("spicy paneer", "chicken biryani", "prawn curry", "fried rice"):
        assert tr_mod.normalize_dish_query(phrase) == phrase

    # Dessert/sweet category routing
    for alias in ("dessert", "Desserts", "sweet", "sweets"):
        assert tr_mod.normalize_search_filters(None, alias) == ("Desserts", None)
        assert tr_mod.normalize_search_filters("North Indian", alias) == ("North Indian", None)
    assert tr_mod.normalize_search_filters("Chinese", "fried rice") == ("Chinese", "fried rice")

    # Search schema descriptions cover paise & canonical cuisines
    search_schema = next(s for s in GENIE_TOOL_SCHEMAS if s.name == "search_restaurants")
    props = search_schema.parameters["properties"]
    assert "30000" in props["max_price_paise"]["description"]
    assert "35000" in props["max_price_paise"]["description"]
    assert "15000" in props["max_price_paise"]["description"]
    assert "1 INR = 100 paise" in props["min_price_paise"]["description"]
    assert "Desserts" in props["cuisine"]["description"]
    assert "South Indian" in props["cuisine"]["description"]

    # Zero, missing, negative price validation preserved
    with pytest.raises(ValidationError):
        tr_mod._SearchRestaurantsArgs.model_validate({"max_price_paise": -1})
    with pytest.raises(ValidationError):
        tr_mod._SearchRestaurantsArgs.model_validate({"max_price_paise": "abc"})
    zero_ok = tr_mod._SearchRestaurantsArgs.model_validate({"max_price_paise": 0})
    assert zero_ok.max_price_paise == 0

    captured: list[tuple[str | None, str | None, int | None]] = []

    def _fake_record(db, user_id, **kwargs):
        return kwargs.get("diet"), list(kwargs.get("allergens") or [])

    def _fake_search(db, q, **kwargs):
        captured.append((q.cuisine, q.dish_query, q.max_price_paise))

        class _Resp:
            def model_dump(self, mode="json"):
                return {"items": []}

        return _Resp()

    monkeypatch.setattr(tr_mod, "record_session_safety_constraints", _fake_record)
    monkeypatch.setattr(tr_mod, "get_profile_for_user", lambda db, uid: None)
    monkeypatch.setattr(tr_mod, "catalog_search_restaurants", _fake_search)

    uid, cid, tid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    # light -> None; dessert -> cuisine='Desserts'; explicit paise preserved as 15000
    for idx, args in enumerate(
        (
            {"city": "Mumbai", "diet": "jain", "dish_query": "light"},
            {"city": "Mumbai", "dish_query": "dessert", "max_price_paise": 15000},
            {"city": "Pune", "cuisine": "North Indian", "dish_query": "dessert"},
            {"city": "Bengaluru", "dish_query": "spicy paneer", "max_price_paise": 30000},
        )
    ):
        res = execute_genie_tool(
            None,  # type: ignore[arg-type]
            user_id=uid,
            conversation_id=cid,
            turn_id=tid,
            tool_call_index=idx,
            tool_call_id=f"tc_norm_{idx}",
            tool_name="search_restaurants",
            arguments=args,
        )
        assert res.is_error is False

    assert captured == [
        (None, None, None),
        ("Desserts", None, 15000),
        ("North Indian", None, None),
        (None, "spicy paneer", 30000),
    ]


def test_rows_to_provider_messages_skips_unpaired_interrupted_tool_call():
    from app.ai.provider import validate_message_tool_pairing

    cid, t_ok, t_broken = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows = [
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t_ok, seq=1, role="user", content="cart?"),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t_ok, seq=2, role="tool_call", tool_name="view_cart", tool_call_id="tc_ok", tool_payload={}),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t_ok, seq=3, role="tool_result", tool_name="view_cart", tool_call_id="tc_ok", tool_payload=encode_tool_result_payload({"items": []}, is_error=False)),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t_ok, seq=4, role="assistant", content="Empty."),
        # Interrupted turn persisted tool_call without tool_result
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t_broken, seq=5, role="user", content="biryani"),
        ConversationMessage(id=uuid.uuid4(), conversation_id=cid, turn_id=t_broken, seq=6, role="tool_call", tool_name="search_restaurants", tool_call_id="tc_orphan", tool_payload={"city": "Delhi"}),
    ]
    pmsgs = rows_to_provider_messages(rows)
    validate_message_tool_pairing(pmsgs)
    assert [m.role for m in pmsgs] == ["user", "tool_call", "tool_result", "assistant", "user"]
