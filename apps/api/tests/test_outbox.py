"""Tests for transactional outbox enqueueing, idempotency, pincode gating, and retries."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, Conversation, NdrEvent, OptOutRegistry, TmsWritebackOutbox
from app.pii.crypto import PIICryptoService
from app.tms.client import TMSClient
from app.tms.outbox import OutboxWorker, compute_idempotency_key, enqueue_writeback
from app.tms.pincode import PincodeValidationError
from app.tms.rate_limiter import PriorityRateLimiter


def _seed_ndr_and_convo(
    session: Session, crypto: PIICryptoService, ndr_id: str = "NDR_OB1", awb: str = "AWB_OB1"
) -> tuple[NdrEvent, Conversation]:
    ndr = NdrEvent(
        ndr_id=ndr_id,
        awb=awb,
        brand="Mamaearth",
        reason_code="ADDRESS_ISSUE",
        courier_remark="Pincode mismatch",
        attempt_no=1,
        attempted_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        payment_mode="COD",
        cod_amount=499,
        customer_name="Rohan",
        customer_phone_enc=crypto.encrypt_text("9876543210"),
        customer_phone_hash=crypto.hash_phone("9876543210"),
        preferred_language="en",
        address_line1_enc=crypto.encrypt_text("Old Addr"),
        city="Pune",
        pincode="411021",
        items=[{"sku": "S1", "name": "Face wash", "qty": 1}],
        tms_status="open",
        ingest_source="poll",
    )
    convo = Conversation(ndr_event=ndr, state="writeback_queued", control_mode="ai")
    session.add_all([ndr, convo])
    session.commit()
    return ndr, convo


def test_idempotency_key_is_deterministic_and_dedupes_enqueue(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    k1 = compute_idempotency_key("AWB1", "reattempt", {"slot": "evening", "date": "2026-12-23"})
    k2 = compute_idempotency_key("AWB1", "reattempt", {"date": "2026-12-23", "slot": "evening"})
    assert k1 == k2

    ndr, convo = _seed_ndr_and_convo(db_session, crypto_service)
    row1, c1 = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"date": "2026-12-23", "slot": "evening", "note": ""},
    )
    row2, c2 = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"note": "", "slot": "evening", "date": "2026-12-23"},
    )
    assert c1 is True
    assert c2 is False
    assert row1.id == row2.id
    assert db_session.query(TmsWritebackOutbox).count() == 1


def test_enqueue_address_rejects_invalid_pincode_before_db_write(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed_ndr_and_convo(db_session, crypto_service)
    with pytest.raises(PincodeValidationError, match="6 digits"):
        enqueue_writeback(
            db_session,
            crypto_service,
            ndr_event=ndr,
            conversation=convo,
            action_type="address",
            payload={
                "line1": "Flat 302, Shanti Apt",
                "landmark": "SBI ATM",
                "city": "Pune",
                "pincode": "41102",
            },
        )
    assert db_session.query(TmsWritebackOutbox).count() == 0


@pytest.mark.asyncio
async def test_outbox_address_blocks_unserviceable_pincode_before_post(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed_ndr_and_convo(db_session, crypto_service)
    entry, created = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="address",
        payload={
            "line1": "Flat 302, Secret Street",
            "landmark": "SBI ATM",
            "city": "Pune",
            "pincode": "999999",
        },
    )
    assert created is True
    assert b"Secret Street" not in entry.payload_enc

    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/v1/pincodes/999999":
            return httpx.Response(200, json={"serviceable": False})
        return httpx.Response(200, json={"ok": True})

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        rate_limiter=PriorityRateLimiter(25),
        transport=httpx.MockTransport(handler),
    ) as client:
        worker = OutboxWorker(client, crypto_service)
        summary = await worker.process_batch(db_session)

    assert calls == [("GET", "/v1/pincodes/999999")]  # POST /address was NEVER called
    assert summary.claimed == 1
    assert summary.needs_ops == 1
    db_session.refresh(entry)
    db_session.refresh(convo)
    assert entry.status == "needs_ops"
    assert convo.state == "escalated_tms_error"


@pytest.mark.asyncio
async def test_outbox_5xx_holds_non_optout_uncertain_and_retries_optout_with_same_key(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    # 1. Non-opt-out 502 MUST hold in uncertain_dispatch (never blindly re-POST)
    ndr, convo = _seed_ndr_and_convo(db_session, crypto_service, "NDR_R1", "AWB_R1")
    entry, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"date": "2026-12-23", "slot": "morning", "note": ""},
    )

    reattempt_calls = 0

    def handler_reattempt(request: httpx.Request) -> httpx.Response:
        nonlocal reattempt_calls
        reattempt_calls += 1
        return httpx.Response(502)

    async def no_sleep(_s: float) -> None:
        return None

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        max_retries=0,
        rate_limiter=PriorityRateLimiter(25, sleep=no_sleep),
        transport=httpx.MockTransport(handler_reattempt),
        sleep=no_sleep,
    ) as client:
        worker = OutboxWorker(client, crypto_service, max_attempts=3)
        s1 = await worker.process_batch(db_session)
        assert s1.uncertain == 1
        assert s1.retried == 0

        db_session.refresh(entry)
        assert entry.status == "uncertain_dispatch"
        assert entry.dispatch_attempt_id is not None
        assert entry.dispatch_started_at is not None
        assert entry.next_reconcile_at is not None
        assert entry.next_retry_at is None
        assert entry.lease_token is None

        # Subsequent batch MUST NOT re-POST uncertain non-opt-out entry
        s2 = await worker.process_batch(db_session)
        assert s2.claimed == 0
        assert reattempt_calls == 1

    # 2. Legal opt-out on 502 remains safely retryable with exact same Idempotency-Key
    ndr2, convo2 = _seed_ndr_and_convo(db_session, crypto_service, "NDR_O1", "AWB_O1")
    db_session.add(
        OptOutRegistry(
            phone_hash=ndr2.customer_phone_hash, ndr_id=ndr2.ndr_id, tms_sync_status="pending"
        )
    )
    db_session.commit()
    opt_entry, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr2,
        conversation=convo2,
        action_type="opt-out",
        payload={},
    )
    seen_opt_keys: list[str | None] = []
    opt_attempt = 0

    def handler_optout(request: httpx.Request) -> httpx.Response:
        nonlocal opt_attempt
        opt_attempt += 1
        seen_opt_keys.append(request.headers.get("Idempotency-Key"))
        if opt_attempt == 1:
            return httpx.Response(502)
        return httpx.Response(200, json={})

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        max_retries=0,
        rate_limiter=PriorityRateLimiter(25, sleep=no_sleep),
        transport=httpx.MockTransport(handler_optout),
        sleep=no_sleep,
    ) as client:
        worker = OutboxWorker(client, crypto_service, max_attempts=3)
        o1 = await worker.process_batch(db_session)
        assert o1.retried == 1
        db_session.refresh(opt_entry)
        assert opt_entry.status == "failed_retryable"
        opt_entry.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db_session.commit()
        o2 = await worker.process_batch(db_session)
        assert o2.succeeded == 1

    assert seen_opt_keys == [opt_entry.idempotency_key, opt_entry.idempotency_key]
    assert db_session.query(OptOutRegistry).filter_by(ndr_id="NDR_O1").one().tms_sync_status == "synced"
    db_session.refresh(convo2)
    assert convo2.state == "opted_out"
    assert convo2.control_mode == "closed"
    assert convo2.is_opted_out is True


@pytest.mark.asyncio
async def test_outbox_4xx_stops_retrying_and_records_audit(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed_ndr_and_convo(db_session, crypto_service, "NDR_4XX", "AWB_4XX")
    entry, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="rto",
        payload={"reason": "Customer refused"},
    )
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(422, json={"error": "already closed"})

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        transport=httpx.MockTransport(handler),
    ) as client:
        summary = await OutboxWorker(client, crypto_service, max_attempts=5).process_batch(db_session)

    assert calls == 1
    assert summary.needs_ops == 1
    db_session.refresh(entry)
    db_session.refresh(convo)
    assert entry.status == "needs_ops"
    assert entry.last_http_status == 422
    assert convo.escalation_reason == "tms_writeback_rejected"
    assert (
        db_session.query(AuditEvent)
        .filter_by(conversation_id=convo.id, event_type="writeback_needs_ops")
        .count()
        == 1
    )
