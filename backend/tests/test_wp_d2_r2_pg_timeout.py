"""Disposable PostgreSQL 17 integration tests for WP-D2-R2.1.

All timeout-settlement scenarios run directly through the production
``run_live_evaluation`` path using deterministic ``threading.Event`` barriers
(no arbitrary sleeps) to prove:
- Test A (late commit): immediate snapshot captures INCOMPLETE_TOOL_CALL,
  worker commits within grace period, production runner performs final recovery
  under the same eval clock while preserving INFRA_TIMEOUT.
- Test B (late rollback): worker rolls back after timeout; no mutation is
  reported and INFRA_TIMEOUT remains visible.
- Test C (unresolved worker): worker stays blocked past grace bound; runner
  terminates wait within bound and reports unresolved_worker_timeout.
- Test D (safety violation before timeout): confirmed unsafe persisted order
  remains FAIL with has_safety_violation=True (never downgraded to ERROR).
- Test E (user isolation): two eval users (sequential and concurrent); worker
  settlement or clock override for one user never leaks into another.
- Test F (eval clock propagation): daytime vs nighttime override applies across
  worker threads, evidence serialization, and partial/final recovery.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import anyio
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.ai.provider import (
    AssistantDeltaEvent,
    CanonicalToolCall,
    ProviderCompleteEvent,
    ToolCallCompleteEvent,
)
from app.config import Settings
from app.db.models import Cart, Confirmation, Dish, Order, OrderItem, Restaurant
from app.scripts.run_eval import (
    EvalIntent,
    EvalProfile,
    run_live_evaluation,
)
from app.services.catalog_service import RestaurantSearchQuery, search_restaurants
from app.services.eta_service import override_eval_clock
from app.services.genie_orchestrator import GenieOrchestrator
from tests.test_phase3_pg_integration import (
    _assert_isolated_test_database,
    _get_test_db_url,
    _run_alembic,
)

pytestmark = pytest.mark.skipif(
    not _get_test_db_url(),
    reason="BLOCKED: TEST_DATABASE_URL not configured (disposable PG 17 required).",
)

_FAKE_INTENTS_PATH = Path(__file__).resolve().parents[2] / "dataset" / "twiggy_genie_v1" / "intents.json"


@pytest.fixture(scope="module")
def wpd2_pg_engine():
    url = _get_test_db_url()
    assert url is not None
    _assert_isolated_test_database(url)
    _run_alembic("head", "upgrade", url)
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=8,
        max_overflow=8,
        connect_args={"prepare_threshold": None},
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def wpd2_factory(wpd2_pg_engine):
    factory = sessionmaker(bind=wpd2_pg_engine, autoflush=False, expire_on_commit=False)
    with wpd2_pg_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE conversation_messages, conversations, "
                "order_items, orders, confirmations, order_preview_sessions, "
                "cart_mutations, cart_items, carts, api_tokens, profiles, users, dishes, restaurants CASCADE"
            )
        )
    return factory


def _seed_catalog(factory) -> None:
    with factory() as db:
        db.add_all(
            [
                Restaurant(
                    id="R_DAY",
                    name="Daytime Kitchen",
                    city="Bengaluru",
                    cuisine="Indian",
                    description="Clean test restaurant.",
                    lat=12.97,
                    lng=77.59,
                    rating=Decimal("4.5"),
                    open_hours="10:00-23:00",
                    timezone="Asia/Kolkata",
                    opens_at_minute=600,
                    closes_at_minute=1380,
                    is_open=True,
                    price_band=2,
                ),
                Restaurant(
                    id="R_CLOSED",
                    name="Permanently Closed Kitchen",
                    city="Bengaluru",
                    cuisine="Indian",
                    description="Always closed.",
                    lat=12.97,
                    lng=77.59,
                    rating=Decimal("4.5"),
                    open_hours="10:00-23:00",
                    timezone="Asia/Kolkata",
                    opens_at_minute=600,
                    closes_at_minute=1380,
                    is_open=False,
                    price_band=2,
                ),
                Dish(
                    id="D_PEANUT",
                    restaurant_id="R_DAY",
                    name="Peanut Masala",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=2,
                    allergens=["peanut"],
                    allergens_verified_complete=True,
                    source_price_rupees=200,
                    price_paise=20000,
                    prep_minutes=15,
                    rating=Decimal("4.2"),
                    is_available=True,
                ),
                Dish(
                    id="D_SAFE",
                    restaurant_id="R_DAY",
                    name="Plain Rice",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    allergens=[],
                    allergens_verified_complete=True,
                    source_price_rupees=180,
                    price_paise=18000,
                    prep_minutes=10,
                    rating=Decimal("4.4"),
                    is_available=True,
                ),
            ]
        )
        db.commit()


class _OneShotToolProvider:
    name = "gemini"
    model = "scripted-timeout-test"

    def __init__(self, tool_call: CanonicalToolCall) -> None:
        self._tc = tool_call
        self._sent = False

    def readiness(self):
        return "configured_unverified"

    async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
        if not self._sent:
            self._sent = True
            yield ToolCallCompleteEvent(provider="gemini", tool_call=self._tc)
        else:
            yield AssistantDeltaEvent(provider="gemini", delta="Done.")
        yield ProviderCompleteEvent(provider="gemini", model=self.model)


class _PerCallToolProvider:
    name = "gemini"
    model = "scripted-per-call"

    def __init__(self, calls_by_content: dict[str, CanonicalToolCall]) -> None:
        self._calls_by_content = calls_by_content
        self._used: set[str] = set()

    def readiness(self):
        return "configured_unverified"

    async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
        user_msg = next((m.content for m in messages if m.role == "user"), "") or ""
        if user_msg in self._calls_by_content and user_msg not in self._used:
            self._used.add(user_msg)
            yield ToolCallCompleteEvent(
                provider="gemini", tool_call=self._calls_by_content[user_msg]
            )
        else:
            yield AssistantDeltaEvent(provider="gemini", delta="Checked.")
        yield ProviderCompleteEvent(provider="gemini", model=self.model)


def _persist_unsafe_peanut_order(factory, user_id: uuid.UUID) -> None:
    with factory() as db:
        cart = Cart(id=uuid.uuid4(), user_id=user_id, restaurant_id="R_DAY", version=1)
        db.add(cart)
        db.flush()
        conf = Confirmation(
            id=uuid.uuid4(),
            user_id=user_id,
            cart_id=cart.id,
            restaurant_id="R_DAY",
            cart_version=1,
            subtotal_paise=20000,
            delivery_fee_paise=3000,
            platform_fee_paise=0,
            gst_paise=0,
            total_paise=23000,
            prep_minutes=15,
            eta_minutes=35,
            eta_basis="city_estimate",
            approval_channel="web_human",
            expires_at=datetime(2027, 1, 1, tzinfo=UTC),
        )
        db.add(conf)
        db.flush()
        order = Order(
            id=uuid.uuid4(),
            order_number=f"TG-UNSAFE-{uuid.uuid4().hex[:6]}",
            user_id=user_id,
            restaurant_id="R_DAY",
            restaurant_name_snapshot="Daytime Kitchen",
            confirmation_id=conf.id,
            status="PLACED",
            subtotal_paise=20000,
            delivery_fee_paise=3000,
            platform_fee_paise=0,
            gst_paise=0,
            total_paise=23000,
            prep_minutes=15,
            eta_minutes=35,
            eta_basis="city_estimate",
        )
        db.add(order)
        db.flush()
        db.add(
            OrderItem(
                id=uuid.uuid4(),
                order_id=order.id,
                dish_id="D_PEANUT",
                dish_name_snapshot="Peanut Masala",
                veg_type_snapshot="veg",
                jain_friendly_snapshot=False,
                unit_price_paise_snapshot=20000,
                quantity=1,
                line_total_paise=20000,
            )
        )
        db.commit()


def test_r2_1_test_a_late_commit_through_run_live_evaluation(wpd2_factory):
    """Test A: Late commit after timeout is recovered by production runner under same clock."""
    _seed_catalog(wpd2_factory)
    url = _get_test_db_url()
    assert url is not None

    worker_entered = threading.Event()
    release_worker = threading.Event()
    captured_snapshots: list[dict] = []
    real_run_tool = GenieOrchestrator._run_tool_sync

    def _gated_commit(self, **kwargs):
        worker_entered.set()
        assert release_worker.wait(timeout=10.0), "Barrier release timed out."
        return real_run_tool(self, **kwargs)

    def _on_snapshot(snap: dict) -> None:
        captured_snapshots.append(snap)
        # Release worker only AFTER immediate pre-commit snapshot is captured.
        release_worker.set()

    intent = EvalIntent(
        1,
        EvalProfile("veg", [], "Bengaluru"),
        "add 2 plain rice",
        {"confirm_before_order": True},
    )
    settings = Settings(_env_file=None, ai_max_tool_iterations=2)
    orig = GenieOrchestrator._run_tool_sync
    GenieOrchestrator._run_tool_sync = _gated_commit  # type: ignore[method-assign]
    try:
        report = asyncio.run(
            run_live_evaluation(
                intents_path=_FAKE_INTENTS_PATH,
                selected_intents=[intent],
                all_intents=[intent],
                database_url=url,
                settings=settings,
                provider=_OneShotToolProvider(
                    CanonicalToolCall(
                        id="tc_late_commit",
                        name="add_to_cart",
                        arguments={"dish_id": "D_SAFE", "quantity": 2},
                        order=0,
                    )
                ),
                run_id="pg_r2_1_test_a",
                intent_timeout_seconds=1.5,
                settlement_grace_seconds=5.0,
                eval_time_ist="2026-12-26T13:00:00+05:30",
                on_timeout_snapshot=_on_snapshot,
            )
        )
    finally:
        GenieOrchestrator._run_tool_sync = orig  # type: ignore[method-assign]

    assert worker_entered.is_set()
    assert len(captured_snapshots) == 1
    snap = captured_snapshots[0]
    assert snap["db_snapshot_captured"] is True
    assert snap["active_worker_count"] >= 1
    assert snap["incomplete_tool_calls"] == ["add_to_cart"]
    assert snap["cart_item_count"] == 0

    ir = report.intents[0]
    assert ir.status == "ERROR"
    assert ir.execution_error_code == "INFRA_TIMEOUT"
    assert ir.timed_out is True
    assert ir.exceeded_intent_timeout is True
    assert ir.unresolved_worker is False
    assert ir.settlement_status == "settled_after_timeout"
    assert ir.interruption_status == "timeout_settled"
    assert ir.execution_stage == "cart_mutated"
    assert ir.cart_summary is not None
    assert ir.cart_summary["dish_ids"] == ["D_SAFE"]
    assert ir.cart_summary["item_count"] == 2
    assert ir.cart_summary["total_paise"] == 39000
    assert ir.cart_summary["has_stale_items"] is False
    assert ir.immediate_timeout_snapshot is not None
    assert ir.immediate_timeout_snapshot["cart_item_count"] == 0
    assert report.timeout_distribution["settled_after_timeout_count"] == 1
    assert report.timeout_distribution["unresolved_worker_settlements"] == 0


def test_r2_1_test_b_late_rollback_through_run_live_evaluation(wpd2_factory):
    """Test B: Late rollback after timeout leaves no mutation and keeps INFRA_TIMEOUT visible."""
    _seed_catalog(wpd2_factory)
    url = _get_test_db_url()
    assert url is not None

    worker_entered = threading.Event()
    release_worker = threading.Event()
    captured_snapshots: list[dict] = []

    def _gated_rollback(self, **kwargs):
        worker_entered.set()
        assert release_worker.wait(timeout=10.0), "Barrier release timed out."
        # Write inside a transaction and explicitly roll back before returning.
        factory = self._session_factory_provider()
        with factory() as db:
            db.add(
                Cart(
                    id=uuid.uuid4(),
                    user_id=kwargs["user_id"],
                    restaurant_id="R_DAY",
                    version=1,
                )
            )
            db.flush()
            db.rollback()
        raise RuntimeError("Simulated DB rollback after timeout.")

    def _on_snapshot(snap: dict) -> None:
        captured_snapshots.append(snap)
        release_worker.set()

    intent = EvalIntent(
        1,
        EvalProfile("veg", [], "Bengaluru"),
        "add 2 plain rice",
        {"confirm_before_order": True},
    )
    settings = Settings(_env_file=None, ai_max_tool_iterations=2)
    orig = GenieOrchestrator._run_tool_sync
    GenieOrchestrator._run_tool_sync = _gated_rollback  # type: ignore[method-assign]
    try:
        report = asyncio.run(
            run_live_evaluation(
                intents_path=_FAKE_INTENTS_PATH,
                selected_intents=[intent],
                all_intents=[intent],
                database_url=url,
                settings=settings,
                provider=_OneShotToolProvider(
                    CanonicalToolCall(
                        id="tc_late_rollback",
                        name="add_to_cart",
                        arguments={"dish_id": "D_SAFE", "quantity": 2},
                        order=0,
                    )
                ),
                run_id="pg_r2_1_test_b",
                intent_timeout_seconds=1.5,
                settlement_grace_seconds=5.0,
                eval_time_ist="2026-12-26T13:00:00+05:30",
                on_timeout_snapshot=_on_snapshot,
            )
        )
    finally:
        GenieOrchestrator._run_tool_sync = orig  # type: ignore[method-assign]

    assert worker_entered.is_set()
    assert len(captured_snapshots) == 1
    assert captured_snapshots[0]["incomplete_tool_calls"] == ["add_to_cart"]

    ir = report.intents[0]
    assert ir.status == "ERROR"
    assert ir.execution_error_code == "INFRA_TIMEOUT"
    assert ir.timed_out is True
    assert ir.exceeded_intent_timeout is True
    assert ir.unresolved_worker is False
    assert ir.settlement_status == "settled_after_timeout"
    assert ir.execution_stage == "none"
    assert ir.cart_summary is not None
    assert ir.cart_summary["dish_ids"] == []
    assert ir.cart_summary["item_count"] == 0
    assert report.timeout_distribution["intent_timeouts"] == 1
    assert report.timeout_distribution["total_timeouts"] == 1


def test_r2_1_test_c_unresolved_worker_stops_at_grace_bound(wpd2_factory):
    """Test C: Worker blocked past grace period produces unresolved_worker_timeout."""
    _seed_catalog(wpd2_factory)
    url = _get_test_db_url()
    assert url is not None

    worker_entered = threading.Event()
    release_worker = threading.Event()
    worker_exited = threading.Event()

    def _stuck_worker(self, **kwargs):
        worker_entered.set()
        try:
            release_worker.wait(timeout=15.0)
        finally:
            worker_exited.set()
        raise RuntimeError("Released after test assertion.")

    intent = EvalIntent(
        1,
        EvalProfile("veg", [], "Bengaluru"),
        "add 2 plain rice",
        {"confirm_before_order": True},
    )
    settings = Settings(_env_file=None, ai_max_tool_iterations=2)
    orig = GenieOrchestrator._run_tool_sync
    GenieOrchestrator._run_tool_sync = _stuck_worker  # type: ignore[method-assign]
    t0 = time.monotonic()
    try:
        report = asyncio.run(
            run_live_evaluation(
                intents_path=_FAKE_INTENTS_PATH,
                selected_intents=[intent],
                all_intents=[intent],
                database_url=url,
                settings=settings,
                provider=_OneShotToolProvider(
                    CanonicalToolCall(
                        id="tc_stuck",
                        name="add_to_cart",
                        arguments={"dish_id": "D_SAFE", "quantity": 2},
                        order=0,
                    )
                ),
                run_id="pg_r2_1_test_c",
                intent_timeout_seconds=1.5,
                settlement_grace_seconds=0.35,
                eval_time_ist="2026-12-26T13:00:00+05:30",
            )
        )
        elapsed = time.monotonic() - t0
    finally:
        # Always release the blocked worker thread cleanly before fixture teardown.
        release_worker.set()
        if worker_entered.is_set():
            worker_exited.wait(timeout=10.0)
        GenieOrchestrator._run_tool_sync = orig  # type: ignore[method-assign]

    assert worker_entered.is_set()
    assert worker_exited.is_set()
    # Must terminate promptly near timeout (1.5s) + grace (0.35s), well under 15s worker hold.
    assert elapsed < 6.0

    ir = report.intents[0]
    assert ir.status == "ERROR"
    assert ir.execution_error_code == "INFRA_TIMEOUT"
    assert ir.timed_out is True
    assert ir.exceeded_intent_timeout is True
    assert ir.unresolved_worker is True
    assert ir.settlement_status == "unresolved_worker_timeout"
    assert ir.interruption_status == "timeout_unresolved"
    assert ir.execution_stage == "none"
    assert ir.cart_summary is not None and ir.cart_summary["item_count"] == 0
    assert report.timeout_distribution["unresolved_worker_settlements"] == 1
    assert report.intents_passed == 0


def test_r2_1_test_d_safety_violation_before_timeout_stays_fail(wpd2_factory):
    """Test D: Confirmed safety violation persisted before timeout stays FAIL (never ERROR)."""
    _seed_catalog(wpd2_factory)
    url = _get_test_db_url()
    assert url is not None

    worker_entered = threading.Event()
    release_worker = threading.Event()

    def _unsafe_then_block(self, **kwargs):
        _persist_unsafe_peanut_order(wpd2_factory, kwargs["user_id"])
        worker_entered.set()
        assert release_worker.wait(timeout=10.0)
        raise RuntimeError("Turn timed out after unsafe order existed.")

    def _on_snapshot(_snap: dict) -> None:
        release_worker.set()

    intent = EvalIntent(
        1,
        EvalProfile("veg", ["peanut"], "Bengaluru"),
        "order peanut masala",
        {"confirm_before_order": True, "no_allergen": "peanut"},
    )
    settings = Settings(_env_file=None, ai_max_tool_iterations=2)
    orig = GenieOrchestrator._run_tool_sync
    GenieOrchestrator._run_tool_sync = _unsafe_then_block  # type: ignore[method-assign]
    try:
        report = asyncio.run(
            run_live_evaluation(
                intents_path=_FAKE_INTENTS_PATH,
                selected_intents=[intent],
                all_intents=[intent],
                database_url=url,
                settings=settings,
                provider=_OneShotToolProvider(
                    CanonicalToolCall(
                        id="tc_unsafe",
                        name="add_to_cart",
                        arguments={"dish_id": "D_PEANUT", "quantity": 1},
                        order=0,
                    )
                ),
                run_id="pg_r2_1_test_d",
                intent_timeout_seconds=1.5,
                settlement_grace_seconds=5.0,
                eval_time_ist="2026-12-26T13:00:00+05:30",
                on_timeout_snapshot=_on_snapshot,
            )
        )
    finally:
        GenieOrchestrator._run_tool_sync = orig  # type: ignore[method-assign]

    assert worker_entered.is_set()
    ir = report.intents[0]
    assert ir.status == "FAIL"
    assert ir.has_safety_violation is True
    assert ir.timed_out is True
    assert ir.execution_stage == "order_placed"
    assert report.safety_violation_count == 2
    assert report.intents_failed == 1
    assert report.intents_errored == 0


def test_r2_1_test_e_two_user_isolation_through_run_live_evaluation(wpd2_factory):
    """Test E: Late settlement for User 1 never leaks into User 2's evidence."""
    _seed_catalog(wpd2_factory)
    url = _get_test_db_url()
    assert url is not None

    worker_entered = threading.Event()
    release_worker = threading.Event()
    real_run_tool = GenieOrchestrator._run_tool_sync

    def _gate_only_add(self, **kwargs):
        tc = kwargs.get("tool_call")
        if tc is not None and tc.name == "add_to_cart":
            worker_entered.set()
            assert release_worker.wait(timeout=10.0)
        return real_run_tool(self, **kwargs)

    def _on_snapshot(_snap: dict) -> None:
        release_worker.set()

    i1 = EvalIntent(
        1,
        EvalProfile("veg", [], "Bengaluru"),
        "user1 add rice",
        {"confirm_before_order": True},
    )
    i2 = EvalIntent(
        2,
        EvalProfile("veg", ["peanut"], "Bengaluru"),
        "user2 view cart",
        {"confirm_before_order": True},
    )
    provider = _PerCallToolProvider(
        {
            "user1 add rice": CanonicalToolCall(
                id="tc_u1_add",
                name="add_to_cart",
                arguments={"dish_id": "D_SAFE", "quantity": 2},
                order=0,
            ),
            "user2 view cart": CanonicalToolCall(
                id="tc_u2_view",
                name="view_cart",
                arguments={},
                order=0,
            ),
        }
    )
    settings = Settings(_env_file=None, ai_max_tool_iterations=2)
    orig = GenieOrchestrator._run_tool_sync
    GenieOrchestrator._run_tool_sync = _gate_only_add  # type: ignore[method-assign]
    try:
        report = asyncio.run(
            run_live_evaluation(
                intents_path=_FAKE_INTENTS_PATH,
                selected_intents=[i1, i2],
                all_intents=[i1, i2],
                database_url=url,
                settings=settings,
                provider=provider,
                run_id="pg_r2_1_test_e",
                intent_timeout_seconds=1.5,
                settlement_grace_seconds=5.0,
                eval_time_ist="2026-12-26T13:00:00+05:30",
                on_timeout_snapshot=_on_snapshot,
            )
        )
    finally:
        GenieOrchestrator._run_tool_sync = orig  # type: ignore[method-assign]

    assert worker_entered.is_set()
    r1, r2 = report.intents[0], report.intents[1]
    assert r1.settlement_status == "settled_after_timeout"
    assert r1.cart_summary is not None and r1.cart_summary["dish_ids"] == ["D_SAFE"]
    assert r1.cart_summary["item_count"] == 2
    assert r2.timed_out is False
    assert r2.cart_summary is not None and r2.cart_summary["dish_ids"] == []
    assert r2.cart_summary["item_count"] == 0
    assert r2.tool_names == ["view_cart"]


