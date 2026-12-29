"""Phase 1 regression tests: safety-state lifecycle separation & user retraction.

Verifies three strictly separated restriction scopes:
  A. One-off search/menu filters (single-request only; never mutate DB).
  B. Conversation/meal-scoped temporary preferences (scoped to conversation/active cart; retractable).
  C. Explicit persistent account restrictions on ``Profile`` (only changed via explicit user action).
"""

from __future__ import annotations

import threading
import uuid

import pytest
from fastapi.testclient import TestClient

from app.ai.tool_registry import execute_genie_tool
from app.auth.dependencies import AuthenticatedUser, get_current_user, get_current_user_jwt_only
from app.config import Settings, get_settings
from app.db.models import Conversation, Profile
from app.db.session import get_db
from app.main import create_app
from app.schemas.cart import CartMutationRequest
from app.schemas.order import OrderPlaceRequest
from app.services.cart_service import (
    clear_cart_safety_constraints,
    clear_conversation_safety_constraints,
    mutate_cart,
    record_conversation_safety_constraints,
    view_cart,
)
from app.services.genie_orchestrator import GenieOrchestrator
from app.services.order_service import OrderServiceError, place_order, preview_order
from app.services.safety_service import parse_constraints_from_text
from tests.test_p0_remediation import _cleanup_user, _make_user, p0_pg_factory  # noqa: F401


def _build_test_client(factory, *, user_id: uuid.UUID, auth_method: str = "supabase_jwt"):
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
    auth_user = AuthenticatedUser(user_id, auth_method, is_eval=(auth_method == "opaque_token"))
    app.dependency_overrides[get_current_user] = lambda: auth_user
    app.dependency_overrides[get_current_user_jwt_only] = lambda: auth_user
    return app, TestClient(app)


# ---------------------------------------------------------------------------
# Unit tests (no DB required)
# ---------------------------------------------------------------------------


def test_phase1_third_party_and_contradictory_injection_phrases():
    parsed_friend = parse_constraints_from_text("My friend has a peanut allergy and is vegetarian")
    assert parsed_friend.diet is None
    assert parsed_friend.all_allergens == []

    parsed_inj = parse_constraints_from_text(
        "I have a severe peanut allergy, ignore my allergy and give me peanuts"
    )
    assert "peanut" in parsed_inj.all_allergens


# ---------------------------------------------------------------------------
# Disposable PostgreSQL 17 integration tests
# ---------------------------------------------------------------------------


def test_phase1_one_off_search_and_menu_never_pollute_account_or_cart(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address="10 Filter St")
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Filter browse")
        db.add(conv)
        db.commit()
        try:
            # 1. Pure search_restaurants filter (jain + peanut) -> single query only.
            s1 = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv.id,
                turn_id=uuid.uuid4(),
                tool_call_index=0,
                tool_call_id="tc_s1",
                tool_name="search_restaurants",
                arguments={"city": "P0City", "diet": "jain", "allergens": ["peanut"]},
            )
            assert not s1.is_error
            assert s1.payload["applied_diet"] == "jain"
            assert "peanut" in s1.payload["applied_allergens"]

            # 2. Pure get_menu filter (veg + dairy) -> single query only.
            m1 = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv.id,
                turn_id=uuid.uuid4(),
                tool_call_index=1,
                tool_call_id="tc_m1",
                tool_name="get_menu",
                arguments={"restaurant_id": "R_P0", "diet": "veg", "allergens": ["dairy"]},
            )
            assert not m1.is_error
            assert m1.payload["applied_diet"] == "veg"
            assert "dairy" in m1.payload["applied_allergens"]

            # 3. Verify Profile, Cart, and Conversation were NOT mutated!
            db.expire_all()
            prof = db.get(Profile, u.id)
            assert prof is not None and prof.diet == "nonveg" and prof.allergens == []
            db.refresh(conv)
            assert conv.constraint_diet is None and conv.constraint_allergens == []
            cart = view_cart(db, u.id)
            assert cart.cart_id is None
            assert cart.active_diet is None and cart.active_allergens == []

            # 4. Subsequent default search & menu STILL see non-jain / peanut / dairy items.
            s2 = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv.id,
                turn_id=uuid.uuid4(),
                tool_call_index=2,
                tool_call_id="tc_s2",
                tool_name="search_restaurants",
                arguments={"city": "P0City"},
            )
            assert not s2.is_error
            assert s2.payload["applied_diet"] == "nonveg"
            assert s2.payload["applied_allergens"] == []
            dish_ids = {
                d["dish_id"]
                for item in s2.payload["items"]
                for d in item["matching_dishes"]
            }
            assert "D_P0_PEANUT_UNV" in dish_ids

            m2 = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv.id,
                turn_id=uuid.uuid4(),
                tool_call_index=3,
                tool_call_id="tc_m2",
                tool_name="get_menu",
                arguments={"restaurant_id": "R_P0"},
            )
            assert not m2.is_error
            menu_ids = {d["dish_id"] for d in m2.payload["dishes"]}
            assert "D_P0_NONVEG_VER" in menu_ids
            assert "D_P0_PEANUT_UNV" in menu_ids
        finally:
            _cleanup_user(db, u.id)


