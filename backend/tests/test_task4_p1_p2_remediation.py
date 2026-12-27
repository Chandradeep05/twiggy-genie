"""Regression tests for Phase 1 & Phase 2 historical audit re-verification and P2 fixes."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.ai.provider import (
    AssistantDeltaEvent,
    CanonicalToolCall,
    FallbackAIProvider,
    ProviderCompleteEvent,
    ProviderMessage,
    ToolCallCompleteEvent,
)
from app.ai.tool_registry import compact_tool_payload, execute_genie_tool
from app.auth.dependencies import AuthenticatedUser, get_current_user, get_current_user_jwt_only
from app.config import Settings, get_settings
from app.db.models import Confirmation, Conversation, Order, OrderItem, Profile
from app.db.session import get_db
from app.main import create_app
from app.schemas.cart import CartMutationRequest
from app.services.cart_service import (
    CartServiceError,
    mutate_cart,
    record_conversation_safety_constraints,
    view_cart,
)
from app.services.genie_orchestrator import GenieOrchestrator
from app.services.order_service import OrderServiceError, preview_order
from app.services.safety_service import parse_constraints_from_text
from tests import test_p0_remediation as _p0_mod

_cleanup_user = _p0_mod._cleanup_user
_make_user = _p0_mod._make_user
p0_pg_factory = _p0_mod.p0_pg_factory


def _build_jwt_client(factory, *, user_id: uuid.UUID):
    def _override_db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://fake:fake@127.0.0.1:5439/twiggy_genie_test",
    )
    app = create_app(settings_override=settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _override_db
    auth_user = AuthenticatedUser(user_id, "supabase_jwt", is_eval=False)
    app.dependency_overrides[get_current_user] = lambda: auth_user
    app.dependency_overrides[get_current_user_jwt_only] = lambda: auth_user
    return TestClient(app)


# ---------------------------------------------------------------------------
# P1-2: Devanagari Hindi, Hinglish, symptoms, and ambiguous safety cue gating
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_diet", "expected_allergens", "expected_clarify"),
    [
        ("mujhe peanut se allergy hai", None, {"peanut"}, False),
        ("मुझे मूंगफली से एलर्जी है", None, {"peanut"}, False),
        ("मुझे पीनट से एलर्जी है", None, {"peanut"}, False),
        ("पीनट से एलर्जी है", None, {"peanut"}, False),
        ("सिर्फ वेज खाना है", "veg", set(), False),
        ("sirf veg khana hai", "veg", set(), False),
        ("peanuts make my throat swell shut", None, {"peanut"}, False),
        ("I get hives from shellfish", None, {"shellfish"}, False),
        ("maybe I am allergic to peanuts", None, set(), True),
        ("eating some foods makes my throat feel weird", None, set(), True),
        ("I am allergic to spicy food", None, set(), True),
        ("I never get hives from shellfish", None, set(), False),
        ("मुझे मूंगफली से एलर्जी नहीं है", None, set(), False),
        ("मेरे दोस्त को मूंगफली से एलर्जी है", None, set(), False),
        ('My friend said "I have a peanut allergy"', None, set(), False),
        ("Is it safe for a peanut allergy?", None, set(), False),
    ],
)
def test_p1_2_hindi_script_symptoms_and_clarification_cues(
    text: str,
    expected_diet: str | None,
    expected_allergens: set[str],
    expected_clarify: bool,
) -> None:
    parsed = parse_constraints_from_text(text)
    assert parsed.diet == expected_diet
    assert set(parsed.all_allergens) == expected_allergens
    assert parsed.needs_clarification is expected_clarify


def test_p1_2_orchestrator_asks_clarification_and_blocks_ambiguous_cart_mutation() -> None:
    class _ScriptedTurn:
        name = "gemini"
        model = "gemini-3.1-flash-lite"

        def __init__(self) -> None:
            self.calls = 0
            self.seen_system_prompts: list[str] = []

        def readiness(self):
            return "configured_unverified"

        async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
            self.seen_system_prompts.append(messages[0].content or "")
            self.calls += 1
            if self.calls == 1:
                yield ToolCallCompleteEvent(
                    "gemini",
                    CanonicalToolCall(
                        id="tc_ambig_1",
                        name="add_to_cart",
                        arguments={"dish_id": "D1", "quantity": 1},
                        order=0,
                    ),
                )
                yield ProviderCompleteEvent("gemini", self.model)
            else:
                yield AssistantDeltaEvent("gemini", "Could you clarify which ingredient affects you?")
                yield ProviderCompleteEvent("gemini", self.model)

    class _MemOrch(GenieOrchestrator):
        def __init__(self, prov) -> None:
            super().__init__(
                provider=FallbackAIProvider(prov, None),
                session_factory_provider=lambda: (lambda: None),
                settings=Settings(_env_file=None, ai_max_tool_iterations=4),
            )
            self.tool_exec_count = 0

        def _acquire(self, conversation_id, user_id, turn_id, content, client_turn_id):
            return SimpleNamespace(
                status="acquired",
                turn_id=turn_id,
                user_message=SimpleNamespace(id=uuid.uuid4(), seq=1),
                replay_assistant_message=None,
            )

        def _load_context(self, conversation_id, user_id, content=""):
            parsed = parse_constraints_from_text(content)
            sys_txt = "Base prompt."
            if parsed.needs_clarification:
                sys_txt += f"\n\nSAFETY CLARIFICATION REQUIRED: {parsed.clarification_reason}"
            return [ProviderMessage(role="system", content=sys_txt), ProviderMessage(role="user", content=content)]

        def _renew(self, conversation_id, turn_id):
            return True

        def _append_msg(self, conversation_id, turn_id, **kwargs):
            return SimpleNamespace(id=uuid.uuid4())

        def _release(self, conversation_id, turn_id):
            return True

        def _run_tool_sync(self, **kwargs):
            self.tool_exec_count += 1
            raise AssertionError("Ambiguous safety cue must block add_to_cart before _run_tool_sync")

    prov = _ScriptedTurn()
    orch = _MemOrch(prov)
    out = asyncio.run(
        orch.run_turn(
            conversation_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            content="maybe I am allergic to peanuts, add dish D1",
            client_turn_id="ambig-safety-1",
        )
    )
    assert out.status == "completed"
    assert orch.tool_exec_count == 0
    assert "SAFETY CLARIFICATION REQUIRED" in prov.seen_system_prompts[0]
    assert "clarify" in (out.assistant_content or "").lower()


# ---------------------------------------------------------------------------
# P2-3: Search compaction preserves 10-restaurant page & honest pagination hint
# ---------------------------------------------------------------------------


def test_p2_3_compact_tool_payload_keeps_10_restaurants_and_guides_oversized_pages() -> None:
    ten_restaurants = [
        {
            "id": f"RD{i:02d}",
            "name": f"Delhi Kitchen {i}",
            "city": "Delhi",
            "cuisine": "North Indian",
            "rating": 4.5,
            "open_hours": "10:00-23:00",
            "timezone": "Asia/Kolkata",
            "is_open_now": True,
            "price_band": 2,
            "eta_minutes": 30,
            "eta_basis": "city_estimate",
            "eta_assumptions": "Assuming standard traffic and preparation estimates.",
            "matching_dishes": [
                {
                    "dish_id": f"DD{i:02d}_{d}",
                    "restaurant_id": f"RD{i:02d}",
                    "restaurant_name": f"Delhi Kitchen {i}",
                    "city": "Delhi",
                    "cuisine": "North Indian",
                    "name": f"Special Signature Paneer Masala Platter {d}",
                    "veg_type": "veg",
                    "jain_friendly": False,
                    "spice_level": 2,
                    "allergens": ["dairy"],
                    "allergens_verified_complete": False,
                    "price_paise": 22000,
                    "source_price_rupees": 220,
                    "prep_minutes": 15,
                    "rating": 4.4,
                    "is_available": True,
                    "safety_eligible": True,
                    "safety_code": "ALLOWED",
                    "safety_reason": "No user allergens declared.",
                    "cross_contamination_warning": False,
                }
                for d in range(3)
            ],
        }
        for i in range(1, 11)
    ]
    payload10 = {
        "items": ten_restaurants,
        "pagination": {"page": 1, "page_size": 10, "total": 20, "total_pages": 2},
    }
    comp10 = compact_tool_payload(payload10)
    assert len(comp10["items"]) == 10
    assert comp10.get("items_truncated") is None
    assert comp10["items"][0]["matching_dishes_total"] == 3
    assert comp10["items"][0]["matching_dishes_truncated"] is True
    assert "get_menu(" in comp10.get("matching_dishes_note", "")

    # Force oversized 25-item list so truncation path must run and preserve continuation guidance.
    twenty_five = list(ten_restaurants) * 2 + ten_restaurants[:5]
    payload25 = {
        "items": twenty_five,
        "pagination": {"page": 1, "page_size": 25, "total": 50, "total_pages": 2},
    }
    comp25 = compact_tool_payload(payload25, max_bytes=3000, max_list_items=8)
    assert comp25.get("items_truncated") is True
    assert comp25.get("items_total_available") == 25
    assert comp25["pagination"]["returned_count"] == len(comp25["items"])
    assert "page_size=" in comp25.get("pagination_note", "")


# ---------------------------------------------------------------------------
# PG17: P1-1, P2-1, P2-2 deterministic verification
# ---------------------------------------------------------------------------


def test_p1_1_search_filter_non_binding_and_add_restriction_enforced_web_and_mcp_pg(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address="11 Filter Rd")
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Filter Binding")
        db.add(conv)
        db.commit()
        try:
            # 1. Search with dairy allergen filter does NOT bind subsequent unrestricted add.
            s = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv.id,
                turn_id=uuid.uuid4(),
                tool_call_index=0,
                tool_call_id="tc_filt_1",
                tool_name="search_restaurants",
                arguments={"city": "P0City", "allergens": ["dairy"]},
            )
            assert not s.is_error and "dairy" in s.payload["applied_allergens"]

            # Unrestricted add succeeds on both Web/MCP underlying service when profile/conv has none.
            added = mutate_cart(
                db,
                u.id,
                CartMutationRequest(dish_id="D_P0_VER_DAIRY", quantity=1, mutation_id="mcp-no-allergen"),
            )
            assert len(added.items) == 1

            # Explicit dairy allergen at add rejects deterministically on MCP and Web.
            with pytest.raises(CartServiceError) as exc_mcp:
                mutate_cart(
                    db,
                    u.id,
                    CartMutationRequest(
                        dish_id="D_P0_VER_DAIRY",
                        quantity=1,
                        mutation_id="mcp-explicit-dairy",
                        allergens=["dairy"],
                    ),
                )
            assert exc_mcp.value.code == "ALLERGEN_CONFLICT"

            web_add_reject = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv.id,
                turn_id=uuid.uuid4(),
                tool_call_index=1,
                tool_call_id="tc_web_rej",
                tool_name="add_to_cart",
                arguments={"dish_id": "D_P0_VER_DAIRY", "quantity": 1, "allergens": ["dairy"]},
            )
            assert web_add_reject.is_error and web_add_reject.error_code == "ALLERGEN_CONFLICT"
        finally:
            _cleanup_user(db, u.id)


def test_p2_1_no_chat_restriction_leak_across_failed_or_successful_previews_pg(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address=None)
        conv_a = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv A")
        conv_b = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv B")
        db.add_all([conv_a, conv_b])
        db.commit()
        try:
            record_conversation_safety_constraints(
                db, u.id, conv_a.id, diet="jain", allergens=["dairy"]
            )
            # 1. Empty-cart failed preview does NOT leak Conv A onto cart.
            with pytest.raises(OrderServiceError) as e_empty:
                preview_order(db, u.id, approval_channel="pending", conversation_id=conv_a.id)
            assert e_empty.value.code == "CART_EMPTY"
            c0 = view_cart(db, u.id)
            assert c0.active_diet is None and c0.active_allergens == []

            # 2. Populated-cart failed preview (DELIVERY_ADDRESS_REQUIRED) does NOT leak Conv A onto cart.
            mutate_cart(
                db,
                u.id,
                CartMutationRequest(dish_id="D_P0_VER_DAIRY", quantity=1, mutation_id="p21-add"),
            )
            with pytest.raises(OrderServiceError) as e_addr:
                preview_order(db, u.id, approval_channel="web_human", conversation_id=conv_a.id)
            assert e_addr.value.code == "DELIVERY_ADDRESS_REQUIRED"
            c1 = view_cart(db, u.id)
            assert c1.active_diet is None and c1.active_allergens == []

            # 3. Restore address: Conv B (unrestricted) still previews cleanly without Conv A contamination!
            prof = db.get(Profile, u.id)
            assert prof is not None
            prof.delivery_address = "15 Clean Rd"
            db.commit()

            p_b = preview_order(db, u.id, approval_channel="web_human", conversation_id=conv_b.id)
            assert p_b.confirmation_id is not None
            c2 = view_cart(db, u.id)
            assert c2.active_diet is None and c2.active_allergens == []

            # 4. Conv A still blocks checkout deterministically!
            with pytest.raises(OrderServiceError) as e_conv_a:
                preview_order(db, u.id, approval_channel="web_human", conversation_id=conv_a.id)
            assert e_conv_a.value.code == "DIETARY_CONFLICT"
            assert db.query(Order).filter(Order.user_id == u.id).count() == 0
        finally:
            _cleanup_user(db, u.id)


def test_p2_2_promotion_omitted_allergens_never_promotes_temporary_allergens_pg(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address="22 Promote Rd")
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Promote Scope")
        db.add(conv)
        db.commit()
        try:
            record_conversation_safety_constraints(
                db, u.id, conv.id, diet="veg", allergens=["peanut", "shellfish"]
            )
            client = _build_jwt_client(factory, user_id=u.id)

            # 1. Omitted allergens with promote_diet=True must promote ONLY diet, NEVER peanut/shellfish!
            r_omitted = client.post(
                "/api/restrictions/promote",
                json={
                    "confirm": True,
                    "promote_diet": True,
                    "conversation_id": str(conv.id),
                    "clear_temporary_after_promote": True,
                },
            )
            assert r_omitted.status_code == 200
            b1 = r_omitted.json()
            assert b1["profile"]["diet"] == "veg"
            assert b1["profile"]["allergens"] == []
            assert set(b1["restrictions"]["conversation"]["constraint_allergens"]) == {"peanut", "shellfish"}

            # 2. Explicit allergens=["shellfish"] promotes ONLY shellfish and leaves peanut temporary.
            r_one = client.post(
                "/api/restrictions/promote",
                json={
                    "confirm": True,
                    "allergens": ["shellfish"],
                    "conversation_id": str(conv.id),
                    "clear_temporary_after_promote": True,
                },
            )
            assert r_one.status_code == 200
            b2 = r_one.json()
            assert b2["profile"]["allergens"] == ["shellfish"]
            assert b2["restrictions"]["conversation"]["constraint_allergens"] == ["peanut"]
        finally:
            _cleanup_user(db, u.id)


def test_p0_complete_chat_restriction_to_web_confirmation_path_pg(p0_pg_factory):  # noqa: F811
    """Verify full REST checkout through /preview -> /acknowledge -> /confirm (both block & place)."""
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(
            db,
            is_eval=False,
            diet="nonveg",
            allergens=[],
            address="42 EndToEnd Ave",
            budget_paise=100000,
        )
        conv_safe = Conversation(id=uuid.uuid4(), user_id=u.id, title="Safe Veg No Peanut")
        conv_conflict = Conversation(id=uuid.uuid4(), user_id=u.id, title="Late Dairy Conflict")
        db.add_all([conv_safe, conv_conflict])
        db.commit()
        try:
            client = _build_jwt_client(factory, user_id=u.id)

            # A. Chat restriction extracted from text -> incompatible item blocked at BOTH /preview and /confirm.
            parsed_bad = parse_constraints_from_text("I am allergic to dairy")
            assert "dairy" in parsed_bad.all_allergens
            mutate_cart(
                db,
                u.id,
                CartMutationRequest(dish_id="D_P0_VER_DAIRY", quantity=1, mutation_id="p0-e2e-blk"),
            )
            p_pre = client.post("/api/orders/preview", json={"conversation_id": str(conv_conflict.id)})
            assert p_pre.status_code == 200
            conf_id_raw = uuid.UUID(p_pre.json()["confirmation_id"])

            # Simulate conversation constraint persisting without clearing confirmation (race / legacy state)
            # so /api/orders/confirm itself must enforce ALLERGEN_CONFLICT deterministically.
            db.query(Conversation).filter(Conversation.id == conv_conflict.id).update(
                {"constraint_allergens": list(parsed_bad.all_allergens)}
            )
            db.commit()
            conf_blocked = client.post(
                "/api/orders/confirm",
                json={"confirmation_id": str(conf_id_raw), "conversation_id": str(conv_conflict.id)},
            )
            assert conf_blocked.status_code == 422
            assert conf_blocked.json()["detail"]["code"] == "ALLERGEN_CONFLICT"
            assert db.query(Order).filter(Order.user_id == u.id).count() == 0
            db.expire_all()
            c_row = db.get(Confirmation, conf_id_raw)
            assert c_row is not None and c_row.invalidated_at is not None

            # B. Compatible chat restriction ("vegetarian, no peanuts") -> full /preview -> /acknowledge -> /confirm -> PLACED.
            parsed_safe = parse_constraints_from_text("I want vegetarian food, no peanuts")
            record_conversation_safety_constraints(
                db,
                u.id,
                conv_safe.id,
                diet=parsed_safe.diet,
                allergens=list(parsed_safe.all_allergens),
            )
            # Replace cart with verified veg, soy-only feast (220,000 paise -> triggers BOTH budget & >200k gates).
            r_clr = client.request("DELETE", "/api/cart", json={"mutation_id": "p0-e2e-clr"})
            assert r_clr.status_code == 200
            r_add = client.post(
                "/api/cart/items",
                json={"dish_id": "D_P0_VER_FEAST", "quantity": 1, "mutation_id": "p0-e2e-ok"},
            )
            assert r_add.status_code == 200

            p_safe = client.post("/api/orders/preview", json={"conversation_id": str(conv_safe.id)})
            assert p_safe.status_code == 200
            p_data = p_safe.json()
            assert p_data["confirmation_id"] is None
            assert set(p_data["required_acknowledgements"]) == {
                "BUDGET_EXCEEDED",
                "HIGH_VALUE_CONFIRMATION_REQUIRED",
            }

            ack = client.post(
                f"/api/orders/preview/{p_data['preview_session_id']}/acknowledge",
                json={
                    "conversation_id": str(conv_safe.id),
                    "acknowledge_budget_exceeded": True,
                    "acknowledge_high_value": True,
                },
            )
            assert ack.status_code == 200
            usable_conf_id = ack.json()["confirmation_id"]
            assert usable_conf_id is not None

            placed = client.post(
                "/api/orders/confirm",
                json={"confirmation_id": usable_conf_id, "conversation_id": str(conv_safe.id)},
            )
            assert placed.status_code == 200
            placed_body = placed.json()
            assert placed_body["status"] == "PLACED"
            order_id = uuid.UUID(placed_body["id"])

            db.expire_all()
            order_row = db.get(Order, order_id)
            assert order_row is not None and order_row.status == "PLACED"
            items = db.query(OrderItem).filter(OrderItem.order_id == order_id).all()
            assert len(items) == 1 and items[0].dish_id == "D_P0_VER_FEAST"

            # Replay with same confirmation_id returns 409 CONFIRMATION_ALREADY_USED without duplicate order.
            replay = client.post(
                "/api/orders/confirm",
                json={"confirmation_id": usable_conf_id, "conversation_id": str(conv_safe.id)},
            )
            assert replay.status_code == 409
            assert replay.json()["detail"]["code"] == "CONFIRMATION_ALREADY_USED"
            assert db.query(Order).filter(Order.user_id == u.id).count() == 1
        finally:
            _cleanup_user(db, u.id)


def test_p2_3_matching_dishes_truncation_and_get_menu_pagination_pg(p0_pg_factory):  # noqa: F811
    """Verify Pass-2 matching_dishes[:1] signals total count & all remaining dishes stay reachable via get_menu."""
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="veg", allergens=[], address="5 Menu St")
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Menu Paging")
        db.add(conv)
        db.commit()
        try:
            search_res = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv.id,
                turn_id=uuid.uuid4(),
                tool_call_index=0,
                tool_call_id="tc_p23_search",
                tool_name="search_restaurants",
                arguments={"city": "P0City", "diet": "veg"},
            )
            assert not search_res.is_error
            items = search_res.payload["items"]
            assert len(items) == 1 and items[0]["id"] == "R_P0"
            orig_dishes = items[0]["matching_dishes"]
            # search_restaurants caps per-restaurant matching_dishes previews at 3, while R_P0 has 5 veg dishes.
            assert len(orig_dishes) == 3

            # Force Pass 2 compaction under a tight byte budget just below full payload size.
            full_bytes = len(
                __import__("json").dumps(search_res.payload).encode("utf-8")
            )
            compacted = compact_tool_payload(search_res.payload, max_bytes=full_bytes - 10)
            c_rest = compacted["items"][0]
            assert len(c_rest["matching_dishes"]) == 1
            assert c_rest["matching_dishes_total"] == 3
            assert c_rest["matching_dishes_truncated"] is True
            assert "get_menu(" in compacted.get("matching_dishes_note", "")

            # Follow-up paginated get_menu retrieves ALL 5 matching veg dishes without loss.
            seen_ids: set[str] = set()
            for page in (1, 2, 3):
                menu_res = execute_genie_tool(
                    db,
                    user_id=u.id,
                    conversation_id=conv.id,
                    turn_id=uuid.uuid4(),
                    tool_call_index=page,
                    tool_call_id=f"tc_p23_menu_{page}",
                    tool_name="get_menu",
                    arguments={
                        "restaurant_id": "R_P0",
                        "diet": "veg",
                        "page": page,
                        "page_size": 2,
                    },
                )
                assert not menu_res.is_error
                seen_ids.update(d["dish_id"] for d in menu_res.payload["dishes"])
            assert seen_ids == {
                "D_P0_PEANUT_UNV",
                "D_P0_DAIRY_UNV",
                "D_P0_EMPTY_UNV",
                "D_P0_VER_DAIRY",
                "D_P0_VER_FEAST",
            }
        finally:
            _cleanup_user(db, u.id)