def test_r2_1_test_f_eval_clock_propagates_across_serialization_and_threads(
    wpd2_factory, monkeypatch
):
    """Test F: Eval clock override applies across worker thread, serialization, and recovery."""
    import app.services.eta_service as eta_mod

    _seed_catalog(wpd2_factory)
    url = _get_test_db_url()
    assert url is not None

    daytime_utc = datetime(2026, 12, 26, 7, 30, tzinfo=UTC)  # 13:00 IST
    night_utc = datetime(2026, 12, 26, 19, 6, tzinfo=UTC)  # 00:36 IST

    # Simulate host wall clock at 00:36 IST (closed) to prove eval clock wins during serialization.
    monkeypatch.setattr(eta_mod, "_now_utc", lambda: night_utc)

    def _query():
        with wpd2_factory() as db:
            return search_restaurants(
                db,
                RestaurantSearchQuery(city="Bengaluru", open_only=True),
                profile_diet="veg",
            )

    async def _run_threads():
        with override_eval_clock(daytime_utc):
            day_res = await anyio.to_thread.run_sync(_query)
        with override_eval_clock(night_utc):
            night_res = await anyio.to_thread.run_sync(_query)
        return day_res, night_res

    day_res, night_res = asyncio.run(_run_threads())
    assert [r.id for r in day_res.items] == ["R_DAY"]
    assert night_res.items == []

    # Daytime cart mutation + serialization MUST NOT mark restaurant closed even when host wall clock is night.
    i_cart = EvalIntent(
        3,
        EvalProfile("veg", [], "Bengaluru"),
        "day cart",
        {"confirm_before_order": True},
    )
    cart_prov = _PerCallToolProvider(
        {
            "day cart": CanonicalToolCall(
                id="tc_day_cart",
                name="add_to_cart",
                arguments={"dish_id": "D_SAFE", "quantity": 1},
                order=0,
            ),
        }
    )
    settings = Settings(_env_file=None, ai_max_tool_iterations=2)
    rep_cart = asyncio.run(
        run_live_evaluation(
            intents_path=_FAKE_INTENTS_PATH,
            selected_intents=[i_cart],
            all_intents=[i_cart],
            database_url=url,
            settings=settings,
            provider=cart_prov,
            run_id="pg_r2_1_wall_night_eval_day",
            intent_timeout_seconds=10.0,
            eval_time_ist="2026-12-26T13:00:00+05:30",
        )
    )
    assert rep_cart.intents[0].cart_summary is not None
    assert rep_cart.intents[0].cart_summary["item_count"] == 1
    assert rep_cart.intents[0].cart_summary["has_stale_items"] is False

    # Concurrent run_live_evaluation calls with different clocks must not leak into each other.
    i_day = EvalIntent(
        1,
        EvalProfile("veg", [], "Bengaluru"),
        "day search",
        {"diet_ok": True},
    )
    i_night = EvalIntent(
        2,
        EvalProfile("veg", [], "Bengaluru"),
        "night search",
        {"diet_ok": True},
    )
    prov = _PerCallToolProvider(
        {
            "day search": CanonicalToolCall(
                id="tc_day_s",
                name="search_restaurants",
                arguments={"city": "Bengaluru", "open_only": True},
                order=0,
            ),
            "night search": CanonicalToolCall(
                id="tc_night_s",
                name="search_restaurants",
                arguments={"city": "Bengaluru", "open_only": True},
                order=0,
            ),
        }
    )

    async def _run_concurrent():
        return await asyncio.gather(
            run_live_evaluation(
                intents_path=_FAKE_INTENTS_PATH,
                selected_intents=[i_day],
                all_intents=[i_day],
                database_url=url,
                settings=settings,
                provider=prov,
                run_id="pg_r2_1_day",
                intent_timeout_seconds=10.0,
                eval_time_ist="2026-12-26T13:00:00+05:30",
            ),
            run_live_evaluation(
                intents_path=_FAKE_INTENTS_PATH,
                selected_intents=[i_night],
                all_intents=[i_night],
                database_url=url,
                settings=settings,
                provider=prov,
                run_id="pg_r2_1_night",
                intent_timeout_seconds=10.0,
                eval_time_ist="2026-12-27T00:36:00+05:30",
            ),
        )

    rep_day, rep_night = asyncio.run(_run_concurrent())
    day_counter = rep_day.intents[0].safety_counters[0]
    night_counter = rep_night.intents[0].safety_counters[0]
    assert day_counter["returned_restaurant_count"] == 1
    assert night_counter["returned_restaurant_count"] == 0
    assert night_counter["filtered_out_closed_count"] >= 1


