"""Tests for idempotent ReminderSweeper (max 1 reminder -> ops escalation)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.agent.orchestrator import ConversationOrchestrator
from app.agent.reminders import ReminderSweeper
from app.db.models import Conversation, Message, NdrEvent
from app.llm.mock import MockLLMProvider
from app.pii.crypto import PIICryptoService


def test_one_reminder_maximum_and_idempotency_and_escalation(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    ndr = NdrEvent(
        ndr_id="NDR_REM1",
        awb="AWB_REM1",
        brand="Plum",
        reason_code="CUSTOMER_NOT_REACHABLE",
        courier_remark="Phone off",
        attempt_no=1,
        attempted_at=t0,
        payment_mode="COD",
        cod_amount=549,
        customer_name="Neha",
        customer_phone_enc=crypto_service.encrypt_text("9876500001"),
        customer_phone_hash=crypto_service.hash_phone("9876500001"),
        preferred_language="en",
        address_line1_enc=crypto_service.encrypt_text("5, MG Road"),
        city="Pune",
        pincode="411021",
        items=[{"sku": "S1", "name": "Face wash", "qty": 1}],
        tms_status="open",
        ingest_source="poll",
    )
    convo = Conversation(ndr_event=ndr, state="pending_outreach", control_mode="ai")
    db_session.add_all([ndr, convo])
    db_session.commit()

    orch = ConversationOrchestrator(llm_provider=MockLLMProvider(), crypto=crypto_service)
    orch.start_conversation(db_session, ndr, convo)
    convo.first_contacted_at = t0
    db_session.commit()

    sweeper = ReminderSweeper(reminder_delay_minutes=20, handoff_delay_minutes=20)

    # Too early -> nothing sent
    assert sweeper.sweep(db_session, now=t0 + timedelta(minutes=10)).reminded == 0

    # After 25 min -> sends EXACTLY 1 reminder
    s1 = sweeper.sweep(db_session, now=t0 + timedelta(minutes=25))
    assert s1.reminded == 1
    db_session.refresh(convo)
    assert convo.reminder_count == 1
    assert convo.state == "reminded"

    # Running sweeper again immediately -> idempotent (0 new reminders!)
    s2 = sweeper.sweep(db_session, now=t0 + timedelta(minutes=30))
    assert s2.reminded == 0
    assert s2.escalated == 0

    # After another 25 min -> escalates to ops, NEVER sends a 2nd reminder
    s3 = sweeper.sweep(db_session, now=t0 + timedelta(minutes=50))
    assert s3.escalated == 1
    assert s3.reminded == 0
    db_session.refresh(convo)
    assert convo.state == "escalated_no_reply"
    assert convo.control_mode == "human"
    assert convo.outcome_action == "no_reply"
    assert convo.reminder_count == 1

    reminders = (
        db_session.query(Message)
        .filter_by(conversation_id=convo.id, is_reminder=True)
        .all()
    )
    assert len(reminders) == 1