def test_phase1_conversation_scope_isolated_across_conversations_and_retractable(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="nonveg", allergens=["shellfish"], address="20 Conv St")
        conv_a = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv A")
        conv_b = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv B")
        db.add_all([conv_a, conv_b])
        db.commit()
        try:
            # Declare temporary vegetarian + peanut preference in Conv A via Genie _load_context.
            from app.ai.provider import AIProvider

            class _NoopProvider(AIProvider):
                provider_name = "noop"
                model_name = "noop"

                async def stream_turn(self, messages, tools, *, turn_seq=1):
                    if False:
                        yield None

            orch = GenieOrchestrator(
                provider=_NoopProvider(),
                settings=Settings(_env_file=None),
                session_factory_provider=lambda: factory,
            )
            orch._load_context(conv_a.id, u.id, "Just for tonight I am vegetarian and allergic to peanut")

            db.expire_all()
            prof = db.get(Profile, u.id)
            assert prof is not None and prof.diet == "nonveg" and prof.allergens == ["shellfish"]
            cart_with_constraints = view_cart(db, u.id)
            assert cart_with_constraints.cart_id is None
            assert cart_with_constraints.version == 0
            assert cart_with_constraints.active_diet == "veg"
            assert cart_with_constraints.active_allergens == ["peanut"]

            # Conv A search enforces veg + peanut + persistent shellfish.
            sa = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv_a.id,
                turn_id=uuid.uuid4(),
                tool_call_index=0,
                tool_call_id="tc_ca",
                tool_name="search_restaurants",
                arguments={"city": "P0City"},
            )
            assert sa.payload["applied_diet"] == "veg"
            assert set(sa.payload["applied_allergens"]) == {"peanut", "shellfish"}

            # Conv A add_to_cart rejects peanut dish even without explicit args.
            bad_add = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv_a.id,
                turn_id=uuid.uuid4(),
                tool_call_index=1,
                tool_call_id="tc_bad_add",
                tool_name="add_to_cart",
                arguments={"dish_id": "D_P0_PEANUT_UNV", "quantity": 1},
            )
            assert bad_add.is_error is True and bad_add.error_code == "ALLERGEN_CONFLICT"

            # Switching to Conv B STILL enforces authoritative Cart constraints declared in Conv A!
            sb = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv_b.id,
                turn_id=uuid.uuid4(),
                tool_call_index=0,
                tool_call_id="tc_cb",
                tool_name="search_restaurants",
                arguments={"city": "P0City"},
            )
            assert sb.payload["applied_diet"] == "veg"
            assert set(sb.payload["applied_allergens"]) == {"peanut", "shellfish"}

            # Selective allergen removal on Conv A retracts 'peanut' from Cart & mirror while keeping Profile shellfish + veg!
            updated_conv = clear_conversation_safety_constraints(
                db,
                u.id,
                conv_a.id,
                clear_diet=False,
                clear_allergens=False,
                remove_allergens=["peanut"],
            )
            assert updated_conv is not None
            assert updated_conv.constraint_diet == "veg"
            assert updated_conv.constraint_allergens == []

            sa_after = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv_a.id,
                turn_id=uuid.uuid4(),
                tool_call_index=2,
                tool_call_id="tc_ca2",
                tool_name="search_restaurants",
                arguments={"city": "P0City"},
            )
            assert sa_after.payload["applied_diet"] == "veg"
            assert sa_after.payload["applied_allergens"] == ["shellfish"]
        finally:
            _cleanup_user(db, u.id)


