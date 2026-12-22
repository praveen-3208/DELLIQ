"""Centralized conversation locking and optimistic concurrency helpers.

Global database lock hierarchy (strictly enforced to prevent AB-BA deadlocks):
    Level 1: conversations      (FOR UPDATE / FOR UPDATE SKIP LOCKED)
    Level 2: tms_writeback_outbox (FOR UPDATE, ordered by id ASC when multi-row)
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Conversation


class VersionConflictError(RuntimeError):
    """Raised when expected_version does not match the locked database row."""

    def __init__(self, expected: int, actual: int) -> None:
        super().__init__(
            f"Conversation version conflict (expected {expected}, current {actual})."
        )
        self.expected = expected
        self.actual = actual


class OwnershipBlockedError(RuntimeError):
    """Raised when an automated write is blocked by human/closed/opt-out control."""

    def __init__(self, message: str, *, control_mode: str) -> None:
        super().__init__(message)
        self.control_mode = control_mode


def lock_conversation(
    session: Session,
    conversation_id: uuid.UUID,
    *,
    expected_version: int | None = None,
    skip_locked: bool = False,
) -> Conversation | None:
    """Lock and return a fresh Conversation row from the DB.

    On PostgreSQL this acquires a real `FOR UPDATE` (or `FOR UPDATE SKIP LOCKED`)
    row lock. On SQLite (unit tests), it performs a fresh SELECT bypassing stale
    ORM identity-map attributes.
    """
    stmt = select(Conversation).where(Conversation.id == conversation_id)
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        stmt = stmt.with_for_update(skip_locked=skip_locked)

    convo = session.execute(stmt).scalar_one_or_none()
    if convo is None:
        return None

    # Ensure we always read committed DB state even if an ORM object existed in session
    session.refresh(convo)

    if expected_version is not None and convo.version != expected_version:
        raise VersionConflictError(expected_version, convo.version)

    return convo


def bump_version(conversation: Conversation) -> None:
    """Uniformly increment conversation optimistic concurrency version."""
    conversation.version += 1
    conversation.updated_at = datetime.now(timezone.utc)
