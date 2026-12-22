"""Increment 4.1: Human takeover hardening (ownership metadata, outbox leases, dispatch identity, uncertain_dispatch).

Revision ID: 0002_human_takeover_hardening
Revises: 0001_initial_schema
Create Date: 2026-12-22
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_human_takeover_hardening"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Exact live constraint name verified from PostgreSQL pg_constraint in 0001_initial_schema
_OLD_PG_OUTBOX_STATUS_CK = (
    "ck_tms_writeback_outbox_ck_tms_writeback_outbox_valid_o_adab"
)
_NEW_OUTBOX_STATUS_CK = "ck_tms_writeback_outbox_valid_outbox_status"
_NEW_TAKEOVER_SOURCE_CK = "ck_conversations_valid_takeover_source"


def upgrade() -> None:
    # 1. conversations additions
    op.add_column(
        "conversations",
        sa.Column("pre_takeover_state", sa.String(length=40), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column("takeover_source", sa.String(length=24), nullable=True),
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            f"ALTER TABLE conversations ADD CONSTRAINT {_NEW_TAKEOVER_SOURCE_CK} "
            "CHECK (takeover_source IS NULL OR takeover_source IN "
            "('manual', 'reply', 'customer_request', 'no_reply_escalation', 'tms_error_escalation'))"
        )

    # 2. tms_writeback_outbox additions (lease, dispatch identity, reconciliation)
    op.add_column(
        "tms_writeback_outbox",
        sa.Column("lease_owner", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "tms_writeback_outbox",
        sa.Column("lease_token", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "tms_writeback_outbox",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "tms_writeback_outbox",
        sa.Column("dispatch_attempt_id", sa.Uuid(as_uuid=True), nullable=True),
    )
    op.add_column(
        "tms_writeback_outbox",
        sa.Column("dispatch_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "tms_writeback_outbox",
        sa.Column("dispatch_deadline_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "tms_writeback_outbox",
        sa.Column("reconcile_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "tms_writeback_outbox",
        sa.Column("last_reconciled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "tms_writeback_outbox",
        sa.Column("next_reconcile_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_index(
        "ix_outbox_status_lease_expires",
        "tms_writeback_outbox",
        ["status", "lease_expires_at"],
    )
    op.create_index(
        "ix_outbox_uncertain_reconcile",
        "tms_writeback_outbox",
        ["status", "next_reconcile_at"],
    )

    if bind.dialect.name == "postgresql":
        op.execute(
            f"ALTER TABLE tms_writeback_outbox DROP CONSTRAINT IF EXISTS {_OLD_PG_OUTBOX_STATUS_CK}"
        )
        op.execute(
            f"ALTER TABLE tms_writeback_outbox ADD CONSTRAINT {_NEW_OUTBOX_STATUS_CK} "
            "CHECK (status IN ("
            "'pending', 'processing', 'dispatching', 'uncertain_dispatch', "
            "'succeeded', 'failed_retryable', 'needs_ops', 'paused_human', 'cancelled'"
            "))"
        )


def downgrade() -> None:
    bind = op.get_bind()

    # Safely convert new statuses to needs_ops (never pending!) to avoid unintended auto-dispatch
    op.execute(
        "UPDATE tms_writeback_outbox "
        "SET status = 'needs_ops', "
        "    lease_owner = NULL, lease_token = NULL, lease_expires_at = NULL "
        "WHERE status IN ('paused_human', 'cancelled', 'dispatching', 'uncertain_dispatch')"
    )

    if bind.dialect.name == "postgresql":
        op.execute(
            f"ALTER TABLE tms_writeback_outbox DROP CONSTRAINT IF EXISTS {_NEW_OUTBOX_STATUS_CK}"
        )
        op.execute(
            f"ALTER TABLE tms_writeback_outbox ADD CONSTRAINT {_OLD_PG_OUTBOX_STATUS_CK} "
            "CHECK (status IN ('pending', 'processing', 'succeeded', 'failed_retryable', 'needs_ops'))"
        )

    op.drop_index("ix_outbox_uncertain_reconcile", table_name="tms_writeback_outbox")
    op.drop_index("ix_outbox_status_lease_expires", table_name="tms_writeback_outbox")

    op.drop_column("tms_writeback_outbox", "next_reconcile_at")
    op.drop_column("tms_writeback_outbox", "last_reconciled_at")
    op.drop_column("tms_writeback_outbox", "reconcile_attempts")
    op.drop_column("tms_writeback_outbox", "dispatch_deadline_at")
    op.drop_column("tms_writeback_outbox", "dispatch_started_at")
    op.drop_column("tms_writeback_outbox", "dispatch_attempt_id")
    op.drop_column("tms_writeback_outbox", "lease_expires_at")
    op.drop_column("tms_writeback_outbox", "lease_token")
    op.drop_column("tms_writeback_outbox", "lease_owner")

    if bind.dialect.name == "postgresql":
        op.execute(
            f"ALTER TABLE conversations DROP CONSTRAINT IF EXISTS {_NEW_TAKEOVER_SOURCE_CK}"
        )
    op.drop_column("conversations", "takeover_source")
    op.drop_column("conversations", "pre_takeover_state")
