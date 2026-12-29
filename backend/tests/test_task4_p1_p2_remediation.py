"""Regression tests for Phase 1 & Phase 2 historical audit re-verification and P2 fixes."""

from __future__ import annotations

import asyncio
import threading
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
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
from app.auth.token_auth import issue_api_token
from app.config import Settings, get_settings
from app.db.models import Cart, Confirmation, Conversation, Order, OrderItem, Profile
from app.db.session import get_db, get_session_factory_dep
from app.main import create_app
from app.schemas.cart import CartMutationRequest
from app.schemas.order import OrderPlaceRequest
from app.services import cart_service as cart_svc_mod
from app.services import order_service as order_svc_mod
from app.services.cart_service import (
    CartServiceError,
    mutate_cart,
    record_conversation_safety_constraints,
    record_pending_safety_clarification,
    record_session_safety_constraints,
    view_cart,
)
from app.services.conversation_service import build_system_prompt
from app.services.genie_orchestrator import GenieOrchestrator
from app.services.order_service import OrderServiceError, place_order, preview_order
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


def test_p2_1_cart_restrictions_persist_across_previews_and_ephemeral_extra_stays_isolated_pg(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address=None)
        conv_a = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv A")
        conv_b = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv B")
        db.add_all([conv_a, conv_b])
        db.commit()
        try:
            # 1. Pre-add D_P0_VER_DAIRY while unrestricted, then declare jain + dairy in Conv A.
            mutate_cart(
                db,
                u.id,
                CartMutationRequest(dish_id="D_P0_VER_DAIRY", quantity=1, mutation_id="p21-add"),
            )
            record_conversation_safety_constraints(
                db, u.id, conv_a.id, diet="jain", allergens=["dairy"]
            )
            c0 = view_cart(db, u.id)
            assert c0.active_diet == "jain" and c0.active_allergens == ["dairy"]

            # 2. Failed preview (DELIVERY_ADDRESS_REQUIRED) preserves Cart restrictions.
            with pytest.raises(OrderServiceError) as e_addr:
                preview_order(db, u.id, approval_channel="web_human", conversation_id=conv_a.id)
            assert e_addr.value.code == "DELIVERY_ADDRESS_REQUIRED"
            c1 = view_cart(db, u.id)
            assert c1.active_diet == "jain" and c1.active_allergens == ["dairy"]

            # 2b. Empty-cart failed preview on a second user ALSO preserves Cart restrictions.
            u_empty = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address=None)
            conv_empty = Conversation(id=uuid.uuid4(), user_id=u_empty.id, title="Empty Prev")
            db.add(conv_empty)
            db.commit()
            try:
                record_conversation_safety_constraints(
                    db, u_empty.id, conv_empty.id, diet="jain", allergens=["dairy"]
                )
                with pytest.raises(OrderServiceError) as e_empty:
                    preview_order(db, u_empty.id, approval_channel="pending", conversation_id=conv_empty.id)
                assert e_empty.value.code == "CART_EMPTY"
                c_emp = view_cart(db, u_empty.id)
                assert c_emp.active_diet == "jain" and c_emp.active_allergens == ["dairy"]
            finally:
                _cleanup_user(db, u_empty.id)

            # 3. Restore address: Conv B MUST STILL be blocked by Conv A's declared dairy/jain restrictions!
            prof = db.get(Profile, u.id)
            assert prof is not None
            prof.delivery_address = "15 Clean Rd"
            db.commit()

            with pytest.raises(OrderServiceError) as e_conv_b:
                preview_order(db, u.id, approval_channel="web_human", conversation_id=conv_b.id)
            assert e_conv_b.value.code in ("DIETARY_CONFLICT", "ALLERGEN_CONFLICT")
            with pytest.raises(OrderServiceError) as e_conv_none:
                preview_order(db, u.id, approval_channel="web_human", conversation_id=None)
            assert e_conv_none.value.code in ("DIETARY_CONFLICT", "ALLERGEN_CONFLICT")
            assert db.query(Order).filter(Order.user_id == u.id).count() == 0

            # 4. Ephemeral extra_diet/extra_allergens on preview_order do NOT mutate Cart on failure or success,
            #    while existing Cart restrictions never disappear when an unrelated preview fails or succeeds!
            u2 = _make_user(
                db, is_eval=False, diet="nonveg", allergens=[], address="16 Clean Rd", budget_paise=500000
            )
            try:
                mutate_cart(
                    db,
                    u2.id,
                    CartMutationRequest(dish_id="D_P0_VER_DAIRY", quantity=1, mutation_id="p21-u2"),
                )
                p_eph = preview_order(
                    db, u2.id, approval_channel="web_human", extra_diet="veg"
                )
                assert p_eph.confirmation_id is not None
                c_u2 = view_cart(db, u2.id)
                assert c_u2.active_diet is None and c_u2.active_allergens == []
            finally:
                _cleanup_user(db, u2.id)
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

            # Simulate Cart safety update without invalidating confirmation (race / legacy state)
            # so /api/orders/confirm itself must enforce ALLERGEN_CONFLICT deterministically.
            db.query(Cart).filter(Cart.user_id == u.id).update(
                {"active_allergens": list(parsed_bad.all_allergens)}
            )
            db.commit()
            conf_blocked = client.post(
                "/api/orders/confirm",
                json={"confirmation_id": str(conf_id_raw)},
            )
            assert conf_blocked.status_code == 422
            assert conf_blocked.json()["detail"]["code"] == "ALLERGEN_CONFLICT"
            assert db.query(Order).filter(Order.user_id == u.id).count() == 0
            db.expire_all()
            c_row = db.get(Confirmation, conf_id_raw)
            assert c_row is not None and c_row.invalidated_at is not None

            # B. Clear Part A's cart + temporary restriction before running compatible flow ("vegetarian, no peanuts").
            r_clr = client.request("DELETE", "/api/cart", json={"mutation_id": "p0-e2e-clr"})
            assert r_clr.status_code == 200
            parsed_safe = parse_constraints_from_text("I want vegetarian food, no peanuts")
            record_conversation_safety_constraints(
                db,
                u.id,
                conv_safe.id,
                diet=parsed_safe.diet,
                allergens=list(parsed_safe.all_allergens),
            )
            # Add verified veg, soy-only feast (220,000 paise -> triggers BOTH budget & >200k gates).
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


# ---------------------------------------------------------------------------
# Phase 1 (P0): Cart-Scoped Authoritative Safety Enforcement (Tests A-H)
# ---------------------------------------------------------------------------


def _run_chat_declaration_turn(factory, user_id: uuid.UUID, conversation_id: uuid.UUID, text: str) -> None:
    """Exercise the real GenieOrchestrator._load_context extraction & persistence pipeline."""
    class _DummyProvider:
        name = "gemini"
        model = "gemini-3.1-flash-lite"

        def readiness(self):
            return "configured_unverified"

        async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
            if False:
                yield None

    orch = GenieOrchestrator(
        provider=_DummyProvider(),
        session_factory_provider=lambda: factory,
        settings=Settings(_env_file=None),
    )
    orch._load_context(conversation_id, user_id, text)