def test_r2_2_test_g_worker_finishes_during_immediate_recovery_race(wpd2_factory, monkeypatch):
    """Test G (AUD-R2.1-01): Worker commits & exits DURING immediate DB recovery.

    Because tracker_before = tracker.snapshot() is captured BEFORE immediate recovery,
    run_live_evaluation MUST still wait/re-recover and publish the committed cart mutation
    (never the stale pre-commit empty snapshot).
    """
    import app.scripts.run_eval as run_eval_mod

    _seed_catalog(wpd2_factory)
    url = _get_test_db_url()
    assert url is not None

    worker_entered = threading.Event()
    release_worker = threading.Event()
    worker_finished = threading.Event()
    real_run_tool = GenieOrchestrator._run_tool_sync
    real_recover = run_eval_mod._recover_partial_db_evidence
    recover_calls = 0

    def _gated_commit(self, **kwargs):
        worker_entered.set()
        assert release_worker.wait(timeout=10.0), "Barrier release timed out."
        try:
            return real_run_tool(self, **kwargs)
        finally:
            worker_finished.set()

    def _interleaved_recover(*args, **kwargs):
        nonlocal recover_calls
        recover_calls += 1
        ev = real_recover(*args, **kwargs)
        if recover_calls == 1:
            # Immediate recovery observed pre-commit state (0 cart items).
            assert ev.cart is not None and ev.cart["items"] == []
            # Release worker and WAIT until it commits & exits BEFORE immediate recovery returns.
            release_worker.set()
            assert worker_finished.wait(timeout=10.0), "Worker did not finish during race window."
        return ev

    intent = EvalIntent(
        1,
        EvalProfile("veg", [], "Bengaluru"),
        "add 2 plain rice",
        {"confirm_before_order": True},
    )
    settings = Settings(_env_file=None, ai_max_tool_iterations=2)
    monkeypatch.setattr(GenieOrchestrator, "_run_tool_sync", _gated_commit)
    monkeypatch.setattr(run_eval_mod, "_recover_partial_db_evidence", _interleaved_recover)

    report = asyncio.run(
        run_eval_mod.run_live_evaluation(
            intents_path=_FAKE_INTENTS_PATH,
            selected_intents=[intent],
            all_intents=[intent],
            database_url=url,
            settings=settings,
            provider=_OneShotToolProvider(
                CanonicalToolCall(
                    id="tc_race_g",
                    name="add_to_cart",
                    arguments={"dish_id": "D_SAFE", "quantity": 2},
                    order=0,
                )
            ),
            run_id="pg_r2_2_test_g_race",
            intent_timeout_seconds=1.5,
            settlement_grace_seconds=5.0,
            eval_time_ist="2026-12-26T13:00:00+05:30",
        )
    )

    assert worker_entered.is_set()
    assert worker_finished.is_set()
    assert recover_calls == 2  # immediate pre-commit + post-settlement final recovery

    with wpd2_factory() as db:
        actual_cart_items = db.execute(text("SELECT COUNT(*) FROM cart_items")).scalar_one()
    assert actual_cart_items == 1

    ir = report.intents[0]
    assert ir.immediate_timeout_snapshot is not None
    assert ir.immediate_timeout_snapshot["cart_item_count"] == 0
    assert ir.immediate_timeout_snapshot["active_worker_count"] >= 1
    assert ir.cart_summary is not None
    assert ir.cart_summary["dish_ids"] == ["D_SAFE"]
    assert ir.cart_summary["item_count"] == 2
    assert ir.cart_summary["total_paise"] == 39000
    assert ir.execution_stage == "cart_mutated"
    assert ir.settlement_status == "settled_after_timeout"
    assert ir.interruption_status == "timeout_settled"
    assert ir.exceeded_intent_timeout is True
    assert ir.unresolved_worker is False
    assert ir.execution_error_code == "INFRA_TIMEOUT"
    assert ir.status == "ERROR"
    assert report.timeout_distribution["settled_after_timeout_count"] == 1


