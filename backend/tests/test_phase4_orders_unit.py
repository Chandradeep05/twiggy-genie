"""Phase 4 unit, schema, lifecycle-boundary, and REST route tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.db.session import get_db
from app.main import create_app
from app.schemas.order import (
    OrderPlaceRequest,
    OrderPreviewAcknowledgeRequest,
)
from app.services.order_service import OrderServiceError, derive_order_status


# ---------------------------------------------------------------------------
# 1. Pure lifecycle boundary tests (DEC-04)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("elapsed_seconds", "expected"),
    [
        (0, "PLACED"),
        (119.9, "PLACED"),
        (120, "ACCEPTED"),
        (299.9, "ACCEPTED"),
        (300, "PREPARING"),
        (599.9, "PREPARING"),
        (600, "OUT_FOR_DELIVERY"),  # prep_minutes = 10
        (1799.9, "OUT_FOR_DELIVERY"),
        (1800, "DELIVERED"),  # eta_minutes = 30
        (3600, "DELIVERED"),
    ],
)
def test_derive_order_status_exact_half_open_boundaries(elapsed_seconds: float, expected: str):
    placed = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)
    now = placed + timedelta(seconds=elapsed_seconds)
    assert (
        derive_order_status(
            placed_at=placed,
            cancelled_at=None,
            prep_minutes=10,
            eta_minutes=30,
            now_utc=now,
        )
        == expected
    )


def test_derive_order_status_cancelled_terminal_and_invalid_timing():
    placed = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)
    assert (
        derive_order_status(
            placed_at=placed,
            cancelled_at=placed + timedelta(seconds=30),
            prep_minutes=10,
            eta_minutes=30,
            now_utc=placed + timedelta(hours=5),
        )
        == "CANCELLED"
    )
    with pytest.raises(OrderServiceError) as exc1:
        derive_order_status(
            placed_at=placed, cancelled_at=None, prep_minutes=5, eta_minutes=20, now_utc=placed
        )
    assert exc1.value.code == "INVALID_ORDER_TIMING"
    with pytest.raises(OrderServiceError) as exc2:
        derive_order_status(
            placed_at=placed, cancelled_at=None, prep_minutes=20, eta_minutes=20, now_utc=placed
        )
    assert exc2.value.code == "INVALID_ORDER_TIMING"


# ---------------------------------------------------------------------------
# 2. Schema validation tests
# ---------------------------------------------------------------------------


def test_order_schemas_instructions_and_extra_forbid():
    cid = uuid.uuid4()
    ok = OrderPlaceRequest(confirmation_id=cid, customer_instructions="x" * 500)
    assert len(ok.customer_instructions or "") == 500

    blank = OrderPlaceRequest(confirmation_id=cid, customer_instructions="   ")
    assert blank.customer_instructions is None

    with pytest.raises(ValidationError):
        OrderPlaceRequest(confirmation_id=cid, customer_instructions="x" * 501)
    with pytest.raises(ValidationError):
        OrderPlaceRequest(confirmation_id=cid, total_paise=100)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        OrderPreviewAcknowledgeRequest(budget_paise=999999)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# 3. REST route authentication, error mapping, and OpenAPI checks
# ---------------------------------------------------------------------------


def _build_client(*, authed: bool = True, user_id: uuid.UUID | None = None):
    app = create_app()
    fake_db = MagicMock()
    uid = user_id or uuid.UUID("00000000-0000-0000-0000-000000000001")
    app.dependency_overrides[get_db] = lambda: (yield fake_db)
    if authed:
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            user_id=uid, auth_method="supabase_jwt", is_eval=False
        )
    return app, uid


def test_order_routes_require_auth_and_reject_invalid_jwt():
    app, _ = _build_client(authed=False)
    oid = uuid.uuid4()
    with TestClient(app) as client:
        assert client.post("/api/orders/preview").status_code == 401
        assert client.post(f"/api/orders/preview/{oid}/acknowledge", json={}).status_code == 401
        assert client.post("/api/orders/confirm", json={"confirmation_id": str(oid)}).status_code == 401
        assert client.get("/api/orders").status_code == 401
        assert client.get(f"/api/orders/{oid}").status_code == 401
        assert client.post(f"/api/orders/{oid}/cancel").status_code == 401
        assert (
            client.get("/api/orders", headers={"Authorization": "Bearer invalid.jwt.tok"}).status_code
            == 401
        )


def test_order_confirm_duplicate_returns_409_with_existing_order_id():
    app, _ = _build_client(authed=True)
    existing_id = uuid.uuid4()
    err = OrderServiceError(
        "CONFIRMATION_ALREADY_USED",
        "Already used.",
        http_status=409,
        existing_order_id=existing_id,
    )
    with patch("app.api.routes_orders.place_order", side_effect=err):
        with TestClient(app) as client:
            resp = client.post("/api/orders/confirm", json={"confirmation_id": str(uuid.uuid4())})
            assert resp.status_code == 409
            body = resp.json()["detail"]
            assert body["code"] == "CONFIRMATION_ALREADY_USED"
            assert body["existing_order_id"] == str(existing_id)


def test_order_routes_safe_500_and_openapi_paths():
    app, _ = _build_client(authed=True)
    with patch("app.api.routes_orders.list_orders", side_effect=RuntimeError("SECRET_SQL_ERROR")):
        with TestClient(app) as client:
            resp = client.get("/api/orders")
            assert resp.status_code == 500
            assert "SECRET_SQL_ERROR" not in resp.text

    paths = app.openapi()["paths"]
    assert "post" in paths["/api/orders/preview"]
    assert "post" in paths["/api/orders/preview/{preview_session_id}/acknowledge"]
    assert "post" in paths["/api/orders/confirm"]
    assert "get" in paths["/api/orders"]
    assert "get" in paths["/api/orders/{order_id}"]
    assert "post" in paths["/api/orders/{order_id}/cancel"]


def test_order_service_requires_explicit_approval_context():
    from app.services.order_service import (
        _issue_confirmation,
        acknowledge_preview,
        place_order,
        preview_order,
    )

    uid = uuid.uuid4()
    pid = uuid.uuid4()
    cid = uuid.uuid4()
    fake_db = MagicMock()
    now = datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)

    with pytest.raises(TypeError, match="approval_channel"):
        _issue_confirmation(fake_db, MagicMock(), now)  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="approval_channel"):
        preview_order(fake_db, uid, is_eval=False)  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="approval_channel"):
        acknowledge_preview(
            fake_db, uid, pid, OrderPreviewAcknowledgeRequest(), is_eval=False
        )  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="caller_channel"):
        place_order(
            fake_db, uid, OrderPlaceRequest(confirmation_id=cid), is_eval=False
        )  # type: ignore[call-arg]
    assert fake_db.execute.call_count == 0


@pytest.mark.parametrize("bad_channel", ["eval_mcp", "mcp", ""])
def test_order_service_rejects_non_eval_invalid_channels_before_db(bad_channel: str):
    from app.services.order_service import acknowledge_preview, place_order, preview_order

    uid = uuid.uuid4()
    pid = uuid.uuid4()
    cid = uuid.uuid4()
    fake_db = MagicMock()

    with pytest.raises(OrderServiceError) as exc_prev:
        preview_order(fake_db, uid, is_eval=False, approval_channel=bad_channel)
    assert exc_prev.value.http_status == 403
    assert exc_prev.value.code == "HUMAN_APPROVAL_REQUIRED"

    with pytest.raises(OrderServiceError) as exc_ack:
        acknowledge_preview(
            fake_db,
            uid,
            pid,
            OrderPreviewAcknowledgeRequest(acknowledge_budget_exceeded=True),
            is_eval=False,
            approval_channel=bad_channel,
        )
    assert exc_ack.value.http_status == 403
    assert exc_ack.value.code == "HUMAN_APPROVAL_REQUIRED"

    with pytest.raises(OrderServiceError) as exc_place:
        place_order(
            fake_db,
            uid,
            OrderPlaceRequest(confirmation_id=cid),
            is_eval=False,
            caller_channel=bad_channel,
        )
    assert exc_place.value.http_status == 403
    assert exc_place.value.code == "HUMAN_APPROVAL_REQUIRED"

    assert fake_db.execute.call_count == 0


def test_order_routes_pass_explicit_channels_for_jwt_eval_and_mcp_tokens():
    from app.api import routes_orders
    from app.auth.dependencies import AuthenticatedUser, get_current_user

    uid = uuid.uuid4()
    pid = uuid.uuid4()
    cid = uuid.uuid4()
    cases = [
        (AuthenticatedUser(uid, "supabase_jwt", is_eval=False), False, "web_human", "web_human"),
        (AuthenticatedUser(uid, "opaque_token", is_eval=True), True, "eval_mcp", "eval_mcp"),
        (AuthenticatedUser(uid, "opaque_token", is_eval=False), False, "pending", "mcp"),
    ]

    for auth_user, exp_eval, exp_prev_ch, exp_action_ch in cases:
        app, _ = _build_client(authed=True)
        app.dependency_overrides[get_current_user] = lambda u=auth_user: u
        with (
            patch("app.api.routes_orders.preview_order", return_value=_dummy_preview_dict(pid)) as p_prev,
            patch("app.api.routes_orders.acknowledge_preview", return_value=_dummy_preview_dict(pid)) as p_ack,
            patch("app.api.routes_orders.place_order", return_value=_dummy_order_dict(cid)) as p_place,
        ):
            # Call route handlers directly to verify exact forwarded kwargs cleanly
            fake_db = MagicMock()
            routes_orders.post_order_preview(user=auth_user, db=fake_db)
            routes_orders.post_order_preview_acknowledge(
                preview_session_id=pid,
                payload=OrderPreviewAcknowledgeRequest(),
                user=auth_user,
                db=fake_db,
            )
            routes_orders.post_order_confirm(
                payload=OrderPlaceRequest(confirmation_id=cid),
                user=auth_user,
                db=fake_db,
            )
            assert p_prev.call_args.kwargs["is_eval"] is exp_eval
            assert p_prev.call_args.kwargs["approval_channel"] == exp_prev_ch
            assert p_ack.call_args.kwargs["is_eval"] is exp_eval
            assert p_ack.call_args.kwargs["approval_channel"] == exp_action_ch
            assert p_place.call_args.kwargs["is_eval"] is exp_eval
            assert p_place.call_args.kwargs["caller_channel"] == exp_action_ch


def _dummy_preview_dict(pid: uuid.UUID) -> MagicMock:
    m = MagicMock()
    m.preview_session_id = pid
    return m


def _dummy_order_dict(cid: uuid.UUID) -> MagicMock:
    m = MagicMock()
    m.id = cid
    return m


def test_genie_preview_passes_pending_and_blocks_place_order():
    from app.ai.tool_registry import execute_genie_tool

    uid = uuid.uuid4()
    conv_id = uuid.uuid4()
    turn_id = uuid.uuid4()
    fake_db = MagicMock()

    mock_preview = MagicMock()
    mock_preview.model_dump.return_value = {"approval_channel": "pending", "confirmation_id": None}
    with patch("app.ai.tool_registry.order_preview_order", return_value=mock_preview) as p_prev:
        res = execute_genie_tool(
            fake_db,
            user_id=uid,
            conversation_id=conv_id,
            turn_id=turn_id,
            tool_call_index=0,
            tool_call_id="tc_0",
            tool_name="preview_order",
            arguments={},
        )
    assert res.is_error is False
    assert p_prev.call_args.kwargs["is_eval"] is False
    assert p_prev.call_args.kwargs["approval_channel"] == "pending"

    blocked = execute_genie_tool(
        fake_db,
        user_id=uid,
        conversation_id=conv_id,
        turn_id=turn_id,
        tool_call_index=1,
        tool_call_id="tc_1",
        tool_name="place_order",
        arguments={"confirmation_id": str(uuid.uuid4())},
    )
    assert blocked.is_error is True
    assert blocked.error_code == "TOOL_NOT_ALLOWED"