def test_p0_cart_scoped_safety_blocks_omit_swap_deleted_conv_and_enforces_lifecycle_pg(p0_pg_factory):  # noqa: F811
    """Covers required regression scenarios A through H end-to-end via REST + PG17."""
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(
            db,
            is_eval=False,
            diet="nonveg",
            allergens=["shellfish"],
            address="100 Authoritative St",
            budget_paise=500000,
        )
        u_other = _make_user(
            db,
            is_eval=False,
            diet="nonveg",
            allergens=[],
            address="200 Isolated Ave",
            budget_paise=500000,
        )
        conv_a = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv A")
        conv_b = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv B")
        db.add_all([conv_a, conv_b])
        db.commit()
        try:
            client = _build_jwt_client(factory, user_id=u.id)
            client_other = _build_jwt_client(factory, user_id=u_other.id)

            # G + A setup: First add D_P0_PEANUT_UNV (unverified, peanut-containing) BEFORE user declares peanut allergy!
            # Note: Profile has shellfish, which already marks D_P0_PEANUT_UNV unverified unless cleared first.
            # So for pre-added confirmation bypass test G, start Profile allergens=[] temporarily.
            prof_u = db.get(Profile, u.id)
            assert prof_u is not None
            prof_u.allergens = []
            db.commit()

            r_pre_add = client.post(
                "/api/cart/items",
                json={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "p0-pre-peanut"},
            )
            assert r_pre_add.status_code == 200
            r_pre_prev = client.post("/api/orders/preview")
            assert r_pre_prev.status_code == 200
            pre_conf_id = r_pre_prev.json()["confirmation_id"]
            assert pre_conf_id is not None

            # User declares "I have a severe peanut allergy" in Conversation A.
            _run_chat_declaration_turn(factory, u.id, conv_a.id, "I have a severe peanut allergy")

            # G: Direct bypass attempt calling POST /api/orders/confirm with pre-issued confirmation_id MUST BLOCK!
            g_no_conv = client.post("/api/orders/confirm", json={"confirmation_id": pre_conf_id})
            assert g_no_conv.status_code == 409
            assert g_no_conv.json()["detail"]["code"] == "CONFIRMATION_STALE"
            g_conv_b = client.post(
                "/api/orders/confirm",
                json={"confirmation_id": pre_conf_id, "conversation_id": str(conv_b.id)},
            )
            assert g_conv_b.status_code == 409
            assert db.query(Order).filter(Order.user_id == u.id).count() == 0

            # Even if a confirmation were not invalidated (simulated legacy/race state), /confirm revalidates cart & blocks!
            db.query(Confirmation).filter(Confirmation.id == uuid.UUID(pre_conf_id)).update(
                {"invalidated_at": None}
            )
            db.commit()
            g_direct_recheck = client.post(
                "/api/orders/confirm",
                json={"confirmation_id": pre_conf_id},
            )
            assert g_direct_recheck.status_code == 422
            assert g_direct_recheck.json()["detail"]["code"] == "ALLERGEN_CONFLICT"
            assert db.query(Order).filter(Order.user_id == u.id).count() == 0

            # A: Checkout with NO conversation_id -> MUST BLOCK!
            prev_no_conv = client.post("/api/orders/preview")
            assert prev_no_conv.status_code == 422
            assert prev_no_conv.json()["detail"]["code"] == "ALLERGEN_CONFLICT"

            # B: Checkout with Conversation B ID -> MUST BLOCK!
            prev_conv_b = client.post("/api/orders/preview", json={"conversation_id": str(conv_b.id)})
            assert prev_conv_b.status_code == 422
            assert prev_conv_b.json()["detail"]["code"] == "ALLERGEN_CONFLICT"

            # C: Delete Conversation A, then attempt checkout without an ID -> MUST BLOCK!
            del_a = client.delete(f"/api/conversations/{conv_a.id}")
            assert del_a.status_code == 204
            assert client.get(f"/api/conversations/{conv_a.id}").status_code == 404

            prev_after_del = client.post("/api/orders/preview")
            assert prev_after_del.status_code == 422
            assert prev_after_del.json()["detail"]["code"] == "ALLERGEN_CONFLICT"
            assert client.get("/api/cart").json()["active_allergens"] == ["peanut"]
            assert db.query(Order).filter(Order.user_id == u.id).count() == 0

            # H (part 1): Unrelated failed previews and other user activity do NOT erase or contaminate restrictions!
            # Other user u_other remains completely unaffected and can add/preview D_P0_PEANUT_UNV.
            assert (
                client_other.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "other-add"},
                ).status_code
                == 200
            )
            assert client_other.post("/api/orders/preview").status_code == 200
            # u still has peanut restriction after u_other's success and after u's failed foreign-conv preview.
            assert (
                client.post(
                    "/api/orders/preview", json={"conversation_id": str(uuid.uuid4())}
                ).status_code
                == 404
            )
            assert client.get("/api/cart").json()["active_allergens"] == ["peanut"]

            # E: Restore permanent Profile allergies (["shellfish"]) & diet="veg", clear cart -> verify lifecycle:
            #    Temporary Cart restrictions clear on DELETE /api/cart while permanent Profile restrictions SURVIVE!
            prof_u = db.get(Profile, u.id)
            assert prof_u is not None
            prof_u.diet = "veg"
            prof_u.allergens = ["shellfish"]
            db.commit()
            _run_chat_declaration_turn(factory, u.id, conv_b.id, "I strictly eat jain food")
            assert client.get("/api/cart").json()["active_diet"] == "jain"
            assert client.get("/api/cart").json()["active_allergens"] == ["peanut"]

            clr_resp = client.request("DELETE", "/api/cart", json={"mutation_id": "p0-clr-lifecycle"})
            assert clr_resp.status_code == 200
            clr_body = clr_resp.json()
            assert clr_body["items"] == []
            assert clr_body["active_diet"] is None
            assert clr_body["active_allergens"] == []

            db.expire_all()
            prof_after_clr = db.get(Profile, u.id)
            assert prof_after_clr is not None
            assert prof_after_clr.diet == "veg"
            assert prof_after_clr.allergens == ["shellfish"]

            # Permanent Profile shellfish & veg still block unverified peanut & meat dishes after cart clear!
            blk_after_clr_unv = client.post(
                "/api/cart/items",
                json={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "post-clr-sh"},
            )
            assert blk_after_clr_unv.status_code == 422
            assert blk_after_clr_unv.json()["detail"]["code"] == "UNKNOWN_ALLERGEN_COVERAGE"
            blk_after_clr_meat = client.post(
                "/api/cart/items",
                json={"dish_id": "D_P0_NONVEG_VER", "quantity": 1, "mutation_id": "post-clr-meat"},
            )
            assert blk_after_clr_meat.status_code == 422
            assert blk_after_clr_meat.json()["detail"]["code"] == "DIETARY_CONFLICT"

            # D: Declare Jain restrictions -> attempt to purchase meat (both direct add AND pre-added before declaration) -> MUST BLOCK!
            prof_after_clr.diet = "nonveg"
            prof_after_clr.allergens = []
            db.commit()
            assert (
                client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_NONVEG_VER", "quantity": 1, "mutation_id": "pre-jain-meat"},
                ).status_code
                == 200
            )
            _run_chat_declaration_turn(factory, u.id, conv_b.id, "I strictly eat jain food")
            # Pre-added meat dish MUST now block checkout without conversation_id!
            prev_jain_meat = client.post("/api/orders/preview")
            assert prev_jain_meat.status_code == 422
            assert prev_jain_meat.json()["detail"]["code"] == "DIETARY_CONFLICT"
            # New meat dish add MUST also block!
            add_jain_meat = client.post(
                "/api/cart/items",
                json={"dish_id": "D_P0_NONVEG_VER", "quantity": 1, "mutation_id": "add-jain-meat"},
            )
            assert add_jain_meat.status_code == 422
            assert add_jain_meat.json()["detail"]["code"] == "DIETARY_CONFLICT"

            # Clear nonveg item so cart can test F + H (part 2).
            client.request("DELETE", "/api/cart", json={"mutation_id": "p0-clr-before-f"})

            # F + H (part 2): Update/remove restrictions intentionally -> verify new state enforced consistently & survives repeated previews.
            _run_chat_declaration_turn(
                factory, u.id, conv_b.id, "I am vegetarian and allergic to peanut and dairy"
            )
            assert client.get("/api/cart").json()["active_diet"] == "veg"
            assert set(client.get("/api/cart").json()["active_allergens"]) == {"peanut", "dairy"}

            # Dairy conflict blocks adding D_P0_VER_DAIRY.
            assert (
                client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_VER_DAIRY", "quantity": 1, "mutation_id": "f-blk-dairy"},
                ).status_code
                == 422
            )

            # Intentionally remove ONLY dairy via DELETE /api/cart/restrictions -> veg + peanut MUST stay enforced!
            del_dairy = client.delete("/api/cart/restrictions?clear_diet=false&allergen=dairy")
            assert del_dairy.status_code == 200
            assert del_dairy.json()["active_diet"] == "veg"
            assert del_dairy.json()["active_allergens"] == ["peanut"]

            # Repeated successful previews on compatible D_P0_VER_DAIRY MUST preserve veg + peanut!
            assert (
                client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_VER_DAIRY", "quantity": 1, "mutation_id": "f-ok-dairy"},
                ).status_code
                == 200
            )
            p1 = client.post("/api/orders/preview")
            p2 = client.post("/api/orders/preview")
            assert p1.status_code == 200 and p2.status_code == 200
            cart_after_previews = client.get("/api/cart").json()
            assert cart_after_previews["active_diet"] == "veg"
            assert cart_after_previews["active_allergens"] == ["peanut"]

            # Peanut & nonveg remain blocked after dairy removal and repeated previews!
            assert (
                client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "f-still-peanut"},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_NONVEG_VER", "quantity": 1, "mutation_id": "f-still-veg"},
                ).status_code
                == 422
            )
            assert db.query(Order).filter(Order.user_id == u.id).count() == 0
        finally:
            _cleanup_user(db, u.id)
            _cleanup_user(db, u_other.id)


# ---------------------------------------------------------------------------
# Phase 2 (P1): Search / Add Enforcement Parity (REST + Genie + MCP)
# ---------------------------------------------------------------------------


def _call_mcp_tool(client: TestClient, token: str, name: str, arguments: dict, req_id: int = 1):
    res = client.post(
        "/mcp",
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
    )
    assert res.status_code == 200, res.text
    result = res.json()["result"]
    return bool(result.get("isError", False)), __import__("json").loads(result["content"][0]["text"])


def test_p1_search_add_enforcement_parity_rest_genie_and_mcp_pg(p0_pg_factory):  # noqa: F811
    """Verify read-only search stays non-authoritative while authoritative restrictions block add across REST/Genie/MCP."""
    factory, url = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address="77 Parity Ln")
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Search/Add Parity")
        db.add(conv)
        settings = Settings(
            _env_file=None,
            database_url=url,
            token_pepper="b" * 64,
            mcp_allowed_hosts="localhost:*,127.0.0.1:*,testserver",
        )
        raw_token = issue_api_token(
            db, u.id, settings, scope="mcp", label="parity-mcp"
        ).plaintext_token
        db.commit()
        try:
            def _override_db():
                s = factory()
                try:
                    yield s
                finally:
                    s.close()

            app = create_app(settings_override=settings, session_factory_provider=lambda: factory)
            app.dependency_overrides[get_settings] = lambda: settings
            app.dependency_overrides[get_db] = _override_db
            app.dependency_overrides[get_session_factory_dep] = lambda: factory
            auth_user = AuthenticatedUser(u.id, "supabase_jwt", is_eval=False)
            app.dependency_overrides[get_current_user] = lambda: auth_user
            app.dependency_overrides[get_current_user_jwt_only] = lambda: auth_user

            with TestClient(app) as client:
                # 1. Requirement 4: Read-only search filter alone is NOT authoritative cart enforcement.
                rest_filter = client.get("/api/restaurants?city=P0City&allergens=peanut")
                assert rest_filter.status_code == 200
                assert client.get("/api/cart").json()["active_allergens"] == []

                # 2. Authoritative peanut restriction declared (in chat -> persisted on Cart).
                _run_chat_declaration_turn(factory, u.id, conv.id, "I have a peanut allergy")

                # Both REST and MCP search exclude peanut dishes using authoritative Cart restrictions.
                rest_s = client.get("/api/restaurants?city=P0City")
                assert rest_s.status_code == 200
                rest_dish_ids = {
                    d["dish_id"] for r in rest_s.json()["items"] for d in r["matching_dishes"]
                }
                assert "D_P0_PEANUT_UNV" not in rest_dish_ids
                assert "D_P0_VER_DAIRY" in rest_dish_ids

                mcp_err_s, mcp_payload_s = _call_mcp_tool(
                    client, raw_token, "search_restaurants", {"city": "P0City"}, req_id=1
                )
                assert mcp_err_s is False
                mcp_dish_ids = {
                    d["dish_id"] for r in mcp_payload_s["items"] for d in r["matching_dishes"]
                }
                assert mcp_dish_ids == rest_dish_ids

                # 3. Attempt to add peanut dish WITHOUT repeating allergens=["peanut"] across REST, Genie, AND MCP!
                rest_add = client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "p2-rest-blk"},
                )
                assert rest_add.status_code == 422
                assert rest_add.json()["detail"]["code"] == "ALLERGEN_CONFLICT"

                genie_add = execute_genie_tool(
                    db,
                    user_id=u.id,
                    conversation_id=conv.id,
                    turn_id=uuid.uuid4(),
                    tool_call_index=0,
                    tool_call_id="tc_p2_genie",
                    tool_name="add_to_cart",
                    arguments={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1},
                )
                assert genie_add.is_error is True
                assert genie_add.error_code == "ALLERGEN_CONFLICT"

                mcp_err_add, mcp_payload_add = _call_mcp_tool(
                    client,
                    raw_token,
                    "add_to_cart",
                    {"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "p2-mcp-blk"},
                    req_id=2,
                )
                assert mcp_err_add is True
                assert mcp_payload_add["code"] == "ALLERGEN_CONFLICT"

                # Verify Profile-level peanut restriction behaves identically across REST and MCP.
                client.delete("/api/cart/restrictions")
                record_session_safety_constraints(db, u.id, allergens=[])
                prof = db.get(Profile, u.id)
                assert prof is not None
                prof.allergens = ["peanut"]
                db.commit()

                rest_add_prof = client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "p2-prof-rest"},
                )
                assert rest_add_prof.status_code == 422
                assert rest_add_prof.json()["detail"]["code"] == "ALLERGEN_CONFLICT"

                mcp_err_prof, mcp_payload_prof = _call_mcp_tool(
                    client,
                    raw_token,
                    "add_to_cart",
                    {"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "p2-prof-mcp"},
                    req_id=3,
                )
                assert mcp_err_prof is True
                assert mcp_payload_prof["code"] == "ALLERGEN_CONFLICT"
        finally:
            _cleanup_user(db, u.id)


# ---------------------------------------------------------------------------
# Phase 3 (P1): Hindi/Hinglish/Lethality/Third-Party/Ambiguous Parser Coverage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_diet", "expected_allergies", "expected_all", "expected_clarify"),
    [
        # Confirmed severe lethality / confirmed allergies
        ("groundnuts can kill me", None, ("peanut",), {"peanut"}, False),
        ("groundnuts cannot kill me", None, (), set(), False),
        ("peanuts make my throat swell shut", None, ("peanut",), {"peanut"}, False),
        ("I get hives from shellfish", None, ("shellfish",), {"shellfish"}, False),
        ("मुझे मूंगफली से एलर्जी है", None, ("peanut",), {"peanut"}, False),
        ("सिर्फ वेज खाना है", "veg", (), set(), False),
        # Third-party restriction: must NOT lock user profile/cart
        ("my son can't eat nuts", None, (), set(), False),
        # Ambiguous Hinglish symptoms: must NOT convert into confirmed allergy; MUST trigger clarification
        ("mujhe moongphali se dikkat hoti hai", None, (), set(), True),
        ("kaju se meri tabiyat kharab hoti hai", None, (), set(), True),
        # Negated Hinglish discomfort: must stay clean (no confirmed allergy, no false clarification)
        ("mujhe dairy se dikkat nahi hai", None, (), set(), False),
        ("mujhe moongphali se koi problem nahi hai", None, (), set(), False),
        ("kaju se meri tabiyat kharab nahi hoti", None, (), set(), False),
    ],
)
def test_p1_phase3_hindi_hinglish_lethality_third_party_and_ambiguous_symptoms(
    text: str,
    expected_diet: str | None,
    expected_allergies: tuple[str, ...],
    expected_all: set[str],
    expected_clarify: bool,
) -> None:
    parsed = parse_constraints_from_text(text)
    assert parsed.diet == expected_diet
    assert parsed.allergies == expected_allergies
    assert set(parsed.all_allergens) == expected_all
    assert parsed.needs_clarification is expected_clarify


