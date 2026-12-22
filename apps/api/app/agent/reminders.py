"""Idempotent reminder sweeper enforcing the MAX 1 reminder -> ops handoff rule.

Concurrency hardening (Increment 4.1):
- Unlocked candidate ID discovery followed by per-row `FOR UPDATE SKIP LOCKED`.
- Fresh re-verification of ownership, opt-out, reminder_count, and inbound messages.
- Per-row commit so one conflict never rolls back other conversations.
- Auto-escalation preserves `state='escalated_no_reply'` with `assigned_agent_id=None`
  and `takeover_source='no_reply_escalation'` (distinct from manual human takeover).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent import templates
from app.db.locking import bump_version, lock_conversation
from app.db.models import AuditEvent, Conversation, Message, NdrEvent
from app.pii.redactor import redact_for_llm
from app.policy.rules import detect_language


@dataclass(slots=True)
class ReminderSweepSummary:
    reminded: int = 0
    escalated: int = 0
    skipped: int = 0


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _primary_item_name(ndr_event: NdrEvent) -> str:
    if isinstance(ndr_event.items, list) and ndr_event.items:
        first = ndr_event.items[0]
        if isinstance(first, dict) and first.get("name"):
            return str(first["name"])
    return "order"


class ReminderSweeper:
    """Enforces one-reminder maximum and no-reply ops escalation."""

    def __init__(
        self,
        *,
        reminder_delay_minutes: int = 20,
        handoff_delay_minutes: int = 20,
    ) -> None:
        self._reminder_delay = timedelta(minutes=reminder_delay_minutes)
        self._handoff_delay = timedelta(minutes=handoff_delay_minutes)

    def sweep(
        self, session: Session, *, now: datetime | None = None
    ) -> ReminderSweepSummary:
        current = now or datetime.now(timezone.utc)
        summary = ReminderSweepSummary()

        # Phase 1: UNLOCKED discovery of reminder candidates
        reminder_cutoff = current - self._reminder_delay
        reminder_ids = list(
            session.execute(
                select(Conversation.id)
                .where(
                    Conversation.state == "awaiting_reply",
                    Conversation.control_mode == "ai",
                    Conversation.is_opted_out.is_(False),
                    Conversation.reminder_count == 0,
                    Conversation.first_contacted_at.is_not(None),
                    Conversation.first_contacted_at <= reminder_cutoff,
                )
                .order_by(Conversation.first_contacted_at.asc())
            )
            .scalars()
            .all()
        )

        for convo_id in reminder_ids:
            convo = lock_conversation(session, convo_id, skip_locked=True)
            if (
                convo is None
                or convo.state != "awaiting_reply"
                or convo.control_mode != "ai"
                or convo.is_opted_out
                or convo.reminder_count != 0
                or convo.first_contacted_at is None
                or _as_utc(convo.first_contacted_at) > _as_utc(reminder_cutoff)
            ):
                session.rollback()
                summary.skipped += 1
                continue

            has_inbound = (
                session.execute(
                    select(Message.id).where(
                        Message.conversation_id == convo.id,
                        Message.direction == "inbound",
                    )
                ).first()
                is not None
            )
            if has_inbound:
                session.rollback()
                summary.skipped += 1
                continue

            ndr = session.get(NdrEvent, convo.ndr_event_id)
            if ndr is None:
                session.rollback()
                summary.skipped += 1
                continue

            lang = detect_language(
                "",
                preferred_language=convo.detected_language or ndr.preferred_language,
                city=ndr.city,
            )
            text = templates.reminder_message(
                lang, brand=ndr.brand, item_name=_primary_item_name(ndr)
            )
            session.add(
                Message(
                    conversation_id=convo.id,
                    direction="outbound",
                    sender_type="ai",
                    body_utf8=text,
                    body_redacted=redact_for_llm(text).redacted_text,
                    language=lang,
                    is_reminder=True,
                )
            )
            convo.reminder_count = 1
            convo.reminded_at = current
            convo.state = "reminded"
            bump_version(convo)
            session.add(
                AuditEvent(
                    conversation_id=convo.id,
                    actor_type="worker",
                    actor_id="reminder_sweeper",
                    event_type="reminder_sent",
                    metadata_json={"reminder_count": 1, "language": lang},
                )
            )
            session.commit()
            summary.reminded += 1

        # Phase 2: UNLOCKED discovery of escalation candidates
        handoff_cutoff = current - self._handoff_delay
        handoff_ids = list(
            session.execute(
                select(Conversation.id)
                .where(
                    Conversation.state == "reminded",
                    Conversation.control_mode == "ai",
                    Conversation.is_opted_out.is_(False),
                    Conversation.reminder_count == 1,
                    Conversation.reminded_at.is_not(None),
                    Conversation.reminded_at <= handoff_cutoff,
                )
                .order_by(Conversation.reminded_at.asc())
            )
            .scalars()
            .all()
        )

        for convo_id in handoff_ids:
            convo = lock_conversation(session, convo_id, skip_locked=True)
            if (
                convo is None
                or convo.state != "reminded"
                or convo.control_mode != "ai"
                or convo.is_opted_out
                or convo.reminder_count != 1
                or convo.reminded_at is None
                or _as_utc(convo.reminded_at) > _as_utc(handoff_cutoff)
            ):
                session.rollback()
                summary.skipped += 1
                continue

            has_inbound = (
                session.execute(
                    select(Message.id).where(
                        Message.conversation_id == convo.id,
                        Message.direction == "inbound",
                    )
                ).first()
                is not None
            )
            if has_inbound:
                session.rollback()
                summary.skipped += 1
                continue

            convo.pre_takeover_state = "reminded"
            convo.state = "escalated_no_reply"
            convo.control_mode = "human"
            convo.assigned_agent_id = None
            convo.takeover_source = "no_reply_escalation"
            convo.outcome_action = "no_reply"
            convo.escalation_reason = "no_reply"
            bump_version(convo)
            session.add(
                AuditEvent(
                    conversation_id=convo.id,
                    actor_type="worker",
                    actor_id="reminder_sweeper",
                    event_type="escalated_no_reply",
                    metadata_json={"reminder_count": 1},
                )
            )
            session.commit()
            summary.escalated += 1

        return summary