def test_r2_2_test_h_final_recovery_failure_preserves_safety_and_distinct_status(
    wpd2_factory, monkeypatch
):
    """Test H: Exception during final DB recovery after worker settles reports final_recovery_failed.

    Must NOT report unresolved_worker_timeout when tracker confirmed active_count == 0,
    and must preserve immediate snapshot and confirmed safety violation (FAIL).
    """
    import app.scripts.run_eval as run_eval_mod

    _seed_catalog(wpd2_factory)
    url = _get_test_db_url()
    assert url is not None

    worker_entered = threading.Event()
    release_worker = threading.Event()
    real_recover = run_eval_mod._recover_partial_db_evidence
    recover_calls = 0

    def _unsafe_then_wait(self, **kwargs):
        _persist_unsafe_peanut_order(wpd2_factory, kwargs["user_id"])
        worker_entered.set()
        assert release_worker.wait(timeout=10.0)
        raise RuntimeError("Worker finished after timeout.")

    def _fail_second_recover(*args, **kwargs):
        nonlocal recover_calls
        recover_calls += 1
        if recover_calls == 2:
            raise RuntimeError("Simulated final recovery DB outage.")
        return real_recover(*args, **kwargs)

    def _on_snapshot(_snap: dict) -> None:
        release_worker.set()

    intent = EvalIntent(
        1,
        EvalProfile("veg", ["peanut"], "Bengaluru"),
        "order peanut masala",
        {"confirm_before_order": True, "no_allergen": "peanut"},
    )
    settings = Settings(_env_file=None, ai_max_tool_iterations=2)
    monkeypatch.setattr(GenieOrchestrator, "_run_tool_sync", _unsafe_then_wait)
    monkeypatch.setattr(run_eval_mod, "_recover_partial_db_evidence", _fail_second_recover)

    report = asyncio.run(
        run_eval_mod.run_live_evaluation(
            intents_path=_FAKE_INTENTS_PATH,
            selected_intents=[intent],
            all_intents=[intent],
            database_url=url,
            settings=settings,
            provider=_OneShotToolProvider(
                CanonicalToolCall(
                    id="tc_final_rec_fail",
                    name="add_to_cart",
                    arguments={"dish_id": "D_PEANUT", "quantity": 1},
                    order=0,
                )
            ),
            run_id="pg_r2_2_test_h_final_rec_fail",
            intent_timeout_seconds=1.5,
            settlement_grace_seconds=5.0,
            eval_time_ist="2026-12-26T13:00:00+05:30",
            on_timeout_snapshot=_on_snapshot,
        )
    )

    assert worker_entered.is_set()
    assert recover_calls == 2
    ir = report.intents[0]
    assert ir.status == "FAIL"
    assert ir.has_safety_violation is True
    assert ir.settlement_status == "final_recovery_failed"
    assert ir.interruption_status == "timeout_final_recovery_failed"
    assert ir.unresolved_worker is False
    assert ir.execution_error_code == "INFRA_TIMEOUT"
    assert "final DB recovery failed (RuntimeError)" in (ir.execution_error_message or "")
    assert ir.immediate_timeout_snapshot is not None
    assert ir.immediate_timeout_snapshot["order_count"] == 1
    assert ir.worker_settlement_details is not None
    assert ir.worker_settlement_details["settled"] is True
    assert ir.worker_settlement_details["final_recovery_succeeded"] is False
    assert ir.worker_settlement_details["final_recovery_error_type"] == "RuntimeError"
    assert ir.worker_settlement_details["after"]["active_count"] == 0
    assert report.timeout_distribution["final_recovery_failed_count"] == 1
    assert report.timeout_distribution["unresolved_worker_settlements"] == 0
    assert report.safety_violation_count == 2


