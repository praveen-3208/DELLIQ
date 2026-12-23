"""Phase 6.1 Worker Resilience & Graceful Shutdown tests (mocked TMS / temp heartbeat).

ZERO live TMS writes and ZERO live OpenAI calls.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import worker as worker_mod
from app.config import Settings
from app.db.models import Conversation, NdrEvent, TmsWritebackOutbox
from app.pii.crypto import PIICryptoService, generate_encryption_key, generate_hmac_key
from app.tms.client import TMSClient
from app.tms.outbox import OutboxWorker, enqueue_writeback
from app.tms.poller import NdrPoller, PollSummary


def _seed_two_outbox_rows(
    db: Session, crypto: PIICryptoService
) -> tuple[list[TmsWritebackOutbox], list[Conversation]]:
    rows: list[TmsWritebackOutbox] = []
    convos: list[Conversation] = []
    for idx in (1, 2):
        ndr = NdrEvent(
            ndr_id=f"NDR_WRK_{idx}",
            awb=f"AWB_WRK_{idx}",
            brand="Plum",
            reason_code="CUSTOMER_NOT_REACHABLE",
            courier_remark="Phone off",
            attempt_no=1,
            attempted_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
            payment_mode="COD",
            cod_amount=499,
            customer_name="Dev",
            customer_phone_enc=crypto.encrypt_text(f"987654321{idx}"),
            customer_phone_hash=crypto.hash_phone(f"987654321{idx}"),
            preferred_language="en",
            address_line1_enc=crypto.encrypt_text("12 Secret Lane"),
            city="Pune",
            pincode="411021",
            items=[{"sku": "S1", "name": "Cream", "qty": 1}],
            tms_status="open",
            ingest_source="poll",
        )
        convo = Conversation(
            ndr_event=ndr,
            state="writeback_queued",
            control_mode="ai",
            detected_language="en",
        )
        db.add_all([ndr, convo])
        db.commit()
        ob, _ = enqueue_writeback(
            db,
            crypto,
            ndr_event=ndr,
            conversation=convo,
            action_type="reattempt",
            payload={"date": "2026-12-23", "slot": "morning", "note": ""},
        )
        rows.append(ob)
        convos.append(convo)
    return rows, convos


def test_backoff_is_bounded_and_jittered() -> None:
    d1 = worker_mod.compute_backoff_seconds(
        base_seconds=5.0, consecutive_errors=1, max_backoff_seconds=30.0, rng=lambda: 1.0
    )
    d2 = worker_mod.compute_backoff_seconds(
        base_seconds=5.0, consecutive_errors=2, max_backoff_seconds=30.0, rng=lambda: 1.0
    )
    d_cap = worker_mod.compute_backoff_seconds(
        base_seconds=5.0, consecutive_errors=20, max_backoff_seconds=30.0, rng=lambda: 1.0
    )
    d_min = worker_mod.compute_backoff_seconds(
        base_seconds=5.0, consecutive_errors=1, max_backoff_seconds=30.0, rng=lambda: 0.0
    )
    assert d1 == 5.0
    assert d2 == 10.0
    assert d_cap == 30.0
    assert d_min == pytest.approx(4.0)


@pytest.mark.asyncio
async def test_poll_loop_survives_transient_errors_and_resets_backoff(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hb_path = str(tmp_path / "hb.json")
    stop_event = asyncio.Event()
    state = worker_mod.WorkerHeartbeatState(mode="poll", status="running")
    calls = 0

    async def fake_poll_once(_poller: Any) -> None:
        nonlocal calls
        calls += 1
        if calls <= 3:
            raise OperationalError("SELECT 1", {}, Exception("sensitive-db-secret"))
        # 4th call recovers and requests clean exit
        stop_event.set()

    monkeypatch.setattr(worker_mod, "_run_poll_once", fake_poll_once)

    await asyncio.wait_for(
        worker_mod._poll_loop(
            poller=object(),  # type: ignore[arg-type]
            stop_event=stop_event,
            state=state,
            interval_seconds=0.01,
            max_backoff_seconds=0.03,
            heartbeat_path=hb_path,
            rng=lambda: 1.0,
        ),
        timeout=3.0,
    )
    assert calls == 4
    assert state.consecutive_poll_errors == 0
    assert state.last_poll_ok_at is not None
    hb_text = Path(hb_path).read_text(encoding="utf-8")
    assert "sensitive-db-secret" not in hb_text


@pytest.mark.asyncio
async def test_poll_error_does_not_cancel_outbox_loop_and_heartbeat_runs_independently(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hb_path = tmp_path / "hb.json"
    stop_event = asyncio.Event()
    state = worker_mod.WorkerHeartbeatState(mode="all", status="running")
    outbox_ran = 0

    async def failing_poll(_poller: Any) -> None:
        raise RuntimeError("transient-poll-boom")

    async def working_outbox(_worker: Any, _bs: int, stop_event: asyncio.Event | None = None) -> None:
        nonlocal outbox_ran
        outbox_ran += 1
        if outbox_ran >= 2:
            stop_event.set()  # type: ignore[union-attr]

    monkeypatch.setattr(worker_mod, "_run_poll_once", failing_poll)
    monkeypatch.setattr(worker_mod, "_run_outbox_once", working_outbox)

    await asyncio.wait_for(
        asyncio.gather(
            worker_mod._heartbeat_loop(stop_event, str(hb_path), state, 0.01),
            worker_mod._poll_loop(
                object(), stop_event, state, interval_seconds=0.02, max_backoff_seconds=0.05, heartbeat_path=str(hb_path)
            ),
            worker_mod._outbox_loop(
                object(), 5, stop_event, state, interval_seconds=0.01, max_backoff_seconds=0.05, heartbeat_path=str(hb_path)
            ),
            return_exceptions=True,
        ),
        timeout=3.0,
    )
    assert outbox_ran >= 2
    assert state.last_outbox_ok_at is not None
    hb = json.loads(hb_path.read_text(encoding="utf-8"))
    assert "transient-poll-boom" not in json.dumps(hb)
    assert hb["last_error_type"] in (None, "RuntimeError")


@pytest.mark.asyncio
async def test_reconcile_error_does_not_abort_outbox_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeWorker:
        async def process_batch(self, _s: Any, *, limit: int, stop_event: Any = None):
            from app.tms.outbox import OutboxBatchSummary
            return OutboxBatchSummary(claimed=1, succeeded=1)

        async def reconcile_uncertain(self, _s: Any, *, limit: int, stop_event: Any = None):
            raise OperationalError("SELECT", {}, Exception("db-blip"))

    class DummyCtx:
        def __enter__(self):
            return object()
        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(worker_mod, "get_session_factory", lambda: (lambda: DummyCtx()))
    # Must NOT raise even though reconcile_uncertain failed
    await worker_mod._run_outbox_once(FakeWorker(), 5)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_stop_event_stops_new_claims_but_finishes_in_flight_dispatch(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    rows, _convos = _seed_two_outbox_rows(db_session, crypto_service)
    stop_event = asyncio.Event()
    dispatched: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        dispatched.append(str(request.url))
        # Simulate SIGTERM arriving WHILE candidate #1 is mid-flight
        stop_event.set()
        await asyncio.sleep(0.02)
        return httpx.Response(200, json={"status": "scheduled"})

    transport = httpx.MockTransport(handler)
    async with TMSClient(
        base_url="https://tms.test",
        api_key="dummy-key",
        transport=transport,
        max_retries=0,
    ) as client:
        ow = OutboxWorker(client, crypto_service, dispatch_deadline_seconds=5.0)
        summary = await ow.process_batch(db_session, limit=10, stop_event=stop_event)

    assert len(dispatched) == 1
    assert summary.claimed == 1
    assert summary.succeeded == 1
    db_session.refresh(rows[0])
    db_session.refresh(rows[1])
    assert rows[0].status == "succeeded"
    assert rows[0].dispatch_attempt_id is not None
    # Candidate #2 was NEVER claimed after SIGTERM
    assert rows[1].status == "pending"
    assert rows[1].dispatch_attempt_id is None


@pytest.mark.asyncio
async def test_uncertain_dispatch_never_retried_and_human_takeover_preserved(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    rows, convos = _seed_two_outbox_rows(db_session, crypto_service)
    # Put conversation #2 under HUMAN takeover before worker runs
    convos[1].control_mode = "human"
    convos[1].state = "human_active"
    db_session.commit()

    hits = 0

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        return httpx.Response(503, json={"error": "upstream_down"})

    transport = httpx.MockTransport(handler)
    async with TMSClient(
        base_url="https://tms.test",
        api_key="dummy-key",
        transport=transport,
        max_retries=0,
    ) as client:
        ow = OutboxWorker(client, crypto_service, dispatch_deadline_seconds=5.0)
        s1 = await ow.process_batch(db_session, limit=10)
        # Second cycle must NOT retry uncertain_dispatch OR dispatch human-owned row
        s2 = await ow.process_batch(db_session, limit=10)

    assert hits == 1  # Strictly single attempt, ZERO blind retries
    assert s1.uncertain == 1 and s1.paused == 1
    assert s2.claimed == 0
    db_session.refresh(rows[0])
    db_session.refresh(rows[1])
    assert rows[0].status == "uncertain_dispatch"
    assert rows[0].dispatch_attempt_id is not None
    assert rows[1].status == "paused_human"


@pytest.mark.asyncio
async def test_poller_does_not_swallow_rollback_failure(
    crypto_service: PIICryptoService, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BrokenSession:
        def rollback(self) -> None:
            raise OperationalError("ROLLBACK", {}, Exception("connection lost"))

    async def fake_list_ndrs(**_kwargs: Any) -> dict[str, Any]:
        return {"items": [{"ndr_id": "N1", "awb": "A1"}], "next_page": None}

    class FakeClient:
        list_ndrs = staticmethod(fake_list_ndrs)

    def boom_ingest(*_a: Any, **_k: Any) -> None:
        raise ValueError("bad event")

    monkeypatch.setattr("app.tms.poller.ingest_ndr_event", boom_ingest)
    poller = NdrPoller(FakeClient(), crypto_service)  # type: ignore[arg-type]
    with pytest.raises(OperationalError):
        await poller.poll_open_ndrs(BrokenSession())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_production_worker_fails_fast_without_tms_api_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = Settings(
        _env_file=None,
        app_env="production",
        pii_encryption_key=generate_encryption_key(),
        pii_hmac_key=generate_hmac_key(),
        tms_api_key="",
        worker_heartbeat_path=str(tmp_path / "hb.json"),
    )
    monkeypatch.setattr(worker_mod, "get_settings", lambda: settings)
    with pytest.raises(ValueError, match="TMS_API_KEY"):
        await worker_mod.run_worker(once=True)


@pytest.mark.asyncio
async def test_run_worker_installs_signals_writes_stopped_heartbeat_and_uses_max_retries_zero(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hb_path = tmp_path / "hb.json"
    settings = Settings(
        _env_file=None,
        app_env="test",
        pii_encryption_key=generate_encryption_key(),
        pii_hmac_key=generate_hmac_key(),
        tms_api_key="dummy-tms-key",
        worker_heartbeat_path=str(hb_path),
    )
    captured_max_retries: list[int] = []
    real_tms_cls = worker_mod.TMSClient

    def spy_tms(*args: Any, **kwargs: Any):
        captured_max_retries.append(kwargs.get("max_retries", -1))
        return real_tms_cls(*args, **kwargs)

    stop_event = asyncio.Event()
    stop_event.set()
    monkeypatch.setattr(worker_mod, "get_settings", lambda: settings)
    monkeypatch.setattr(worker_mod, "TMSClient", spy_tms)

    await worker_mod.run_worker(
        mode="all",
        stop_event=stop_event,
        heartbeat_path=str(hb_path),
        poll_interval_seconds=0.05,
        outbox_interval_seconds=0.05,
        heartbeat_interval_seconds=0.05,
    )
    assert captured_max_retries == [0]
    hb = json.loads(hb_path.read_text(encoding="utf-8"))
    assert hb["status"] == "stopped"
    assert "dummy-tms-key" not in json.dumps(hb)


def test_compose_worker_healthcheck_configured() -> None:
    local_compose = (Path(__file__).resolve().parents[3] / "docker-compose.yml").read_text(
        encoding="utf-8"
    )
    prod_compose = (Path(__file__).resolve().parents[3] / "docker-compose.prod.yml").read_text(
        encoding="utf-8"
    )
    assert "WORKER_HEARTBEAT_PATH" in local_compose
    assert "WORKER_HEARTBEAT_PATH" in prod_compose
    assert "delliq-worker-heartbeat.json" in local_compose
    assert "stop_grace_period: ${STOP_GRACE_PERIOD:-75s}" in prod_compose
