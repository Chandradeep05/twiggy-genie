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
