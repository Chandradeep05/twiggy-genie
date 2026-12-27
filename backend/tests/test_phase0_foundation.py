"""Phase 0 & 0.1 foundation smoke, security, logging, and health tests."""

from __future__ import annotations

import json
import logging
import sys
import uuid

import pytest
from fastapi.testclient import TestClient

from app.api import health as health_module
from app.config import DEFAULT_ENV_FILE, Settings, get_settings
from app.logging import (
    MAX_REQUEST_ID_LENGTH,
    REDACTED,
    JsonRedactingFormatter,
    _TWIGGY_HANDLER_ATTR,
    configure_logging,
    redact_text,
    redact_value,
    sanitize_request_id,
)
from app.main import create_app


@pytest.fixture(autouse=True)
def _clear_health_cache() -> None:
    health_module.reset_readiness_cache()


def _client_with_settings(settings: Settings) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


def test_default_env_file_resolves_to_backend_dir() -> None:
    assert DEFAULT_ENV_FILE.name == ".env"
    assert DEFAULT_ENV_FILE.parent.name == "backend"


def test_health_live_returns_200_and_valid_request_id() -> None:
    client = _client_with_settings(Settings(database_url=None))
    resp = client.get("/health/live", headers={"X-Request-ID": "req-test_123.ok"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "alive", "service": "twiggy-genie-backend"}
    assert resp.headers["X-Request-ID"] == "req-test_123.ok"


@pytest.mark.parametrize(
    "bad_id",
    [
        None,
        "",
        "   ",
        "a" * (MAX_REQUEST_ID_LENGTH + 1),
        "bad\r\nInjected: true",
        "bad\nline",
        "bad\x00null",
        "has spaces inside",
        "bad/slash$char",
    ],
)
def test_invalid_request_id_falls_back_to_uuid(bad_id: str | None) -> None:
    sanitized = sanitize_request_id(bad_id)
    parsed = uuid.UUID(sanitized)
    assert parsed.version == 4


def test_oversized_and_space_request_id_replaced_in_response_header() -> None:
    client = _client_with_settings(Settings(database_url=None))
    resp = client.get("/health/live", headers={"X-Request-ID": "x" * 100})
    assert resp.status_code == 200
    parsed = uuid.UUID(resp.headers["X-Request-ID"])
    assert parsed.version == 4


def test_health_ready_returns_503_when_db_unconfigured() -> None:
    client = _client_with_settings(Settings(database_url=None))
    for path in ("/health/ready", "/health"):
        resp = client.get(path)
        assert resp.status_code == 503
        body = resp.json()
        assert body["status"] == "not_ready"
        assert body["database"] == "unconfigured"


def test_health_ready_returns_503_when_db_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        health_module, "check_database_readiness", lambda dsn, timeout_seconds=3: (False, "unknown")
    )
    client = _client_with_settings(
        Settings(database_url="postgresql+psycopg://user:secret@127.0.0.1:5432/nonexistent")
    )
    resp = client.get("/health/ready")
    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "not_ready"
    assert body["database"] == "unavailable"
    assert body["schema_status"] == "unknown"
    assert "secret" not in resp.text


def test_health_ready_returns_200_when_db_probe_mock_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    # Mocked probe only — does NOT substitute for real PostgreSQL integration test.
    monkeypatch.setattr(
        health_module, "check_database_readiness", lambda dsn, timeout_seconds=3: (True, "ok")
    )
    client = _client_with_settings(
        Settings(database_url="postgresql+psycopg://user:pass@127.0.0.1:5432/twiggy")
    )
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["database"] == "ok"
    assert body["schema_status"] == "ok"


def test_health_ready_ttl_cache_prevents_connection_amplification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def fake_probe(dsn: str, timeout_seconds: int = 3) -> tuple[bool, str]:
        nonlocal calls
        calls += 1
        return True, "ok"

    monkeypatch.setattr(health_module, "check_database_readiness", fake_probe)
    client = _client_with_settings(
        Settings(
            database_url="postgresql+psycopg://user:pass@127.0.0.1:5432/twiggy",
            db_health_cache_ttl_seconds=10.0,
        )
    )
    assert client.get("/health/ready").status_code == 200
    assert client.get("/health/ready").status_code == 200
    assert calls == 1

    health_module.reset_readiness_cache()
    assert client.get("/health/ready").status_code == 200
    assert calls == 2


