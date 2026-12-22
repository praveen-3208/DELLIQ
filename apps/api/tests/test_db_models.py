"""SQLAlchemy ORM metadata, constraint, UTF-8, and Alembic migration tests."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import (
    AuditEvent,
    Conversation,
    CostLedgerEntry,
    Message,
    NdrEvent,
    OptOutRegistry,
    TmsWritebackOutbox,
)
from app.pii.crypto import PIICryptoService


def _make_ndr(
    crypto: PIICryptoService, *, ndr_id: str = "NDR001", awb: str = "DLV001"
) -> NdrEvent:
    return NdrEvent(
        ndr_id=ndr_id,
        awb=awb,
        brand="Wakefit",
        reason_code="CUSTOMER_NOT_REACHABLE",
        courier_remark="Phone switched off",
        attempt_no=1,
        attempted_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
        payment_mode="COD",
        cod_amount=799,
        customer_name="Kavya Sharma",
        customer_phone_enc=crypto.encrypt_text("9167021521"),
        customer_phone_hash=crypto.hash_phone("9167021521"),
        preferred_language="hi",
        address_line1_enc=crypto.encrypt_text("108, Civil Lines"),
        city="Delhi",
        pincode="110033",
        items=[{"sku": "SKU1", "name": "Pillow", "qty": 1}],
        tms_status="open",
        ingest_source="poll",
    )


def test_expected_tables_registered() -> None:
    expected = {
        "ndr_events",
        "opt_out_registry",
        "conversations",
        "messages",
        "tms_writeback_outbox",
        "cost_ledger",
        "audit_events",
        "eval_runs",
        "eval_results",
    }
    assert expected.issubset(set(Base.metadata.tables.keys()))


def test_end_to_end_persistence_and_constraints(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr = _make_ndr(crypto_service)
    db_session.add(ndr)
    db_session.flush()

    convo = Conversation(ndr_event_id=ndr.id, state="awaiting_reply", control_mode="ai")
    db_session.add(convo)
    db_session.flush()

    msg = Message(
        conversation_id=convo.id,
        direction="inbound",
        sender_type="customer",
        body_utf8="हाँ चाहिए, कल शाम को भेजिए — நாளை மாலை",
        body_redacted="हाँ चाहिए, कल शाम को भेजिए — நாளை மாலை",
        language="hi",
    )
    outbox = TmsWritebackOutbox(
        ndr_event_id=ndr.id,
        conversation_id=convo.id,
        action_type="reattempt",
        idempotency_key="DLV001:reattempt:2026-12-23:evening",
        payload_enc=crypto_service.encrypt_text('{"date":"2026-12-23","slot":"evening"}'),
    )
    cost = CostLedgerEntry(
        conversation_id=convo.id,
        category="llm_input",
        model_or_channel="mock-deterministic-v1",
        units=0,
        unit_cost_inr=Decimal("0"),
        total_cost_inr=Decimal("0"),
    )
    audit = AuditEvent(
        conversation_id=convo.id,
        actor_type="system",
        actor_id="test",
        event_type="created",
        metadata_json={"source": "unit_test"},
    )
    opt_out = OptOutRegistry(
        phone_hash=crypto_service.hash_phone("9167021521"),
        ndr_id=ndr.ndr_id,
        tms_sync_status="pending",
    )
    db_session.add_all([msg, outbox, cost, audit, opt_out])
    db_session.commit()

    # Verify plaintext phone is not stored in encrypted column and decrypts cleanly
    stored_ndr = db_session.query(NdrEvent).filter_by(ndr_id="NDR001").one()
    assert b"9167021521" not in stored_ndr.customer_phone_enc
    assert crypto_service.decrypt_text(stored_ndr.customer_phone_enc) == "9167021521"
    assert "நாளை" in db_session.query(Message).one().body_utf8


def test_duplicate_idempotency_key_rejected(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr = _make_ndr(crypto_service, ndr_id="NDR002", awb="DLV002")
    db_session.add(ndr)
    db_session.flush()
    convo = Conversation(ndr_event_id=ndr.id)
    db_session.add(convo)
    db_session.flush()

    db_session.add(
        TmsWritebackOutbox(
            ndr_event_id=ndr.id,
            conversation_id=convo.id,
            action_type="reattempt",
            idempotency_key="same-key",
            payload_enc=crypto_service.encrypt_text("{}"),
        )
    )
    db_session.commit()

    db_session.add(
        TmsWritebackOutbox(
            ndr_event_id=ndr.id,
            conversation_id=convo.id,
            action_type="reattempt",
            idempotency_key="same-key",
            payload_enc=crypto_service.encrypt_text("{}"),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_max_one_reminder_constraint_enforced(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr = _make_ndr(crypto_service, ndr_id="NDR003", awb="DLV003")
    db_session.add(ndr)
    db_session.flush()
    db_session.add(Conversation(ndr_event_id=ndr.id, reminder_count=2))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_alembic_offline_upgrade_sql_compiles(capsys) -> None:
    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head", sql=True)
    out = capsys.readouterr().out
    assert "CREATE TABLE ndr_events" in out
    assert "CREATE TABLE tms_writeback_outbox" in out
    assert "CREATE TABLE opt_out_registry" in out
    assert "ck_conversations_max_one_reminder" in out
