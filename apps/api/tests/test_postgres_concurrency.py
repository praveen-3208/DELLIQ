"""Real multi-session PostgreSQL concurrency tests (mocked HTTP transport ONLY).

ZERO live TMS writes are performed. Tests automatically clean up every created
row so the database stays in its prior state.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.agent.reminders import ReminderSweeper
from app.config import get_settings
from app.db.locking import lock_conversation
from app.db.models import (
    AuditEvent,
    Conversation,
    Message,
    NdrEvent,
    OptOutRegistry,
    TmsWritebackOutbox,
)
from app.pii.crypto import PIICryptoService, generate_encryption_key, generate_hmac_key
from app.tms.client import TMSClient
from app.tms.outbox import OutboxWorker, enqueue_writeback


def _pg_session_factory():
    settings = get_settings()
    if not settings.database_url.startswith("postgresql"):
        pytest.skip("DATABASE_URL is not PostgreSQL.")
    engine = create_engine(settings.database_url, pool_size=8, max_overflow=4, future=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            has_col = conn.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_name = 'tms_writeback_outbox' AND column_name = 'dispatch_attempt_id'"
                )
            ).first()
            if not has_col:
                engine.dispose()
                pytest.skip("Migration 0002_human_takeover_hardening not yet applied.")
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"PostgreSQL unavailable: {type(exc).__name__}")
    return engine, sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _cleanup(SessionLocal, ndr_ids: list[str], phone_hashes: list[str]) -> None:
    if not ndr_ids and not phone_hashes:
        return
    with SessionLocal() as db:
        if ndr_ids:
            db.execute(
                text("DELETE FROM tms_writeback_outbox WHERE ndr_event_id IN (SELECT id FROM ndr_events WHERE ndr_id = ANY(:ids))"),
                {"ids": ndr_ids},
            )
            db.execute(
                text("DELETE FROM messages WHERE conversation_id IN (SELECT c.id FROM conversations c JOIN ndr_events n ON c.ndr_event_id = n.id WHERE n.ndr_id = ANY(:ids))"),
                {"ids": ndr_ids},
            )
            db.execute(
                text("DELETE FROM audit_events WHERE conversation_id IN (SELECT c.id FROM conversations c JOIN ndr_events n ON c.ndr_event_id = n.id WHERE n.ndr_id = ANY(:ids))"),
                {"ids": ndr_ids},
            )
            db.execute(
                text("DELETE FROM conversations WHERE ndr_event_id IN (SELECT id FROM ndr_events WHERE ndr_id = ANY(:ids))"),
                {"ids": ndr_ids},
            )
            db.execute(
                text("DELETE FROM ndr_events WHERE ndr_id = ANY(:ids)"),
                {"ids": ndr_ids},
            )
        if phone_hashes:
            db.execute(
                text("DELETE FROM opt_out_registry WHERE phone_hash = ANY(:hashes)"),
                {"hashes": phone_hashes},
            )
        db.commit()


def _seed_pg(
    SessionLocal,
    crypto: PIICryptoService,
    *,
    tag: str,
    state: str = "writeback_queued",
    control_mode: str = "ai",
    with_outbox: bool = True,
    action_type: str = "reattempt",
) -> tuple[str, str, uuid.UUID, uuid.UUID | None]:
    ndr_id = f"PGTEST_NDR_{tag}"
    awb = f"PGTEST_AWB_{tag}"
    phone = "9876543210"
    phone_hash = crypto.hash_phone(f"9{int(tag[:9], 16) % 10**9:09d}")
    with SessionLocal() as db:
        ndr = NdrEvent(
            ndr_id=ndr_id,
            awb=awb,
            brand="PGTest",
            reason_code="CUSTOMER_NOT_REACHABLE",
            courier_remark="test",
            attempt_no=1,
            attempted_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
            payment_mode="COD",
            cod_amount=499,
            customer_name="Test",
            customer_phone_enc=crypto.encrypt_text(phone),
            customer_phone_hash=phone_hash,
            preferred_language="en",
            address_line1_enc=crypto.encrypt_text("1 Test Addr"),
            city="Pune",
            pincode="411021",
            items=[{"sku": "S1", "name": "Item", "qty": 1}],
            tms_status="open",
            ingest_source="poll",
        )
        convo = Conversation(
            ndr_event=ndr,
            state=state,
            control_mode=control_mode,
            detected_language="en",
            first_contacted_at=datetime(2026, 12, 22, 10, 5, tzinfo=timezone.utc),
        )
        db.add_all([ndr, convo])
        db.commit()
        convo_id = convo.id
        outbox_id = None
        if with_outbox:
            row, _ = enqueue_writeback(
                db,
                crypto,
                ndr_event=ndr,
                conversation=convo,
                action_type=action_type,  # type: ignore[arg-type]
                payload={"date": "2026-12-23", "slot": "morning", "note": ""}
                if action_type == "reattempt"
                else {},
            )
            outbox_id = row.id
    return ndr_id, phone_hash, convo_id, outbox_id


def test_pg_two_workers_skip_locked_exactly_one_dispatch() -> None:
    engine, SessionLocal = _pg_session_factory()
    crypto = PIICryptoService(generate_encryption_key(), generate_hmac_key())
    tag = uuid.uuid4().hex[:10]
    ndr_id, ph, convo_id, outbox_id = _seed_pg(SessionLocal, crypto, tag=tag)
    dispatch_count = 0
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def worker_fn(name: str) -> int:
        nonlocal dispatch_count

        async def _run() -> int:
            def handler(_r: httpx.Request) -> httpx.Response:
                nonlocal dispatch_count
                with lock:
                    dispatch_count += 1
                return httpx.Response(200, json={"ok": True})

            async with TMSClient(
                base_url="https://tms.mock.local",
                api_key="k",
                max_retries=0,
                transport=httpx.MockTransport(handler),
            ) as client:
                with SessionLocal() as db:
                    worker = OutboxWorker(client, crypto, worker_id=name)
                    barrier.wait(timeout=5)
                    summary = await worker.process_batch(
                        db, conversation_id=convo_id, outbox_id=outbox_id, limit=1
                    )
                    return summary.succeeded

        return asyncio.run(_run())

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker_fn, ["w1", "w2"]))
        assert sum(results) == 1
        assert dispatch_count == 1
        with SessionLocal() as db:
            row = db.get(TmsWritebackOutbox, outbox_id)
            assert row is not None and row.status == "succeeded"
    finally:
        _cleanup(SessionLocal, [ndr_id], [ph])
        engine.dispose()


def test_pg_worker_claim_blocks_takeover_and_takeover_before_dispatch_pauses_row() -> None:
    engine, SessionLocal = _pg_session_factory()
    crypto = PIICryptoService(generate_encryption_key(), generate_hmac_key())
    tag = uuid.uuid4().hex[:10]
    ndr_id, ph, convo_id, outbox_id = _seed_pg(SessionLocal, crypto, tag=tag)

    try:
        # 1. Worker claims row -> status='processing', blocking query finds row!
        with SessionLocal() as db:
            convo = lock_conversation(db, convo_id)
            assert convo is not None
            row = db.get(TmsWritebackOutbox, outbox_id)
            assert row is not None
            row.status = "processing"
            row.lease_owner = "w1"
            row.lease_token = "tok1"
            row.lease_expires_at = datetime.now(timezone.utc) + timedelta(seconds=60)
            db.commit()

        # Simulate takeover blocking check under Postgres FOR UPDATE lock
        with SessionLocal() as db:
            convo = lock_conversation(db, convo_id)
            assert convo is not None
            blocking = (
                db.query(TmsWritebackOutbox)
                .filter(
                    TmsWritebackOutbox.conversation_id == convo_id,
                    TmsWritebackOutbox.action_type != "opt-out",
                    TmsWritebackOutbox.status.in_(("processing", "dispatching", "uncertain_dispatch")),
                )
                .with_for_update()
                .all()
            )
            assert len(blocking) == 1
            db.rollback()

        # 2. If takeover succeeded first -> worker TX 2 pauses row and never calls HTTP
        with SessionLocal() as db:
            convo = lock_conversation(db, convo_id)
            assert convo is not None
            convo.control_mode = "human"
            convo.state = "human_active"
            convo.version += 1
            row = db.get(TmsWritebackOutbox, outbox_id)
            assert row is not None
            row.status = "pending"
            row.lease_token = None
            row.lease_owner = None
            row.lease_expires_at = None
            db.commit()

        http_called = False

        async def _run_paused() -> None:
            def handler(_r: httpx.Request) -> httpx.Response:
                nonlocal http_called
                http_called = True
                return httpx.Response(200, json={})

            async with TMSClient(
                base_url="https://tms.mock.local",
                api_key="k",
                max_retries=0,
                transport=httpx.MockTransport(handler),
            ) as client:
                with SessionLocal() as db:
                    s = await OutboxWorker(client, crypto).process_batch(
                        db, conversation_id=convo_id, outbox_id=outbox_id
                    )
                    assert s.paused == 1

        asyncio.run(_run_paused())
        assert http_called is False
        with SessionLocal() as db:
            row = db.get(TmsWritebackOutbox, outbox_id)
            assert row is not None and row.status == "paused_human"
    finally:
        _cleanup(SessionLocal, [ndr_id], [ph])
        engine.dispose()


def test_pg_competing_recovery_reconcile_worker_and_takeover_no_deadlocks() -> None:
    engine, SessionLocal = _pg_session_factory()
    crypto = PIICryptoService(generate_encryption_key(), generate_hmac_key())
    tag = uuid.uuid4().hex[:10]
    ndr_id, ph, convo_id, outbox_id = _seed_pg(SessionLocal, crypto, tag=tag)

    try:
        # Mark row as expired dispatching lease
        with SessionLocal() as db:
            row = db.get(TmsWritebackOutbox, outbox_id)
            assert row is not None
            row.status = "dispatching"
            row.dispatch_attempt_id = uuid.uuid4()
            row.dispatch_started_at = datetime.now(timezone.utc) - timedelta(seconds=120)
            row.lease_owner = "crashed-worker"
            row.lease_token = "stale-tok"
            row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=30)
            db.commit()

        errors: list[Exception] = []
        barrier = threading.Barrier(3)

        def run_recover() -> None:
            try:
                async def _go() -> None:
                    async with TMSClient(
                        base_url="https://tms.mock.local",
                        api_key="k",
                        max_retries=0,
                        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"timeline": []})),
                    ) as c:
                        with SessionLocal() as db:
                            barrier.wait(timeout=5)
                            OutboxWorker(c, crypto).recover_expired_leases(db, limit=10)
                asyncio.run(_go())
            except Exception as exc:
                errors.append(exc)

        def run_reconcile() -> None:
            try:
                async def _go() -> None:
                    async with TMSClient(
                        base_url="https://tms.mock.local",
                        api_key="k",
                        max_retries=0,
                        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"timeline": []})),
                    ) as c:
                        with SessionLocal() as db:
                            barrier.wait(timeout=5)
                            await OutboxWorker(c, crypto).reconcile_uncertain(db, limit=10)
                asyncio.run(_go())
            except Exception as exc:
                errors.append(exc)

        def run_takeover_check() -> None:
            try:
                with SessionLocal() as db:
                    barrier.wait(timeout=5)
                    convo = lock_conversation(db, convo_id)
                    if convo is not None:
                        (
                            db.query(TmsWritebackOutbox)
                            .filter(TmsWritebackOutbox.conversation_id == convo_id)
                            .order_by(TmsWritebackOutbox.id.asc())
                            .with_for_update()
                            .all()
                        )
                    db.rollback()
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=run_recover),
            threading.Thread(target=run_reconcile),
            threading.Thread(target=run_takeover_check),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)

        assert errors == []
        with SessionLocal() as db:
            row = db.get(TmsWritebackOutbox, outbox_id)
            assert row is not None and row.status == "uncertain_dispatch"
            assert row.dispatch_attempt_id is not None
    finally:
        _cleanup(SessionLocal, [ndr_id], [ph])
        engine.dispose()


def test_pg_concurrent_reminder_sweeper_sends_exactly_one_reminder() -> None:
    engine, SessionLocal = _pg_session_factory()
    crypto = PIICryptoService(generate_encryption_key(), generate_hmac_key())
    tag = uuid.uuid4().hex[:10]
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    ndr_id, ph, convo_id, _ = _seed_pg(
        SessionLocal, crypto, tag=tag, state="awaiting_reply", with_outbox=False
    )
    try:
        with SessionLocal() as db:
            convo = db.get(Conversation, convo_id)
            assert convo is not None
            convo.first_contacted_at = t0
            db.commit()

        barrier = threading.Barrier(2)

        def sweep_fn(_i: int) -> int:
            with SessionLocal() as db:
                barrier.wait(timeout=5)
                s = ReminderSweeper(reminder_delay_minutes=20, handoff_delay_minutes=20).sweep(
                    db, now=t0 + timedelta(minutes=25)
                )
                return s.reminded

        with ThreadPoolExecutor(max_workers=2) as pool:
            counts = list(pool.map(sweep_fn, [1, 2]))
        assert sum(counts) == 1
        with SessionLocal() as db:
            assert (
                db.query(Message)
                .filter_by(conversation_id=convo_id, is_reminder=True)
                .count()
                == 1
            )
    finally:
        _cleanup(SessionLocal, [ndr_id], [ph])
        engine.dispose()


def test_pg_legal_opt_out_executes_during_human_takeover() -> None:
    engine, SessionLocal = _pg_session_factory()
    crypto = PIICryptoService(generate_encryption_key(), generate_hmac_key())
    tag = uuid.uuid4().hex[:10]
    ndr_id, ph, convo_id, outbox_id = _seed_pg(
        SessionLocal,
        crypto,
        tag=tag,
        state="human_active",
        control_mode="human",
        action_type="opt-out",
    )
    try:
        with SessionLocal() as db:
            db.add(OptOutRegistry(phone_hash=ph, ndr_id=ndr_id, tms_sync_status="pending"))
            db.commit()

        async def _go() -> None:
            async with TMSClient(
                base_url="https://tms.mock.local",
                api_key="k",
                max_retries=0,
                transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
            ) as c:
                with SessionLocal() as db:
                    s = await OutboxWorker(c, crypto).process_batch(
                        db, conversation_id=convo_id, outbox_id=outbox_id
                    )
                    assert s.succeeded == 1

        asyncio.run(_go())
        with SessionLocal() as db:
            row = db.get(TmsWritebackOutbox, outbox_id)
            assert row is not None and row.status == "succeeded"
            convo = db.get(Conversation, convo_id)
            assert convo is not None and convo.is_opted_out is True and convo.control_mode == "closed"
    finally:
        _cleanup(SessionLocal, [ndr_id], [ph])
        engine.dispose()