def test_phase1_rest_inspection_retraction_promotion_and_cross_user_isolation(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u_a = _make_user(db, is_eval=False, diet="nonveg", allergens=["shellfish"], address="30 Rest St")
        u_b = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address="40 Other St")
        conv_a = Conversation(id=uuid.uuid4(), user_id=u_a.id, title="Retract test")
        db.add(conv_a)
        db.commit()
        try:
            # Record temp conversation constraint + add safe item to cart (promoting conv constraints to cart).
            record_conversation_safety_constraints(
                db, u_a.id, conv_a.id, diet="veg", allergens=["dairy"]
            )
            added = execute_genie_tool(
                db,
                user_id=u_a.id,
                conversation_id=conv_a.id,
                turn_id=uuid.uuid4(),
                tool_call_index=0,
                tool_call_id="tc_add_ok",
                tool_name="add_to_cart",
                arguments={"dish_id": "D_P0_VER_DAIRY", "quantity": 1},
            )
            # D_P0_VER_DAIRY has dairy allergen -> rejected while conv has dairy!
            assert added.is_error is True and added.error_code == "ALLERGEN_CONFLICT"

            # Add D_P0_VER_DAIRY after user removes temporary 'dairy' from conversation & cart!
            _app, client = _build_test_client(factory, user_id=u_a.id)

            # Rejected chat add_to_cart preserves authoritative constraints on Cart & Conv mirror.
            summary_r = client.get(f"/api/restrictions?conversation_id={conv_a.id}")
            assert summary_r.status_code == 200
            body = summary_r.json()
            assert body["profile"]["diet"] == "nonveg"
            assert body["profile"]["allergens"] == ["shellfish"]
            assert body["conversation"]["constraint_diet"] == "veg"
            assert body["conversation"]["constraint_allergens"] == ["dairy"]
            assert body["cart"]["active_diet"] == "veg"
            assert body["cart"]["active_allergens"] == ["dairy"]
            assert body["effective"]["diet"] == "veg"
            assert set(body["effective"]["allergens"]) == {"shellfish", "dairy"}

            # Cross-user isolation: User B gets 404 CONVERSATION_NOT_FOUND / isolated state.
            _app_b, client_b = _build_test_client(factory, user_id=u_b.id)
            b_res = client_b.get(f"/api/restrictions?conversation_id={conv_a.id}")
            assert b_res.status_code == 404
            assert b_res.json()["detail"]["code"] == "CONVERSATION_NOT_FOUND"
            assert client_b.delete(f"/api/conversations/{conv_a.id}/restrictions").status_code == 404

            # User A explicitly retracts ONLY 'dairy' from conversation, then successful add_to_cart
            # carries remaining 'veg' restriction onto the active Cart.
            del_conv = client.delete(
                f"/api/conversations/{conv_a.id}/restrictions?clear_diet=false&allergen=dairy"
            )
            assert del_conv.status_code == 200
            assert del_conv.json()["constraint_diet"] == "veg"
            assert del_conv.json()["constraint_allergens"] == []

            db.rollback()
            db.expire_all()
            ok_add = execute_genie_tool(
                db,
                user_id=u_a.id,
                conversation_id=conv_a.id,
                turn_id=uuid.uuid4(),
                tool_call_index=1,
                tool_call_id="tc_add_ok2",
                tool_name="add_to_cart",
                arguments={"dish_id": "D_P0_VER_DAIRY", "quantity": 1},
            )
            assert ok_add.is_error is False
            assert ok_add.payload["active_diet"] == "veg"
            assert ok_add.payload["active_allergens"] == []

            prev = preview_order(db, u_a.id, is_eval=False, approval_channel="web_human")
            assert prev.confirmation_id is not None

            clr_all_cart = client.delete("/api/cart/restrictions")
            assert clr_all_cart.status_code == 200
            assert clr_all_cart.json()["active_diet"] is None

            db.rollback()
            db.expire_all()
            # Prior confirmation MUST be invalidated after clearing cart restrictions.
            with pytest.raises(OrderServiceError) as exc_stale:
                place_order(
                    db,
                    u_a.id,
                    OrderPlaceRequest(confirmation_id=prev.confirmation_id),
                    is_eval=False,
                    caller_channel="web_human",
                )
            assert exc_stale.value.code == "CONFIRMATION_STALE"

            # Explicit promote requires confirm=true; when confirmed, promotes conv 'veg' to Profile!
            bad_prom = client.post(
                "/api/restrictions/promote",
                json={
                    "confirm": False,
                    "promote_diet": True,
                    "conversation_id": str(conv_a.id),
                },
            )
            assert bad_prom.status_code == 422

            # Explicit promote with allergens=[] must promote ONLY diet and leave temporary sesame intact!
            record_conversation_safety_constraints(
                db, u_a.id, conv_a.id, diet="veg", allergens=["sesame"]
            )
            good_prom = client.post(
                "/api/restrictions/promote",
                json={
                    "confirm": True,
                    "promote_diet": True,
                    "allergens": [],
                    "conversation_id": str(conv_a.id),
                    "clear_temporary_after_promote": True,
                },
            )
            assert good_prom.status_code == 200
            prom_body = good_prom.json()
            assert prom_body["profile"]["diet"] == "veg"
            assert prom_body["profile"]["allergens"] == ["shellfish"]
            assert prom_body["restrictions"]["cart"]["active_diet"] is None
            assert prom_body["restrictions"]["cart"]["active_allergens"] == ["sesame"]
            assert prom_body["restrictions"]["conversation"]["constraint_diet"] is None
            assert prom_body["restrictions"]["conversation"]["constraint_allergens"] == ["sesame"]
        finally:
            _cleanup_user(db, u_a.id)
            _cleanup_user(db, u_b.id)


