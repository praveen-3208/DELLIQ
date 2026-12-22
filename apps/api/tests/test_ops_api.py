"""Tests for Ops Command Center read/control endpoints (takeover, release, opt-out guard, eval report)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.models import Conversation, CostLedgerEntry, Message, NdrEvent
from app.db.session import get_db
from app.main import create_app
from app.pii.crypto import PIICryptoService


def _seed(db: Session, crypto: PIICryptoService) -> tuple[NdrEvent, Conversation]:
    ndr = NdrEvent(
        ndr_id="NDR_OPS1",
        awb="AWB_OPS1",
        brand="Wakefit",
        reason_code="CUSTOMER_NOT_REACHABLE",
        courier_remark="Phone off",
        attempt_no=1,
        attempted_at=datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc),
        payment_mode="COD",
        cod_amount=899,
        customer_name="Meera",
        customer_phone_enc=crypto.encrypt_text("9876543210"),
        customer_phone_hash=crypto.hash_phone("9876543210"),
        preferred_language="hi",
        address_line1_enc=crypto.encrypt_text("99, Private Road"),
        city="Delhi",
        pincode="110016",
        items=[{"sku": "S1", "name": "Pillow", "qty": 1}],
        tms_status="open",
        ingest_source="poll",
    )
    convo = Conversation(
        ndr_event=ndr,
        state="awaiting_reply",
        control_mode="ai",
        detected_language="hi",
        first_contacted_at=datetime(2026, 12, 22, 9, 5, tzinfo=timezone.utc),
    )
    db.add_all([ndr, convo])
    db.flush()
    db.add(
        Message(
            conversation_id=convo.id,
            direction="outbound",
            sender_type="ai",
            body_utf8="नमस्ते!",
            body_redacted="नमस्ते!",
            language="hi",
        )
    )
    db.add(
        CostLedgerEntry(
            conversation_id=convo.id,
            category="llm_output",
            model_or_channel="mock-deterministic-v1",
            units=0,
            unit_cost_inr=Decimal("0"),
            total_cost_inr=Decimal("0"),
        )
    )
    db.commit()
    return ndr, convo


def test_ops_overview_shipments_and_pii_masking(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    _seed(db_session, crypto_service)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: (yield db_session)
    client = TestClient(app)

    r_ov = client.get("/api/ops/overview")
    assert r_ov.status_code == 200
    ov = r_ov.json()
    assert ov["kpis"]["total_ndrs"] == 1
    assert ov["kpis"]["customers_contacted"] == 1
    assert ov["data_source"] == "database"

    r_ship = client.get("/api/ops/shipments")
    assert r_ship.status_code == 200
    assert r_ship.json()["total"] == 1
    assert "9876543210" not in r_ship.text
    assert "Private Road" not in r_ship.text

    r_eval = client.get("/api/ops/evaluations/latest")
    assert r_eval.status_code == 200
    assert "available" in r_eval.json()

    r_cost = client.get("/api/ops/cost")
    assert r_cost.status_code == 200
    assert r_cost.json()["cost_target_inr"] == 10.0

    r_sys = client.get("/api/ops/system")
    assert r_sys.status_code == 200
    assert "tms_api_key" not in r_sys.text
    assert "api_key_configured" in r_sys.json()["tms"]


def test_ops_takeover_reply_release_and_opt_out_block(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    _ndr, convo = _seed(db_session, crypto_service)
    app = create_app()
    app.dependency_overrides[get_db] = lambda: (yield db_session)
    client = TestClient(app)

    cid = str(convo.id)

    # Takeover
    r_take = client.post(f"/api/ops/conversations/{cid}/takeover", json={"agent_id": "fatima"})
    assert r_take.status_code == 200
    assert r_take.json()["control_mode"] == "human"
    assert r_take.json()["assigned_agent_id"] == "fatima"

    # Human reply persists
    r_msg = client.post(
        f"/api/ops/conversations/{cid}/messages",
        json={"text": "Hi, I am Fatima from Dellivery support.", "agent_id": "fatima"},
    )
    assert r_msg.status_code == 200
    assert r_msg.json()["sender_type"] == "human_agent"

    # Detail contains thread and NO raw PII
    r_det = client.get(f"/api/ops/conversations/{cid}")
    assert r_det.status_code == 200
    assert len(r_det.json()["messages"]) == 2
    assert "9876543210" not in r_det.text
    assert "Private Road" not in r_det.text

    # Release back to AI
    r_rel = client.post(f"/api/ops/conversations/{cid}/release", json={"agent_id": "fatima"})
    assert r_rel.status_code == 200
    assert r_rel.json()["control_mode"] == "ai"

    # Opt-out permanently blocks human outbound replies & release
    convo.is_opted_out = True
    convo.control_mode = "closed"
    db_session.commit()
    assert (
        client.post(
            f"/api/ops/conversations/{cid}/messages", json={"text": "hi"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/ops/conversations/{cid}/takeover", json={"agent_id": "fatima"}
        ).status_code
        == 409
    )
