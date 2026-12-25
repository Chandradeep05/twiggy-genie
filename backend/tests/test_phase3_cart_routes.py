"""Phase 3.4 REST API tests for authenticated cart routes and OpenAPI contracts.

Uses FastAPI TestClient with dependency overrides and mocked/in-memory CartService
calls strictly for route-layer verification. Does NOT prove real PostgreSQL
locking or concurrency (which remains BLOCKED pending isolated TEST_DATABASE_URL).
"""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.db.session import get_db
from app.main import create_app
from app.schemas.cart import CartResponse
from app.services.cart_service import CartServiceError


def _empty_resp(*, version: int = 0, cart_id: uuid.UUID | None = None, replay: bool = False) -> CartResponse:
    return CartResponse(
        cart_id=cart_id,
        version=version,
        restaurant_id=None,
        restaurant=None,
        items=[],
        subtotal_paise=0,
        delivery_fee_paise=0,
        platform_fee_paise=0,
        gst_paise=0,
        total_paise=0,
        idempotent_replay=replay,
    )


def _build_client(
    *,
    authed: bool = True,
    user_id: uuid.UUID | None = None,
    auth_method: str = "supabase_jwt",
):
    app = create_app()
    fake_db = MagicMock()
    uid = user_id or uuid.UUID("00000000-0000-0000-0000-000000000001")

    def _override_db():
        yield fake_db

    app.dependency_overrides[get_db] = _override_db
    if authed:
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            user_id=uid,
            auth_method=auth_method,  # type: ignore[arg-type]
            is_eval=(auth_method == "opaque_token"),
        )
    return app, uid


# ---------------------------------------------------------------------------
# 1. Authentication & isolation
# ---------------------------------------------------------------------------


def test_cart_routes_require_authentication():
    app, _ = _build_client(authed=False)
    with TestClient(app) as client:
        assert client.get("/api/cart").status_code == 401
        assert (
            client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1, "mutation_id": "m-1"}).status_code
            == 401
        )
        assert client.request("DELETE", "/api/cart", json={"mutation_id": "c-1"}).status_code == 401


def test_cart_routes_reject_invalid_jwt_without_opaque_fallback():
    app, _ = _build_client(authed=False)
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer invalid.jwt.token"}
        assert client.get("/api/cart", headers=headers).status_code == 401


@pytest.mark.parametrize("auth_method", ["supabase_jwt", "opaque_token"])
def test_cart_routes_support_jwt_and_opaque_auth_and_derive_user_id(auth_method: str):
    uid_a = uuid.UUID("00000000-0000-0000-0000-0000000000aa")
    app, _ = _build_client(authed=True, user_id=uid_a, auth_method=auth_method)
    with patch("app.api.routes_cart.view_cart", return_value=_empty_resp(version=0)) as mock_view:
        with TestClient(app) as client:
            resp = client.get("/api/cart")
            assert resp.status_code == 200
            assert resp.json()["version"] == 0
            assert resp.json()["cart_id"] is None
            mock_view.assert_called_once()
            assert mock_view.call_args.args[1] == uid_a


# ---------------------------------------------------------------------------
# 2. Endpoint happy paths
# ---------------------------------------------------------------------------


def test_post_mutate_and_delete_clear_delegate_to_cart_service():
    uid = uuid.UUID("00000000-0000-0000-0000-0000000000bb")
    cid = uuid.uuid4()
    app, _ = _build_client(authed=True, user_id=uid)

    with (
        patch("app.api.routes_cart.mutate_cart", return_value=_empty_resp(version=1, cart_id=cid)) as mock_mut,
        patch("app.api.routes_cart.clear_cart", return_value=_empty_resp(version=2, cart_id=cid)) as mock_clr,
    ):
        with TestClient(app) as client:
            r_add = client.post(
                "/api/cart/items",
                json={"dish_id": "D0001", "quantity": 2, "mode": "add", "mutation_id": "m-1", "expected_version": 0},
            )
            assert r_add.status_code == 200
            assert r_add.json()["version"] == 1
            assert mock_mut.call_args.args[1] == uid

            r_rm = client.post(
                "/api/cart/items",
                json={"dish_id": "D0001", "quantity": 0, "mode": "set", "mutation_id": "m-2"},
            )
            assert r_rm.status_code == 200

            r_del = client.request(
                "DELETE",
                "/api/cart",
                json={"mutation_id": "clr-1", "expected_version": 1},
            )
            assert r_del.status_code == 200
            assert r_del.json()["version"] == 2
            assert mock_clr.call_args.args[1] == uid


