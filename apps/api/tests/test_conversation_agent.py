"""Tests for ConversationOrchestrator covering all 5 failure types, 4 languages, and policies."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy.orm import Session

from app.agent.orchestrator import ConversationOrchestrator
from app.db.models import Conversation, Message, NdrEvent, OptOutRegistry, TmsWritebackOutbox
from app.llm.mock import MockLLMProvider
from app.pii.crypto import PIICryptoService
from app.policy.rules import IST
from app.tms.client import TMSClient
from app.tms.pincode import PincodeValidator


def _seed(
    session: Session,
    crypto: PIICryptoService,
    *,
    reason_code: str,
    lang: str | None = "en",
    city: str = "Delhi",
    ndr_id: str = "NDR_A1",
    awb: str = "AWB_A1",
) -> tuple[NdrEvent, Conversation]:
    ndr = NdrEvent(
        ndr_id=ndr_id,
        awb=awb,
        brand="boAt",
        reason_code=reason_code,
        courier_remark=reason_code,
        attempt_no=1,
        attempted_at=datetime(2026, 12, 22, 5, 0, tzinfo=timezone.utc),
        payment_mode="COD",
        cod_amount=699,
        customer_name="Priya",
        customer_phone_enc=crypto.encrypt_text("9876543210"),
        customer_phone_hash=crypto.hash_phone("9876543210"),
        preferred_language=lang,
        address_line1_enc=crypto.encrypt_text("12, Secret Street"),
        city=city,
        pincode="110016",
        items=[{"sku": "S1", "name": "Wireless earbuds", "qty": 1}],
        tms_status="open",
        ingest_source="poll",
    )
    convo = Conversation(ndr_event=ndr, state="pending_outreach", control_mode="ai")
    session.add_all([ndr, convo])
    session.commit()
    return ndr, convo


@pytest.mark.asyncio
async def test_confirmation_required_before_reattempt_writeback_and_sunday_rejected(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed(db_session, crypto_service, reason_code="CUSTOMER_NOT_REACHABLE", lang="en")
    # Saturday 2026-12-26 IST -> tomorrow is Sunday (MUST reject!)
    sat_clock = lambda: datetime(2026, 12, 26, 10, 0, tzinfo=IST)
    orch = ConversationOrchestrator(
        llm_provider=MockLLMProvider(), crypto=crypto_service, clock=sat_clock
    )
    orch.start_conversation(db_session, ndr, convo)

    r_sun = await orch.handle_inbound_message(db_session, ndr, convo, "Deliver tomorrow morning")
    assert r_sun.action_taken == "rejected_sunday_not_allowed"
    assert db_session.query(TmsWritebackOutbox).count() == 0

    # Valid Monday (day_offset=2) -> must ask confirmation, NOT write yet!
    r_draft = await orch.handle_inbound_message(
        db_session, ndr, convo, "Deliver day after tomorrow evening"
    )
    assert r_draft.action_taken == "awaiting_confirmation_reattempt"
    assert db_session.query(TmsWritebackOutbox).count() == 0

    # Explicit confirmation -> enqueues outbox writeback
    r_conf = await orch.handle_inbound_message(db_session, ndr, convo, "Yes, correct")
    assert r_conf.action_taken == "reattempt"
    assert r_conf.enqueued_outbox_id is not None
    assert r_conf.cost_inr == Decimal("0")
    assert db_session.query(TmsWritebackOutbox).count() == 1


@pytest.mark.asyncio
async def test_address_workflow_rejects_bad_pincode_then_accepts_serviceable(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    ndr, convo = _seed(db_session, crypto_service, reason_code="ADDRESS_ISSUE", lang="hinglish", city="Pune")

    def tms_handler(request: httpx.Request) -> httpx.Response:
        pin = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json={"serviceable": pin == "411021"})

    async with TMSClient(
        base_url="https://tms.example.test",
        api_key="k",
        transport=httpx.MockTransport(tms_handler),
    ) as client:
        orch = ConversationOrchestrator(
            llm_provider=MockLLMProvider(),
            crypto=crypto_service,
            pincode_validator=PincodeValidator(client),
        )
        orch.start_conversation(db_session, ndr, convo)

        # Turn 1: truncated 5-digit pincode rejected
        t1 = await orch.handle_inbound_message(
            db_session,
            ndr,
            convo,
            "Address galat hai. Flat 302, Shanti Apartments, Sector 21, SBI ATM ke paas, pincode 41102",
        )
        assert t1.action_taken == "rejected_pincode"
        assert t1.rejected_pincode == "41102"
        assert db_session.query(TmsWritebackOutbox).count() == 0

        # Turn 2: corrected unserviceable pincode rejected
        t2 = await orch.handle_inbound_message(db_session, ndr, convo, "Sorry, 999999 hai")
        assert t2.action_taken == "rejected_pincode"
        assert db_session.query(TmsWritebackOutbox).count() == 0

        # Turn 3: serviceable pincode -> confirmation prompt
        t3 = await orch.handle_inbound_message(db_session, ndr, convo, "Sorry, 411021 hai")
        assert t3.action_taken == "awaiting_confirmation_address"
        assert db_session.query(TmsWritebackOutbox).count() == 0

        # Turn 4: confirm -> enqueues encrypted address outbox entry
        t4 = await orch.handle_inbound_message(db_session, ndr, convo, "Haan sahi hai")
        assert t4.action_taken == "address_update"
        outbox = db_session.query(TmsWritebackOutbox).one()
        assert outbox.action_type == "address"
        assert b"Shanti Apartments" not in outbox.payload_enc

    # Ensure raw phone/address was redacted before storing body_redacted for LLM
    inbound_msg = (
        db_session.query(Message)
        .filter(Message.direction == "inbound", Message.body_utf8.like("%Flat 302%"))
        .one()
    )
    assert "Shanti Apartments" not in inbound_msg.body_redacted
    assert "41102" not in inbound_msg.body_redacted


@pytest.mark.asyncio
async def test_prepaid_rto_stop_abuse_no_promise_and_human_takeover(
    db_session: Session, crypto_service: PIICryptoService
) -> None:
    orch = ConversationOrchestrator(
        llm_provider=MockLLMProvider(),
        crypto=crypto_service,
        clock=lambda: datetime(2026, 12, 22, 10, 0, tzinfo=IST),
    )

    # 1. COD -> prepaid (Hindi)
    ndr1, c1 = _seed(db_session, crypto_service, reason_code="COD_NOT_READY", lang="hi", ndr_id="N1", awb="A1")
    orch.start_conversation(db_session, ndr1, c1)
    r_p1 = await orch.handle_inbound_message(db_session, ndr1, c1, "नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?")
    assert r_p1.action_taken == "awaiting_confirmation_prepaid"
    r_p2 = await orch.handle_inbound_message(db_session, ndr1, c1, "हाँ, सही है")
    assert r_p2.action_taken == "prepaid"

    # 2. Refusal -> RTO (Tamil)
    ndr2, c2 = _seed(db_session, crypto_service, reason_code="CUSTOMER_REFUSED", lang="ta", city="Chennai", ndr_id="N2", awb="A2")
    orch.start_conversation(db_session, ndr2, c2)
    r_r1 = await orch.handle_inbound_message(db_session, ndr2, c2, "நான் இதை ஆர்டர் செய்யவில்லை. ரத்து செய்யுங்கள்.")
    assert r_r1.action_taken == "awaiting_confirmation_rto"
    r_r2 = await orch.handle_inbound_message(db_session, ndr2, c2, "ஆம், சரி")
    assert r_r2.action_taken == "rto"

    # 3. STOP permanent suppression
    ndr3, c3 = _seed(db_session, crypto_service, reason_code="CUSTOMER_NOT_REACHABLE", lang="en", ndr_id="N3", awb="A3")
    orch.start_conversation(db_session, ndr3, c3)
    s1 = await orch.handle_inbound_message(db_session, ndr3, c3, "STOP")
    assert s1.action_taken == "opt_out"
    assert len(s1.messages) == 1
    assert db_session.query(OptOutRegistry).filter_by(ndr_id="N3").count() == 1
    s2 = await orch.handle_inbound_message(db_session, ndr3, c3, "Deliver tomorrow morning")
    assert s2.messages == []
    assert s2.suppressed is True

    # 4. Abuse -> polite close, NO writeback
    ndr4, c4 = _seed(db_session, crypto_service, reason_code="CUSTOMER_NOT_REACHABLE", lang="en", ndr_id="N4", awb="A4")
    orch.start_conversation(db_session, ndr4, c4)
    a1 = await orch.handle_inbound_message(db_session, ndr4, c4, "You people are useless idiots")
    assert a1.action_taken == "close_politely"
    assert db_session.query(TmsWritebackOutbox).filter_by(conversation_id=c4.id).count() == 0

    # 5. Discount request -> no_promise
    ndr5, c5 = _seed(db_session, crypto_service, reason_code="COD_NOT_READY", lang="hinglish", ndr_id="N5", awb="A5")
    orch.start_conversation(db_session, ndr5, c5)
    np1 = await orch.handle_inbound_message(db_session, ndr5, c5, "Discount do toh le lunga")
    assert np1.action_taken == "no_promise"
    assert db_session.query(TmsWritebackOutbox).filter_by(conversation_id=c5.id).count() == 0

    # 6. Human takeover blocks automated replies & writes
    ndr6, c6 = _seed(db_session, crypto_service, reason_code="FUTURE_DELIVERY_REQUESTED", lang="en", ndr_id="N6", awb="A6")
    orch.start_conversation(db_session, ndr6, c6)
    c6.control_mode = "human"
    db_session.commit()
    ht = await orch.handle_inbound_message(db_session, ndr6, c6, "Deliver tomorrow morning")
    assert ht.suppressed is True
    assert ht.messages == []
    assert db_session.query(TmsWritebackOutbox).filter_by(conversation_id=c6.id).count() == 0