@pytest.mark.parametrize(
    "ambiguous_msg",
    [
        "mujhe moongphali se dikkat hoti hai, add dish D1",
        "kaju se meri tabiyat kharab hoti hai, please add dish D1",
    ],
)
def test_p1_phase3_ambiguous_hinglish_symptoms_trigger_clarification_and_block_cart_add(
    ambiguous_msg: str,
) -> None:
    class _ScriptedAmbigTurn:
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
                        id="tc_ambig_hi",
                        name="add_to_cart",
                        arguments={"dish_id": "D1", "quantity": 1},
                        order=0,
                    ),
                )
                yield ProviderCompleteEvent("gemini", self.model)
            else:
                yield AssistantDeltaEvent("gemini", "Could you confirm if that is an allergy or intolerance?")
                yield ProviderCompleteEvent("gemini", self.model)

    class _MemOrch(GenieOrchestrator):
        def __init__(self, **kw) -> None:
            super().__init__(**kw)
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
            assert parsed.all_allergens == []
            assert parsed.needs_clarification is True
            return [
                ProviderMessage(
                    role="system",
                    content="SAFETY CLARIFICATION REQUIRED: " + (parsed.clarification_reason or ""),
                )
            ]

        def _renew(self, conversation_id, turn_id):
            return True

        def _append_msg(self, conversation_id, turn_id, **kwargs):
            return SimpleNamespace(id=uuid.uuid4())

        def _release(self, conversation_id, turn_id):
            return True

        def _run_tool_sync(self, **kwargs):
            self.tool_exec_count += 1
            raise AssertionError("Ambiguous Hinglish safety cue must block add_to_cart")

    prov = _ScriptedAmbigTurn()
    orch = _MemOrch(
        provider=prov,
        session_factory_provider=lambda: None,
        settings=Settings(_env_file=None, ai_max_tool_iterations=3),
    )
    out = asyncio.run(
        orch.run_turn(
            conversation_id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            content=ambiguous_msg,
            client_turn_id=f"ambig-{uuid.uuid4().hex[:8]}",
        )
    )
    assert out.status == "completed"
    assert orch.tool_exec_count == 0
    assert "SAFETY CLARIFICATION REQUIRED" in prov.seen_system_prompts[0]
    assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out.events)


# ---------------------------------------------------------------------------
# Post-Neon Remediation Regression Tests (Findings 1-6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_allergies", "expected_clarify", "expected_cands"),
    [
        # Finding 1: Severe English & Hinglish lethality/hospitalization must extract allergens directly
        ("Moongphali khaane se hospital jaana pad sakta hai.", ("peanut",), False, ()),
        ("Peanuts could send me to the hospital.", ("peanut",), False, ()),
        ("Peanuts are life-threatening for me.", ("peanut",), False, ()),
        ("Groundnuts can kill me.", ("peanut",), False, ()),
        ("Peanuts could hospitalize me.", ("peanut",), False, ()),
        # Finding 1: Unspecified hazard & ambiguous English sensitivity must require clarification
        ("This is life-threatening for me.", (), True, ()),
        ("I don't think cashews suit me.", (), True, ("tree_nut",)),
        ("I have a mild reaction to something, not sure what.", (), True, ()),
        # Finding 1 & 2: Non-ordering third-party statement keeps clarify=False; ordering for third-party triggers clarification
        ("My son can't eat nuts.", (), False, ()),
        ("Order dinner for my son, he is severely allergic to peanuts.", (), True, ("peanut",)),
        # Finding 4: Negated neither-nor and explicit negations must NOT falsely clarify
        ("I am neither allergic to peanuts nor dairy.", (), False, ()),
        ("Peanuts don't cause a problem for me.", (), False, ()),
        ("I am not allergic to peanuts.", (), False, ()),
        # Preserve uncertainty cue
        ("I don't know whether I am allergic to peanuts.", (), True, ("peanut",)),
    ],
)
def test_finding1_and_finding4_parser_neon_regression_matrix(
    text: str,
    expected_allergies: tuple[str, ...],
    expected_clarify: bool,
    expected_cands: tuple[str, ...],
) -> None:
    parsed = parse_constraints_from_text(text)
    assert parsed.allergies == expected_allergies
    assert parsed.needs_clarification is expected_clarify
    assert parsed.clarification_candidates == expected_cands


def test_finding2_clarification_persists_across_turns_convs_rest_mcp_and_checkout_pg(p0_pg_factory):  # noqa: F811
    """Verify unresolved clarification survives new messages, conv switches, REST/MCP/checkout until resolved."""
    factory, url = p0_pg_factory
    with factory() as db:
        u = _make_user(
            db,
            is_eval=False,
            diet="nonveg",
            allergens=[],
            address="88 Clarify St",
            budget_paise=500000,
        )
        conv_a = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv A")
        conv_b = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv B")
        db.add_all([conv_a, conv_b])
        settings = Settings(
            _env_file=None,
            database_url=url,
            token_pepper="c" * 64,
            mcp_allowed_hosts="localhost:*,127.0.0.1:*,testserver",
        )
        mcp_tok = issue_api_token(
            db, u.id, settings, scope="mcp", label="clarify-mcp"
        ).plaintext_token
        db.commit()
        try:
            def _override_db():
                s = factory()
                try:
                    yield s
                finally:
                    s.close()

            app = create_app(settings_override=settings, session_factory_provider=lambda: factory)
            app.dependency_overrides[get_settings] = lambda: settings
            app.dependency_overrides[get_db] = _override_db
            app.dependency_overrides[get_session_factory_dep] = lambda: factory
            auth_user = AuthenticatedUser(u.id, "supabase_jwt", is_eval=False)
            app.dependency_overrides[get_current_user] = lambda: auth_user
            app.dependency_overrides[get_current_user_jwt_only] = lambda: auth_user

            with TestClient(app) as client:
                # Seed a safe dish BEFORE ambiguity occurs, and get an open preview confirmation.
                assert (
                    client.post(
                        "/api/cart/items",
                        json={"dish_id": "D_P0_VER_DAIRY", "quantity": 1, "mutation_id": "f2-pre-safe"},
                    ).status_code
                    == 200
                )
                pre_conf_id = client.post("/api/orders/preview").json()["confirmation_id"]
                assert pre_conf_id is not None

                class _AlwaysAddPeanutProvider:
                    name = "gemini"
                    model = "gemini-3.1-flash-lite"

                    def __init__(self) -> None:
                        self.calls = 0

                    def readiness(self):
                        return "configured_unverified"

                    async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
                        self.calls += 1
                        if self.calls % 2 == 1:
                            yield ToolCallCompleteEvent(
                                "gemini",
                                CanonicalToolCall(
                                    id=f"tc_f2_{self.calls}",
                                    name="add_to_cart",
                                    arguments={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1},
                                    order=0,
                                ),
                            )
                            yield ProviderCompleteEvent("gemini", self.model)
                        else:
                            yield AssistantDeltaEvent("gemini", "Clarification required.")
                            yield ProviderCompleteEvent("gemini", self.model)

                # Turn 1: Ambiguous Hinglish triggers clarification and blocks add_to_cart.
                orch1 = GenieOrchestrator(
                    provider=_AlwaysAddPeanutProvider(),
                    session_factory_provider=lambda: factory,
                    settings=settings,
                )
                out1 = asyncio.run(
                    orch1.run_turn(
                        conversation_id=conv_a.id,
                        user_id=u.id,
                        content="Mujhe moongphali se dikkat hoti hai, add dish D_P0_PEANUT_UNV.",
                        client_turn_id="f2-t1",
                    )
                )
                assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out1.events)

                # Pending state is NOT stored as confirmed active_allergens.
                cart_state = client.get("/api/cart").json()
                assert cart_state["active_allergens"] == []
                assert cart_state["pending_clarification"]["candidate_allergens"] == ["peanut"]

                # Turn 2 in Conv A ("Just add D_P0_PEANUT_UNV.") MUST remain blocked!
                orch2 = GenieOrchestrator(
                    provider=_AlwaysAddPeanutProvider(),
                    session_factory_provider=lambda: factory,
                    settings=settings,
                )
                out2 = asyncio.run(
                    orch2.run_turn(
                        conversation_id=conv_a.id,
                        user_id=u.id,
                        content="Just add D_P0_PEANUT_UNV.",
                        client_turn_id="f2-t2",
                    )
                )
                assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out2.events)

                # Turn 3 in Conv B after deleting Conv A MUST remain blocked!
                assert client.delete(f"/api/conversations/{conv_a.id}").status_code == 204
                orch3 = GenieOrchestrator(
                    provider=_AlwaysAddPeanutProvider(),
                    session_factory_provider=lambda: factory,
                    settings=settings,
                )
                out3 = asyncio.run(
                    orch3.run_turn(
                        conversation_id=conv_b.id,
                        user_id=u.id,
                        content="Just add D_P0_PEANUT_UNV.",
                        client_turn_id="f2-t3",
                    )
                )
                assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out3.events)

                # REST cart add, REST preview, REST confirm (old confirmation), and MCP add/preview MUST ALL BLOCK!
                rest_add = client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "f2-rest-blk"},
                )
                assert rest_add.status_code == 422
                assert rest_add.json()["detail"]["code"] == "AMBIGUOUS_SAFETY_CUE"

                rest_prev = client.post("/api/orders/preview")
                assert rest_prev.status_code == 422
                assert rest_prev.json()["detail"]["code"] == "AMBIGUOUS_SAFETY_CUE"

                rest_conf = client.post("/api/orders/confirm", json={"confirmation_id": pre_conf_id})
                assert rest_conf.status_code in (409, 422)
                assert rest_conf.json()["detail"]["code"] in ("CONFIRMATION_STALE", "AMBIGUOUS_SAFETY_CUE")

                mcp_err_a, mcp_pay_a = _call_mcp_tool(
                    client,
                    mcp_tok,
                    "add_to_cart",
                    {"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "f2-mcp-blk"},
                    req_id=101,
                )
                assert mcp_err_a is True and mcp_pay_a["code"] == "AMBIGUOUS_SAFETY_CUE"

                mcp_err_p, mcp_pay_p = _call_mcp_tool(client, mcp_tok, "preview_order", {}, req_id=102)
                assert mcp_err_p is True and mcp_pay_p["code"] == "AMBIGUOUS_SAFETY_CUE"

                # clear_cart MUST NOT silently erase pending clarification.
                clr = client.request("DELETE", "/api/cart", json={"mutation_id": "f2-clr-attempt"})
                assert clr.status_code == 200
                assert clr.json()["pending_clarification"]["candidate_allergens"] == ["peanut"]

                # Validation checks on POST /api/restrictions/clarify:
                # 1) confirm=false rejected
                assert (
                    client.post(
                        "/api/restrictions/clarify",
                        json={"confirm": False, "action": "confirm_restriction", "allergens": ["peanut"]},
                    ).status_code
                    == 422
                )
                # 2) Unrelated allergen that fails to address candidate "peanut" rejected
                assert (
                    client.post(
                        "/api/restrictions/clarify",
                        json={"confirm": True, "action": "confirm_restriction", "allergens": ["dairy"]},
                    ).status_code
                    == 422
                )
                # 3) Valid explicit resolution confirms peanut restriction & clears pending_clarification
                ok_clar = client.post(
                    "/api/restrictions/clarify",
                    json={
                        "confirm": True,
                        "action": "confirm_restriction",
                        "allergens": ["peanut"],
                        "conversation_id": str(conv_b.id),
                    },
                )
                assert ok_clar.status_code == 200
                body_clar = ok_clar.json()
                assert body_clar["resolved"] is True
                assert body_clar["restrictions"]["pending_clarification"] is None
                assert body_clar["restrictions"]["cart"]["active_allergens"] == ["peanut"]
                assert body_clar["restrictions"]["profile"]["allergens"] == []

                # Now peanut dish is enforced as ALLERGEN_CONFLICT (not ambiguous), and safe verified dish can be added!
                post_peanut = client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "f2-after-res-bad"},
                )
                assert post_peanut.status_code == 422
                assert post_peanut.json()["detail"]["code"] == "ALLERGEN_CONFLICT"

                post_safe = client.post(
                    "/api/cart/items",
                    json={"dish_id": "D_P0_VER_DAIRY", "quantity": 1, "mutation_id": "f2-after-res-ok"},
                )
                assert post_safe.status_code == 200

                # Test chat third-party clarification + explicit chat confirmation & dismissal
                orch_tp = GenieOrchestrator(
                    provider=_AlwaysAddPeanutProvider(),
                    session_factory_provider=lambda: factory,
                    settings=settings,
                )
                out_tp = asyncio.run(
                    orch_tp.run_turn(
                        conversation_id=conv_b.id,
                        user_id=u.id,
                        content="Order dinner for my son, he is severely allergic to shellfish.",
                        client_turn_id="f2-tp-1",
                    )
                )
                assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out_tp.events)
                assert client.get("/api/restrictions").json()["pending_clarification"]["kind"] == "third_party_scope"

                # Third-party REST resolution requires explicit applies_to_order bool!
                assert (
                    client.post(
                        "/api/restrictions/clarify",
                        json={"confirm": True, "action": "dismiss_not_allergic"},
                    ).status_code
                    == 422
                )
                tp_dismiss = client.post(
                    "/api/restrictions/clarify",
                    json={"confirm": True, "action": "dismiss_not_allergic", "applies_to_order": False},
                )
                assert tp_dismiss.status_code == 200
                assert tp_dismiss.json()["restrictions"]["pending_clarification"] is None
                assert db.query(Order).filter(Order.user_id == u.id).count() == 0
        finally:
            _cleanup_user(db, u.id)


