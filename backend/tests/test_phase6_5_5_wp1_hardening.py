"""Phase 6.5.5-B WP-1 hardening & regression tests (HF-01, HF-05, HF-06, HF-07, HF-09, HF-11)."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import jwt as pyjwt
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from app.ai.provider import (
    AssistantDeltaEvent,
    CanonicalToolCall,
    ProviderCompleteEvent,
)
from app.ai.tool_registry import (
    GENIE_TOOL_SCHEMAS,
    ToolExecutionResult,
    deterministic_mutation_id,
    execute_genie_tool,
)
from app.api.routes_chat import get_genie_provider, get_session_factory_dep
from app.auth.dependencies import get_or_create_supabase_user
from app.auth.jwt_auth import VerifiedJWTIdentity
from app.auth.rate_limit import SlidingWindowRateLimiter
from app.config import Settings, get_settings
from app.db.models import Conversation, Dish, Profile, Restaurant, User
from app.db.session import get_db
from app.logging import JsonRedactingFormatter, redact_text
from app.main import create_app
from app.schemas.cart import CartResponse
from app.services.conversation_service import build_system_prompt
from app.services.genie_orchestrator import GenieOrchestrator
from tests.test_phase3_pg_integration import (
    _assert_isolated_test_database,
    _get_test_db_url,
    _run_alembic,
)


def _mint_hs256_jwt(user_id: uuid.UUID, email: str, *, secret: str, supabase_url: str) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "email": email,
        "aud": "authenticated",
        "iss": f"{supabase_url}/auth/v1",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=15)).timestamp()),
    }
    return pyjwt.encode(payload, secret, algorithm="HS256")


# ---------------------------------------------------------------------------
# HF-07: Bare Google AQ. key redaction
# ---------------------------------------------------------------------------


def test_wp1_hf07_redacts_bare_google_aq_keys():
    synthetic_key = "AQ." + "AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    scrubbed = redact_text(f"upstream failed with credential {synthetic_key} in header")
    assert synthetic_key not in scrubbed
    assert "[REDACTED]" in scrubbed

    fmt = JsonRedactingFormatter()
    rec = logging.LogRecord(
        "twiggy.test",
        logging.ERROR,
        __file__,
        1,
        "transport error: %s",
        (synthetic_key,),
        None,
    )
    rendered = fmt.format(rec)
    assert synthetic_key not in rendered
    assert "[REDACTED]" in rendered


# ---------------------------------------------------------------------------
# HF-09: SlidingWindowRateLimiter stale IP eviction
# ---------------------------------------------------------------------------


def test_wp1_hf09_rate_limiter_evicts_stale_ips_preserving_active():
    limiter = SlidingWindowRateLimiter(window_seconds=60.0, max_keys=50)
    for i in range(49):
        assert limiter.allow(f"198.51.100.{i}", limit=5, now=0.0) is True

    # Active IP hits at t=50.0 (2 of 3 allowed), filling max_keys=50
    assert limiter.allow("203.0.113.10", limit=3, now=50.0) is True
    assert limiter.allow("203.0.113.10", limit=3, now=51.0) is True

    # At t=61.0, the 49 keys from t=0.0 are expired and evicted on new-key insertion
    assert limiter.allow("203.0.113.99", limit=3, now=61.0) is True
    assert len(limiter._hits) == 2

    # Active IP's window from t=50.0..51.0 is still enforced at t=61.0
    assert limiter.allow("203.0.113.10", limit=3, now=61.0) is True
    assert limiter.allow("203.0.113.10", limit=3, now=61.0) is False


def test_wp1_aud03_rate_limiter_concurrent_threadpool_and_active_capacity():
    """AUD-03: ThreadPoolExecutor concurrency and fail-closed capacity when all buckets are active."""
    limiter = SlidingWindowRateLimiter(window_seconds=60.0, max_keys=5)
    barrier = threading.Barrier(20, timeout=5.0)

    def _hit(_idx: int) -> bool:
        barrier.wait()
        return limiter.allow("203.0.113.5", limit=5, now=100.0)

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(_hit, range(20)))
    assert sum(1 for r in results if r) == 5
    assert sum(1 for r in results if not r) == 15

    # Fill remaining 4 capacity slots with active keys at t=100.0..104.0
    for i in range(4):
        assert limiter.allow(f"198.51.100.{i}", limit=2, now=101.0 + i) is True
    assert len(limiter._hits) == 5

    # All 5 buckets are active: new unseen key fails closed without evicting active buckets
    assert limiter.allow("192.0.2.99", limit=2, now=110.0) is False
    assert len(limiter._hits) == 5
    assert limiter.allow("203.0.113.5", limit=5, now=110.0) is False
    assert limiter.allow("198.51.100.0", limit=2, now=110.0) is True
    assert limiter.allow("198.51.100.0", limit=2, now=110.0) is False

    # After the 60s window expires, stale buckets are evicted and new keys succeed
    assert limiter.allow("192.0.2.99", limit=2, now=171.0) is True
    assert len(limiter._hits) == 1


# ---------------------------------------------------------------------------
# HF-11: System prompt and preview_order tool description guidance
# ---------------------------------------------------------------------------


def test_wp1_hf11_system_prompt_and_preview_tool_guide_ui_acknowledgements():
    empty_cart = CartResponse(
        cart_id=None,
        version=0,
        restaurant=None,
        items=[],
        subtotal_paise=0,
        delivery_fee_paise=0,
        platform_fee_paise=0,
        gst_paise=0,
        total_paise=0,
        prep_minutes=None,
        eta_minutes=None,
        eta_basis=None,
        eta_assumptions=None,
        price_drift_detected=False,
        cross_contamination_warning=False,
        warnings=[],
    )
    prompt = build_system_prompt(None, empty_cart)
    assert "required_acknowledgements" in prompt
    assert "Review & Confirm Order" in prompt

    preview_schema = next(s for s in GENIE_TOOL_SCHEMAS if s.name == "preview_order")
    assert "required_acknowledgements" in preview_schema.description
    assert "Review & Confirm Order" in preview_schema.description


# ---------------------------------------------------------------------------
# Real PostgreSQL 17 integration tests (HF-01, HF-05, HF-06)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def wp1_pg_engine():
    url = _get_test_db_url()
    if not url:
        pytest.skip("BLOCKED: TEST_DATABASE_URL not configured.")
    _assert_isolated_test_database(url)
    _run_alembic("0005_phase6_conversations", "upgrade", url)
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"prepare_threshold": None},
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def wp1_pg_factory(wp1_pg_engine):
    factory = sessionmaker(bind=wp1_pg_engine, autoflush=False, expire_on_commit=False)
    with wp1_pg_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE conversation_messages, conversations, "
                "order_items, orders, confirmations, order_preview_sessions, "
                "cart_mutations, cart_items, carts, api_tokens, profiles, users, dishes, restaurants CASCADE"
            )
        )
    return factory


def test_wp1_hf01_real_http_jwt_sse_releases_db_connection_before_stream(wp1_pg_factory):
    """HF-01: Full ASGI HTTP request with real signed JWT must hold 0 DB connections during SSE."""
    url = _get_test_db_url()
    assert url is not None
    tiny_engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=1,
        max_overflow=0,
        pool_timeout=1.5,
        connect_args={"prepare_threshold": None},
    )
    tiny_factory = sessionmaker(bind=tiny_engine, autoflush=False, expire_on_commit=False)

    u1 = uuid.uuid4()
    cid = uuid.uuid4()
    email = f"hf01-{u1}@example.com"
    with tiny_factory() as db:
        db.add(User(id=u1, email=email, auth_provider="supabase", is_eval=False))
        db.flush()
        db.add(Conversation(id=cid, user_id=u1, title="HF01"))
        db.commit()

    jwt_secret = "wp1-test-jwt-secret-at-least-32-chars-long"
    supa_url = "https://wp1-test.supabase.co"
    token = _mint_hs256_jwt(u1, email, secret=jwt_secret, supabase_url=supa_url)

    entered_stream = asyncio.Event()
    release_stream = asyncio.Event()

    class _PausedProvider:
        name = "gemini"
        model = "paused-hf01"

        def readiness(self):
            return "configured_unverified"

        async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
            entered_stream.set()
            await release_stream.wait()
            yield AssistantDeltaEvent("gemini", "ok")
            yield ProviderCompleteEvent("gemini", "paused-hf01")

    settings = Settings(
        supabase_url=supa_url,
        supabase_jwt_secret=jwt_secret,
        ai_max_tool_iterations=4,
    )

    def _override_db():
        s = tiny_factory()
        try:
            yield s
        finally:
            s.close()

    app = create_app(settings_override=settings, session_factory_provider=lambda: tiny_factory)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_session_factory_dep] = lambda: tiny_factory
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_genie_provider] = lambda: _PausedProvider()
    # Crucially: DO NOT override get_current_user / get_current_user_short_lived!

    async def _exercise() -> str:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            async def _do_request() -> str:
                async with client.stream(
                    "POST",
                    f"/api/conversations/{cid}/messages",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"content": "hello", "client_turn_id": "hf01-turn-1"},
                ) as resp:
                    assert resp.status_code == 200
                    raw_bytes = await resp.aread()
                    return raw_bytes.decode("utf-8")

            req_task = asyncio.create_task(_do_request())
            await asyncio.wait_for(entered_stream.wait(), timeout=5.0)
            # While SSE is paused mid-provider-stream, ZERO connections may be checked out!
            assert tiny_engine.pool.checkedout() == 0
            with tiny_factory() as probe_db:
                assert probe_db.execute(text("SELECT 1")).scalar_one() == 1
            assert tiny_engine.pool.checkedout() == 0
            release_stream.set()
            return await asyncio.wait_for(req_task, timeout=5.0)

    try:
        sse_body = asyncio.run(_exercise())
        assert "event: message_completed" in sse_body
    finally:
        tiny_engine.dispose()


def test_wp1_hf05_recreated_supabase_user_email_conflict_fails_closed(wp1_pg_factory, caplog):
    """HF-05: Distinct Supabase sub sharing an existing email fails closed with 409."""
    u1, u2 = uuid.uuid4(), uuid.uuid4()
    shared_email = f"shared-{u1}@example.com"
    with wp1_pg_factory() as db:
        db.add(User(id=u1, email=shared_email, auth_provider="supabase", is_eval=False))
        db.commit()

    with caplog.at_level(logging.WARNING, logger="twiggy.auth"):
        with wp1_pg_factory() as db:
            with pytest.raises(HTTPException) as exc_info:
                get_or_create_supabase_user(
                    db,
                    VerifiedJWTIdentity(user_id=u2, email=shared_email),
                )
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "ACCOUNT_IDENTITY_CONFLICT"
    assert shared_email not in caplog.text

    with wp1_pg_factory() as db:
        assert db.get(User, u1) is not None
        assert db.get(User, u2) is None


def test_wp1_aud01_unrelated_integrity_error_is_reraised_not_misclassified(wp1_pg_factory):
    """AUD-01: Non-email IntegrityError (e.g. null/check constraint) must not return 409."""
    from types import SimpleNamespace

    u1 = uuid.uuid4()
    with wp1_pg_factory() as db:
        db.add(User(id=u1, email=f"orig-{u1}@example.com", auth_provider="supabase", is_eval=False))
        db.commit()

    # Real PG check-constraint violation via invalid auth_provider directly on User insert
    # or IntegrityError on an unrelated constraint (simulated with real PG diag shape).
    class _UnrelatedIntegritySession:
        def get(self, model, pk):
            return None

        def add(self, obj):
            pass

        def commit(self):
            fake_orig = SimpleNamespace(
                sqlstate="23514",
                diag=SimpleNamespace(constraint_name="ck_users_auth_provider"),
            )
            raise IntegrityError("INSERT", {}, fake_orig)  # type: ignore[arg-type]

        def rollback(self):
            pass

    with pytest.raises(IntegrityError):
        get_or_create_supabase_user(
            _UnrelatedIntegritySession(),  # type: ignore[arg-type]
            VerifiedJWTIdentity(user_id=uuid.uuid4(), email=f"orig-{u1}@example.com"),
        )

    # Original user remains untouched
    with wp1_pg_factory() as db:
        assert db.get(User, u1) is not None


def test_wp1_hf06_pg_statement_timeout_and_client_turn_id_mutation_id(wp1_pg_factory, monkeypatch):
    """HF-06: Tool sessions set SET LOCAL timeouts and mutation_id uses client_turn_id."""
    u1, cid = uuid.uuid4(), uuid.uuid4()
    with wp1_pg_factory() as db:
        db.add(User(id=u1, email=f"{u1}@example.com", auth_provider="supabase", is_eval=False))
        db.flush()
        db.add(Profile(user_id=u1, diet="veg", allergens=[], city="Bengaluru"))
        db.add(
            Restaurant(
                id="R001",
                name="Spice Route",
                city="Bengaluru",
                cuisine="North Indian",
                description="Safe",
                lat=12.9716,
                lng=77.5946,
                rating=Decimal("4.5"),
                open_hours="00:00-23:59",
                timezone="Asia/Kolkata",
                opens_at_minute=0,
                closes_at_minute=1439,
                is_open=True,
                price_band=2,
            )
        )
        db.flush()
        db.add(
            Dish(
                id="D_FAST",
                restaurant_id="R001",
                name="Paneer Roll",
                veg_type="veg",
                jain_friendly=False,
                spice_level=2,
                allergens=["dairy"],
                allergens_verified_complete=True,
                source_price_rupees=200,
                price_paise=20000,
                prep_minutes=12,
                rating=Decimal("4.6"),
                is_available=True,
            )
        )
        db.add(Conversation(id=cid, user_id=u1, title="HF06"))
        db.commit()

    # Part A: deterministic_mutation_id stability across turn_id rollover for same client_turn_id
    t1, t2 = uuid.uuid4(), uuid.uuid4()
    assert deterministic_mutation_id(cid, "ct-1", 0) == deterministic_mutation_id(cid, "ct-1", 0)

    with wp1_pg_factory() as db:
        res1 = execute_genie_tool(
            db,
            user_id=u1,
            conversation_id=cid,
            turn_id=t1,
            client_turn_id="ct-1",
            tool_call_index=0,
            tool_call_id="tc_1",
            tool_name="add_to_cart",
            arguments={"dish_id": "D_FAST", "quantity": 1},
        )
        assert res1.is_error is False
        assert res1.payload["items"][0]["quantity"] == 1

    # Simulate abandoned-turn recovery with a new turn_id (t2) but same client_turn_id ("ct-1")
    with wp1_pg_factory() as db:
        res2 = execute_genie_tool(
            db,
            user_id=u1,
            conversation_id=cid,
            turn_id=t2,
            client_turn_id="ct-1",
            tool_call_index=0,
            tool_call_id="tc_2",
            tool_name="add_to_cart",
            arguments={"dish_id": "D_FAST", "quantity": 1},
        )
        assert res2.is_error is False
        assert res2.payload["idempotent_replay"] is True
        assert res2.payload["items"][0]["quantity"] == 1

    # Part B: Verify SET LOCAL statement_timeout & lock_timeout are active inside _run_tool_sync
    observed_timeouts: dict[str, str] = {}

    def _inspect_timeouts(db, *, user_id, conversation_id, turn_id, tool_call_index, tool_call_id, tool_name, arguments, client_turn_id=None):
        observed_timeouts["statement_timeout"] = db.execute(text("SHOW statement_timeout")).scalar_one()
        observed_timeouts["lock_timeout"] = db.execute(text("SHOW lock_timeout")).scalar_one()
        return ToolExecutionResult(
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            payload={"ok": True},
        )

    monkeypatch.setattr("app.services.genie_orchestrator.execute_genie_tool", _inspect_timeouts)
    orch = GenieOrchestrator(
        provider=type("_P", (), {"name": "gemini", "model": "m", "readiness": lambda s: "configured_unverified"})(),
        session_factory_provider=lambda: wp1_pg_factory,
        settings=Settings(ai_max_tool_iterations=4),
    )
    res_sync = orch._run_tool_sync(
        user_id=u1,
        conversation_id=cid,
        turn_id=uuid.uuid4(),
        client_turn_id="ct-2",
        tool_call_index=0,
        tool_call=CanonicalToolCall(id="tc_x", name="view_cart", arguments={}, order=0),
    )
    assert res_sync.is_error is False
    assert observed_timeouts["statement_timeout"] == "10s"
    assert observed_timeouts["lock_timeout"] == "5s"


def test_wp1_aud02_pg_real_statement_timeout_cancels_query_and_releases_pool(
    wp1_pg_factory, monkeypatch
):
    """AUD-02: Real PostgreSQL 17 cancels pg_sleep via statement_timeout and frees the pool."""
    url = _get_test_db_url()
    assert url is not None
    tiny_engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=1,
        max_overflow=0,
        pool_timeout=1.5,
        connect_args={"prepare_threshold": None},
    )
    tiny_factory = sessionmaker(bind=tiny_engine, autoflush=False, expire_on_commit=False)

    def _blocking_pg_tool(db, **kwargs):
        db.execute(text("SELECT pg_sleep(15)"))
        raise AssertionError("pg_sleep(15) should have been cancelled by 10s statement_timeout")

    monkeypatch.setattr("app.services.genie_orchestrator.execute_genie_tool", _blocking_pg_tool)
    orch = GenieOrchestrator(
        provider=type("_P", (), {"name": "gemini", "model": "m", "readiness": lambda s: "configured_unverified"})(),
        session_factory_provider=lambda: tiny_factory,
        settings=Settings(ai_max_tool_iterations=4),
    )

    started = time.monotonic()
    try:
        with pytest.raises(OperationalError) as exc_info:
            orch._run_tool_sync(
                user_id=uuid.uuid4(),
                conversation_id=uuid.uuid4(),
                turn_id=uuid.uuid4(),
                client_turn_id="aud02-sleep",
                tool_call_index=0,
                tool_call=CanonicalToolCall(id="tc_sleep", name="view_cart", arguments={}, order=0),
            )
        elapsed = time.monotonic() - started
        assert "statement timeout" in str(exc_info.value).lower()
        assert 9.0 <= elapsed < 14.0
        # Connection must be closed and returned to the single-connection pool
        assert tiny_engine.pool.checkedout() == 0
        with tiny_factory() as probe_db:
            assert probe_db.execute(text("SELECT 1")).scalar_one() == 1
        assert tiny_engine.pool.checkedout() == 0
    finally:
        tiny_engine.dispose()
