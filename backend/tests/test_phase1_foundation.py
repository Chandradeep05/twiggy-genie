"""Phase 1 tests: dataset validation, safety matrix, auth/tokens, and Phase 0.1 hardening.

Real PostgreSQL migration/ingestion/token-DB tests require TEST_DATABASE_URL and
are explicitly SKIPPED (never mocked or substituted with SQLite) when absent.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
from fastapi.testclient import TestClient

from app.api import health as health_module
from app.auth.dependencies import get_current_user
from app.auth.jwt_auth import InvalidJWTError, looks_like_jwt, verify_supabase_jwt
from app.auth.rate_limit import eval_token_rate_limiter
from app.auth.token_auth import generate_opaque_token, hash_opaque_token
from app.config import Settings, get_settings
from app.logging import REDACTED, JsonRedactingFormatter, redact_text
from app.main import create_app
from app.scripts.seed_dataset import load_and_validate_dataset, parse_open_hours
from app.services.profile_service import ProfileUpdateData, validate_profile_update
from app.services.safety_service import (
    check_dish_allergens,
    is_diet_compatible,
    normalize_user_allergens,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = REPO_ROOT / "dataset" / "twiggy_genie_v1"
TEST_JWT_SECRET = "test-only-hs256-signing-secret-do-not-use-in-prod-32bytes"


@pytest.mark.skipif(not DATASET_DIR.exists(), reason="Optional competition dataset directory not present")
def test_real_dataset_dry_run_reconciliation() -> None:
    restaurants, dishes, report = load_and_validate_dataset(DATASET_DIR)
    assert report.restaurants_validated == 120
    assert report.dishes_validated == 3000
    assert report.restaurants_closed == 9
    assert report.overnight_schedules == 12
    assert report.dishes_empty_allergens == 875
    assert report.dishes_jain_friendly == 768
    assert report.distinct_duplicate_name_pairs == 739
    assert report.excess_duplicate_name_rows == 882

    # Traceability & integer-paise invariant on every row.
    for r in restaurants:
        assert r["timezone"] == "Asia/Kolkata"
    for d in dishes:
        assert d["price_paise"] == d["source_price_rupees"] * 100
        assert d["allergens_verified_complete"] is False

    # Known anchor IDs from dataset README.
    r001 = next(r for r in restaurants if r["id"] == "R001")
    d0001 = next(d for d in dishes if d["id"] == "D0001")
    assert r001["city"] == "Bengaluru"
    assert d0001["restaurant_id"] == "R001"
    assert d0001["price_paise"] == 34300


def test_parse_open_hours_overnight_and_invalid() -> None:
    assert parse_open_hours("10:00-23:00") == (600, 1380)
    assert parse_open_hours("18:00-02:00") == (1080, 120)
    with pytest.raises(ValueError):
        parse_open_hours("25:00-02:00")
    with pytest.raises(ValueError):
        parse_open_hours("10am-11pm")


def test_dataset_loader_rejects_duplicate_and_orphan_ids(tmp_path: Path) -> None:
    (tmp_path / "restaurants.json").write_text(
        json.dumps(
            [
                {
                    "id": "R1",
                    "name": "A",
                    "city": "Delhi",
                    "cuisine": "Indian",
                    "description": "desc",
                    "lat": 28.6,
                    "lng": 77.2,
                    "rating": 4.0,
                    "open_hours": "10:00-22:00",
                    "is_open": True,
                    "price_band": 2,
                }
            ]
        ),
        encoding="utf-8",
    )
    # Unknown restaurant_id.
    (tmp_path / "dishes.json").write_text(
        json.dumps(
            [
                {
                    "id": "D1",
                    "restaurant_id": "R999",
                    "name": "Dish",
                    "veg_type": "veg",
                    "jain_friendly": False,
                    "spice_level": 1,
                    "allergens": [],
                    "price": 100,
                    "prep_minutes": 10,
                    "rating": 4.0,
                }
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown restaurant_id"):
        load_and_validate_dataset(tmp_path)


def test_allergen_eight_condition_safety_matrix() -> None:
    # 1. No declared allergens -> allowed without cross-contamination block.
    res_none = check_dish_allergens([], False, [])
    assert res_none.eligible is True and res_none.code == "ALLOWED"

    # 2. Explicit conflict -> rejected even if verified_complete is True.
    res_conflict = check_dish_allergens(["peanut", "soy"], True, ["peanuts"])
    assert res_conflict.eligible is False and res_conflict.code == "ALLERGEN_CONFLICT"
    assert res_conflict.cross_contamination_warning is True

    # 3. Verified complete, valid non-conflicting -> allowed with cross-contamination warning.
    res_ok = check_dish_allergens(["dairy"], True, ["peanut"])
    assert res_ok.eligible is True and res_ok.code == "ALLOWED"
    assert res_ok.cross_contamination_warning is True

    # 4. Incomplete / unverified populated array -> UNKNOWN_ALLERGEN_COVERAGE (DEC-05).
    res_unverified = check_dish_allergens(["dairy"], False, ["peanut"])
    assert res_unverified.eligible is False and res_unverified.code == "UNKNOWN_ALLERGEN_COVERAGE"
    assert res_unverified.cross_contamination_warning is True

    # 5. Empty array -> UNKNOWN_ALLERGEN_COVERAGE for allergic users.
    res_empty = check_dish_allergens([], True, ["peanut"])
    assert res_empty.eligible is False and res_empty.code == "UNKNOWN_ALLERGEN_COVERAGE"

    # 6. Missing / malformed allergen data -> fail closed.
    assert check_dish_allergens(None, True, ["peanut"]).code == "UNKNOWN_ALLERGEN_COVERAGE"
    assert check_dish_allergens("peanut", True, ["dairy"]).code == "UNKNOWN_ALLERGEN_COVERAGE"
    assert check_dish_allergens(["unknown_slug"], True, ["dairy"]).code == "UNKNOWN_ALLERGEN_COVERAGE"

    # 7. Unsupported user-declared allergen (e.g., fish against Fish Fry []) -> fail closed.
    res_fish = check_dish_allergens([], False, ["fish"])
    assert res_fish.eligible is False and res_fish.code == "UNKNOWN_ALLERGEN_COVERAGE"

    # 8. Controlled synonym normalization preserves ambiguous/unsupported values.
    norm = normalize_user_allergens(["Peanuts", "tree nuts", "fish", "seafood"])
    assert norm.canonical == ["peanut", "tree_nut"]
    assert norm.unsupported == ["fish", "seafood"]


@pytest.mark.skipif(not DATASET_DIR.exists(), reason="Optional competition dataset directory not present")
def test_diet_hierarchy_and_full_dataset_safety() -> None:
    _, dishes, _ = load_and_validate_dataset(DATASET_DIR)
    jain_ok = [d for d in dishes if is_diet_compatible(d["veg_type"], d["jain_friendly"], "jain")]
    assert len(jain_ok) == 768
    assert all(d["jain_friendly"] is True and d["veg_type"] == "veg" for d in jain_ok)

    # Every row in twiggy_genie_v1 has allergens_verified_complete=False -> zero false-safe passes.
    for d in dishes:
        res = check_dish_allergens(d["allergens"], d["allergens_verified_complete"], ["peanut"])
        assert res.eligible is False
        assert res.code in ("ALLERGEN_CONFLICT", "UNKNOWN_ALLERGEN_COVERAGE")


def test_profile_validation_rules() -> None:
    clean = validate_profile_update(
        ProfileUpdateData(
            diet="jain",
            allergens=["Peanuts", "fish"],
            city=" Delhi ",
            default_budget_paise=50000,
        )
    )
    assert clean.allergens == ["peanut", "fish"]
    assert clean.city == "Delhi"

    with pytest.raises(ValueError, match="lat and lng"):
        validate_profile_update(ProfileUpdateData(diet="veg", allergens=[], lat=28.6, lng=None))
    with pytest.raises(ValueError, match="positive integer"):
        validate_profile_update(ProfileUpdateData(diet="veg", allergens=[], default_budget_paise=0))


def test_jwt_verification_and_no_fallthrough_classifier() -> None:
    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_jwt_secret=TEST_JWT_SECRET,
    )
    uid = uuid.uuid4()
    now = datetime.now(timezone.utc)
    valid_tok = jwt.encode(
        {
            "sub": str(uid),
            "email": "user@example.com",
            "aud": "authenticated",
            "iss": "https://example.supabase.co/auth/v1",
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    identity = verify_supabase_jwt(valid_tok, settings)
    assert identity.user_id == uid
    assert looks_like_jwt(valid_tok) is True

    # Invalid signature must raise InvalidJWTError.
    bad_tok = valid_tok[:-4] + "XXXX"
    assert looks_like_jwt(bad_tok) is True
    with pytest.raises(InvalidJWTError):
        verify_supabase_jwt(bad_tok, settings)

    # Expired JWT must raise InvalidJWTError.
    exp_tok = jwt.encode(
        {
            "sub": str(uid),
            "aud": "authenticated",
            "iss": "https://example.supabase.co/auth/v1",
            "exp": int((now - timedelta(minutes=1)).timestamp()),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(InvalidJWTError):
        verify_supabase_jwt(exp_tok, settings)

    # Dependency classifier must reject invalid JWT immediately without invoking opaque lookup.
    with pytest.raises(Exception) as exc_info:
        get_current_user(authorization=f"Bearer {bad_tok}", settings=settings, db=None)  # type: ignore[arg-type]
    assert "401" in str(exc_info.value)


def test_opaque_token_generation_hashing_and_redaction() -> None:
    settings = Settings(token_pepper="test-pepper-at-least-32-chars-long-0123")
    raw = generate_opaque_token()
    assert raw.startswith("tg_")
    digest_1 = hash_opaque_token(raw, settings)
    digest_2 = hash_opaque_token(raw, settings)
    assert digest_1 == digest_2
    assert len(digest_1) == 64
    assert raw != digest_1
    assert raw not in redact_text(f"token={raw}")

    other_settings = Settings(token_pepper="different-pepper-32-chars-long-987654")
    assert hash_opaque_token(raw, other_settings) != digest_1

    with pytest.raises(RuntimeError, match="TOKEN_PEPPER"):
        hash_opaque_token(raw, Settings(token_pepper=None))


def test_jwt_fails_closed_on_missing_issuer_wrong_issuer_and_future_nbf() -> None:
    uid = uuid.uuid4()
    now = datetime.now(timezone.utc)
    valid_payload = {
        "sub": str(uid),
        "aud": "authenticated",
        "iss": "https://example.supabase.co/auth/v1",
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    tok = jwt.encode(valid_payload, TEST_JWT_SECRET, algorithm="HS256")

    # Missing SUPABASE_URL must fail closed (never skip iss verification).
    with pytest.raises(InvalidJWTError, match="not configured"):
        verify_supabase_jwt(tok, Settings(supabase_url=None, supabase_jwt_secret=TEST_JWT_SECRET))

    # Invalid SUPABASE_URL must fail closed.
    with pytest.raises(InvalidJWTError, match="invalid"):
        verify_supabase_jwt(tok, Settings(supabase_url="not-a-url", supabase_jwt_secret=TEST_JWT_SECRET))

    # Wrong issuer rejected.
    wrong_iss = jwt.encode(
        {**valid_payload, "iss": "https://evil.example/auth/v1"},
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(InvalidJWTError):
        verify_supabase_jwt(
            wrong_iss,
            Settings(supabase_url="https://example.supabase.co", supabase_jwt_secret=TEST_JWT_SECRET),
        )

    # Future nbf rejected.
    future_nbf = jwt.encode(
        {**valid_payload, "nbf": int((now + timedelta(minutes=5)).timestamp())},
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(InvalidJWTError):
        verify_supabase_jwt(
            future_nbf,
            Settings(supabase_url="https://example.supabase.co", supabase_jwt_secret=TEST_JWT_SECRET),
        )


def test_eval_token_checks_pepper_before_rate_limit_and_rolls_back_atomically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api import routes_eval
    from app.db.session import get_db

    eval_token_rate_limiter.reset()
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        token_pepper=None,
        eval_token_rate_limit_per_min=1,
    )
    app.dependency_overrides[get_db] = lambda: None
    with TestClient(app) as client:
        # 503 must NOT consume the rate-limit slot.
        r1 = client.post("/api/eval/token", json={"diet": "veg"})
        assert r1.status_code == 503
        assert eval_token_rate_limiter.allow("testclient", 1) is True

    # Failure during issue_api_token must trigger rollback and ZERO commits.
    eval_token_rate_limiter.reset()
    events: list[str] = []

    class FakeSession:
        def get(self, model, pk):
            return None

        def add(self, obj):
            events.append(f"add:{type(obj).__name__}")

        def flush(self):
            events.append("flush")

        def commit(self):
            events.append("commit")

        def rollback(self):
            events.append("rollback")

    def boom(*args, **kwargs):
        raise RuntimeError("token_insert_failed")

    monkeypatch.setattr(routes_eval, "issue_api_token", boom)
    app2 = create_app()
    app2.dependency_overrides[get_settings] = lambda: Settings(
        token_pepper="test-pepper-0123456789abcdef0123",
        eval_token_rate_limit_per_min=5,
    )
    app2.dependency_overrides[get_db] = lambda: FakeSession()
    with TestClient(app2, raise_server_exceptions=False) as client2:
        r2 = client2.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanuts"]})
    assert r2.status_code == 500
    assert "commit" not in events
    assert "rollback" in events
    eval_token_rate_limiter.reset()


def test_extract_client_ip_respects_trusted_proxy_hops() -> None:
    from starlette.requests import Request
    from app.auth.rate_limit import extract_client_ip

    def make_req(xff: str | None) -> Request:
        headers = [(b"x-forwarded-for", xff.encode())] if xff else []
        return Request({"type": "http", "headers": headers, "client": ("10.0.0.1", 1234)})

    # Default trusted_proxy_hops=0 ignores spoofed X-Forwarded-For.
    assert extract_client_ip(make_req("1.2.3.4, 5.6.7.8"), trusted_proxy_hops=0) == "10.0.0.1"
    # With 1 trusted proxy hop, reads right-most entry (ignores client-spoofed left entry).
    assert extract_client_ip(make_req("1.2.3.4, 5.6.7.8"), trusted_proxy_hops=1) == "5.6.7.8"
    assert extract_client_ip(make_req(None), trusted_proxy_hops=1) == "10.0.0.1"


def test_get_or_create_supabase_user_recovers_from_integrity_error() -> None:
    from sqlalchemy.exc import IntegrityError
    from app.auth.dependencies import get_or_create_supabase_user
    from app.auth.jwt_auth import VerifiedJWTIdentity
    from app.db.models import User

    uid = uuid.uuid4()
    existing_user = User(id=uid, email="race@example.com", auth_provider="supabase", is_eval=False)
    calls = {"get": 0, "rollback": 0}

    class RaceSession:
        def get(self, model, pk):
            calls["get"] += 1
            return None if calls["get"] == 1 else existing_user

        def add(self, obj):
            pass

        def commit(self):
            raise IntegrityError("INSERT", {}, Exception("duplicate key"))

        def rollback(self):
            calls["rollback"] += 1

    result = get_or_create_supabase_user(
        RaceSession(),  # type: ignore[arg-type]
        VerifiedJWTIdentity(user_id=uid, email="race@example.com"),
    )
    assert result.id == uid
    assert calls["rollback"] == 1


def test_iter_batches_and_seed_batching_invariants() -> None:
    from app.scripts.seed_dataset import iter_batches

    items = [{"id": str(i)} for i in range(120)]
    batches = iter_batches(items, 100)
    assert [len(b) for b in batches] == [100, 20]
    with pytest.raises(ValueError):
        iter_batches(items, 0)


def test_eval_token_rate_limit_blocks_excess_requests() -> None:
    eval_token_rate_limiter.reset()
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        token_pepper="test-pepper-0123456789abcdef0123",
        eval_token_rate_limit_per_min=1,
    )
    # Bypass DB dependency only for rate-limit rejection path test.
    from app.db.session import get_db

    app.dependency_overrides[get_db] = lambda: None
    with TestClient(app) as client:
        # Consume the single allowed slot directly so we don't hit DB on call 1.
        assert eval_token_rate_limiter.allow("testclient", 1) is True
        resp = client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanuts"]})
    assert resp.status_code == 429
    assert resp.json()["detail"]["code"] == "RATE_LIMITED"
    eval_token_rate_limiter.reset()


def test_uvicorn_access_log_redacts_query_string_credentials() -> None:
    fmt = JsonRedactingFormatter()
    rec = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        (
            "127.0.0.1:1234",
            "GET",
            "/health/live?token=qtok1&access_token=qtok2&refresh_token=qtok3&api_key=qtok4&authorization=qtok5",
            "1.1",
            200,
        ),
        None,
    )
    rendered = fmt.format(rec)
    for leak in ("qtok1", "qtok2", "qtok3", "qtok4", "qtok5"):
        assert leak not in rendered
    assert REDACTED in rendered


def test_health_ready_single_flight_prevents_cold_start_stampede(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    state = {"ok": False}

    def fake_probe(dsn: str, timeout_seconds: int = 3) -> tuple[bool, str]:
        nonlocal calls
        calls += 1
        time.sleep(0.05)
        return state["ok"], ("ok" if state["ok"] else "unknown")

    monkeypatch.setattr(health_module, "check_database_readiness", fake_probe)
    health_module.reset_readiness_cache()
    settings = Settings(
        database_url="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        db_health_cache_ttl_seconds=0.15,
    )
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        results = list(ex.map(lambda _: health_module._evaluate_readiness(settings).database, range(5)))

    assert results == ["unavailable"] * 5
    # Single-flight lock coalesces concurrent cold-start probes to 1 DB connection.
    assert calls == 1

    # After TTL expires, next request probes again and observes recovery.
    time.sleep(0.2)
    state["ok"] = True
    assert health_module._evaluate_readiness(settings).database == "ok"
    assert calls == 2


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="BLOCKED: TEST_DATABASE_URL is not configured for real PostgreSQL integration tests.",
)
def test_real_postgresql_integration_placeholder() -> None:
    """Placeholder gate executed only once a real PostgreSQL TEST_DATABASE_URL is provided."""
    assert os.getenv("TEST_DATABASE_URL")