# ---------------------------------------------------------------------------
# 3. Request validation (extra fields, malformed JSON, strict types)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_body",
    [
        {"dish_id": "D0001", "quantity": 1},  # missing mutation_id
        {"dish_id": "D0001", "quantity": 0, "mode": "add", "mutation_id": "m-1"},  # add 0
        {"dish_id": "D0001", "quantity": 51, "mutation_id": "m-1"},  # > 50
        {"dish_id": "D0001", "quantity": 1, "mode": "replace", "mutation_id": "m-1"},  # invalid mode
        {"dish_id": "D0001", "quantity": 1, "mutation_id": "m-1", "user_id": str(uuid.uuid4())},
        {"dish_id": "D0001", "quantity": 1, "mutation_id": "m-1", "cart_id": str(uuid.uuid4())},
        {"dish_id": "D0001", "quantity": 1, "mutation_id": "m-1", "restaurant_id": "R001"},
        {"dish_id": "D0001", "quantity": 1, "mutation_id": "m-1", "unit_price": 100},
        {"dish_id": "D0001", "quantity": 1, "mutation_id": "m-1", "total": 100},
    ],
)
def test_post_cart_items_rejects_invalid_and_authoritative_extra_fields(bad_body):
    app, _ = _build_client(authed=True)
    with TestClient(app) as client:
        resp = client.post("/api/cart/items", json=bad_body)
        assert resp.status_code == 422


def test_malformed_json_and_delete_validation():
    app, _ = _build_client(authed=True)
    with TestClient(app) as client:
        bad_json = client.post(
            "/api/cart/items",
            content=b"{not-valid-json",
            headers={"Content-Type": "application/json"},
        )
        assert bad_json.status_code == 422

        missing_mut = client.request("DELETE", "/api/cart", json={})
        assert missing_mut.status_code == 422

        extra_del = client.request("DELETE", "/api/cart", json={"mutation_id": "c-1", "user_id": "spoof"})
        assert extra_del.status_code == 422


# ---------------------------------------------------------------------------
# 4. Centralized HTTP error mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "expected_status"),
    [
        ("CART_NOT_FOUND", 404),
        ("DISH_NOT_FOUND", 404),
        ("DIFFERENT_RESTAURANT", 409),
        ("CART_VERSION_CONFLICT", 409),
        ("IDEMPOTENCY_CONFLICT", 409),
        ("PRICE_CHANGED", 409),
        ("RESTAURANT_CLOSED", 409),
        ("DISH_UNAVAILABLE", 409),
        ("QUANTITY_LIMIT_EXCEEDED", 422),
        ("DIETARY_CONFLICT", 422),
        ("ALLERGEN_CONFLICT", 422),
        ("UNKNOWN_ALLERGEN_COVERAGE", 422),
        ("INVALID_MUTATION", 422),
    ],
)
def test_cart_error_status_mapping(code: str, expected_status: int):
    app, _ = _build_client(authed=True)
    err = CartServiceError(code, f"error {code}", http_status=400, details={"k": "v"})  # type: ignore[arg-type]
    with patch("app.api.routes_cart.mutate_cart", side_effect=err):
        with TestClient(app) as client:
            resp = client.post(
                "/api/cart/items",
                json={"dish_id": "D0001", "quantity": 1, "mutation_id": "m-err"},
            )
            assert resp.status_code == expected_status
            assert resp.json()["detail"]["code"] == code
            assert resp.json()["detail"]["message"] == f"error {code}"


def test_unexpected_exception_returns_safe_500_without_leaking_details():
    app, _ = _build_client(authed=True)
    with patch("app.api.routes_cart.view_cart", side_effect=RuntimeError("SECRET_DB_PASSWORD_LEAK")):
        with TestClient(app) as client:
            resp = client.get("/api/cart")
            assert resp.status_code == 500
            body = resp.json()
            assert body["detail"]["code"] == "INTERNAL_ERROR"
            assert "SECRET_DB_PASSWORD_LEAK" not in resp.text
            assert "Traceback" not in resp.text


# ---------------------------------------------------------------------------
# 5. OpenAPI schema contract verification
# ---------------------------------------------------------------------------


def test_openapi_exposes_all_cart_endpoints_without_description():
    app, _ = _build_client(authed=False)
    schema = app.openapi()
    paths = schema["paths"]
    assert "get" in paths["/api/cart"]
    assert "delete" in paths["/api/cart"]
    assert "post" in paths["/api/cart/items"]

    rest_schema = schema["components"]["schemas"]["CartRestaurantSummary"]
    assert "description" not in rest_schema.get("properties", {})