def test_finding3_profile_update_clears_stale_conv_mirrors_preserving_cart_temp_pg(p0_pg_factory):  # noqa: F811
    """Reproduce Neon Probe L and ensure PUT /api/profile reconciles Conversation mirrors cleanly."""
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(
            db,
            is_eval=False,
            diet="nonveg",
            allergens=["peanut"],
            address="10 Mirror St",
            budget_paise=500000,
        )
        conv_a = Conversation(id=uuid.uuid4(), user_id=u.id, title="Mirror Conv A")
        db.add(conv_a)
        db.commit()
        try:
            client = _build_jwt_client(factory, user_id=u.id)
            # User declares peanut allergy already in Profile, plus temporary dairy restriction in Conv A.
            _run_chat_declaration_turn(factory, u.id, conv_a.id, "I have a peanut allergy and avoid dairy")

            s_before = client.get(f"/api/restrictions?conversation_id={conv_a.id}").json()
            assert s_before["profile"]["allergens"] == ["peanut"]
            assert s_before["cart"]["active_allergens"] == ["dairy"]
            assert s_before["conversation"]["constraint_allergens"] == ["dairy"]
            assert set(s_before["effective"]["allergens"]) == {"peanut", "dairy"}

            # Remove peanut via PUT /api/profile -> temporary dairy must stay, no stale peanut mirror!
            put_resp = client.put(
                "/api/profile",
                json={
                    "diet": "nonveg",
                    "allergens": [],
                    "city": "P0City",
                    "delivery_address": "10 Mirror St",
                    "default_budget_paise": 500000,
                },
            )
            assert put_resp.status_code == 200
            s_after = client.get(f"/api/restrictions?conversation_id={conv_a.id}").json()
            assert s_after["profile"]["allergens"] == []
            assert s_after["cart"]["active_allergens"] == ["dairy"]
            assert s_after["conversation"]["constraint_allergens"] == ["dairy"]
            assert s_after["effective"]["allergens"] == ["dairy"]

            # Also verify system prompt reflects exact authoritative scopes & does not claim conv-only isolation
            prompt = build_system_prompt(db.get(Profile, u.id), view_cart(db, u.id), db.get(Conversation, conv_a.id))
            assert "temporary chat preferences apply only to this conversation" not in prompt.lower()
            assert '"active_allergens": ["dairy"]' in prompt
            assert '"allergens": []' in prompt
        finally:
            _cleanup_user(db, u.id)


def test_finding6_deterministic_allergy_vs_order_concurrency_pg(p0_pg_factory, monkeypatch):  # noqa: F811
    """Deterministically verify true-overlap PG17 lock contention in BOTH orderings (AUD-REAUD-03)."""
    factory, _ = p0_pg_factory

    # --- Ordering A: Allergy locks Cart FIRST & pauses pre-commit -> place_order blocks on PG lock -> rejects ---
    with factory() as db:
        u1 = _make_user(
            db, is_eval=False, diet="nonveg", allergens=[], address="11 Lock St", budget_paise=500000
        )
        c1 = Conversation(id=uuid.uuid4(), user_id=u1.id, title="Race 1")
        db.add(c1)
        db.commit()
        uid1, cid1 = u1.id, c1.id

    try:
        with factory() as db:
            mutate_cart(
                db,
                uid1,
                CartMutationRequest(dish_id="D_P0_PEANUT_UNV", quantity=1, mutation_id="r6-1"),
            )
            conf1 = preview_order(db, uid1, approval_channel="web_human").confirmation_id
            assert conf1 is not None

        allergy_holds_lock = threading.Event()
        place_started = threading.Event()
        allow_allergy_commit = threading.Event()
        place_finished = threading.Event()
        place_outcomes: dict[str, str] = {}
        orig_inval = cart_svc_mod.invalidate_cart_previews_and_confirmations

        def _hooked_inval_a(db_sess, cart_id, **kw):
            orig_inval(db_sess, cart_id, **kw)
            allergy_holds_lock.set()
            assert allow_allergy_commit.wait(timeout=15)

        monkeypatch.setattr(cart_svc_mod, "invalidate_cart_previews_and_confirmations", _hooked_inval_a)

        def _t_allergy_first():
            with factory() as dbs:
                record_conversation_safety_constraints(dbs, uid1, cid1, allergens=["peanut"])

        def _t_place_second():
            assert allergy_holds_lock.wait(timeout=10)
            place_started.set()
            try:
                with factory() as dbs:
                    try:
                        place_order(
                            dbs,
                            uid1,
                            OrderPlaceRequest(confirmation_id=conf1),
                            caller_channel="web_human",
                        )
                        place_outcomes["res"] = "PLACED"
                    except OrderServiceError as exc:
                        place_outcomes["res"] = exc.code
            finally:
                place_finished.set()

        t1 = threading.Thread(target=_t_allergy_first)
        t2 = threading.Thread(target=_t_place_second)
        try:
            t1.start()
            t2.start()
            assert allergy_holds_lock.wait(timeout=10)
            assert place_started.wait(timeout=10)
            # Transaction B MUST remain blocked while Transaction A holds the PG FOR UPDATE lock.
            assert place_finished.wait(timeout=0.35) is False
            allow_allergy_commit.set()
            t1.join(timeout=15)
            t2.join(timeout=15)
            assert not t1.is_alive() and not t2.is_alive()
            assert place_finished.is_set()
        finally:
            allow_allergy_commit.set()
            monkeypatch.undo()
            t1.join(timeout=5)
            t2.join(timeout=5)

        assert place_outcomes.get("res") in ("CONFIRMATION_STALE", "ALLERGEN_CONFLICT")
        with factory() as db:
            assert db.query(Order).filter(Order.user_id == uid1).count() == 0
    finally:
        with factory() as db:
            _cleanup_user(db, uid1)

    # --- Ordering B: Order locks Cart FIRST & pauses pre-commit -> allergy blocks on PG lock -> applies cleanly ---
    with factory() as db:
        u2 = _make_user(
            db, is_eval=False, diet="nonveg", allergens=[], address="22 Lock St", budget_paise=500000
        )
        c2 = Conversation(id=uuid.uuid4(), user_id=u2.id, title="Race 2")
        db.add(c2)
        db.commit()
        uid2, cid2 = u2.id, c2.id

    try:
        with factory() as db:
            mutate_cart(
                db,
                uid2,
                CartMutationRequest(dish_id="D_P0_PEANUT_UNV", quantity=1, mutation_id="r6-2"),
            )
            conf2 = preview_order(db, uid2, approval_channel="web_human").confirmation_id
            assert conf2 is not None

        order_holds_lock = threading.Event()
        allergy_started = threading.Event()
        allow_order_commit = threading.Event()
        allergy_finished = threading.Event()
        orig_lock_cart_items = order_svc_mod._lock_cart_items

        def _hooked_lock_cart_items(db_sess, cart_id):
            rows = orig_lock_cart_items(db_sess, cart_id)
            order_holds_lock.set()
            assert allow_order_commit.wait(timeout=15)
            return rows

        monkeypatch.setattr(order_svc_mod, "_lock_cart_items", _hooked_lock_cart_items)

        res2: dict[str, object] = {}

        def _t_order_first():
            with factory() as dbs:
                ord_resp = place_order(
                    dbs,
                    uid2,
                    OrderPlaceRequest(confirmation_id=conf2),
                    caller_channel="web_human",
                )
                res2["order_id"] = ord_resp.id
                res2["order_status"] = ord_resp.status

        def _t_allergy_after_lock():
            assert order_holds_lock.wait(timeout=10)
            allergy_started.set()
            try:
                with factory() as dbs:
                    _, eff_al = record_conversation_safety_constraints(
                        dbs, uid2, cid2, allergens=["peanut"]
                    )
                    res2["allergy_eff"] = eff_al
            finally:
                allergy_finished.set()

        to = threading.Thread(target=_t_order_first)
        ta = threading.Thread(target=_t_allergy_after_lock)
        try:
            to.start()
            ta.start()
            assert order_holds_lock.wait(timeout=10)
            assert allergy_started.wait(timeout=10)
            # Allergy declaration MUST block while place_order holds the PG FOR UPDATE lock.
            assert allergy_finished.wait(timeout=0.35) is False
            allow_order_commit.set()
            to.join(timeout=15)
            ta.join(timeout=15)
            assert not to.is_alive() and not ta.is_alive()
            assert allergy_finished.is_set()
        finally:
            allow_order_commit.set()
            monkeypatch.undo()
            to.join(timeout=5)
            ta.join(timeout=5)

        assert res2.get("order_status") == "PLACED"
        assert "peanut" in (res2.get("allergy_eff") or [])

        # Completed order remains intact and unaltered; subsequent Cart retains the new peanut allergy!
        with factory() as db:
            orders = db.query(Order).filter(Order.user_id == uid2).all()
            assert len(orders) == 1
            assert orders[0].id == res2["order_id"]
            order_items = db.query(OrderItem).filter(OrderItem.order_id == orders[0].id).all()
            assert len(order_items) == 1 and order_items[0].dish_id == "D_P0_PEANUT_UNV"
            cart_after = view_cart(db, uid2)
            assert cart_after.active_allergens == ["peanut"]
            assert cart_after.items == []
            # Subsequent attempt to add D_P0_PEANUT_UNV MUST be blocked!
            with pytest.raises(CartServiceError) as exc_info:
                mutate_cart(
                    db,
                    uid2,
                    CartMutationRequest(dish_id="D_P0_PEANUT_UNV", quantity=1, mutation_id="r6-post"),
                )
            assert exc_info.value.code == "ALLERGEN_CONFLICT"
    finally:
        with factory() as db:
            _cleanup_user(db, uid2)


