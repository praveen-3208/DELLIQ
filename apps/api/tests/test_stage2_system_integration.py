"""Stage 2 Complete System Integration tests (mocked TMS & AI, zero live calls).

Covers gaps identified after Phase 6.1:
- Direct signal-handler invocation (SIGTERM/SIGINT) & handler restoration
- Heartbeat degraded transition (>=3 consecutive errors) & recovery
- _outbox_loop exponential backoff & recovery reset
- reconcile_uncertain(stop_event=...) cooperative shutdown
- Worker restart safety (never re-dispatches uncertain_dispatch)
- Duplicate poll + webhook NDR ingestion preserving Human Takeover state
- Global OptOutRegistry suppression across new NDRs
- Mocked OpenAI timeout/error during Human Takeover + log secret/PII hygiene
- Mocked TMS timeout -> uncertain_dispatch while legal opt-out bypass succeeds
"""

from __future__ import annotations

import asyncio
import json
import logging
import signal
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import worker as worker_mod
from app.agent.orchestrator import ConversationOrchestrator
from app.config import Settings
from app.db.models import AuditEvent, Conversation, NdrEvent, OptOutRegistry, TmsWritebackOutbox
from app.llm.base import LLMProvider, LLMProviderError, LLMRequest, LLMResponse
from app.pii.crypto import PIICryptoService, generate_encryption_key, generate_hmac_key
from app.tms.client import TMSClient
from app.tms.ingestion import ingest_ndr_event
from app.tms.outbox import OutboxWorker, enqueue_writeback


def _sample_ndr(ndr_id: str, awb: str, phone: str = "9000000101") -> dict[str, Any]:
    return {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": "Plum",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "Phone switched off",
        "attempt_no": 1,
        "attempted_at": "2026-12-22T10:00:00+00:00",
        "payment_mode": "COD",
        "cod_amount": 499,
        "customer": {"name": "Synthetic User", "phone": phone, "preferred_language": "en"},
        "address": {"line1": "10 Test Street", "city": "Pune", "pincode": "411021"},
        "items": [{"sku": "S1", "name": "Serum", "qty": 1}],
        "status": "open",
    }


