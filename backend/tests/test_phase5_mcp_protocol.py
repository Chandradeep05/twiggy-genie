"""Phase 5 MCP protocol, config, schema, Host header, and auth unit tests."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth.dependencies import AuthenticatedUser
from app.config import Settings
from app.main import create_app
from app.mcp.auth import MCPAuthASGIMiddleware, current_mcp_user, get_current_mcp_user
from app.mcp.server import MANDATORY_MCP_TOOLS

MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "Authorization": "Bearer test-opaque-token",
}


def _fake_session_factory():
    class _DummyDB:
        def close(self) -> None:
            pass

    return _DummyDB()


def _make_settings(**overrides) -> Settings:
    return Settings(
        token_pepper="a" * 64,
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret="s" * 32,
        mcp_allowed_hosts=overrides.pop("mcp_allowed_hosts", "localhost:*,127.0.0.1:*,testserver"),
        **overrides,
    )


def _rpc(method: str, params: dict | None = None, req_id: int = 1) -> dict:
    body: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    return body


def test_mcp_allowed_hosts_validation():
    s = Settings(mcp_allowed_hosts="twiggy-genie.onrender.com,localhost:*,127.0.0.1:*")
    assert s.mcp_allowed_hosts_list == [
        "twiggy-genie.onrender.com",
        "localhost:*",
        "127.0.0.1:*",
    ]
    for bad in ("", "   ", "*", "localhost:*,*", "https://example.com", "example.com/mcp", "bad host"):
        with pytest.raises(ValidationError):
            Settings(mcp_allowed_hosts=bad)


def test_mcp_tool_discovery_exposes_exact_eight_tools(monkeypatch):
    uid = uuid.uuid4()
    monkeypatch.setattr(
        "app.mcp.auth.authenticate_mcp_header",
        lambda auth, settings, db: AuthenticatedUser(uid, "opaque_token", is_eval=True),
    )
    app = create_app(
        settings_override=_make_settings(),
        session_factory_provider=lambda: _fake_session_factory,
    )
    with TestClient(app) as client:
        # Existing health route remains intact alongside root-mounted /mcp
        assert client.get("/health/live").status_code == 200

        init_res = client.post(
            "/mcp",
            headers=MCP_HEADERS,
            json=_rpc(
                "initialize",
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            ),
        )
        assert init_res.status_code == 200
        assert init_res.json()["result"]["serverInfo"]["name"] == "twiggy-genie"

        list_res = client.post("/mcp", headers=MCP_HEADERS, json=_rpc("tools/list", {}, req_id=2))
        assert list_res.status_code == 200
        tools = list_res.json()["result"]["tools"]
        names = [t["name"] for t in tools]
        assert len(names) == 8
        assert set(names) == set(MANDATORY_MCP_TOOLS)

        # Confirm add_to_cart requires mutation_id in its published JSON schema
        add_tool = next(t for t in tools if t["name"] == "add_to_cart")
        assert "mutation_id" in add_tool["inputSchema"]["required"]
        assert "dish_id" in add_tool["inputSchema"]["required"]
        assert "quantity" in add_tool["inputSchema"]["required"]


def test_mcp_input_schema_and_validation_errors(monkeypatch):
    uid = uuid.uuid4()
    monkeypatch.setattr(
        "app.mcp.auth.authenticate_mcp_header",
        lambda auth, settings, db: AuthenticatedUser(uid, "opaque_token", is_eval=True),
    )
    app = create_app(
        settings_override=_make_settings(),
        session_factory_provider=lambda: _fake_session_factory,
    )
    with TestClient(app) as client:
        # Inverted price range in search_restaurants
        r1 = client.post(
            "/mcp",
            headers=MCP_HEADERS,
            json=_rpc(
                "tools/call",
                {
                    "name": "search_restaurants",
                    "arguments": {"min_price_paise": 50000, "max_price_paise": 10000},
                },
                req_id=10,
            ),
        )
        assert r1.status_code == 200
        payload1 = r1.json()["result"]
        assert payload1["isError"] is True
        assert json.loads(payload1["content"][0]["text"])["code"] == "VALIDATION_ERROR"

        # Pre-acknowledgement without preview_session_id rejected
        r2 = client.post(
            "/mcp",
            headers=MCP_HEADERS,
            json=_rpc(
                "tools/call",
                {
                    "name": "preview_order",
                    "arguments": {"acknowledge_high_value": True},
                },
                req_id=11,
            ),
        )
        assert r2.status_code == 200
        payload2 = r2.json()["result"]
        assert payload2["isError"] is True
        assert json.loads(payload2["content"][0]["text"])["code"] == "VALIDATION_ERROR"

        # add_to_cart missing mutation_id rejected
        r3 = client.post(
            "/mcp",
            headers=MCP_HEADERS,
            json=_rpc(
                "tools/call",
                {
                    "name": "add_to_cart",
                    "arguments": {"dish_id": "D0001", "quantity": 1},
                },
                req_id=12,
            ),
        )
        assert r3.status_code == 200
        assert r3.json()["result"]["isError"] is True


def test_mcp_host_header_dns_rebinding_protection(monkeypatch):
    uid = uuid.uuid4()
    monkeypatch.setattr(
        "app.mcp.auth.authenticate_mcp_header",
        lambda auth, settings, db: AuthenticatedUser(uid, "opaque_token", is_eval=True),
    )
    app = create_app(
        settings_override=_make_settings(mcp_allowed_hosts="twiggy-genie.onrender.com,localhost:*"),
        session_factory_provider=lambda: _fake_session_factory,
    )
    with TestClient(app) as client:
        # Allowed Render hostname passes
        ok = client.post(
            "/mcp",
            headers={**MCP_HEADERS, "Host": "twiggy-genie.onrender.com"},
            json=_rpc("tools/list", {}, req_id=1),
        )
        assert ok.status_code == 200

        # Disallowed host rejected with 421 Misdirected Request
        bad = client.post(
            "/mcp",
            headers={**MCP_HEADERS, "Host": "evil.example.com"},
            json=_rpc("tools/list", {}, req_id=2),
        )
        assert bad.status_code == 421


def test_mcp_auth_failures_no_jwt_fallthrough_and_log_redaction(caplog):
    app = create_app(
        settings_override=_make_settings(),
        session_factory_provider=lambda: _fake_session_factory,
    )
    secret_tok = "opaque_secret_never_log_me_12345"
    bad_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.invalidsignature"

    with TestClient(app) as client:
        # Missing Authorization
        r_missing = client.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json=_rpc("tools/list", {}),
        )
        assert r_missing.status_code == 401
        assert r_missing.headers.get("www-authenticate") == "Bearer"

        # Malformed Authorization
        r_mal = client.post(
            "/mcp",
            headers={**MCP_HEADERS, "Authorization": f"Basic {secret_tok}"},
            json=_rpc("tools/list", {}),
        )
        assert r_mal.status_code == 401
        assert r_mal.headers.get("www-authenticate") == "Bearer"

        # Invalid JWT immediately returns 401 (never falls through to opaque token auth)
        r_jwt = client.post(
            "/mcp",
            headers={**MCP_HEADERS, "Authorization": f"Bearer {bad_jwt}"},
            json=_rpc("tools/list", {}),
        )
        assert r_jwt.status_code == 401
        assert r_jwt.headers.get("www-authenticate") == "Bearer"

    assert secret_tok not in caplog.text
    assert bad_jwt not in caplog.text


def test_mcp_auth_contextvar_isolation_and_reset_on_exception(monkeypatch):
    u1, u2 = uuid.uuid4(), uuid.uuid4()
    seen: list[tuple[str, uuid.UUID]] = []

    def _fake_auth(auth, settings, db):
        if auth == "Bearer u1":
            return AuthenticatedUser(u1, "opaque_token", is_eval=True)
        return AuthenticatedUser(u2, "opaque_token", is_eval=True)

    monkeypatch.setattr("app.mcp.auth.authenticate_mcp_header", _fake_auth)

    async def _inner(scope, receive, send):
        tag = "u1" if scope["headers"][0][1] == b"Bearer u1" else "u2"
        await asyncio.sleep(0.02 if tag == "u1" else 0.005)
        seen.append((tag, get_current_mcp_user().user_id))
        if tag == "u1":
            raise RuntimeError("boom")

    mw = MCPAuthASGIMiddleware(
        _inner,
        settings_provider=_make_settings,
        session_factory_provider=lambda: _fake_session_factory,
    )

    async def _run():
        async def _send(_msg):
            pass

        async def _recv():
            return {"type": "http.request", "body": b""}

        s1 = {"type": "http", "path": "/mcp", "headers": [(b"authorization", b"Bearer u1")]}
        s2 = {"type": "http", "path": "/mcp", "headers": [(b"authorization", b"Bearer u2")]}
        results = await asyncio.gather(mw(s1, _recv, _send), mw(s2, _recv, _send), return_exceptions=True)
        assert isinstance(results[0], RuntimeError)
        assert results[1] is None

    asyncio.run(_run())
    assert ("u1", u1) in seen
    assert ("u2", u2) in seen
    assert current_mcp_user.get() is None


def test_mcp_search_restaurants_normalization_parity_with_genie(monkeypatch):
    import app.mcp.server as mcp_srv_mod

    uid = uuid.uuid4()
    monkeypatch.setattr(
        "app.mcp.auth.authenticate_mcp_header",
        lambda auth, settings, db: AuthenticatedUser(uid, "opaque_token", is_eval=True),
    )
    monkeypatch.setattr(
        mcp_srv_mod,
        "record_session_safety_constraints",
        lambda db, u, **kwargs: (kwargs.get("diet"), list(kwargs.get("allergens") or [])),
    )
    monkeypatch.setattr(mcp_srv_mod, "get_profile_for_user", lambda db, u: None)

    captured: list[tuple[str | None, str | None, int | None]] = []

    class _FakeResp:
        def model_dump(self, mode="json"):
            return {
                "items": [],
                "pagination": {"page": 1, "page_size": 10, "total": 0, "total_pages": 0},
            }

    def _fake_search(db, q, **kwargs):
        captured.append((q.cuisine, q.dish_query, q.max_price_paise))
        return _FakeResp()

    monkeypatch.setattr(mcp_srv_mod, "catalog_search_restaurants", _fake_search)

    app = create_app(
        settings_override=_make_settings(),
        session_factory_provider=lambda: _fake_session_factory,
    )
    with TestClient(app) as client:
        for req_id, arguments in (
            (20, {"city": "Mumbai", "dish_query": "light"}),
            (21, {"city": "Mumbai", "dish_query": "dessert", "max_price_paise": 15000}),
            (22, {"city": "Pune", "cuisine": "North Indian", "dish_query": "sweet"}),
            (23, {"city": "Bengaluru", "dish_query": "spicy paneer", "max_price_paise": 30000}),
        ):
            r = client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json=_rpc(
                    "tools/call",
                    {"name": "search_restaurants", "arguments": arguments},
                    req_id=req_id,
                ),
            )
            assert r.status_code == 200
            assert r.json()["result"]["isError"] is False

    assert captured == [
        (None, None, None),
        ("Desserts", None, 15000),
        ("North Indian", None, None),
        (None, "spicy paneer", 30000),
    ]


def test_mcp_search_restaurants_normalizes_dish_query_edges(monkeypatch):
    import app.mcp.server as mcp_server_mod

    uid = uuid.uuid4()
    monkeypatch.setattr(
        "app.mcp.auth.authenticate_mcp_header",
        lambda auth, settings, db: AuthenticatedUser(uid, "opaque_token", is_eval=True),
    )
    monkeypatch.setattr(
        mcp_server_mod,
        "record_session_safety_constraints",
        lambda db, user_id, **kwargs: (kwargs.get("diet"), list(kwargs.get("allergens") or [])),
    )
    monkeypatch.setattr(mcp_server_mod, "get_profile_for_user", lambda db, user_id: None)

    captured_queries: list[dict] = []

    class _FakeResp:
        def model_dump(self, mode="json"):
            return {"items": [], "pagination": {"page": 1, "page_size": 10, "total": 0, "total_pages": 0}}

    def _fake_search(db, query, **kwargs):
        captured_queries.append(
            {
                "city": query.city,
                "cuisine": query.cuisine,
                "dish_query": query.dish_query,
                "max_price_paise": query.max_price_paise,
                "page": query.page,
                "page_size": query.page_size,
            }
        )
        return _FakeResp()

    monkeypatch.setattr(mcp_server_mod, "catalog_search_restaurants", _fake_search)

    app = create_app(
        settings_override=_make_settings(),
        session_factory_provider=lambda: _fake_session_factory,
    )
    cases = [
        (None, None),
        ("", None),
        ("   ", None),
        ("dinner", None),
        ("Lunch", None),
        ("BREAKFAST", None),
        ("meal", None),
        ("snacks", None),
        ("  Masala Dosa  ", "Masala Dosa"),
        ("dinner biryani", "dinner biryani"),
    ]
    with TestClient(app) as client:
        for idx, (raw_query, expected_query) in enumerate(cases, start=1):
            args = {"city": "Bengaluru", "cuisine": "Indian", "max_price_paise": 50000}
            if raw_query is not None:
                args["dish_query"] = raw_query
            res = client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json=_rpc("tools/call", {"name": "search_restaurants", "arguments": args}, req_id=idx),
            )
            assert res.status_code == 200
            assert res.json()["result"]["isError"] is False
            assert captured_queries[-1] == {
                "city": "Bengaluru",
                "cuisine": "Indian",
                "dish_query": expected_query,
                "max_price_paise": 50000,
                "page": 1,
                "page_size": 10,
            }