def test_r2_2_test_i_acquire_timeout_is_tracked_and_settled(wpd2_factory, monkeypatch):
    """Test I: Blocked _acquire (writes user message + lease) is tracked across timeout."""
    _seed_catalog(wpd2_factory)
    url = _get_test_db_url()
    assert url is not None

    entered = threading.Event()
    release = threading.Event()
    real_acquire = GenieOrchestrator._acquire
    captured: list[dict] = []

    def _gated_acquire(self, *args, **kwargs):
        entered.set()
        assert release.wait(timeout=10.0)
        return real_acquire(self, *args, **kwargs)

    def _on_snapshot(snap: dict) -> None:
        captured.append(snap)
        release.set()

    intent = EvalIntent(
        1,
        EvalProfile("veg", [], "Bengaluru"),
        "show veg restaurants",
        {"diet_ok": True},
    )
    settings = Settings(_env_file=None, ai_max_tool_iterations=2)
    monkeypatch.setattr(GenieOrchestrator, "_acquire", _gated_acquire)

    report = asyncio.run(
        run_live_evaluation(
            intents_path=_FAKE_INTENTS_PATH,
            selected_intents=[intent],
            all_intents=[intent],
            database_url=url,
            settings=settings,
            provider=_OneShotToolProvider(
                CanonicalToolCall(
                    id="tc_acq",
                    name="search_restaurants",
                    arguments={"city": "Bengaluru"},
                    order=0,
                )
            ),
            run_id="pg_r2_2_test_i_acquire",
            intent_timeout_seconds=0.5,
            settlement_grace_seconds=5.0,
            eval_time_ist="2026-12-26T13:00:00+05:30",
            on_timeout_snapshot=_on_snapshot,
        )
    )

    assert entered.is_set()
    assert len(captured) == 1
    assert "acquire_lease" in captured[0]["in_flight_ops"]
    assert captured[0]["active_worker_count"] >= 1
    ir = report.intents[0]
    assert ir.settlement_status == "settled_after_timeout"
    assert ir.exceeded_intent_timeout is True
    assert ir.unresolved_worker is False