@pytest.mark.asyncio
async def test_signal_handler_callback_sets_stop_event_and_restores(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    installed: dict[Any, Any] = {}
    orig = object()

    monkeypatch.setattr(signal, "getsignal", lambda _sig: orig)
    monkeypatch.setattr(signal, "signal", lambda sig, handler: installed.__setitem__(sig, handler))

    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()
    previous = worker_mod._install_shutdown_signals(loop, stop_event)
    assert installed

    # Invoke installed handler directly (simulating OS SIGTERM / SIGINT)
    target_sig = getattr(signal, "SIGTERM", signal.SIGINT)
    installed[target_sig](int(target_sig), None)
    await asyncio.sleep(0)
    assert stop_event.is_set()

    worker_mod._restore_signals(previous)
    assert installed[target_sig] is orig


@pytest.mark.asyncio
async def test_outbox_loop_backoff_degraded_heartbeat_and_recovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hb_path = tmp_path / "hb_outbox.json"
    stop_event = asyncio.Event()
    state = worker_mod.WorkerHeartbeatState(mode="outbox", status="running")
    seen_statuses: list[str] = []
    calls = 0

    async def fake_outbox(_w: Any, _bs: int, stop_event: asyncio.Event | None = None) -> None:
        nonlocal calls
        calls += 1
        if calls <= 3:
            raise OperationalError("SELECT 1", {}, Exception("temp-db-down"))
        # Read heartbeat after 3rd consecutive failure -> must have transitioned to degraded
        hb_mid = json.loads(hb_path.read_text(encoding="utf-8"))
        seen_statuses.append(hb_mid["status"])
        stop_event.set()  # type: ignore[union-attr]

    monkeypatch.setattr(worker_mod, "_run_outbox_once", fake_outbox)
    await asyncio.wait_for(
        worker_mod._outbox_loop(
            worker=object(),  # type: ignore[arg-type]
            batch_size=5,
            stop_event=stop_event,
            state=state,
            interval_seconds=0.01,
            max_backoff_seconds=0.03,
            heartbeat_path=str(hb_path),
            rng=lambda: 1.0,
        ),
        timeout=3.0,
    )
    assert calls == 4
    assert seen_statuses == ["degraded"]
    assert state.consecutive_outbox_errors == 0
    hb_final = json.loads(hb_path.read_text(encoding="utf-8"))
    assert hb_final["status"] == "running"
    assert "temp-db-down" not in json.dumps(hb_final)


@pytest.mark.asyncio
async def test_reconcile_uncertain_respects_stop_event(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    for idx in (1, 2):
        res = ingest_ndr_event(
            db_session,
            crypto_service,
            _sample_ndr(f"NDR_REC_{idx}", f"AWB_REC_{idx}", phone=f"900000020{idx}"),
            ingest_source="poll",
        )
        ndr = db_session.get(NdrEvent, uuid.UUID(res.ndr_event_id))
        convo = db_session.query(Conversation).filter_by(ndr_event_id=ndr.id).one()
        ob, _ = enqueue_writeback(
            db_session,
            crypto_service,
            ndr_event=ndr,
            conversation=convo,
            action_type="reattempt",
            payload={"date": "2026-12-24", "slot": "morning", "note": ""},
        )
        ob.status = "uncertain_dispatch"
        ob.dispatch_attempt_id = uuid.uuid4()
        ob.dispatch_started_at = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    db_session.commit()

    stop_event = asyncio.Event()
    reconcile_calls = 0

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal reconcile_calls
        reconcile_calls += 1
        stop_event.set()
        return httpx.Response(200, json={"awb": "AWB_REC_1", "status": "ndr", "timeline": []})

    async with TMSClient(
        base_url="https://tms.test",
        api_key="dummy-key",
        transport=httpx.MockTransport(handler),
        max_retries=0,
    ) as client:
        ow = OutboxWorker(client, crypto_service)
        await ow.reconcile_uncertain(db_session, limit=10, stop_event=stop_event)

    assert reconcile_calls == 1


@pytest.mark.asyncio
async def test_worker_restart_does_not_retry_uncertain_dispatch(
    db_session: Session, crypto_service: PIICryptoService, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    res = ingest_ndr_event(
        db_session, crypto_service, _sample_ndr("NDR_RST_1", "AWB_RST_1"), ingest_source="poll"
    )
    ndr = db_session.get(NdrEvent, uuid.UUID(res.ndr_event_id))
    convo = db_session.query(Conversation).filter_by(ndr_event_id=ndr.id).one()
    ob, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=ndr,
        conversation=convo,
        action_type="reattempt",
        payload={"date": "2026-12-24", "slot": "morning", "note": ""},
    )

    hits = 0

    async def timeout_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        raise httpx.ReadTimeout("simulated timeout")

    async with TMSClient(
        base_url="https://tms.test",
        api_key="dummy-key",
        transport=httpx.MockTransport(timeout_handler),
        max_retries=0,
    ) as client:
        ow = OutboxWorker(client, crypto_service, dispatch_deadline_seconds=2.0)
        s1 = await ow.process_batch(db_session, limit=10)
        db_session.refresh(ob)
        attempt_1 = ob.dispatch_attempt_id
        assert ob.status == "uncertain_dispatch" and attempt_1 is not None
        # Simulated clean restart -> new OutboxWorker instance runs again
        ow_restarted = OutboxWorker(client, crypto_service, dispatch_deadline_seconds=2.0)
        s2 = await ow_restarted.process_batch(db_session, limit=10)
        db_session.refresh(ob)

    assert s1.uncertain == 1
    assert s2.claimed == 0
    assert hits == 1
    assert ob.dispatch_attempt_id == attempt_1


@pytest.mark.asyncio
async def test_duplicate_poll_webhook_and_global_opt_out_suppression(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    raw = _sample_ndr("NDR_DUP_1", "AWB_DUP_1", phone="9000000303")
    r1 = ingest_ndr_event(db_session, crypto_service, raw, ingest_source="poll")
    assert r1.created is True

    convo = db_session.query(Conversation).filter_by(ndr_event_id=uuid.UUID(r1.ndr_event_id)).one()
    convo.control_mode = "human"
    convo.state = "human_active"
    convo.assigned_agent_id = "lead-01"
    db_session.commit()

    # Duplicate webhook arrival must NOT create second row or reset human takeover state
    r2 = ingest_ndr_event(db_session, crypto_service, raw, ingest_source="webhook")
    assert r2.created is False
    db_session.refresh(convo)
    assert db_session.query(NdrEvent).count() == 1
    assert convo.control_mode == "human"
    assert convo.assigned_agent_id == "lead-01"

    # Global OptOutRegistry suppresses brand-new NDR for same phone hash
    db_session.add(
        OptOutRegistry(
            phone_hash=crypto_service.hash_phone("9000000303"),
            ndr_id="NDR_DUP_1",
            tms_sync_status="synced",
        )
    )
    db_session.commit()

    r3 = ingest_ndr_event(
        db_session,
        crypto_service,
        _sample_ndr("NDR_AFTER_OPT", "AWB_AFTER_OPT", phone="9000000303"),
        ingest_source="poll",
    )
    assert r3.suppressed_by_opt_out is True
    convo3 = db_session.query(Conversation).filter_by(ndr_event_id=uuid.UUID(r3.ndr_event_id)).one()
    assert convo3.is_opted_out is True
    assert convo3.control_mode == "closed"

    # Legal opt-out writeback still executes even during human takeover on convo #1
    ob_opt, _ = enqueue_writeback(
        db_session,
        crypto_service,
        ndr_event=db_session.get(NdrEvent, uuid.UUID(r1.ndr_event_id)),
        conversation=convo,
        action_type="opt-out",
        payload={"source": "customer_stop"},
    )
    assert ob_opt.status == "pending"

    opt_hits = 0

    async def ok_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal opt_hits
        opt_hits += 1
        return httpx.Response(200, json={"status": "opted_out"})

    async with TMSClient(
        base_url="https://tms.test",
        api_key="dummy-key",
        transport=httpx.MockTransport(ok_handler),
        max_retries=0,
    ) as client:
        s = await OutboxWorker(client, crypto_service).process_batch(db_session, limit=10)
    assert opt_hits == 1 and s.succeeded == 1
    db_session.refresh(ob_opt)
    assert ob_opt.status == "succeeded"


@pytest.mark.asyncio
async def test_mocked_ai_failure_under_takeover_suppresses_reply_and_protects_logs(
    db_session: Session, crypto_service: PIICryptoService, caplog: pytest.LogCaptureFixture
) -> None:
    secret_phone = "9876543299"
    res = ingest_ndr_event(
        db_session,
        crypto_service,
        _sample_ndr("NDR_AI_FAIL", "AWB_AI_FAIL", phone=secret_phone),
        ingest_source="eval",
    )
    ndr = db_session.get(NdrEvent, uuid.UUID(res.ndr_event_id))
    convo = db_session.query(Conversation).filter_by(ndr_event_id=ndr.id).one()

    class FailingLLM(LLMProvider):
        name = "mock-failing"

        async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
            # Flip conversation to HUMAN while LLM is in flight, then fail
            convo.control_mode = "human"
            convo.state = "human_active"
            db_session.commit()
            raise LLMProviderError("simulated_provider_timeout")

    with caplog.at_level(logging.INFO):
        orch = ConversationOrchestrator(llm_provider=FailingLLM(), crypto=crypto_service)
        turn = await orch.handle_inbound_message(
            db_session, ndr, convo, "maybe later"
        )

    assert turn.messages == []
    assert secret_phone not in caplog.text
    audits = db_session.query(AuditEvent).filter_by(conversation_id=convo.id).all()
    assert all(secret_phone not in json.dumps(a.metadata_json) for a in audits)