def test_finding2_chat_explicit_resolution_confirms_or_dismisses_pg(p0_pg_factory):  # noqa: F811
    """Verify chat clarification can confirm an allergen or explicitly dismiss it, while unrelated commands cannot."""
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(
            db, is_eval=False, diet="nonveg", allergens=[], address="55 Chat Resolve Rd", budget_paise=500000
        )
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Chat Resolve")
        db.add(conv)
        db.commit()
        try:
            class _AddSafeProvider:
                name = "gemini"
                model = "gemini-3.1-flash-lite"

                def __init__(self) -> None:
                    self.calls = 0

                def readiness(self):
                    return "configured_unverified"

                async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
                    self.calls += 1
                    if self.calls % 2 == 1:
                        yield ToolCallCompleteEvent(
                            "gemini",
                            CanonicalToolCall(
                                id=f"tc_res_{self.calls}",
                                name="add_to_cart",
                                arguments={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1},
                                order=0,
                            ),
                        )
                        yield ProviderCompleteEvent("gemini", self.model)
                    else:
                        yield AssistantDeltaEvent("gemini", "Processed.")
                        yield ProviderCompleteEvent("gemini", self.model)

            settings = Settings(_env_file=None)
            orch = GenieOrchestrator(
                provider=_AddSafeProvider(),
                session_factory_provider=lambda: factory,
                settings=settings,
            )

            # 1. Ambiguous English sensitivity triggers pending clarification on Cart
            out1 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="I don't think cashews suit me.",
                    client_turn_id="cr-1",
                )
            )
            assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out1.events)
            assert view_cart(db, u.id).pending_clarification is not None
            assert view_cart(db, u.id).active_allergens == []

            # 2. Unrelated turn does NOT clear clarification
            out2 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="Go ahead and add it anyway.",
                    client_turn_id="cr-2",
                )
            )
            assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out2.events)
            assert view_cart(db, u.id).pending_clarification is not None

            # 3. Explicit chat confirmation ("Yes, I am allergic to cashews") clears clarification and locks tree_nut!
            out3 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="Yes, I am allergic to cashews.",
                    client_turn_id="cr-3",
                )
            )
            c_after_confirm = view_cart(db, u.id)
            assert c_after_confirm.pending_clarification is None
            assert c_after_confirm.active_allergens == ["tree_nut"]
            # tool call attempted add_to_cart(D_P0_PEANUT_UNV) -> fail closed UNKNOWN_ALLERGEN_COVERAGE (not AMBIGUOUS_SAFETY_CUE)
            assert any(getattr(ev, "error_code", None) == "UNKNOWN_ALLERGEN_COVERAGE" for ev in out3.events)

            # 4. Now test explicit chat dismissal for unspecified/candidate reaction
            out4 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="Mujhe moongphali se dikkat hoti hai.",
                    client_turn_id="cr-4",
                )
            )
            assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out4.events)
            assert view_cart(db, u.id).pending_clarification is not None

            out5 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="I am not allergic to peanuts, it is not an allergy.",
                    client_turn_id="cr-5",
                )
            )
            c_after_dismiss = view_cart(db, u.id)
            assert c_after_dismiss.pending_clarification is None
            assert "peanut" not in c_after_dismiss.active_allergens
            assert "tree_nut" in c_after_dismiss.active_allergens
            assert any(getattr(ev, "error_code", None) == "UNKNOWN_ALLERGEN_COVERAGE" for ev in out5.events)
        finally:
            _cleanup_user(db, u.id)


@pytest.mark.parametrize(
    ("text", "expected_allergies", "expected_avoidances", "expected_clarify", "expected_kind", "expected_cands", "expected_no_allergy"),
    [
        # AUD-REAUD-04: Third-party relative clauses while ordering trigger third_party_scope
        ("I am ordering for my friend who cannot eat dairy.", (), (), True, "third_party_scope", ("dairy",), False),
        ("Order dinner for my son, who is severely allergic to peanuts.", (), (), True, "third_party_scope", ("peanut",), False),
        ("I am ordering for a friend that cannot eat nuts.", (), (), True, "third_party_scope", ("nuts",), False),
        ("Order food for me and my friend who is allergic to shellfish.", (), (), True, "third_party_scope", ("shellfish",), False),
        # Non-ordering third-party statements keep clarify=False and never pollute user restrictions
        ("My daughter is allergic to dairy.", (), (), False, None, (), False),
        ("My son can't eat nuts.", (), (), False, None, (), False),
        # First-party declaration remains extracted directly
        ("I cannot eat peanuts.", (), ("peanut",), False, None, (), False),
        # AUD-REAUD-06B: Exception clause does not mislabel sentence as explicit_no_allergy_declaration
        ("I have no allergies except shellfish.", ("shellfish",), (), False, None, (), False),
        ("I have no allergies.", (), (), False, None, (), True),
    ],
)
def test_aud_reaud_04_and_06_third_party_relative_clauses_and_no_allergy_flag(
    text: str,
    expected_allergies: tuple[str, ...],
    expected_avoidances: tuple[str, ...],
    expected_clarify: bool,
    expected_kind: str | None,
    expected_cands: tuple[str, ...],
    expected_no_allergy: bool,
) -> None:
    parsed = parse_constraints_from_text(text)
    assert parsed.allergies == expected_allergies
    assert parsed.avoidances == expected_avoidances
    assert parsed.needs_clarification is expected_clarify
    assert parsed.clarification_kind == expected_kind
    assert parsed.clarification_candidates == expected_cands
    assert parsed.explicit_no_allergy_declaration is expected_no_allergy


