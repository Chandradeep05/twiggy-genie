"""Phase 6.1 unit tests for AI runtime provider configuration validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_missing_provider_credentials_do_not_block_startup():
    s = Settings(
        gemini_api_key=None,
        gemini_model=None,
        groq_api_key=None,
        groq_model=None,
    )
    assert s.ai_primary_provider == "gemini"
    assert s.ai_fallback_provider == "groq"
    assert s.is_provider_configured("gemini") is False
    assert s.is_provider_configured("groq") is False


def test_placeholder_credentials_and_models_treated_as_unconfigured():
    s = Settings(
        gemini_api_key="CHANGE_ME",
        gemini_model="UNVERIFIED_CONFIRM_BEFORE_PHASE_5",
        groq_api_key="gsk_fake_test_key_value",
        groq_model="UNVERIFIED_MODEL",
    )
    assert s.is_provider_configured("gemini") is False
    assert s.is_provider_configured("groq") is False


def test_valid_configured_providers_and_secret_safe_repr():
    fake_gemini_key = "fake_gemini_key_for_unit_test_only"
    fake_groq_key = "fake_groq_key_for_unit_test_only"
    s = Settings(
        ai_primary_provider="GROQ",
        ai_fallback_provider="GEMINI",
        gemini_api_key=fake_gemini_key,
        gemini_model="test-gemini-model-id",
        groq_api_key=fake_groq_key,
        groq_model="test-groq-model-id",
        ai_request_timeout_seconds=30,
        ai_max_tool_iterations=6,
    )
    assert s.ai_primary_provider == "groq"
    assert s.ai_fallback_provider == "gemini"
    assert s.is_provider_configured("gemini") is True
    assert s.is_provider_configured("groq") is True
    assert s.is_provider_configured("unknown") is False
    assert fake_gemini_key not in repr(s)
    assert fake_groq_key not in repr(s)


def test_invalid_provider_and_bounds_rejected():
    with pytest.raises(ValidationError):
        Settings(ai_primary_provider="openai")
    with pytest.raises(ValidationError):
        Settings(ai_fallback_provider="anthropic")
    with pytest.raises(ValidationError):
        Settings(ai_request_timeout_seconds=0)
    with pytest.raises(ValidationError):
        Settings(ai_request_timeout_seconds=121)
    with pytest.raises(ValidationError):
        Settings(ai_max_tool_iterations=0)
    with pytest.raises(ValidationError):
        Settings(ai_max_tool_iterations=21)


def test_empty_fallback_provider_disables_fallback():
    s = Settings(ai_fallback_provider="   ")
    assert s.ai_fallback_provider is None


def test_identical_primary_and_fallback_providers_rejected():
    with pytest.raises(ValidationError, match="AI_FALLBACK_PROVIDER"):
        Settings(ai_primary_provider="gemini", ai_fallback_provider="gemini")
    with pytest.raises(ValidationError, match="AI_FALLBACK_PROVIDER"):
        Settings(ai_primary_provider="GROQ", ai_fallback_provider="groq")
    ok = Settings(ai_primary_provider="gemini", ai_fallback_provider="groq")
    assert ok.ai_primary_provider == "gemini"
    assert ok.ai_fallback_provider == "groq"


def test_default_cors_origins_support_localhost_and_127_0_0_1(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import create_app

    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    dev_settings = Settings(_env_file=None)
    assert dev_settings.cors_origins_list == [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]

    dev_app = create_app(settings_override=dev_settings)
    with TestClient(dev_app) as client:
        for origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
            resp = client.options(
                "/api/cart",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "Authorization",
                },
            )
            assert resp.status_code == 200
            assert resp.headers.get("access-control-allow-origin") == origin

        blocked = client.options(
            "/api/cart",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert blocked.headers.get("access-control-allow-origin") is None


def test_production_cors_origins_do_not_include_dev_localhost():
    from fastapi.testclient import TestClient

    from app.main import create_app

    prod_settings = Settings(
        _env_file=None,
        app_env="production",
        cors_origins="https://twiggy-genie.vercel.app",
    )
    assert prod_settings.cors_origins_list == ["https://twiggy-genie.vercel.app"]

    prod_app = create_app(settings_override=prod_settings)
    with TestClient(prod_app) as client:
        ok_resp = client.options(
            "/api/cart",
            headers={
                "Origin": "https://twiggy-genie.vercel.app",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert ok_resp.status_code == 200
        assert (
            ok_resp.headers.get("access-control-allow-origin")
            == "https://twiggy-genie.vercel.app"
        )

        for dev_origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
            denied = client.options(
                "/api/cart",
                headers={
                    "Origin": dev_origin,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "Authorization",
                },
            )
            assert denied.headers.get("access-control-allow-origin") is None


def test_cors_origins_normalizes_trailing_slashes_and_rejects_wildcard():
    s = Settings(
        _env_file=None,
        cors_origins=" HTTPS://Twiggy-Genie-Frontend-Psi.Vercel.App/ , http://localhost:3000/// ",
    )
    assert s.cors_origins_list == [
        "https://twiggy-genie-frontend-psi.vercel.app",
        "http://localhost:3000",
    ]
    for bad in ("*", "https://twiggy.vercel.app,*", "https://*.vercel.app", "null", "https://a.test, null", "   "):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, cors_origins=bad)
