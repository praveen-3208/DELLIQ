"""Tests for paginated NDR polling, deduplication, opt-out suppression, and webhook receiver."""

from __future__ import annotations

import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import Conversation, NdrEvent, OptOutRegistry
from app.db.session import get_db
from app.main import create_app
from app.pii.crypto import PIICryptoService, generate_encryption_key, generate_hmac_key
from app.tms.client import TMSClient
from app.tms.ingestion import ingest_ndr_event
from app.tms.poller import NdrPoller
from app.tms.rate_limiter import PriorityRateLimiter


def _sample_ndr(ndr_id: str, awb: str, phone: str = "9876543210") -> dict:
    return {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": "boAt",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "Phone switched off",
        "attempt_no": 1,
        "attempted_at": "2026-12-22T10:00:00Z",
        "payment_mode": "COD",
        "cod_amount": 649,
        "customer": {"name": "Asha Rao", "phone": phone, "preferred_language": "hi"},
        "address": {"line1": "Flat 302, Civil Lines", "city": "Delhi", "pincode": "110016"},
        "items": [{"sku": "SKU1", "name": "Wireless earbuds", "qty": 1}],
    }


@pytest.mark.asyncio
async def test_poller_paginates_and_deduplicates_without_overwriting_state(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    pages = {
        1: {"items": [_sample_ndr("NDR1", "AWB1", "9876543211")], "next_page": 2},
        2: {
            "items": [
                _sample_ndr("NDR2", "AWB2", "9876543212"),
                _sample_ndr("NDR1", "AWB1", "9876543211"),  # duplicate across pages
            ],
            "next_page": None,
        },
    }
    seen_params: list[tuple[str, str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        seen_params.append(
            (
                request.url.params["status"],
                request.url.params["page"],
                request.url.params["per_page"],
            )
        )
        return httpx.Response(200, json=pages[page])

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        rate_limiter=PriorityRateLimiter(25),
        transport=httpx.MockTransport(handler),
    ) as client:
        poller = NdrPoller(client, crypto_service, per_page=50)
        summary1 = await poller.poll_open_ndrs(db_session)

        # Simulate conversation progressing before second poll
        convo = db_session.query(Conversation).first()
        convo.state = "awaiting_confirmation"
        convo.reminder_count = 1
        db_session.commit()

        summary2 = await poller.poll_open_ndrs(db_session)

    assert seen_params[:2] == [("open", "1", "50"), ("open", "2", "50")]
    assert summary1.pages_fetched == 2
    assert summary1.events_seen == 3
    assert summary1.events_created == 2
    assert summary1.events_deduped == 1
    assert summary1.errors == []

    assert summary2.events_created == 0
    assert summary2.events_deduped == 3
    assert db_session.query(NdrEvent).count() == 2

    # Ensure conversation state wasn't reset by re-poll
    db_session.refresh(convo)
    assert convo.state == "awaiting_confirmation"
    assert convo.reminder_count == 1

    # Ensure PII is encrypted at rest
    stored = db_session.query(NdrEvent).filter_by(ndr_id="NDR1").one()
    assert b"9876543211" not in stored.customer_phone_enc
    assert b"Flat 302" not in stored.address_line1_enc


def test_ingest_respects_global_opt_out_registry(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    db_session.add(
        OptOutRegistry(
            phone_hash=crypto_service.hash_phone("+91 99999-88888"),
            ndr_id="OLD_NDR",
            tms_sync_status="synced",
        )
    )
    db_session.commit()

    res = ingest_ndr_event(
        db_session,
        crypto_service,
        _sample_ndr("NDR_OPT", "AWB_OPT", "9999988888"),
        ingest_source="poll",
    )
    assert res.created is True
    assert res.suppressed_by_opt_out is True
    convo = db_session.query(Conversation).one()
    assert convo.is_opted_out is True
    assert convo.control_mode == "closed"
    assert convo.state == "opted_out"


def test_webhook_auth_and_dedupe_and_hmac_signature(
    db_session: Session, monkeypatch
) -> None:
    enc_key = generate_encryption_key()
    hmac_key = generate_hmac_key()
    webhook_secret = "wh-secret-test"

    def _override_db():
        yield db_session

    app = create_app()
    app.dependency_overrides[get_db] = _override_db

    # 1. Fail closed when webhook secret is not configured
    monkeypatch.setattr(
        "app.routers.webhooks.get_settings",
        lambda: Settings(
            _env_file=None,
            tms_webhook_secret="",
            pii_encryption_key=enc_key,
            pii_hmac_key=hmac_key,
        ),
    )
    client = TestClient(app)
    payload_bytes = json.dumps(
        {"event": "ndr.created", "data": _sample_ndr("NDR_WH1", "AWB_WH1")}
    ).encode("utf-8")
    r_unconf = client.post("/api/webhooks/tms", content=payload_bytes)
    assert r_unconf.status_code == 503

    # 2. Configure secret -> invalid header must return 401
    monkeypatch.setattr(
        "app.routers.webhooks.get_settings",
        lambda: Settings(
            _env_file=None,
            tms_webhook_secret=webhook_secret,
            pii_encryption_key=enc_key,
            pii_hmac_key=hmac_key,
        ),
    )
    assert client.post("/api/webhooks/tms", content=payload_bytes).status_code == 401
    assert (
        client.post(
            "/api/webhooks/tms",
            content=payload_bytes,
            headers={"X-TMS-Webhook-Secret": "wrong"},
        ).status_code
        == 401
    )

    # 3. Valid shared secret -> accepted, duplicate -> duplicate
    r_ok = client.post(
        "/api/webhooks/tms",
        content=payload_bytes,
        headers={"X-TMS-Webhook-Secret": webhook_secret},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "accepted"

    r_dup = client.post(
        "/api/webhooks/tms",
        content=payload_bytes,
        headers={"X-TMS-Webhook-Secret": webhook_secret},
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["status"] == "duplicate"
    assert db_session.query(NdrEvent).count() == 1

    # 4. Valid HMAC-SHA256 signature header -> accepted
    payload2 = json.dumps(
        {"event": "ndr.created", "data": _sample_ndr("NDR_WH2", "AWB_WH2", "9811112222")}
    ).encode("utf-8")
    sig = hmac.new(webhook_secret.encode("utf-8"), payload2, hashlib.sha256).hexdigest()
    r_sig = client.post(
        "/api/webhooks/tms",
        content=payload2,
        headers={"X-TMS-Signature": f"sha256={sig}"},
    )
    assert r_sig.status_code == 200
    assert r_sig.json()["status"] == "accepted"

    # 5. Unknown event ignored
    r_ign = client.post(
        "/api/webhooks/tms",
        json={"event": "shipment.delivered", "data": {}},
        headers={"X-TMS-Webhook-Secret": webhook_secret},
    )
    assert r_ign.status_code == 200
    assert r_ign.json()["status"] == "ignored"