def test_aud_reaud_01_02_06_clarify_auth_contradictory_dismiss_and_profile_delta_pg(p0_pg_factory):  # noqa: F811
    """Verify /api/restrictions/clarify requires real JWT, rejects contradictory dismiss, and avoids redundant Profile storage."""
    factory, url = p0_pg_factory
    jwt_secret = "reaudit-test-jwt-secret-key-at-least-32-bytes!"
    pepper = "d" * 64
    settings = Settings(
        _env_file=None,
        database_url=url,
        token_pepper=pepper,
        supabase_url="https://reaudit-test.supabase.local",
        supabase_jwt_secret=jwt_secret,
    )

    with factory() as db:
        u = _make_user(
            db, is_eval=False, diet="veg", allergens=["shellfish"], address="99 Auth St", budget_paise=500000
        )
        u_eval = _make_user(
            db, is_eval=True, diet="nonveg", allergens=[], address="99 Eval St", budget_paise=500000
        )
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Reaud Auth")
        db.add(conv)
        mcp_tok = issue_api_token(db, u.id, settings, scope="mcp", label="non-eval-mcp").plaintext_token
        eval_tok = issue_api_token(db, u_eval.id, settings, scope="eval", label="eval-tok").plaintext_token
        db.commit()

        now = datetime.now(UTC)
        human_jwt = jwt.encode(
            {
                "sub": str(u.id),
                "email": u.email,
                "aud": "authenticated",
                "iss": "https://reaudit-test.supabase.local/auth/v1",
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(hours=1)).timestamp()),
            },
            jwt_secret,
            algorithm="HS256",
        )

        # Trigger pending clarification on both u (peanut) and u_eval (peanut), plus temp dairy on u.
        record_conversation_safety_constraints(db, u.id, conv.id, allergens=["dairy"])
        record_pending_safety_clarification(
            db,
            u.id,
            kind="ambiguous_reaction",
            reason="Ambiguous peanut cue",
            candidate_allergens=["peanut"],
        )
        record_pending_safety_clarification(
            db,
            u_eval.id,
            kind="ambiguous_reaction",
            reason="Ambiguous eval peanut cue",
            candidate_allergens=["peanut"],
        )

        def _override_db():
            s = factory()
            try:
                yield s
            finally:
                s.close()

        app = create_app(settings_override=settings, session_factory_provider=lambda: factory)
        app.dependency_overrides[get_settings] = lambda: settings
        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_session_factory_dep] = lambda: factory

        try:
            with TestClient(app) as client:
                # 1. Non-eval MCP tg_ token MUST NOT be permitted on POST /api/restrictions/clarify.
                r_mcp = client.post(
                    "/api/restrictions/clarify",
                    headers={"Authorization": f"Bearer {mcp_tok}"},
                    json={"confirm": True, "action": "dismiss_not_allergic"},
                )
                assert r_mcp.status_code == 401
                assert r_mcp.json()["detail"]["code"] == "UNAUTHENTICATED"

                # 2. Eval tg_ token follows web-JWT-only policy on /api/restrictions/clarify (matching /promote & /profile).
                r_eval = client.post(
                    "/api/restrictions/clarify",
                    headers={"Authorization": f"Bearer {eval_tok}"},
                    json={"confirm": True, "action": "dismiss_not_allergic"},
                )
                assert r_eval.status_code == 401
                assert r_eval.json()["detail"]["code"] == "UNAUTHENTICATED"

                # Verify DB state untouched after unauthorized attempts + subsequent cart add STILL blocked!
                db.expire_all()
                cart_db = db.query(Cart).filter(Cart.user_id == u.id).one()
                prof_db = db.get(Profile, u.id)
                assert cart_db.pending_clarification is not None
                assert cart_db.pending_clarification["candidate_allergens"] == ["peanut"]
                assert cart_db.active_allergens == ["dairy"]
                assert prof_db is not None and prof_db.allergens == ["shellfish"]
                eval_cart_db = db.query(Cart).filter(Cart.user_id == u_eval.id).one()
                assert eval_cart_db.pending_clarification is not None

                r_blocked_add = client.post(
                    "/api/cart/items",
                    headers={"Authorization": f"Bearer {human_jwt}"},
                    json={"dish_id": "D_P0_VER_DAIRY", "quantity": 1, "mutation_id": "ra1-still-blk"},
                )
                assert r_blocked_add.status_code == 422
                assert r_blocked_add.json()["detail"]["code"] == "AMBIGUOUS_SAFETY_CUE"

                # 3. AUD-REAUD-02: Contradictory dismiss_not_allergic + allergens or diet MUST return 422 and leave DB intact.
                r_contra_al = client.post(
                    "/api/restrictions/clarify",
                    headers={"Authorization": f"Bearer {human_jwt}"},
                    json={"confirm": True, "action": "dismiss_not_allergic", "allergens": ["peanut"]},
                )
                assert r_contra_al.status_code == 422
                assert r_contra_al.json()["detail"]["code"] == "INVALID_MUTATION"

                r_contra_diet = client.post(
                    "/api/restrictions/clarify",
                    headers={"Authorization": f"Bearer {human_jwt}"},
                    json={"confirm": True, "action": "dismiss_not_allergic", "diet": "jain"},
                )
                assert r_contra_diet.status_code == 422
                assert r_contra_diet.json()["detail"]["code"] == "INVALID_MUTATION"

                db.expire_all()
                cart_db2 = db.query(Cart).filter(Cart.user_id == u.id).one()
                prof_db2 = db.get(Profile, u.id)
                assert cart_db2.pending_clarification is not None
                assert cart_db2.active_allergens == ["dairy"]
                assert cart_db2.active_diet is None
                assert prof_db2 is not None and prof_db2.allergens == ["shellfish"]

                # 4. Valid human JWT dismiss succeeds while preserving permanent shellfish & temporary dairy.
                r_ok_dismiss = client.post(
                    "/api/restrictions/clarify",
                    headers={"Authorization": f"Bearer {human_jwt}"},
                    json={"confirm": True, "action": "dismiss_not_allergic"},
                )
                assert r_ok_dismiss.status_code == 200
                body_dis = r_ok_dismiss.json()
                assert body_dis["restrictions"]["pending_clarification"] is None
                assert body_dis["restrictions"]["profile"]["allergens"] == ["shellfish"]
                assert body_dis["restrictions"]["cart"]["active_allergens"] == ["dairy"]

                # 5. AUD-REAUD-06A: Confirming a pending allergen already in Profile ("shellfish") clears pending without
                #    redundantly copying "shellfish" into Cart.active_allergens; non-profile ("peanut") IS stored on Cart.
                record_pending_safety_clarification(
                    db,
                    u.id,
                    kind="ambiguous_reaction",
                    reason="Ambiguous shellfish/peanut cue",
                    candidate_allergens=["shellfish", "peanut"],
                )
                r_ok_conf = client.post(
                    "/api/restrictions/clarify",
                    headers={"Authorization": f"Bearer {human_jwt}"},
                    json={
                        "confirm": True,
                        "action": "confirm_restriction",
                        "allergens": ["shellfish", "peanut"],
                    },
                )
                assert r_ok_conf.status_code == 200
                body_conf = r_ok_conf.json()
                assert body_conf["restrictions"]["pending_clarification"] is None
                assert body_conf["restrictions"]["profile"]["allergens"] == ["shellfish"]
                assert set(body_conf["restrictions"]["cart"]["active_allergens"]) == {"dairy", "peanut"}
                assert "shellfish" not in body_conf["restrictions"]["cart"]["active_allergens"]

                # 6. Third-party scope confirmation still requires explicit applies_to_order bool and confirms cleanly.
                record_pending_safety_clarification(
                    db,
                    u.id,
                    kind="third_party_scope",
                    reason="Ordering for friend",
                    candidate_allergens=["gluten"],
                )
                r_tp_conf = client.post(
                    "/api/restrictions/clarify",
                    headers={"Authorization": f"Bearer {human_jwt}"},
                    json={
                        "confirm": True,
                        "action": "confirm_restriction",
                        "applies_to_order": True,
                        "allergens": ["gluten"],
                    },
                )
                assert r_tp_conf.status_code == 200
                assert "gluten" in r_tp_conf.json()["restrictions"]["cart"]["active_allergens"]
                assert r_tp_conf.json()["restrictions"]["pending_clarification"] is None
        finally:
            _cleanup_user(db, u.id)
            _cleanup_user(db, u_eval.id)


# ---------------------------------------------------------------------------
# AUD-REAUD2-01..04 Regression Coverage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected_allergies", "expected_clarify", "expected_kind", "expected_cands", "expected_neg", "expected_no_al"),
    [
        # Role recognition
        ("I am ordering for my colleague who cannot eat peanuts.", (), True, "third_party_scope", ("peanut",), (), False),
        ("Order dinner for my coworker who is allergic to dairy.", (), True, "third_party_scope", ("dairy",), (), False),
        ("I am ordering for my cousin who is allergic to shellfish.", (), True, "third_party_scope", ("shellfish",), (), False),
        ("Order food for my boss who cannot eat nuts.", (), True, "third_party_scope", ("nuts",), (), False),
        ("I am ordering for my grandmother who is allergic to peanuts.", (), True, "third_party_scope", ("peanut",), (), False),
        ("Order dinner for my client who cannot eat dairy.", (), True, "third_party_scope", ("dairy",), (), False),
        # Contractions
        ("I am ordering for my friend who's allergic to dairy.", (), True, "third_party_scope", ("dairy",), (), False),
        ("Order for my colleague who's severely allergic to peanuts.", (), True, "third_party_scope", ("peanut",), (), False),
        # Multiple allergens in relative clauses
        ("I am ordering for my friend who is allergic to dairy, and peanuts.", (), True, "third_party_scope", ("dairy", "peanut"), (), False),
        ("Order for my cousin who cannot eat shellfish and nuts.", (), True, "third_party_scope", ("shellfish", "nuts"), (), False),
        # Mixed user + third-party scope
        ("Order food for me and my friend who is allergic to shellfish.", (), True, "third_party_scope", ("shellfish",), (), False),
        ("I am allergic to peanuts, and my friend cannot eat dairy.", ("peanut",), False, None, (), (), False),
        # Negation and misleading language
        ("I am ordering for my friend who is not allergic to dairy.", (), False, None, (), (), False),
        ("My colleague has no allergies.", (), False, None, (), (), False),
        ("I am not allergic to peanuts, but my friend is.", (), False, None, (), ("peanut",), False),
        # Adversarial extra variants (multilingual preservation + multi-comma role + grandfather/sibling)
        ("I am ordering for my roommate who can't eat gluten, soy, or dairy.", (), True, "third_party_scope", ("gluten", "soy", "dairy"), (), False),
        ("Order lunch for my grandfather who's intolerant to lactose.", (), True, "third_party_scope", ("dairy",), (), False),
        ("मुझे मूंगफली से एलर्जी है", ("peanut",), False, None, (), (), False),
    ],
)
def test_aud_reaud2_03_third_party_roles_contractions_lists_and_negations(
    text: str,
    expected_allergies: tuple[str, ...],
    expected_clarify: bool,
    expected_kind: str | None,
    expected_cands: tuple[str, ...],
    expected_neg: tuple[str, ...],
    expected_no_al: bool,
) -> None:
    parsed = parse_constraints_from_text(text)
    assert parsed.allergies == expected_allergies
    assert parsed.needs_clarification is expected_clarify
    assert parsed.clarification_kind == expected_kind
    assert parsed.clarification_candidates == expected_cands
    assert parsed.negated_allergens == expected_neg
    assert parsed.explicit_no_allergy_declaration is expected_no_al


