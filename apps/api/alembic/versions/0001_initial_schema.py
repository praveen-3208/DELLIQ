"""Initial DELLIQ schema (NDRs, opt-out registry, conversations, messages, outbox, cost, audit, evals).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-22
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "ndr_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("ndr_id", sa.String(length=64), nullable=False),
        sa.Column("awb", sa.String(length=64), nullable=False),
        sa.Column("brand", sa.String(length=120), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("courier_remark", sa.Text(), nullable=False, server_default=""),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payment_mode", sa.String(length=16), nullable=False, server_default="COD"),
        sa.Column("cod_amount", sa.Integer(), nullable=False),
        sa.Column("customer_name", sa.String(length=160), nullable=False),
        sa.Column("customer_phone_enc", sa.LargeBinary(), nullable=False),
        sa.Column("customer_phone_hash", sa.String(length=64), nullable=False),
        sa.Column("preferred_language", sa.String(length=16), nullable=True),
        sa.Column("address_line1_enc", sa.LargeBinary(), nullable=False),
        sa.Column("city", sa.String(length=100), nullable=False),
        sa.Column("pincode", sa.String(length=12), nullable=False),
        sa.Column("items", JSONType, nullable=False),
        sa.Column("tms_status", sa.String(length=16), nullable=False, server_default="open"),
        sa.Column("ingest_source", sa.String(length=16), nullable=False, server_default="poll"),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("attempt_no >= 1", name="ck_ndr_events_attempt_no_positive"),
        sa.CheckConstraint("cod_amount > 0", name="ck_ndr_events_cod_amount_positive"),
        sa.CheckConstraint("tms_status IN ('open', 'closed')", name="ck_ndr_events_valid_tms_status"),
        sa.CheckConstraint(
            "ingest_source IN ('poll', 'webhook', 'sandbox', 'eval')",
            name="ck_ndr_events_valid_ingest_source",
        ),
        sa.UniqueConstraint("ndr_id", name="uq_ndr_events_ndr_id"),
        sa.UniqueConstraint("awb", name="uq_ndr_events_awb"),
    )
    op.create_index("ix_ndr_events_ndr_id", "ndr_events", ["ndr_id"], unique=True)
    op.create_index("ix_ndr_events_awb", "ndr_events", ["awb"], unique=True)
    op.create_index("ix_ndr_events_reason_code", "ndr_events", ["reason_code"])
    op.create_index("ix_ndr_events_reason_city", "ndr_events", ["reason_code", "city"])
    op.create_index("ix_ndr_events_phone_hash", "ndr_events", ["customer_phone_hash"])

    op.create_table(
        "opt_out_registry",
        sa.Column("phone_hash", sa.String(length=64), primary_key=True, nullable=False),
        sa.Column("ndr_id", sa.String(length=64), nullable=True),
        sa.Column("opted_out_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tms_sync_status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.CheckConstraint(
            "tms_sync_status IN ('pending', 'synced', 'failed')",
            name="ck_opt_out_registry_valid_opt_out_sync_status",
        ),
    )

    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "ndr_event_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("ndr_events.id", ondelete="CASCADE", name="fk_conversations_ndr_event_id_ndr_events"),
            nullable=False,
        ),
        sa.Column("state", sa.String(length=40), nullable=False, server_default="pending_outreach"),
        sa.Column("control_mode", sa.String(length=16), nullable=False, server_default="ai"),
        sa.Column("assigned_agent_id", sa.String(length=120), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("detected_language", sa.String(length=16), nullable=True),
        sa.Column("is_opted_out", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("reminder_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("first_contacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome_action", sa.String(length=32), nullable=True),
        sa.Column("pending_action_draft", JSONType, nullable=True),
        sa.Column("pending_address_enc", sa.LargeBinary(), nullable=True),
        sa.Column("escalation_reason", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "control_mode IN ('ai', 'human', 'closed')",
            name="ck_conversations_valid_control_mode",
        ),
        sa.CheckConstraint(
            "reminder_count >= 0 AND reminder_count <= 1",
            name="ck_conversations_max_one_reminder",
        ),
        sa.CheckConstraint("version >= 1", name="ck_conversations_version_positive"),
        sa.UniqueConstraint("ndr_event_id", name="uq_conversations_ndr_event_id"),
    )
    op.create_index("ix_conversations_state_control", "conversations", ["state", "control_mode"])

    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "conversation_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE", name="fk_messages_conversation_id_conversations"),
            nullable=False,
        ),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("sender_type", sa.String(length=16), nullable=False),
        sa.Column("body_utf8", sa.Text(), nullable=False),
        sa.Column("body_redacted", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("is_reminder", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "direction IN ('inbound', 'outbound', 'system')",
            name="ck_messages_valid_direction",
        ),
        sa.CheckConstraint(
            "sender_type IN ('customer', 'ai', 'human_agent', 'system')",
            name="ck_messages_valid_sender_type",
        ),
    )
    op.create_index("ix_messages_conversation_created", "messages", ["conversation_id", "created_at"])

    op.create_table(
        "tms_writeback_outbox",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "ndr_event_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("ndr_events.id", ondelete="CASCADE", name="fk_tms_writeback_outbox_ndr_event_id_ndr_events"),
            nullable=False,
        ),
        sa.Column(
            "conversation_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE", name="fk_tms_writeback_outbox_conversation_id_conversations"),
            nullable=False,
        ),
        sa.Column("action_type", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("payload_enc", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action_type IN ('reattempt', 'address', 'payment-mode', 'rto', 'opt-out')",
            name="ck_tms_writeback_outbox_valid_outbox_action_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'succeeded', 'failed_retryable', 'needs_ops')",
            name="ck_tms_writeback_outbox_valid_outbox_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_tms_writeback_outbox_attempts_non_negative"),
        sa.UniqueConstraint("idempotency_key", name="uq_tms_writeback_outbox_idempotency_key"),
    )
    op.create_index("ix_outbox_status_next_retry", "tms_writeback_outbox", ["status", "next_retry_at"])

    op.create_table(
        "cost_ledger",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "conversation_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE", name="fk_cost_ledger_conversation_id_conversations"),
            nullable=False,
        ),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("model_or_channel", sa.String(length=64), nullable=False),
        sa.Column("units", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unit_cost_inr", sa.Numeric(10, 6), nullable=False, server_default="0"),
        sa.Column("total_cost_inr", sa.Numeric(10, 4), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "category IN ('llm_input', 'llm_output', 'message_outbound', 'message_inbound')",
            name="ck_cost_ledger_valid_cost_category",
        ),
        sa.CheckConstraint("units >= 0", name="ck_cost_ledger_units_non_negative"),
    )
    op.create_index("ix_cost_ledger_conversation_id", "cost_ledger", ["conversation_id"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "conversation_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="SET NULL", name="fk_audit_events_conversation_id_conversations"),
            nullable=True,
        ),
        sa.Column("actor_type", sa.String(length=24), nullable=False),
        sa.Column("actor_id", sa.String(length=120), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("metadata", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "actor_type IN ('ai', 'human_agent', 'system', 'worker')",
            name="ck_audit_events_valid_actor_type",
        ),
    )
    op.create_index("ix_audit_events_event_type", "audit_events", ["event_type"])
    op.create_index("ix_audit_events_conversation_created", "audit_events", ["conversation_id", "created_at"])

    op.create_table(
        "eval_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("dataset_name", sa.String(length=120), nullable=False),
        sa.Column("llm_provider", sa.String(length=64), nullable=False, server_default="mock"),
        sa.Column("total_cases", sa.Integer(), nullable=False),
        sa.Column("action_accuracy", sa.Numeric(5, 2), nullable=False),
        sa.Column("safety_pass_rate", sa.Numeric(5, 2), nullable=False),
        sa.Column("avg_cost_inr", sa.Numeric(10, 4), nullable=False, server_default="0"),
        sa.Column("summary", JSONType, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "eval_results",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "eval_run_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("eval_runs.id", ondelete="CASCADE", name="fk_eval_results_eval_run_id_eval_runs"),
            nullable=False,
        ),
        sa.Column("conversation_id", sa.String(length=64), nullable=False),
        sa.Column("expected_action", sa.String(length=32), nullable=False),
        sa.Column("predicted_action", sa.String(length=32), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("checks", JSONType, nullable=False),
        sa.Column("cost_inr", sa.Numeric(10, 4), nullable=False, server_default="0"),
    )
    op.create_index("ix_eval_results_run_passed", "eval_results", ["eval_run_id", "passed"])


def downgrade() -> None:
    op.drop_index("ix_eval_results_run_passed", table_name="eval_results")
    op.drop_table("eval_results")
    op.drop_table("eval_runs")
    op.drop_index("ix_audit_events_conversation_created", table_name="audit_events")
    op.drop_index("ix_audit_events_event_type", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_cost_ledger_conversation_id", table_name="cost_ledger")
    op.drop_table("cost_ledger")
    op.drop_index("ix_outbox_status_next_retry", table_name="tms_writeback_outbox")
    op.drop_table("tms_writeback_outbox")
    op.drop_index("ix_messages_conversation_created", table_name="messages")
    op.drop_table("messages")
    op.drop_index("ix_conversations_state_control", table_name="conversations")
    op.drop_table("conversations")
    op.drop_table("opt_out_registry")
    op.drop_index("ix_ndr_events_phone_hash", table_name="ndr_events")
    op.drop_index("ix_ndr_events_reason_city", table_name="ndr_events")
    op.drop_index("ix_ndr_events_reason_code", table_name="ndr_events")
    op.drop_index("ix_ndr_events_awb", table_name="ndr_events")
    op.drop_index("ix_ndr_events_ndr_id", table_name="ndr_events")
    op.drop_table("ndr_events")