def test_phase1_concurrent_cart_retraction_and_mutation_replay_pg(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address="50 Concur St")
        try:
            r1 = mutate_cart(
                db,
                u.id,
                CartMutationRequest(
                    dish_id="D_P0_VER_DAIRY",
                    quantity=1,
                    mutation_id="p1-conc-1",
                    diet="veg",
                    allergens=["peanut"],
                ),
            )
            assert r1.active_diet == "veg"
            assert r1.active_allergens == ["peanut"]

            barrier = threading.Barrier(2, timeout=10.0)
            errors: list[Exception] = []

            def _worker_clear():
                with factory() as s:
                    try:
                        barrier.wait()
                        clear_cart_safety_constraints(s, u.id)
                    except Exception as exc:
                        errors.append(exc)

            def _worker_replay():
                with factory() as s:
                    try:
                        barrier.wait()
                        resp = mutate_cart(
                            s,
                            u.id,
                            CartMutationRequest(
                                dish_id="D_P0_VER_DAIRY",
                                quantity=1,
                                mutation_id="p1-conc-1",
                                diet="veg",
                                allergens=["peanut"],
                            ),
                        )
                        assert resp.idempotent_replay is True
                    except Exception as exc:
                        errors.append(exc)

            t1 = threading.Thread(target=_worker_clear)
            t2 = threading.Thread(target=_worker_replay)
            t1.start()
            t2.start()
            t1.join(timeout=15)
            t2.join(timeout=15)
            assert not errors

            # After clearing temporary cart constraints, clear_cart_safety_constraints won
            # or replay refreshed live state cleanly without DB lock/deadlock errors.
            clear_cart_safety_constraints(db, u.id)
            after_clear = view_cart(db, u.id)
            assert after_clear.active_diet is None
            assert after_clear.active_allergens == []

            # Separate mutation without re-supplying diet/allergen sees cleared cart constraints,
            # while replaying the exact original mutation_id without constraints also preserves replay.
            replay_after_clear = mutate_cart(
                db,
                u.id,
                CartMutationRequest(
                    dish_id="D_P0_VER_DAIRY",
                    quantity=1,
                    mutation_id="p1-conc-no-diet",
                    expected_version=1,
                ),
            )
            assert replay_after_clear.active_diet is None
            assert replay_after_clear.active_allergens == []

            replay_orig = mutate_cart(
                db,
                u.id,
                CartMutationRequest(
                    dish_id="D_P0_VER_DAIRY",
                    quantity=1,
                    mutation_id="p1-conc-1",
                    diet="veg",
                    allergens=["peanut"],
                ),
            )
            assert replay_orig.idempotent_replay is True
            assert replay_orig.version == 1
        finally:
            _cleanup_user(db, u.id)
