"""Shared idempotent NDR event ingestion (used by both poller and webhook)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, Conversation, NdrEvent, OptOutRegistry
from app.pii.crypto import PIICryptoService


class TmsCustomerPayload(BaseModel):
    name: str
    phone: str
    preferred_language: str | None = None


class TmsAddressPayload(BaseModel):
    line1: str
    city: str
    pincode: str


class TmsItemPayload(BaseModel):
    sku: str
    name: str
    qty: int = Field(default=1, ge=1)


class TmsNdrPayload(BaseModel):
    """Exact schema matching pilot-pack/ndr_events.jsonl & TMS GET /v1/ndr."""

    ndr_id: str
    awb: str
    brand: str
    reason_code: str
    courier_remark: str = ""
    attempt_no: int = Field(ge=1)
    attempted_at: datetime
    payment_mode: str = "COD"
    cod_amount: int = Field(gt=0)
    customer: TmsCustomerPayload
    address: TmsAddressPayload
    items: list[TmsItemPayload] = Field(default_factory=list)
    status: str | None = None


@dataclass(slots=True)
class IngestResult:
    created: bool
    ndr_event_id: str
    ndr_id: str
    awb: str
    suppressed_by_opt_out: bool = False


def ingest_ndr_event(
    session: Session,
    crypto: PIICryptoService,
    raw_event: dict[str, Any],
    *,
    ingest_source: Literal["poll", "webhook", "sandbox", "eval"],
) -> IngestResult:
    """Validate, encrypt PII, check global opt-outs, and upsert an NDR event idempotently.

    Duplicate arrivals (same `ndr_id` or `awb` from polling + webhook overlap)
    update `last_synced_at` / `tms_status` only and never reset conversation state.
    """
    payload = TmsNdrPayload.model_validate(raw_event)
    now = datetime.now(timezone.utc)
    tms_status = "closed" if (payload.status or "").lower() == "closed" else "open"

    existing = session.execute(
        select(NdrEvent).where(
            or_(NdrEvent.ndr_id == payload.ndr_id, NdrEvent.awb == payload.awb)
        )
    ).scalar_one_or_none()

    if existing is not None:
        existing.last_synced_at = now
        if payload.status is not None:
            existing.tms_status = tms_status
        session.commit()
        return IngestResult(
            created=False,
            ndr_event_id=str(existing.id),
            ndr_id=existing.ndr_id,
            awb=existing.awb,
        )

    phone_hash = crypto.hash_phone(payload.customer.phone)
    phone_enc = crypto.encrypt_text(
        payload.customer.phone, associated_data=f"ndr:{payload.ndr_id}:phone"
    )
    address_enc = crypto.encrypt_text(
        payload.address.line1, associated_data=f"ndr:{payload.ndr_id}:address"
    )

    is_opted_out = (
        session.execute(
            select(OptOutRegistry).where(OptOutRegistry.phone_hash == phone_hash)
        ).scalar_one_or_none()
        is not None
    )

    ndr_event = NdrEvent(
        ndr_id=payload.ndr_id,
        awb=payload.awb,
        brand=payload.brand,
        reason_code=payload.reason_code,
        courier_remark=payload.courier_remark,
        attempt_no=payload.attempt_no,
        attempted_at=payload.attempted_at,
        payment_mode=payload.payment_mode,
        cod_amount=payload.cod_amount,
        customer_name=payload.customer.name,
        customer_phone_enc=phone_enc,
        customer_phone_hash=phone_hash,
        preferred_language=payload.customer.preferred_language,
        address_line1_enc=address_enc,
        city=payload.address.city,
        pincode=payload.address.pincode,
        items=[item.model_dump() for item in payload.items],
        tms_status=tms_status,
        ingest_source=ingest_source,
        first_seen_at=now,
        last_synced_at=now,
    )

    conversation = Conversation(
        ndr_event=ndr_event,
        state="opted_out" if is_opted_out else "pending_outreach",
        control_mode="closed" if is_opted_out else "ai",
        is_opted_out=is_opted_out,
        outcome_action="opt_out" if is_opted_out else None,
        escalation_reason=None,
    )

    audit = AuditEvent(
        conversation=conversation,
        actor_type="system",
        actor_id=f"ingest:{ingest_source}",
        event_type="ndr_ingested",
        metadata_json={
            "ndr_id": payload.ndr_id,
            "awb": payload.awb,
            "reason_code": payload.reason_code,
            "ingest_source": ingest_source,
            "suppressed_by_opt_out": is_opted_out,
        },
    )

    session.add_all([ndr_event, conversation, audit])
    try:
        session.commit()
    except IntegrityError:
        # Handle concurrent poll + webhook race cleanly as a duplicate
        session.rollback()
        raced = session.execute(
            select(NdrEvent).where(
                or_(NdrEvent.ndr_id == payload.ndr_id, NdrEvent.awb == payload.awb)
            )
        ).scalar_one()
        return IngestResult(
            created=False,
            ndr_event_id=str(raced.id),
            ndr_id=raced.ndr_id,
            awb=raced.awb,
        )

    return IngestResult(
        created=True,
        ndr_event_id=str(ndr_event.id),
        ndr_id=ndr_event.ndr_id,
        awb=ndr_event.awb,
        suppressed_by_opt_out=is_opted_out,
    )