def test_mcp_endpoint_requires_auth_after_phase5() -> None:
    """Phase 5 replaced the 501 placeholder with the authenticated /mcp endpoint."""
    client = _client_with_settings(Settings(database_url=None))
    resp = client.get("/mcp")
    assert resp.status_code == 401
    assert resp.headers.get("www-authenticate") == "Bearer"
    assert resp.json()["code"] == "UNAUTHENTICATED"


def test_logging_redacts_secrets_headers_special_dsns_and_bare_keys() -> None:
    # Synthetic test-only strings (not real credentials).
    raw = (
        "Authorization: Bearer super_secret_token_value\n"
        "Cookie: session=abc123; theme=dark\n"
        "Set-Cookie: sid=xyz789; HttpOnly\n"
        "postgresql+psycopg://admin:p@ss/w:ord!@db.example:5432/app "
        "bare_google=AIzaSyDummyTestKey012345678901234567890 "
        "bare_groq=gsk_DummyTestGroqKey1234567890abcdef "
        "bare_sb=sb_secret_DummySupabaseKey123456 "
        "token_pepper=abcdef0123456789 "
        "password=my_password "
        "delivery_address=221B_Baker_Street "
        "jwt=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signaturevalue123"
    )
    scrubbed = redact_text(raw)
    for leak in (
        "super_secret_token_value",
        "abc123",
        "xyz789",
        "p@ss/w:ord!",
        "AIzaSyDummyTestKey012345678901234567890",
        "gsk_DummyTestGroqKey1234567890abcdef",
        "sb_secret_DummySupabaseKey123456",
        "abcdef0123456789",
        "my_password",
        "221B_Baker_Street",
        "signaturevalue123",
    ):
        assert leak not in scrubbed
    assert REDACTED in scrubbed

    nested = redact_value(
        {
            "authorization": "Bearer xyz",
            "cookie": "sid=secret",
            "delivery_address": "123 Main St",
            "TOKEN_PEPPER": "pepperval",
            "safe_field": "ok",
        }
    )
    assert nested["authorization"] == REDACTED
    assert nested["cookie"] == REDACTED
    assert nested["delivery_address"] == REDACTED
    assert nested["TOKEN_PEPPER"] == REDACTED
    assert nested["safe_field"] == "ok"


def test_logging_redacts_exception_tracebacks() -> None:
    formatter = JsonRedactingFormatter()
    try:
        raise RuntimeError("Failed connecting to postgresql://user:superpw@db.example:5432/prod")
    except RuntimeError:
        record = logging.LogRecord(
            name="twiggy.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="db_error",
            args=(),
            exc_info=sys.exc_info(),
        )
    parsed = json.loads(formatter.format(record))
    assert "superpw" not in parsed["exception"]
    assert REDACTED in parsed["exception"]


def test_configure_logging_is_idempotent_and_preserves_caplog(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Repeated create_app() calls must not clear caplog or duplicate managed handlers.
    create_app()
    create_app()
    with caplog.at_level(logging.INFO):
        logging.getLogger("twiggy.caplog_check").info("hello_caplog")
    assert "hello_caplog" in caplog.text

    configure_logging("INFO")
    configure_logging("INFO")
    root_managed = [h for h in logging.getLogger().handlers if getattr(h, _TWIGGY_HANDLER_ATTR, False)]
    assert len(root_managed) == 1
    for uv_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_managed = [
            h for h in logging.getLogger(uv_name).handlers if getattr(h, _TWIGGY_HANDLER_ATTR, False)
        ]
        assert len(uv_managed) == 1


def test_request_middleware_does_not_log_query_strings(caplog: pytest.LogCaptureFixture) -> None:
    client = _client_with_settings(Settings(database_url=None))
    formatter = JsonRedactingFormatter()
    with caplog.at_level(logging.INFO, logger="twiggy.http"):
        resp = client.get("/health/live?token=secret_query_token")
    assert resp.status_code == 200
    http_records = [r for r in caplog.records if r.name == "twiggy.http"]
    assert http_records
    for rec in http_records:
        rendered = formatter.format(rec)
        assert "secret_query_token" not in rendered
        assert "/health/live" in rendered
