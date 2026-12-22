"""SQLAlchemy 2.0 ORM models matching ARCHITECTURE.md Section 7.

Design invariants:
- UTF-8 strings across all text fields (Devanagari Hindi, Tamil, Hinglish, English).
- PII columns (`customer_phone_enc`, `address_line1_enc`, `pending_address_enc`,
  `payload_enc`) store AES-256-GCM ciphertext bytes — never plaintext.
- `opt_out_registry` uses HMAC-SHA256 `phone_hash` as PK so opt-outs work globally
  without plaintext phone numbers.
- `tms_writeback_outbox.idempotency_key` is UNIQUE to guarantee zero double-bookings.
- `conversations.reminder_count` is constrained to 0 or 1 (max 1 reminder policy).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

# Native JSONB on PostgreSQL, portable JSON fallback on SQLite (for unit tests)
JSONType = JSON().with_variant(JSONB(), "postgresql")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class NdrEvent(Base):
    """Ingested NDR event from the Dellivery TMS (poll or webhook, deduped by ndr_id)."""

    __tablename__ = "ndr_events"
    __table_args__ = (
        CheckConstraint("attempt_no >= 1", name="attempt_no_positive"),
        CheckConstraint("cod_amount > 0", name="cod_amount_positive"),
        CheckConstraint(
            "tms_status IN ('open', 'closed')", name="valid_tms_status"
        ),
        CheckConstraint(
            "ingest_source IN ('poll', 'webhook', 'sandbox', 'eval')",
            name="valid_ingest_source",
        ),
        Index("ix_ndr_events_reason_city", "reason_code", "city"),
        Index("ix_ndr_events_phone_hash", "customer_phone_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ndr_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    awb: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    brand: Mapped[str] = mapped_column(String(120), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    courier_remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payment_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="COD")
    cod_amount: Mapped[int] = mapped_column(Integer, nullable=False)

    # Customer & Address — sensitive values stored encrypted at rest
    customer_name: Mapped[str] = mapped_column(String(160), nullable=False)
    customer_phone_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    customer_phone_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    preferred_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    address_line1_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    pincode: Mapped[str] = mapped_column(String(12), nullable=False)

    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    tms_status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    ingest_source: Mapped[str] = mapped_column(String(16), nullable=False, default="poll")
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    conversation: Mapped[Conversation | None] = relationship(
        back_populates="ndr_event", uselist=False, cascade="all, delete-orphan"
    )
    outbox_entries: Mapped[list[TmsWritebackOutbox]] = relationship(
        back_populates="ndr_event", cascade="all, delete-orphan"
    )


class OptOutRegistry(Base):
    """Global legal STOP suppression registry keyed by HMAC-SHA256 phone hash."""

    __tablename__ = "opt_out_registry"
    __table_args__ = (
        CheckConstraint(
            "tms_sync_status IN ('pending', 'synced', 'failed')",
            name="valid_opt_out_sync_status",
        ),
    )

    phone_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    ndr_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    opted_out_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    tms_sync_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")


class Conversation(Base):
    """Per-NDR rescue conversation state machine & human-takeover control record."""

    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint(
            "control_mode IN ('ai', 'human', 'closed')", name="valid_control_mode"
        ),
        CheckConstraint(
            "reminder_count >= 0 AND reminder_count <= 1",
            name="max_one_reminder",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint(
            "takeover_source IS NULL OR takeover_source IN "
            "('manual', 'reply', 'customer_request', 'no_reply_escalation', 'tms_error_escalation')",
            name="valid_takeover_source",
        ),
        Index("ix_conversations_state_control", "state", "control_mode"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ndr_event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ndr_events.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    state: Mapped[str] = mapped_column(
        String(40), nullable=False, default="pending_outreach"
    )
    control_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="ai")
    assigned_agent_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pre_takeover_state: Mapped[str | None] = mapped_column(String(40), nullable=True)
    takeover_source: Mapped[str | None] = mapped_column(String(24), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    detected_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_opted_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reminder_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    first_contacted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome_action: Mapped[str | None] = mapped_column(String(32), nullable=True)

    pending_action_draft: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    pending_address_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    ndr_event: Mapped[NdrEvent] = relationship(back_populates="conversation")
    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.created_at",
    )
    outbox_entries: Mapped[list[TmsWritebackOutbox]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    cost_entries: Mapped[list[CostLedgerEntry]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )
    audit_events: Mapped[list[AuditEvent]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )


class Message(Base):
    """Single UTF-8 chat message in a conversation (stores redacted copy for LLM context)."""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            "direction IN ('inbound', 'outbound', 'system')", name="valid_direction"
        ),
        CheckConstraint(
            "sender_type IN ('customer', 'ai', 'human_agent', 'system')",
            name="valid_sender_type",
        ),
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    sender_type: Mapped[str] = mapped_column(String(16), nullable=False)
    body_utf8: Mapped[str] = mapped_column(Text, nullable=False)
    body_redacted: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_reminder: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class TmsWritebackOutbox(Base):
    """Transactional outbox ensuring idempotent, retry-safe writes to Dellivery TMS."""

    __tablename__ = "tms_writeback_outbox"
    __table_args__ = (
        CheckConstraint(
            "action_type IN ('reattempt', 'address', 'payment-mode', 'rto', 'opt-out')",
            name="valid_outbox_action_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'processing', 'dispatching', 'uncertain_dispatch', "
            "'succeeded', 'failed_retryable', 'needs_ops', 'paused_human', 'cancelled')",
            name="valid_outbox_status",
        ),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        Index("ix_outbox_status_next_retry", "status", "next_retry_at"),
        Index("ix_outbox_status_lease_expires", "status", "lease_expires_at"),
        Index("ix_outbox_uncertain_reconcile", "status", "next_reconcile_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ndr_event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ndr_events.id", ondelete="CASCADE"),
        nullable=False,
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    payload_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Ephemeral DB lease fields (cleared on recovery/finalize)
    lease_owner: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Persistent external dispatch attempt identity (NOT cleared by lease recovery)
    dispatch_attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    dispatch_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    dispatch_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Read-only causal reconciliation tracking
    reconcile_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_reconciled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_reconcile_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    ndr_event: Mapped[NdrEvent] = relationship(back_populates="outbox_entries")
    conversation: Mapped[Conversation] = relationship(back_populates="outbox_entries")


class CostLedgerEntry(Base):
    """Granular INR cost ledger tracking spend against the INR 10/rescued shipment target."""

    __tablename__ = "cost_ledger"
    __table_args__ = (
        CheckConstraint(
            "category IN ('llm_input', 'llm_output', 'message_outbound', 'message_inbound')",
            name="valid_cost_category",
        ),
        CheckConstraint("units >= 0", name="units_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    model_or_channel: Mapped[str] = mapped_column(String(64), nullable=False)
    units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unit_cost_inr: Mapped[Decimal] = mapped_column(
        Numeric(10, 6), nullable=False, default=Decimal("0")
    )
    total_cost_inr: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), nullable=False, default=Decimal("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    conversation: Mapped[Conversation] = relationship(back_populates="cost_entries")


class AuditEvent(Base):
    """Immutable audit log (metadata MUST never contain raw PII)."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint(
            "actor_type IN ('ai', 'human_agent', 'system', 'worker')",
            name="valid_actor_type",
        ),
        Index("ix_audit_events_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    actor_type: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(120), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONType, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    conversation: Mapped[Conversation | None] = relationship(back_populates="audit_events")


class EvalRun(Base):
    """Summary of an evaluation run across sample_conversations.jsonl."""

    __tablename__ = "eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dataset_name: Mapped[str] = mapped_column(String(120), nullable=False)
    llm_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="mock")
    total_cases: Mapped[int] = mapped_column(Integer, nullable=False)
    action_accuracy: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    safety_pass_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    avg_cost_inr: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), nullable=False, default=Decimal("0")
    )
    summary: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    results: Mapped[list[EvalResult]] = relationship(
        back_populates="eval_run", cascade="all, delete-orphan"
    )


class EvalResult(Base):
    """Per-conversation result belonging to an EvalRun."""

    __tablename__ = "eval_results"
    __table_args__ = (
        Index("ix_eval_results_run_passed", "eval_run_id", "passed"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    eval_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("eval_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    conversation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    expected_action: Mapped[str] = mapped_column(String(32), nullable=False)
    predicted_action: Mapped[str] = mapped_column(String(32), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    checks: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    cost_inr: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), nullable=False, default=Decimal("0")
    )

    eval_run: Mapped[EvalRun] = relationship(back_populates="results")
