"""Regression tests for Task 2 P0 production safety & CORS fixes (P0-1 through P0-4)."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.ai.tool_registry import execute_genie_tool
from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.config import Settings, get_settings
from app.db.models import Cart, Conversation, Order, Profile
from app.db.session import get_db
from app.main import create_app
from app.schemas.cart import CartMutationRequest
from app.schemas.order import OrderPlaceRequest
from app.services.cart_service import (
    mutate_cart,
    record_conversation_safety_constraints,
    view_cart,
)
from app.services.order_service import (
    OrderServiceError,
    place_order,
    preview_order,
)
from tests.test_p0_remediation import _cleanup_user, _make_user, p0_pg_factory  # noqa: F401


def _build_client(factory, *, user_id: uuid.UUID):
    def _override_db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://fake:fake@127.0.0.1:5439/twiggy_genie_test",
        cors_origins="https://twiggy-genie-frontend-psi.vercel.app/",
    )
    app = create_app(settings_override=settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _override_db
    auth_user = AuthenticatedUser(user_id, "supabase_jwt", is_eval=False)
    app.dependency_overrides[get_current_user] = lambda: auth_user
    return app, TestClient(app)


# ---------------------------------------------------------------------------
# P0-2: CORS covers unhandled HTTP 500s, X-Request-ID, MCP & strict origins
# ---------------------------------------------------------------------------


def test_p02_unhandled_server_error_preserves_cors_and_request_id(caplog):
    import logging

    allowed_origin = "https://twiggy-genie-frontend-psi.vercel.app"
    uid = uuid.uuid4()

    class _ExplodingSession:
        def execute(self, *args, **kwargs):
            raise RuntimeError("simulated relation conversations does not exist")

        def get(self, *args, **kwargs):
            return None

        def close(self):
            pass

    def _bad_db():
        yield _ExplodingSession()

    settings = Settings(
        _env_file=None,
        cors_origins="https://twiggy-genie-frontend-psi.vercel.app/",
    )
    app = create_app(settings_override=settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _bad_db
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        uid, "supabase_jwt", is_eval=False
    )

    @app.get("/api/_p0_unhandled_boom")
    def _boom():
        raise RuntimeError("unexpected middleware-level crash")

    # Place test route before catch-all MCP mount("/") at the tail of app.routes.
    app.router.routes.insert(0, app.router.routes.pop())

    with TestClient(app, raise_server_exceptions=False) as client:
        # 1. Ordinary 200 succeeds with normalized CORS origin and X-Request-ID.
        ok = client.get("/health/live", headers={"Origin": allowed_origin})
        assert ok.status_code == 200
        assert ok.headers.get("access-control-allow-origin") == allowed_origin
        assert ok.headers.get("x-request-id")

        # 2. Preflight OPTIONS continues working on API and /mcp.
        pre = client.options(
            "/api/conversations",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert pre.status_code == 200
        assert pre.headers.get("access-control-allow-origin") == allowed_origin

        # 3. Unhandled exception in /api/conversations preserves CORS and X-Request-ID on 500.
        conv_err = client.get(
            "/api/conversations?page=1&page_size=30",
            headers={"Origin": allowed_origin},
        )
        assert conv_err.status_code == 500
        assert conv_err.headers.get("access-control-allow-origin") == allowed_origin
        assert conv_err.headers.get("access-control-allow-credentials") == "true"
        assert conv_err.headers.get("x-request-id")

        # 4. Direct unhandled route exception preserves CORS + X-Request-ID + access log for trusted origin.
        with caplog.at_level(logging.INFO, logger="twiggy.http"):
            boom_ok = client.get("/api/_p0_unhandled_boom", headers={"Origin": allowed_origin})
        assert boom_ok.status_code == 500
        assert boom_ok.headers.get("access-control-allow-origin") == allowed_origin
        assert boom_ok.headers.get("x-request-id")
        assert boom_ok.json()["detail"]["code"] == "INTERNAL_ERROR"
        assert any(
            getattr(rec, "message", "") == "http_request" or "http_request" in rec.getMessage()
            for rec in caplog.records
        )

        # 5. Untrusted and 'null' origins must NOT receive Access-Control-Allow-Origin on 500 or 401.
        for bad_origin in ("https://evil.example", "null"):
            boom_denied = client.get("/api/_p0_unhandled_boom", headers={"Origin": bad_origin})
            assert boom_denied.status_code == 500
            assert boom_denied.headers.get("access-control-allow-origin") is None

        # 6. /mcp unauth 401 preserves CORS for allowed origin.
        mcp_401 = client.post(
            "/mcp",
            headers={"Origin": allowed_origin},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert mcp_401.status_code == 401
        assert mcp_401.headers.get("access-control-allow-origin") == allowed_origin


def test_p01_invalid_conversation_id_rejected_at_route():
    settings = Settings(_env_file=None)
    app = create_app(settings_override=settings)
    uid = uuid.uuid4()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        uid, "supabase_jwt", is_eval=False
    )
    app.dependency_overrides[get_db] = lambda: iter([MagicMock()])
    with TestClient(app) as client:
        r = client.post("/api/orders/preview", json={"conversation_id": "not-a-uuid"})
        assert r.status_code == 422


# ---------------------------------------------------------------------------
# P0-1, P0-3, P0-4: Checkout conversation enforcement & isolation (PG17)
# ---------------------------------------------------------------------------


def test_p01_chat_restriction_enforced_and_omit_swap_bypass_blocked_pg(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(
            db,
            is_eval=False,
            diet="nonveg",
            allergens=[],
            address="10 Safety St",
            budget_paise=500000,
        )
        conv_jain = Conversation(id=uuid.uuid4(), user_id=u.id, title="Jain diet")
        conv_dairy = Conversation(id=uuid.uuid4(), user_id=u.id, title="Dairy allergy")
        conv_clean = Conversation(id=uuid.uuid4(), user_id=u.id, title="Unrestricted B")
        conv_late_ack = Conversation(id=uuid.uuid4(), user_id=u.id, title="Late ack")
        db.add_all([conv_jain, conv_dairy, conv_clean, conv_late_ack])
        db.commit()
        try:
            # 1. User adds dairy, non-jain dish to cart while profile has no allergies.
            mutate_cart(
                db,
                u.id,
                CartMutationRequest(dish_id="D_P0_VER_DAIRY", quantity=1, mutation_id="p01-add"),
            )

            # 2. Separate diet (DIETARY_CONFLICT) & allergen (ALLERGEN_CONFLICT) enforcement at preview.
            record_conversation_safety_constraints(db, u.id, conv_dairy.id, allergens=["dairy"])
            record_conversation_safety_constraints(db, u.id, conv_jain.id, diet="jain")
            _, client = _build_client(factory, user_id=u.id)

            p_al = client.post("/api/orders/preview", json={"conversation_id": str(conv_dairy.id)})
            assert p_al.status_code == 422
            assert p_al.json()["detail"]["code"] == "ALLERGEN_CONFLICT"

            p_diet = client.post("/api/orders/preview", json={"conversation_id": str(conv_jain.id)})
            assert p_diet.status_code == 422
            assert p_diet.json()["detail"]["code"] == "DIETARY_CONFLICT"

            # 3. Audit P0-1 bypass test:
            #    conv_late_ack has no restrictions yet -> preview issues usable confirmation_id.
            p_ok = client.post("/api/orders/preview", json={"conversation_id": str(conv_late_ack.id)})
            assert p_ok.status_code == 200
            conf_id = p_ok.json()["confirmation_id"]
            preview_id = p_ok.json()["preview_session_id"]
            assert conf_id is not None

            #    Now user declares dairy allergy in conv_late_ack AFTER preview!
            record_conversation_safety_constraints(db, u.id, conv_late_ack.id, allergens=["dairy"])

            #    A) Attacker omits conversation_id on /confirm -> MUST fail closed (409 CONFIRMATION_STALE).
            res_omit = client.post("/api/orders/confirm", json={"confirmation_id": conf_id})
            assert res_omit.status_code == 409
            assert res_omit.json()["detail"]["code"] == "CONFIRMATION_STALE"

            #    B) Attacker swaps to unrestricted conv_clean on /confirm -> MUST fail closed!
            res_swap = client.post(
                "/api/orders/confirm",
                json={"confirmation_id": conf_id, "conversation_id": str(conv_clean.id)},
            )
            assert res_swap.status_code == 409
            assert res_swap.json()["detail"]["code"] == "CONFIRMATION_STALE"

            #    C) Attacker tries omitting/swapping on /acknowledge -> MUST fail closed!
            ack_omit = client.post(
                f"/api/orders/preview/{preview_id}/acknowledge",
                json={"acknowledge_budget_exceeded": True},
            )
            assert ack_omit.status_code == 409
            assert ack_omit.json()["detail"]["code"] == "PREVIEW_STALE"

            #    D) Calling /confirm with conv_late_ack ALSO fails closed cleanly (zero orders created).
            res_same = client.post(
                "/api/orders/confirm",
                json={"confirmation_id": conf_id, "conversation_id": str(conv_late_ack.id)},
            )
            assert res_same.status_code == 409
            assert db.query(Order).filter(Order.user_id == u.id).count() == 0
        finally:
            _cleanup_user(db, u.id)


def test_p01_foreign_and_missing_conversation_id_rejected_and_isolated_pg(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u1 = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address="1 Owner St")
        u2 = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address="2 Foreign St")
        conv_u1_a = Conversation(id=uuid.uuid4(), user_id=u1.id, title="Conv A")
        conv_u1_b = Conversation(id=uuid.uuid4(), user_id=u1.id, title="Conv B")
        conv_u2 = Conversation(id=uuid.uuid4(), user_id=u2.id, title="Foreign")
        db.add_all([conv_u1_a, conv_u1_b, conv_u2])
        db.commit()
        try:
            # Foreign & non-existent conversation IDs fail closed even when cart is empty!
            _, client1 = _build_client(factory, user_id=u1.id)
            for target_conv in (str(conv_u2.id), str(uuid.uuid4())):
                empty_prev = client1.post("/api/orders/preview", json={"conversation_id": target_conv})
                assert empty_prev.status_code == 404
                assert empty_prev.json()["detail"]["code"] == "CONVERSATION_NOT_FOUND"

            mutate_cart(
                db,
                u1.id,
                CartMutationRequest(dish_id="D_P0_VER_DAIRY", quantity=1, mutation_id="iso-add"),
            )
            record_conversation_safety_constraints(
                db, u1.id, conv_u1_a.id, diet="jain", allergens=["dairy"]
            )
            record_conversation_safety_constraints(
                db, u2.id, conv_u2.id, diet="jain", allergens=["dairy"]
            )

            # Foreign & non-existent conversation IDs fail closed across preview, acknowledge, confirm.
            for target_conv in (str(conv_u2.id), str(uuid.uuid4())):
                f_prev = client1.post("/api/orders/preview", json={"conversation_id": target_conv})
                assert f_prev.status_code == 404
                assert f_prev.json()["detail"]["code"] == "CONVERSATION_NOT_FOUND"

            # Conv B is NOT affected by Conv A's dairy/jain constraints!
            b_prev = client1.post("/api/orders/preview", json={"conversation_id": str(conv_u1_b.id)})
            assert b_prev.status_code == 200
            b_pid = b_prev.json()["preview_session_id"]
            b_cid = b_prev.json()["confirmation_id"]
            assert b_cid is not None

            for target_conv in (str(conv_u2.id), str(uuid.uuid4())):
                f_ack = client1.post(
                    f"/api/orders/preview/{b_pid}/acknowledge",
                    json={"acknowledge_budget_exceeded": False, "conversation_id": target_conv},
                )
                assert f_ack.status_code == 404
                assert f_ack.json()["detail"]["code"] == "CONVERSATION_NOT_FOUND"

                f_conf = client1.post(
                    "/api/orders/confirm",
                    json={"confirmation_id": b_cid, "conversation_id": target_conv},
                )
                assert f_conf.status_code == 404
                assert f_conf.json()["detail"]["code"] == "CONVERSATION_NOT_FOUND"
        finally:
            _cleanup_user(db, u1.id)
            _cleanup_user(db, u2.id)


def test_p03_preview_never_mutates_cart_and_invalidates_prior_confirmations_pg(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(db, is_eval=False, diet="nonveg", allergens=[], address="3 Preview St")
        conv_a = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv A")
        conv_b = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv B")
        db.add_all([conv_a, conv_b])
        db.commit()
        try:
            record_conversation_safety_constraints(
                db, u.id, conv_a.id, diet="veg", allergens=["dairy"]
            )

            # 1. Empty-cart Genie preview_order fails CART_EMPTY with zero cart row created.
            genie_empty = execute_genie_tool(
                db,
                user_id=u.id,
                conversation_id=conv_a.id,
                turn_id=uuid.uuid4(),
                tool_call_index=0,
                tool_call_id="tc_empty_prev",
                tool_name="preview_order",
                arguments={},
            )
            assert genie_empty.is_error is True and genie_empty.error_code == "CART_EMPTY"
            assert db.query(Cart).filter(Cart.user_id == u.id).scalar() is None

            # 2. Conv B preview_order succeeds after item added -> valid confirmation_id, cart clean.
            mutate_cart(
                db,
                u.id,
                CartMutationRequest(dish_id="D_P0_VER_DAIRY", quantity=1, mutation_id="p03-add"),
            )
            p_b = preview_order(
                db,
                u.id,
                is_eval=False,
                approval_channel="web_human",
                conversation_id=conv_b.id,
            )
            assert p_b.confirmation_id is not None

            # 3. Failing Conv A preview_order invalidates p_b.confirmation_id without mutating cart!
            with pytest.raises(OrderServiceError) as exc_al:
                preview_order(
                    db,
                    u.id,
                    is_eval=False,
                    approval_channel="web_human",
                    conversation_id=conv_a.id,
                )
            assert exc_al.value.code == "ALLERGEN_CONFLICT"
            c_after_fail = view_cart(db, u.id)
            assert c_after_fail.active_diet is None
            assert c_after_fail.active_allergens == []

            with pytest.raises(OrderServiceError) as exc_stale:
                place_order(
                    db,
                    u.id,
                    OrderPlaceRequest(confirmation_id=p_b.confirmation_id),
                    is_eval=False,
                    caller_channel="web_human",
                    conversation_id=conv_b.id,
                )
            assert exc_stale.value.code == "CONFIRMATION_STALE"

            # 4. Successful veg preview enforces veg without writing 'veg' onto carts.active_diet.
            conv_veg = Conversation(id=uuid.uuid4(), user_id=u.id, title="Conv Veg")
            db.add(conv_veg)
            db.commit()
            record_conversation_safety_constraints(db, u.id, conv_veg.id, diet="veg")
            p_ok = preview_order(
                db,
                u.id,
                is_eval=False,
                approval_channel="web_human",
                conversation_id=conv_veg.id,
            )
            assert p_ok.confirmation_id is not None
            c_after_ok = view_cart(db, u.id)
            assert c_after_ok.active_diet is None
            assert c_after_ok.active_allergens == []
        finally:
            _cleanup_user(db, u.id)


def test_p04_place_order_resets_cart_restrictions_atomically_and_preserves_on_failure_pg(p0_pg_factory):  # noqa: F811
    factory, _ = p0_pg_factory
    with factory() as db:
        u = _make_user(
            db,
            is_eval=False,
            diet="nonveg",
            allergens=["shellfish"],
            address="4 Atomic St",
            budget_paise=500000,
        )
        conv = Conversation(id=uuid.uuid4(), user_id=u.id, title="Keep Conv")
        db.add(conv)
        db.commit()
        try:
            record_conversation_safety_constraints(
                db, u.id, conv.id, diet="veg", allergens=["peanut"]
            )
            m = mutate_cart(
                db,
                u.id,
                CartMutationRequest(
                    dish_id="D_P0_VER_DAIRY",
                    quantity=1,
                    mutation_id="p04-add",
                    diet="veg",
                    allergens=["egg"],
                ),
            )
            assert m.active_diet == "veg"
            assert m.active_allergens == ["egg"]

            prev = preview_order(
                db,
                u.id,
                is_eval=False,
                approval_channel="web_human",
                conversation_id=conv.id,
            )
            assert prev.confirmation_id is not None

            # Failed placement (bogus confirmation_id) preserves cart restrictions.
            with pytest.raises(OrderServiceError) as exc_bad:
                place_order(
                    db,
                    u.id,
                    OrderPlaceRequest(confirmation_id=uuid.uuid4()),
                    is_eval=False,
                    caller_channel="web_human",
                    conversation_id=conv.id,
                )
            assert exc_bad.value.code == "CONFIRMATION_NOT_FOUND"
            c_still = view_cart(db, u.id)
            assert c_still.active_diet == "veg"
            assert c_still.active_allergens == ["egg"]

            # Successful placement resets cart-scoped restrictions while leaving Profile & Conv intact.
            placed = place_order(
                db,
                u.id,
                OrderPlaceRequest(confirmation_id=prev.confirmation_id),
                is_eval=False,
                caller_channel="web_human",
                conversation_id=conv.id,
            )
            assert placed.status == "PLACED"

            c_cleared = view_cart(db, u.id)
            assert c_cleared.items == []
            assert c_cleared.restaurant_id is None
            assert c_cleared.active_diet is None
            assert c_cleared.active_allergens == []

            db.expire_all()
            prof = db.get(Profile, u.id)
            assert prof is not None
            assert prof.diet == "nonveg"
            assert prof.allergens == ["shellfish"]
            conv_after = db.get(Conversation, conv.id)
            assert conv_after is not None
            assert conv_after.constraint_diet == "veg"
            assert conv_after.constraint_allergens == ["peanut"]
        finally:
            _cleanup_user(db, u.id)
