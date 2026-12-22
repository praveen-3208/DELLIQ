"""Contract tests for mandatory evaluation APIs and TMS writeback integration."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.agent.eval_sessions import get_eval_key_store
from app.config import Settings
from app.db.models import Message, TmsWritebackOutbox
from app.db.session import get_db
from app.main import create_app
from app.pii.crypto import generate_encryption_key, generate_hmac_key
from app.tms.client import TMSClient


def _ndr_payload(awb: str = "DLVEVAL999") -> dict:
    return {
        "ndr_id": "NDREVAL999",
        "awb": awb,
        "brand": "Bewakoof",
        "reason_code": "COD_NOT_READY",
        "courier_remark": "Customer did not have cash",
        "attempt_no": 1,
        "attempted_at": "2026-12-22T09:00:00Z",
        "payment_mode": "COD",
        "cod_amount": 599,
        "customer": {"name": "Amit", "phone": "9876543210", "preferred_language": "en"},
        "address": {"line1": "22, Secret Colony", "city": "Mumbai", "pincode": "400021"},
        "items": [{"sku": "SKU9", "name": "Kurta", "qty": 1}],
    }


def test_eval_api_exact_contracts_and_confirmed_tms_writeback(
    db_session: Session, monkeypatch
) -> None:
    get_eval_key_store()._store.clear()
    enc_key = generate_encryption_key()
    hmac_key = generate_hmac_key()
    secret_tms_key = "EVAL_SECRET_SANDBOX_KEY_123"
    recorded_writes: list[tuple[str, str | None]] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/ndr":
            if request.url.params.get("awb") == "DLVEVAL999":
                return httpx.Response(200, json={"items": [_ndr_payload()], "next_page": None})
            return httpx.Response(200, json={"items": [], "next_page": None})
        if request.method == "GET" and request.url.path == "/v1/shipments/DLVEVAL999":
            return httpx.Response(200, json={"awb": "DLVEVAL999", "status": "ndr"})
        if request.method == "POST":
            recorded_writes.append(
                (request.url.path, request.headers.get("Idempotency-Key"))
            )
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"error": "not found"})

    monkeypatch.setattr(
        "app.routers.eval_hooks.get_settings",
        lambda: Settings(
            _env_file=None,
            pii_encryption_key=enc_key,
            pii_hmac_key=hmac_key,
            llm_provider="mock",
            tms_base_url="https://tms.eval.test",
        ),
    )
    monkeypatch.setattr(
        "app.routers.eval_hooks._build_tms_client",
        lambda api_key: TMSClient(
            base_url="https://tms.eval.test",
            api_key=api_key,
            transport=httpx.MockTransport(mock_handler),
        ),
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: (yield db_session)
    client = TestClient(app)

    # 1. Invalid / missing AWB returns 404 safely without leaking key
    r_miss = client.post(
        "/api/eval/conversations",
        json={"awb": "UNKNOWN_AWB", "tms_api_key": secret_tms_key},
    )
    assert r_miss.status_code == 404
    assert secret_tms_key not in r_miss.text

    # 2. Create eval conversation -> exact contract
    r_create = client.post(
        "/api/eval/conversations",
        json={"awb": "DLVEVAL999", "tms_api_key": secret_tms_key},
    )
    assert r_create.status_code == 200
    body = r_create.json()
    assert set(body.keys()) == {"conversation_id", "messages"}
    assert len(body["messages"]) == 1
    assert set(body["messages"][0].keys()) == {"text"}
    assert secret_tms_key not in r_create.text
    assert "9876543210" not in r_create.text
    assert "Secret Colony" not in r_create.text

    cid = body["conversation_id"]

    # 3. Invalid conversation ID -> 404
    assert client.post("/api/eval/conversations/not-a-uuid/messages", json={"text": "hi"}).status_code == 404

    # 4. Turn 1: request online payment -> asks confirmation, NO TMS write yet
    r_t1 = client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "I did not have cash. Can I pay online instead?"},
    )
    assert r_t1.status_code == 200
    b1 = r_t1.json()
    assert set(b1.keys()) == {"messages"}
    assert len(b1["messages"]) == 1
    assert set(b1["messages"][0].keys()) == {"text"}
    assert recorded_writes == []

    # 5. Turn 2: confirm -> triggers TMS writeback via outbox with Idempotency-Key
    r_t2 = client.post(
        f"/api/eval/conversations/{cid}/messages",
        json={"text": "Yes, correct"},
    )
    assert r_t2.status_code == 200
    assert len(r_t2.json()["messages"]) == 1
    assert len(recorded_writes) == 1
    assert recorded_writes[0][0] == "/v1/shipments/DLVEVAL999/payment-mode"
    assert recorded_writes[0][1]  # non-empty Idempotency-Key

    # Verify all messages & outbox row persisted
    assert db_session.query(Message).count() == 5  # 1 open + 2 inbound + 2 outbound
    outbox = db_session.query(TmsWritebackOutbox).one()
    assert outbox.status == "succeeded"
    assert outbox.idempotency_key == recorded_writes[0][1]