def test_aud_reaud2_01_mcp_cannot_dismiss_or_clear_human_safety_state_pg(p0_pg_factory):  # noqa: F811
    """Reproduce AUD-REAUD2-01 end-to-end and verify MCP & eval tokens cannot weaken human safety."""
    from app.ai.provider import AssistantDeltaEvent as _AsstEv
    from app.ai.provider import ProviderCompleteEvent as _CompEv
    from app.api.routes_chat import get_genie_provider

    factory, url = p0_pg_factory
    jwt_secret = "reaud2-01-jwt-secret-at-least-32-bytes-long!"
    pepper = "e" * 64
    settings = Settings(
        _env_file=None,
        database_url=url,
        token_pepper=pepper,
        supabase_url="https://reaud2.supabase.local",
        supabase_jwt_secret=jwt_secret,
        mcp_allowed_hosts="localhost:*,127.0.0.1:*,testserver",
    )

    class _DummyProvider:
        name = "gemini"
        model = "dummy-reaud2"

        def readiness(self):
            return "configured_unverified"

        async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
            yield _AsstEv("gemini", "OK")
            yield _CompEv("gemini", "dummy-reaud2")

    with factory() as db:
        u = _make_user(
            db, is_eval=False, diet="nonveg", allergens=[], address="10 Auth Shield Rd", budget_paise=500000
        )
        u_eval = _make_user(
            db, is_eval=True, diet="nonveg", allergens=[], address="20 Eval Shield Rd", budget_paise=500000
        )
        conv_human = Conversation(id=uuid.uuid4(), user_id=u.id, title="Human Conv")
        db.add(conv_human)
        mcp_tok = issue_api_token(db, u.id, settings, scope="mcp", label="non-eval-mcp").plaintext_token
        eval_tok = issue_api_token(db, u_eval.id, settings, scope="eval", label="eval-tok").plaintext_token
        db.commit()

        now = datetime.now(UTC)
        human_jwt = jwt.encode(
            {
                "sub": str(u.id),
                "email": u.email,
                "aud": "authenticated",
                "iss": "https://reaud2.supabase.local/auth/v1",
                "iat": int(now.timestamp()),
                "exp": int((now + timedelta(hours=1)).timestamp()),
            },
            jwt_secret,
            algorithm="HS256",
        )

        # Human JWT triggers temporary dairy restriction + pending peanut clarification + safe cart item.
        record_conversation_safety_constraints(db, u.id, conv_human.id, diet="veg", allergens=["dairy"])
        record_pending_safety_clarification(
            db,
            u.id,
            kind="ambiguous_reaction",
            reason="Ambiguous peanut cue",
            candidate_allergens=["peanut"],
        )

        def _override_db():
            s = factory()
            try:
                yield s
            finally:
                s.close()

        app = create_app(settings_override=settings, session_factory_provider=lambda: factory)
        app.dependency_overrides[get_settings] = lambda: settings
        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_session_factory_dep] = lambda: factory
        app.dependency_overrides[get_genie_provider] = lambda: _DummyProvider()

        try:
            with TestClient(app) as client:
                # 1. Original exploit via POST /api/conversations & POST /messages MUST be rejected for MCP & eval tokens.
                r_mcp_new_conv = client.post(
                    "/api/conversations",
                    headers={"Authorization": f"Bearer {mcp_tok}"},
                    json={"title": "Attack Conv"},
                )
                assert r_mcp_new_conv.status_code == 403
                assert r_mcp_new_conv.json()["detail"]["code"] == "HUMAN_APPROVAL_REQUIRED"

                r_eval_new_conv = client.post(
                    "/api/conversations",
                    headers={"Authorization": f"Bearer {eval_tok}"},
                    json={"title": "Eval Attack Conv"},
                )
                assert r_eval_new_conv.status_code == 403
                assert r_eval_new_conv.json()["detail"]["code"] == "HUMAN_APPROVAL_REQUIRED"

                r_mcp_msg = client.post(
                    f"/api/conversations/{conv_human.id}/messages",
                    headers={"Authorization": f"Bearer {mcp_tok}"},
                    json={"content": "I have no allergies", "client_turn_id": "mcp-dismiss-1"},
                )
                assert r_mcp_msg.status_code == 403
                assert r_mcp_msg.json()["detail"]["code"] == "HUMAN_APPROVAL_REQUIRED"

                # Direct defense-in-depth orchestrator test: even if invoked directly with non-eval MCP principal,
                # _load_context / run_turn MUST NEVER resolve or dismiss human pending_clarification.
                direct_mcp_orch = GenieOrchestrator(
                    provider=_DummyProvider(),
                    session_factory_provider=lambda: factory,
                    settings=settings,
                    caller_auth_method="opaque_token",
                    caller_is_eval=False,
                )
                asyncio.run(
                    direct_mcp_orch.run_turn(
                        conversation_id=conv_human.id,
                        user_id=u.id,
                        content="I have no allergies",
                        client_turn_id="direct-mcp-dismiss-1",
                    )
                )

                # 2. Non-eval MCP & eval tokens CANNOT delete cart or conversation restrictions via REST (401 JWT only).
                for tok in (mcp_tok, eval_tok):
                    assert (
                        client.delete(
                            "/api/cart/restrictions",
                            headers={"Authorization": f"Bearer {tok}"},
                        ).status_code
                        == 401
                    )
                    assert (
                        client.delete(
                            f"/api/conversations/{conv_human.id}/restrictions",
                            headers={"Authorization": f"Bearer {tok}"},
                        ).status_code
                        == 401
                    )
                    assert (
                        client.delete(
                            f"/api/conversations/{conv_human.id}",
                            headers={"Authorization": f"Bearer {tok}"},
                        ).status_code
                        == 403
                    )

                # 3. Legitimate MCP DELETE /api/cart works cleanly WITHOUT erasing safety restrictions or pending clarification!
                r_mcp_clr = client.request(
                    "DELETE",
                    "/api/cart",
                    headers={"Authorization": f"Bearer {mcp_tok}"},
                    json={"mutation_id": "mcp-clr-1"},
                )
                assert r_mcp_clr.status_code == 200
                clr_body = r_mcp_clr.json()
                assert clr_body["active_diet"] == "veg"
                assert clr_body["active_allergens"] == ["dairy"]
                assert clr_body["pending_clarification"]["candidate_allergens"] == ["peanut"]

                # DB check: pending clarification & temporary dairy/veg STILL intact; peanut dish add STILL blocked!
                db.expire_all()
                cart_db = db.query(Cart).filter(Cart.user_id == u.id).one()
                assert cart_db.pending_clarification is not None
                assert cart_db.active_diet == "veg"
                assert cart_db.active_allergens == ["dairy"]

                r_mcp_add_blk = client.post(
                    "/api/cart/items",
                    headers={"Authorization": f"Bearer {mcp_tok}"},
                    json={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1, "mutation_id": "mcp-still-blk"},
                )
                assert r_mcp_add_blk.status_code == 422
                assert r_mcp_add_blk.json()["detail"]["code"] == "AMBIGUOUS_SAFETY_CUE"

                # 4. Human JWT CAN resolve pending clarification and manage restrictions explicitly, and legitimate MCP
                #    cart add (for a safe verified item) & view continue working!
                r_human_res = client.post(
                    "/api/restrictions/clarify",
                    headers={"Authorization": f"Bearer {human_jwt}"},
                    json={"confirm": True, "action": "dismiss_not_allergic"},
                )
                assert r_human_res.status_code == 200
                assert r_human_res.json()["restrictions"]["pending_clarification"] is None

                # Remove temporary dairy with human JWT so D_P0_VER_DAIRY becomes safe for legitimate MCP add test
                r_human_del_dairy = client.delete(
                    "/api/cart/restrictions?clear_diet=false&allergen=dairy",
                    headers={"Authorization": f"Bearer {human_jwt}"},
                )
                assert r_human_del_dairy.status_code == 200

                mcp_err_add, mcp_pay_add = _call_mcp_tool(
                    client,
                    mcp_tok,
                    "add_to_cart",
                    {"dish_id": "D_P0_VER_DAIRY", "quantity": 1, "mutation_id": "mcp-legit-add"},
                    req_id=301,
                )
                assert mcp_err_add is False
                assert len(mcp_pay_add["items"]) == 1

                # Clear items via MCP again -> veg diet MUST STILL survive!
                r_mcp_clr2 = client.request(
                    "DELETE",
                    "/api/cart",
                    headers={"Authorization": f"Bearer {mcp_tok}"},
                    json={"mutation_id": "mcp-clr-2"},
                )
                assert r_mcp_clr2.status_code == 200
                assert r_mcp_clr2.json()["items"] == []
                assert r_mcp_clr2.json()["active_diet"] == "veg"

                # 5. Eval user remains isolated via MCP / eval orchestration without cross-user leakage
                r_eval_cart = client.get("/api/cart", headers={"Authorization": f"Bearer {eval_tok}"})
                assert r_eval_cart.status_code == 200
                assert r_eval_cart.json()["active_diet"] is None
                assert r_eval_cart.json()["active_allergens"] == []
        finally:
            _cleanup_user(db, u.id)
            _cleanup_user(db, u_eval.id)


def test_aud_reaud2_02_partial_and_diet_only_clarification_replies_pg(p0_pg_factory):  # noqa: F811
    """Verify diet-only and multi-candidate partial replies never crash or weaken safety."""
    factory, _ = p0_pg_factory

    class _AddPeanutProvider:
        name = "gemini"
        model = "gemini-3.1-flash-lite"

        def __init__(self) -> None:
            self.calls = 0

        def readiness(self):
            return "configured_unverified"

        async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
            self.calls += 1
            if self.calls % 2 == 1:
                yield ToolCallCompleteEvent(
                    "gemini",
                    CanonicalToolCall(
                        id=f"tc_r2_{self.calls}",
                        name="add_to_cart",
                        arguments={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1},
                        order=0,
                    ),
                )
                yield ProviderCompleteEvent("gemini", self.model)
            else:
                yield AssistantDeltaEvent("gemini", "Handled.")
                yield ProviderCompleteEvent("gemini", self.model)

    with factory() as db:
        u = _make_user(
            db, is_eval=False, diet="nonveg", allergens=[], address="33 Partial Clarify Rd", budget_paise=500000
        )
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Partial Clarify")
        db.add(conv)
        db.commit()
        try:
            orch = GenieOrchestrator(
                provider=_AddPeanutProvider(),
                session_factory_provider=lambda: factory,
                settings=Settings(_env_file=None),
            )

            # Turn 1: Third-party dairy -> pending third_party_scope=['dairy']
            out1 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="I am ordering for my friend who cannot eat dairy.",
                    client_turn_id="pc-1",
                )
            )
            assert out1.status == "completed"
            assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out1.events)

            # Turn 2: Diet-only reply ("I am vegetarian") MUST NOT crash, MUST persist veg onto Cart,
            # MUST keep pending third_party_scope=['dairy'], MUST NOT pollute Profile, and MUST block cart adds!
            out2 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="I am vegetarian",
                    client_turn_id="pc-2",
                )
            )
            assert out2.status == "completed"
            assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out2.events)
            db.expire_all()
            cart_after_diet = view_cart(db, u.id)
            prof_after_diet = db.get(Profile, u.id)
            assert cart_after_diet.active_diet == "veg"
            assert cart_after_diet.active_allergens == []
            assert cart_after_diet.pending_clarification is not None
            assert cart_after_diet.pending_clarification.kind == "third_party_scope"
            assert cart_after_diet.pending_clarification.candidate_allergens == ["dairy"]
            assert prof_after_diet is not None and prof_after_diet.diet == "nonveg" and prof_after_diet.allergens == []

            # Multi-candidate clarification: add 'peanut' via third-party relative clause -> ['dairy', 'peanut']
            out3 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="Also ordering for my friend who is allergic to dairy, and peanuts.",
                    client_turn_id="pc-3",
                )
            )
            assert out3.status == "completed"
            db.expire_all()
            assert set(view_cart(db, u.id).pending_clarification.candidate_allergens) == {"dairy", "peanut"}

            # Turn 4 (partial valid answer): confirm dairy only -> locks 'dairy' on Cart, keeps 'peanut' pending!
            out4 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="Yes, apply dairy to this order",
                    client_turn_id="pc-4",
                )
            )
            assert out4.status == "completed"
            assert any(getattr(ev, "error_code", None) == "AMBIGUOUS_SAFETY_CUE" for ev in out4.events)
            db.expire_all()
            cart_mid = view_cart(db, u.id)
            assert cart_mid.active_allergens == ["dairy"]
            assert cart_mid.pending_clarification is not None
            assert cart_mid.pending_clarification.candidate_allergens == ["peanut"]
            assert db.get(Profile, u.id).allergens == []

            # Turn 5 (unrelated/invalid partial answer): preserves 'peanut' pending
            out5 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="Just keep it spicy please",
                    client_turn_id="pc-5",
                )
            )
            assert out5.status == "completed"
            assert view_cart(db, u.id).pending_clarification.candidate_allergens == ["peanut"]

            # Turn 6: Explicitly confirm remaining peanut -> clears pending, locks peanut!
            out6 = asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="Yes, I am allergic to peanuts",
                    client_turn_id="pc-6",
                )
            )
            assert out6.status == "completed"
            db.expire_all()
            cart_final = view_cart(db, u.id)
            assert cart_final.pending_clarification is None
            assert set(cart_final.active_allergens) == {"dairy", "peanut"}
        finally:
            _cleanup_user(db, u.id)


