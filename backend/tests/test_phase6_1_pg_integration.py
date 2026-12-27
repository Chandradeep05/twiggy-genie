"""Phase 6.1 real PostgreSQL 17 integration & concurrency tests."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.db.conversation_primitives import (
    INITIAL_LEASE_SECONDS,
    RENEWAL_LEASE_SECONDS,
    ConversationBusyError,
    ConversationNotFoundError,
    IdempotencyConflictError,
    LeaseLostError,
    acquire_turn_lease,
    append_fenced_message,
    hash_turn_content,
    release_turn_lease,
    renew_turn_lease,
)
from app.db.models import Conversation, ConversationMessage, User
from tests.test_phase3_pg_integration import (
    _assert_isolated_test_database,
    _get_test_db_url,
    _run_alembic,
)

pytestmark = pytest.mark.skipif(
    not _get_test_db_url(),
    reason="BLOCKED: TEST_DATABASE_URL not configured (real PG 17 required for Phase 6.1 tests).",
)


@pytest.fixture(scope="module")
def pg61_engine():
    url = _get_test_db_url()
    assert url is not None
    _assert_isolated_test_database(url)

    _run_alembic("0004_phase4_retention", "upgrade", url)
    _run_alembic("0005_phase6_conversations", "upgrade", url)
    _run_alembic("0004_phase4_retention", "downgrade", url)
    _run_alembic("0005_phase6_conversations", "upgrade", url)
    _run_alembic("head", "upgrade", url)

    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=10,
        connect_args={"prepare_threshold": None},
    )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def pg61_factory(pg61_engine):
    factory = sessionmaker(bind=pg61_engine, autoflush=False, expire_on_commit=False)
    with pg61_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE conversation_messages, conversations, "
                "order_items, orders, confirmations, order_preview_sessions, "
                "cart_mutations, cart_items, carts, api_tokens, profiles, users, dishes, restaurants CASCADE"
            )
        )
    return factory


def _seed_user_and_conversation(factory, title: str = "Dinner search") -> tuple[uuid.UUID, uuid.UUID]:
    uid = uuid.uuid4()
    cid = uuid.uuid4()
    with factory() as db:
        db.add(User(id=uid, email=f"{uid}@example.com", auth_provider="supabase", is_eval=False))
        db.flush()
        db.add(Conversation(id=cid, user_id=uid, title=title))
        db.commit()
    return uid, cid


def test_pg61_schema_constraints_and_cascade(pg61_engine, pg61_factory):
    tables = set(inspect(pg61_engine).get_table_names())
    assert {"conversations", "conversation_messages"}.issubset(tables)

    uid, cid = _seed_user_and_conversation(pg61_factory)
    tid = uuid.uuid4()
    with pg61_factory() as db:
        # Invalid role rejected by CHECK constraint
        db.add(
            ConversationMessage(
                id=uuid.uuid4(),
                conversation_id=cid,
                turn_id=tid,
                seq=1,
                role="system_override",
                content="bad",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Duplicate seq rejected by UNIQUE constraint
        db.add(
            ConversationMessage(
                id=uuid.uuid4(),
                conversation_id=cid,
                turn_id=tid,
                seq=1,
                role="user",
                content="hi",
            )
        )
        db.commit()
        db.add(
            ConversationMessage(
                id=uuid.uuid4(),
                conversation_id=cid,
                turn_id=tid,
                seq=1,
                role="assistant",
                content="dup seq",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Cascade delete removes messages
        db.execute(text("DELETE FROM conversations WHERE id = :cid"), {"cid": cid})
        db.commit()
        assert (
            db.execute(
                select(ConversationMessage).where(ConversationMessage.conversation_id == cid)
            )
            .scalars()
            .all()
            == []
        )
        assert db.get(User, uid) is not None


def test_pg61_lease_acquire_renew_fencing_and_release(pg61_factory):
    uid, cid = _seed_user_and_conversation(pg61_factory)
    other_uid, _ = _seed_user_and_conversation(pg61_factory)
    t0 = datetime(2026, 12, 25, 16, 0, 0, tzinfo=timezone.utc)
    turn_a = uuid.uuid4()
    turn_b = uuid.uuid4()

    with pg61_factory() as db:
        # Cross-user cannot acquire lease
        with pytest.raises(ConversationNotFoundError):
            acquire_turn_lease(db, cid, other_uid, turn_id=turn_a, content="sneak", now_utc=t0)

        res_a = acquire_turn_lease(
            db, cid, uid, turn_id=turn_a, content="Find veg biryani", client_turn_id="ct-1", now_utc=t0
        )
        assert res_a.status == "acquired"
        assert res_a.expires_at == t0 + timedelta(seconds=INITIAL_LEASE_SECONDS)

        # Renewal by active turn succeeds (+60s)
        t1 = t0 + timedelta(seconds=40)
        assert renew_turn_lease(db, cid, turn_a, now_utc=t1) is True
        conv = db.get(Conversation, cid)
        assert conv is not None and conv.active_turn_expires_at == t1 + timedelta(seconds=RENEWAL_LEASE_SECONDS)

        # Renewal by stale/foreign turn fails
        assert renew_turn_lease(db, cid, turn_b, now_utc=t1) is False

        # Tool call/result persisted by active turn
        tc = append_fenced_message(
            db,
            cid,
            turn_a,
            role="tool_call",
            tool_name="search_restaurants",
            tool_call_id="tc_1_0",
            tool_payload={"city": "Bengaluru"},
            now_utc=t1,
        )
        assert tc.seq == 2

        # After lease expiry, turn_b takes over fencing token
        t_exp = t1 + timedelta(seconds=RENEWAL_LEASE_SECONDS + 1)
        res_b = acquire_turn_lease(
            db, cid, uid, turn_id=turn_b, content="New turn after crash", client_turn_id="ct-2", now_utc=t_exp
        )
        assert res_b.status == "acquired"

        # Stale worker turn_a cannot write messages or clear turn_b's lease!
        with pytest.raises(LeaseLostError):
            append_fenced_message(db, cid, turn_a, role="assistant", content="stale reply", now_utc=t_exp)
        assert release_turn_lease(db, cid, turn_a, now_utc=t_exp) is False

        # turn_b still holds the lease and completes cleanly
        asst_b = append_fenced_message(
            db, cid, turn_b, role="assistant", content="Fresh reply", provider="gemini", model="test", now_utc=t_exp
        )
        assert asst_b.seq == 4
        assert release_turn_lease(db, cid, turn_b, now_utc=t_exp) is True


def test_pg61_client_turn_id_idempotency_replay_conflict_and_recovery(pg61_factory):
    uid, cid = _seed_user_and_conversation(pg61_factory)
    t0 = datetime(2026, 12, 25, 16, 0, 0, tzinfo=timezone.utc)
    turn_1 = uuid.uuid4()

    with pg61_factory() as db:
        r1 = acquire_turn_lease(
            db, cid, uid, turn_id=turn_1, content="  Hello Genie  ", client_turn_id="c-1", now_utc=t0
        )
        assert r1.status == "acquired"
        assert r1.user_message.client_turn_hash == hash_turn_content("Hello Genie")

        # Duplicate while in-flight -> ConversationBusyError
        with pytest.raises(ConversationBusyError):
            acquire_turn_lease(
                db, cid, uid, turn_id=uuid.uuid4(), content="Hello Genie", client_turn_id="c-1", now_utc=t0
            )

        # Same ID with different content -> IdempotencyConflictError
        with pytest.raises(IdempotencyConflictError):
            acquire_turn_lease(
                db, cid, uid, turn_id=uuid.uuid4(), content="Different msg", client_turn_id="c-1", now_utc=t0
            )

        # Complete turn_1
        asst = append_fenced_message(
            db, cid, turn_1, role="assistant", content="Hi there!", provider="groq", model="test", now_utc=t0
        )
        assert release_turn_lease(db, cid, turn_1, now_utc=t0) is True

        # Retry after completion with identical normalized content -> replay
        replay = acquire_turn_lease(
            db, cid, uid, turn_id=uuid.uuid4(), content="Hello Genie", client_turn_id="c-1", now_utc=t0
        )
        assert replay.status == "replay"
        assert replay.turn_id == turn_1
        assert replay.replay_assistant_message is not None
        assert replay.replay_assistant_message.id == asst.id

        # Abandoned turn (no assistant row, lease expired) -> recovered
        t_ab = t0 + timedelta(seconds=10)
        turn_ab = uuid.uuid4()
        acquire_turn_lease(
            db, cid, uid, turn_id=turn_ab, content="Interrupted", client_turn_id="c-ab", now_utc=t_ab
        )
        rec = acquire_turn_lease(
            db,
            cid,
            uid,
            turn_id=uuid.uuid4(),
            content="Interrupted",
            client_turn_id="c-ab",
            now_utc=t_ab + timedelta(seconds=INITIAL_LEASE_SECONDS + 1),
        )
        assert rec.status == "recovered"


def test_pg61_concurrent_lease_acquisition_allows_only_one_winner(pg61_factory):
    uid, cid = _seed_user_and_conversation(pg61_factory)
    t0 = datetime(2026, 12, 25, 16, 0, 0, tzinfo=timezone.utc)
    barrier = threading.Barrier(2, timeout=10)

    def _worker(tag: str):
        with pg61_factory() as db:
            barrier.wait()
            return acquire_turn_lease(
                db,
                cid,
                uid,
                turn_id=uuid.uuid4(),
                content=f"msg-{tag}",
                client_turn_id=f"ct-{tag}",
                now_utc=t0,
            )

    wins, busy = [], []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for fut in (pool.submit(_worker, "1"), pool.submit(_worker, "2")):
            try:
                wins.append(fut.result(timeout=15))
            except ConversationBusyError as exc:
                busy.append(exc)

    assert len(wins) == 1
    assert len(busy) == 1


def test_pg61_recovered_turn_reparents_messages_fences_stale_and_replays(pg61_factory):
    """P1-1 regression: recovered turn T2 reparents T1 rows, fences T1, and replays after completion."""
    uid, cid = _seed_user_and_conversation(pg61_factory)
    t0 = datetime(2026, 12, 25, 16, 0, 0, tzinfo=timezone.utc)
    t1_id = uuid.uuid4()
    t2_id = uuid.uuid4()
    client_id = "c-recover-replay"
    text_body = "Order veg biryani"

    with pg61_factory() as db:
        acq1 = acquire_turn_lease(
            db, cid, uid, turn_id=t1_id, content=text_body, client_turn_id=client_id, now_utc=t0
        )
        assert acq1.status == "acquired"
        user_msg_id = acq1.user_message.id
        partial_tc = append_fenced_message(
            db,
            cid,
            t1_id,
            role="tool_call",
            tool_name="search_restaurants",
            tool_call_id="tc_1_0",
            tool_payload={"city": "Bengaluru"},
            now_utc=t0,
        )

    # Expire T1 lease and recover with fresh fencing token T2
    t_exp = t0 + timedelta(seconds=INITIAL_LEASE_SECONDS + 1)
    with pg61_factory() as db:
        rec = acquire_turn_lease(
            db, cid, uid, turn_id=t2_id, content=text_body, client_turn_id=client_id, now_utc=t_exp
        )
        assert rec.status == "recovered"
        assert rec.turn_id == t2_id
        assert rec.user_message.id == user_msg_id
        assert rec.user_message.turn_id == t2_id

        # Verify all prior rows of T1 now belong to T2 with seq and hash intact
        reparented_user = db.get(ConversationMessage, user_msg_id)
        reparented_tc = db.get(ConversationMessage, partial_tc.id)
        assert reparented_user is not None and reparented_user.turn_id == t2_id
        assert reparented_user.seq == 1
        assert reparented_user.client_turn_id == client_id
        assert reparented_user.client_turn_hash == hash_turn_content(text_body)
        assert reparented_tc is not None and reparented_tc.turn_id == t2_id
        assert reparented_tc.seq == 2

        # Stale worker T1 cannot write, renew, or release T2's lease
        with pytest.raises(LeaseLostError):
            append_fenced_message(db, cid, t1_id, role="assistant", content="stale", now_utc=t_exp)
        assert renew_turn_lease(db, cid, t1_id, now_utc=t_exp) is False
        assert release_turn_lease(db, cid, t1_id, now_utc=t_exp) is False

        # T2 completes cleanly
        asst = append_fenced_message(
            db, cid, t2_id, role="assistant", content="Found veg biryani!", provider="gemini", model="test", now_utc=t_exp
        )
        assert asst.seq == 3
        assert release_turn_lease(db, cid, t2_id, now_utc=t_exp) is True

        # Retry with same client_turn_id and content MUST replay (NOT recover again!)
        replay = acquire_turn_lease(
            db, cid, uid, turn_id=uuid.uuid4(), content=text_body, client_turn_id=client_id, now_utc=t_exp
        )
        assert replay.status == "replay"
        assert replay.turn_id == t2_id
        assert replay.replay_assistant_message is not None
        assert replay.replay_assistant_message.id == asst.id
        assert replay.replay_assistant_message.content == "Found veg biryani!"

        # Confirm zero duplicate user messages
        user_rows = (
            db.execute(
                select(ConversationMessage).where(
                    ConversationMessage.conversation_id == cid,
                    ConversationMessage.role == "user",
                )
            )
            .scalars()
            .all()
        )
        assert len(user_rows) == 1


def test_pg61_concurrent_identical_client_turn_id_single_winner(pg61_factory):
    """P3-2: Two concurrent sessions sending identical client_turn_id yield 1 win & 1 BUSY."""
    uid, cid = _seed_user_and_conversation(pg61_factory)
    t0 = datetime(2026, 12, 25, 16, 0, 0, tzinfo=timezone.utc)
    barrier = threading.Barrier(2, timeout=10)

    def _worker():
        with pg61_factory() as db:
            barrier.wait()
            return acquire_turn_lease(
                db,
                cid,
                uid,
                turn_id=uuid.uuid4(),
                content="Same prompt",
                client_turn_id="same-client-turn-id",
                now_utc=t0,
            )

    wins, busy = [], []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for fut in (pool.submit(_worker), pool.submit(_worker)):
            try:
                wins.append(fut.result(timeout=15))
            except ConversationBusyError as exc:
                busy.append(exc)

    assert len(wins) == 1
    assert len(busy) == 1

    with pg61_factory() as db:
        rows = (
            db.execute(
                select(ConversationMessage).where(
                    ConversationMessage.conversation_id == cid,
                    ConversationMessage.role == "user",
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        conv = db.get(Conversation, cid)
        assert conv is not None and conv.active_turn_id == wins[0].turn_id