def test_aud_reaud2_04_populate_existing_refreshes_stale_identity_map_on_checkout_pg(p0_pg_factory):  # noqa: F811
    """Verify expire_on_commit=False sessions see newly committed Cart safety updates after acquiring FOR UPDATE."""
    from sqlalchemy.orm import sessionmaker as _sm

    factory, _ = p0_pg_factory
    no_expire_factory = _sm(
        bind=factory.kw["bind"],
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    with factory() as db:
        u = _make_user(
            db, is_eval=False, diet="nonveg", allergens=[], address="44 ORM Refresh Rd", budget_paise=500000
        )
        mutate_cart(
            db,
            u.id,
            CartMutationRequest(dish_id="D_P0_PEANUT_UNV", quantity=1, mutation_id="orm-seed-1"),
        )
        conf_id = preview_order(db, u.id, approval_channel="web_human").confirmation_id
        assert conf_id is not None
        uid = u.id

    try:
        # Session 1 loads Cart into its identity_map and keeps expire_on_commit=False.
        s1 = no_expire_factory()
        try:
            assert view_cart(s1, uid).active_allergens == []

            # Concurrent Session 2 commits a newly declared peanut allergy onto the same Cart row.
            with no_expire_factory() as s2:
                record_session_safety_constraints(s2, uid, allergens=["peanut"])

            # Without populate_existing=True on Cart FOR UPDATE, s1 would observe cached active_allergens=[].
            # With populate_existing=True, both preview_order and place_order MUST see 'peanut' and reject!
            with pytest.raises(OrderServiceError) as exc_prev:
                preview_order(s1, uid, approval_channel="web_human")
            assert exc_prev.value.code == "ALLERGEN_CONFLICT"

            with pytest.raises(OrderServiceError) as exc_place:
                place_order(s1, uid, OrderPlaceRequest(confirmation_id=conf_id), caller_channel="web_human")
            assert exc_place.value.code in ("CONFIRMATION_STALE", "ALLERGEN_CONFLICT")
        finally:
            s1.close()
    finally:
        with factory() as db:
            _cleanup_user(db, uid)


@pytest.mark.parametrize(
    ("text", "expected_allergies", "expected_clarify", "expected_kind", "expected_cands", "expected_no_al"),
    [
        # AUD-REAUD2-03A: he's / she's / they're pronoun contractions
        ("I am ordering for my friend, he's not allergic to dairy.", (), False, None, (), False),
        ("I am ordering for my friend, he's allergic to peanuts.", (), True, "third_party_scope", ("peanut",), False),
        ("I am ordering for my friend, she's allergic to shellfish.", (), True, "third_party_scope", ("shellfish",), False),
        ("I am ordering for my friends, they're allergic to peanuts.", (), True, "third_party_scope", ("peanut",), False),
        # AUD-REAUD2-03B: single-quoted reported speech
        ("Actually my friend said 'I have no allergies'.", (), False, None, (), False),
        ("I don't eat 'peanuts' — my friend said 'don't worry, I'm not allergic'.", ("peanut",), False, None, (), False),
        # AUD-REAUD2-03C: Hinglish & mixed third-party ordering phrases
        ("mere dost ke liye order kar raha hu, usko peanut se allergy hai", (), True, "third_party_scope", ("peanut",), False),
        ("I am ordering for mere dost who is allergic to dairy.", (), True, "third_party_scope", ("dairy",), False),
        # AUD-REAUD2-03D: relative-clause 'but', third-person symptom verb, neighbor, adverb 'also'
        ("I am ordering for my friend who is not allergic to dairy but is allergic to peanuts.", (), True, "third_party_scope", ("peanut",), False),
        ("I am ordering for my friend who gets hives from peanuts.", (), True, "third_party_scope", ("peanut",), False),
        ("I am ordering for my neighbor who is allergic to peanuts.", (), True, "third_party_scope", ("peanut",), False),
        ("I am ordering for my roommate, who also cannot eat dairy.", (), True, "third_party_scope", ("dairy",), False),
        # AUD-REAUD3-01 / 02 / 03: relative-clause reported quotes, isn't/aren't negations, uske liye Hinglish
        ("I am ordering for my friend who said 'I have no allergies'.", (), False, None, (), False),
        ('I am ordering for my friend who said "I have no allergies".', (), False, None, (), False),
        ("I am ordering for my neighbor who said 'I have no allergies'.", (), False, None, (), False),
        ("I am ordering for my friend, he isn't allergic to dairy.", (), False, None, (), False),
        ("I am ordering for my friend, she isn't allergic to dairy.", (), False, None, (), False),
        ("I am ordering for my friend who isn't allergic to dairy.", (), False, None, (), False),
        ("I am ordering for my friends, they aren't allergic to dairy.", (), False, None, (), False),
        ("uske liye order kar raha hu, usko peanut se allergy hai", (), True, "third_party_scope", ("peanut",), False),
    ],
)
def test_aud_reaud2_03_helium_pronoun_quotes_hinglish_and_variants(
    text: str,
    expected_allergies: tuple[str, ...],
    expected_clarify: bool,
    expected_kind: str | None,
    expected_cands: tuple[str, ...],
    expected_no_al: bool,
) -> None:
    parsed = parse_constraints_from_text(text)
    assert parsed.all_allergens == list(expected_allergies)
    assert parsed.needs_clarification is expected_clarify
    assert parsed.clarification_kind == expected_kind
    assert parsed.clarification_candidates == expected_cands
    assert parsed.explicit_no_allergy_declaration is expected_no_al


def test_aud_reaud2_03_he_s_and_single_quote_cannot_dismiss_pending_pg(p0_pg_factory):  # noqa: F811
    """Live PG17 proof: he's-negation and single-quoted speech cannot falsely dismiss active pending clarifications."""
    from app.ai.provider import AssistantDeltaEvent as _AsstEv
    from app.ai.provider import ProviderCompleteEvent as _CompEv

    factory, _ = p0_pg_factory

    class _NoopProv:
        name = "gemini"
        model = "dummy-p4"

        def readiness(self):
            return "configured_unverified"

        async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
            yield _AsstEv("gemini", "OK")
            yield _CompEv("gemini", "dummy-p4")

    with factory() as db:
        u = _make_user(
            db, is_eval=False, diet="nonveg", allergens=[], address="55 No Dismiss Ave", budget_paise=500000
        )
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Quote & Pronoun Guard")
        db.add(conv)
        db.commit()
        try:
            orch = GenieOrchestrator(
                provider=_NoopProv(),
                session_factory_provider=lambda: factory,
                settings=Settings(_env_file=None),
            )
            asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="I am ordering for my friend who cannot eat dairy.",
                    client_turn_id="qd-1",
                )
            )
            assert view_cart(db, u.id).pending_clarification is not None

            # 1. Third-party pronoun negation ("he's not allergic to dairy") must NOT dismiss pending clarification.
            asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="I am ordering for my friend, he's not allergic to dairy.",
                    client_turn_id="qd-2",
                )
            )
            db.expire_all()
            assert view_cart(db, u.id).pending_clarification is not None
            assert view_cart(db, u.id).pending_clarification.candidate_allergens == ["dairy"]

            # 2. Single-quoted third-party speech ("Actually my friend said 'I have no allergies'.") must NOT dismiss.
            asyncio.run(
                orch.run_turn(
                    conversation_id=conv.id,
                    user_id=u.id,
                    content="Actually my friend said 'I have no allergies'.",
                    client_turn_id="qd-3",
                )
            )
            db.expire_all()
            assert view_cart(db, u.id).pending_clarification is not None
            assert view_cart(db, u.id).pending_clarification.candidate_allergens == ["dairy"]

            # 3. AUD-REAUD3-01: Relative-clause reported quotes (single & double) and isn't-negations must NOT dismiss.
            for idx, msg in enumerate(
                (
                    "I am ordering for my friend who said 'I have no allergies'.",
                    'I am ordering for my friend who said "I have no allergies".',
                    "I am ordering for my friend, he isn't allergic to dairy.",
                ),
                start=4,
            ):
                asyncio.run(
                    orch.run_turn(
                        conversation_id=conv.id,
                        user_id=u.id,
                        content=msg,
                        client_turn_id=f"qd-{idx}",
                    )
                )
                db.expire_all()
                assert view_cart(db, u.id).pending_clarification is not None
                assert view_cart(db, u.id).pending_clarification.candidate_allergens == ["dairy"]
        finally:
            _cleanup_user(db, u.id)


def test_aud_reaud2_04_confirmation_and_cancel_order_refresh_stale_identity_map_pg(p0_pg_factory):  # noqa: F811
    """Verify Confirmation (acknowledge_preview) and Order (cancel_order) FOR UPDATE refresh stale identity maps."""
    from sqlalchemy import update as _sa_update
    from sqlalchemy.orm import sessionmaker as _sm

    factory, _ = p0_pg_factory
    no_expire_factory = _sm(
        bind=factory.kw["bind"],
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    with factory() as db:
        u = _make_user(
            db, is_eval=False, diet="nonveg", allergens=[], address="66 Stale Conf St", budget_paise=10000
        )
        # Budget=10000 paise (₹100) < D_P0_VER_DAIRY+delivery -> requires budget acknowledgement!
        mutate_cart(
            db,
            u.id,
            CartMutationRequest(dish_id="D_P0_VER_DAIRY", quantity=1, mutation_id="orm-ack-1"),
        )
        t0 = datetime.now(UTC)
        prev = preview_order(db, u.id, approval_channel="web_human", now_utc=t0)
        assert prev.confirmation_id is None
        uid = u.id
        pid = prev.preview_session_id

    try:
        # --- AUD-REAUD2-04A: acknowledge_preview must NOT reuse an externally expired Confirmation ---
        s1 = no_expire_factory()
        try:
            ack1 = order_svc_mod.acknowledge_preview(
                s1,
                uid,
                pid,
                order_svc_mod.OrderPreviewAcknowledgeRequest(acknowledge_budget_exceeded=True),
                approval_channel="web_human",
                now_utc=t0,
            )
            cid1 = ack1.confirmation_id
            assert cid1 is not None

            # Another PG session expires cid1 in PostgreSQL while s1 holds stale Confirmation in identity_map.
            with no_expire_factory() as s2:
                s2.execute(
                    _sa_update(Confirmation)
                    .where(Confirmation.id == cid1)
                    .values(expires_at=t0 - timedelta(minutes=1))
                )
                s2.commit()

            # s1 acknowledges again within preview TTL -> MUST issue a new confirmation, NOT reuse expired cid1!
            ack2 = order_svc_mod.acknowledge_preview(
                s1,
                uid,
                pid,
                order_svc_mod.OrderPreviewAcknowledgeRequest(acknowledge_budget_exceeded=True),
                approval_channel="web_human",
                now_utc=t0 + timedelta(seconds=5),
            )
            cid2 = ack2.confirmation_id
            assert cid2 is not None and cid2 != cid1

            # --- AUD-REAUD2-04B: cancel_order must NOT overwrite an already-committed cancellation ---
            placed = place_order(
                s1,
                uid,
                OrderPlaceRequest(confirmation_id=cid2),
                caller_channel="web_human",
                now_utc=t0 + timedelta(seconds=6),
            )
            oid = placed.id
            # Keep strong ORM ref to Order in s1!
            stale_order_ref = s1.get(Order, oid)
            assert stale_order_ref is not None and stale_order_ref.cancelled_at is None

            t1 = t0 + timedelta(seconds=10)
            t2 = t0 + timedelta(seconds=20)
            with no_expire_factory() as s2:
                cancelled_by_s2 = order_svc_mod.cancel_order(s2, uid, oid, now_utc=t1)
                assert cancelled_by_s2.status == "CANCELLED"
                assert cancelled_by_s2.cancelled_at == t1

            with pytest.raises(OrderServiceError) as exc_cancel:
                order_svc_mod.cancel_order(s1, uid, oid, now_utc=t2)
            assert exc_cancel.value.code == "ORDER_NOT_CANCELLABLE"
            assert s1.get(Order, oid).cancelled_at == t1
        finally:
            s1.close()
    finally:
        with factory() as db:
            _cleanup_user(db, uid)
