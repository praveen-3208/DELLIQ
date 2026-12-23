"""Transactional outbox with Increment 4.1 mutual-exclusion, fencing, and causal reconciliation.

Global lock order (strictly enforced across every transaction):
    1. conversations      (FOR UPDATE / FOR UPDATE SKIP LOCKED)
    2. tms_writeback_outbox (FOR UPDATE, ordered by id ASC for multi-row locks)

State separation:
    - lease_owner / lease_token / lease_expires_at: ephemeral DB coordination (cleared on recovery/finalize).
    - dispatch_attempt_id / dispatch_started_at / dispatch_deadline_at: persistent external-call
      identity (NOT cleared by lease recovery).
    - 'processing' (dispatch_started_at IS NULL): confirmed pre-dispatch crash is safe to retry.
    - 'dispatching' (dispatch_started_at IS NOT NULL): external outcome uncertain after crash/timeout.
    - 'uncertain_dispatch': persistent non-auto-retrying hold (blocks non-opt-out takeover with 409).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.locking import OwnershipBlockedError, bump_version, lock_conversation
from app.db.models import (
    AuditEvent,
    Conversation,
    NdrEvent,
    OptOutRegistry,
    TmsWritebackOutbox,
)
from app.pii.crypto import PIICryptoService
from app.policy.rules import ALLOWED_SLOTS, validate_reattempt_date
from app.tms.client import (
    TMSClient,
    TMSClientError,
    TMSError,
    TMSRateLimitError,
    TMSServerError,
)
from app.tms.pincode import PincodeValidationError, PincodeValidator, is_valid_pincode_format

logger = logging.getLogger(__name__)

OutboxActionType = Literal["reattempt", "address", "payment-mode", "rto", "opt-out"]

_ACTION_TO_OUTCOME: dict[str, str] = {
    "reattempt": "reattempt",
    "address": "address_update",
    "payment-mode": "prepaid",
    "rto": "rto",
    "opt-out": "opt_out",
}

_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_SLOT_TOKEN_RE = re.compile(r"\b(morning|afternoon|evening)\b", re.IGNORECASE)
_RECONCILE_BACKOFF_SECONDS = (30, 60, 120, 300)
_SUPERSEDING_STATUSES = (
    "pending",
    "processing",
    "dispatching",
    "uncertain_dispatch",
    "succeeded",
    "failed_retryable",
)


def compute_idempotency_key(
    awb: str,
    action_type: OutboxActionType,
    payload: dict[str, Any],
) -> str:
    """Compute a deterministic SHA-256 Idempotency-Key from canonical inputs."""
    canonical = json.dumps(
        {"awb": awb.strip(), "action_type": action_type, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def enqueue_writeback(
    session: Session,
    crypto: PIICryptoService,
    *,
    ndr_event: NdrEvent,
    conversation: Conversation,
    action_type: OutboxActionType,
    payload: dict[str, Any],
    expected_version: int | None = None,
    allow_human_override: bool = False,
    commit: bool = True,
) -> tuple[TmsWritebackOutbox, bool]:
    """Atomically verify ownership under a fresh DB lock and enqueue an outbox row.

    Legal `opt-out` writes are ALWAYS permitted regardless of control_mode.
    Non-opt-out writes are blocked with OwnershipBlockedError if control_mode != 'ai'
    (unless `allow_human_override=True` for explicit manual ops actions).
    """
    if action_type == "address":
        pincode = str(payload.get("pincode") or "").strip()
        if not is_valid_pincode_format(pincode):
            raise PincodeValidationError(
                "Address update rejected: pincode must be exactly 6 digits.",
                reason="invalid_format",
                pincode=pincode,
            )

    # Strict global lock order: Level 1 = conversations
    fresh_convo = lock_conversation(
        session, conversation.id, expected_version=expected_version
    )
    if fresh_convo is None:
        raise OwnershipBlockedError(
            "Conversation does not exist.", control_mode="closed"
        )

    if action_type != "opt-out":
        if fresh_convo.is_opted_out:
            raise OwnershipBlockedError(
                "Cannot enqueue non-opt-out write on an opted-out conversation.",
                control_mode=fresh_convo.control_mode,
            )
        if not allow_human_override and fresh_convo.control_mode != "ai":
            raise OwnershipBlockedError(
                f"Automated write blocked while conversation control_mode is '{fresh_convo.control_mode}'.",
                control_mode=fresh_convo.control_mode,
            )

    idem_key = compute_idempotency_key(ndr_event.awb, action_type, payload)
    existing = session.execute(
        select(TmsWritebackOutbox).where(TmsWritebackOutbox.idempotency_key == idem_key)
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False

    raw_json = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    payload_enc = crypto.encrypt_text(raw_json, associated_data=f"outbox:{idem_key}")

    entry = TmsWritebackOutbox(
        ndr_event_id=ndr_event.id,
        conversation_id=fresh_convo.id,
        action_type=action_type,
        idempotency_key=idem_key,
        payload_enc=payload_enc,
        status="pending",
        attempts=0,
    )
    session.add(entry)
    if commit:
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            existing = session.execute(
                select(TmsWritebackOutbox).where(
                    TmsWritebackOutbox.idempotency_key == idem_key
                )
            ).scalar_one()
            return existing, False
    else:
        session.flush()

    return entry, True


def _lock_outbox_row(session: Session, outbox_id: uuid.UUID) -> TmsWritebackOutbox | None:
    stmt = select(TmsWritebackOutbox).where(TmsWritebackOutbox.id == outbox_id)
    if session.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    row = session.execute(stmt).scalar_one_or_none()
    if row is not None:
        session.refresh(row)
    return row


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _clear_lease(entry: TmsWritebackOutbox) -> None:
    entry.lease_owner = None
    entry.lease_token = None
    entry.lease_expires_at = None


def _reconcile_backoff_seconds(reconcile_attempts: int) -> int:
    idx = min(max(0, reconcile_attempts - 1), len(_RECONCILE_BACKOFF_SECONDS) - 1)
    return _RECONCILE_BACKOFF_SECONDS[idx]


def _retry_delay_seconds(attempts: int, *, base: float = 5.0, cap: float = 300.0) -> float:
    exp_delay = min(cap, base * (2 ** max(0, attempts - 1)))
    return exp_delay + random.uniform(0.0, min(2.0, exp_delay * 0.25))


def _record_audit(
    session: Session,
    conversation_id: Any,
    event_type: str,
    metadata: dict[str, Any],
    *,
    actor_type: str = "worker",
    actor_id: str = "outbox_worker",
) -> None:
    session.add(
        AuditEvent(
            conversation_id=conversation_id,
            actor_type=actor_type,
            actor_id=actor_id,
            event_type=event_type,
            metadata_json=metadata,
        )
    )


def _escalate_conversation_for_tms_error(
    convo: Conversation, *, reason: str
) -> None:
    """Separate automatic TMS error escalation from manual human takeover."""
    if convo.control_mode == "ai":
        convo.pre_takeover_state = convo.state
        convo.control_mode = "human"
        convo.state = "escalated_tms_error"
        convo.assigned_agent_id = None
        convo.takeover_source = "tms_error_escalation"
    convo.escalation_reason = reason
    bump_version(convo)


def _parse_timeline_at(raw_at: Any) -> datetime | None:
    """Strictly parse TMS timeline `at` field as timezone-aware UTC datetime."""
    if not isinstance(raw_at, str) or not raw_at.strip():
        return None
    text = raw_at.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(timezone.utc)


def has_causal_reconciliation_evidence(
    *,
    action_type: str,
    payload: dict[str, Any],
    shipment_response: dict[str, Any],
    dispatch_started_at: datetime | None,
) -> tuple[bool, str]:
    """Verify causal post-dispatch evidence from exact verified TMS timeline shape.

    Verified shape: `{"timeline": [{"at": ISO8601, "event": str, "detail": str}]}`.
    - Reads strictly `at` (never `timestamp`), `event`, and `detail`.
    - Requires timezone-aware `at >= dispatch_started_at` (UTC).
    - `reattempt`: requires `event == "REATTEMPT_SCHEDULED"` and unambiguous exact
      requested YYYY-MM-DD date and slot inside textual `detail`.
    - `address`, `payment-mode`, `rto`: live event/detail formats are currently
      unverified, so reconciliation FAILS CLOSED (`False`, `"unsupported_action_evidence"`).
    """
    if dispatch_started_at is None:
        return False, "missing_dispatch_started_at"

    started_utc = (
        dispatch_started_at.replace(tzinfo=timezone.utc)
        if dispatch_started_at.tzinfo is None
        else dispatch_started_at.astimezone(timezone.utc)
    )

    if action_type != "reattempt":
        return False, "unsupported_action_evidence"

    timeline = shipment_response.get("timeline")
    if not isinstance(timeline, list) or not timeline:
        return False, "missing_timeline"

    expected_date = str(payload.get("date") or "").strip()
    expected_slot = str(payload.get("slot") or "").strip().lower()
    if not expected_date or expected_slot not in ALLOWED_SLOTS:
        return False, "invalid_expected_payload"

    for entry in timeline:
        if not isinstance(entry, dict):
            continue
        event_at = _parse_timeline_at(entry.get("at"))
        if event_at is None or event_at < started_utc:
            continue
        if entry.get("event") != "REATTEMPT_SCHEDULED":
            continue
        detail = entry.get("detail")
        if not isinstance(detail, str) or not detail.strip():
            continue

        found_dates = set(_ISO_DATE_RE.findall(detail))
        found_slots = {s.lower() for s in _SLOT_TOKEN_RE.findall(detail)}
        # Require exact unambiguous match (no conflicting second date or slot)
        if found_dates == {expected_date} and found_slots == {expected_slot}:
            return True, "matched_reattempt_scheduled"

    return False, "no_causal_timeline_match"


@dataclass(slots=True)
class OutboxBatchSummary:
    claimed: int = 0
    succeeded: int = 0
    retried: int = 0
    paused: int = 0
    uncertain: int = 0
    needs_ops: int = 0
    recovered: int = 0
    reconciled: int = 0


@dataclass(slots=True)
class ResumeOutboxSummary:
    resumed: int = 0
    cancelled: int = 0


def resume_paused_outbox_rows(
    session: Session,
    crypto: PIICryptoService,
    *,
    conversation: Conversation,
    only_outbox_id: uuid.UUID | None = None,
    actor_id: str = "ops-desk-agent",
    reference_dt: datetime | None = None,
) -> ResumeOutboxSummary:
    """Safely resume or cancel paused_human rows under caller's conversation lock.

    CALLER MUST ALREADY HOLD `lock_conversation(session, conversation.id)`.
    Locks outbox rows strictly in `ORDER BY id ASC`.
    """
    stmt = (
        select(TmsWritebackOutbox)
        .where(
            TmsWritebackOutbox.conversation_id == conversation.id,
            TmsWritebackOutbox.status.in_(("paused_human", *_SUPERSEDING_STATUSES)),
        )
        .order_by(TmsWritebackOutbox.id.asc())
    )
    if session.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()

    all_rows = list(session.execute(stmt).scalars().all())
    summary = ResumeOutboxSummary()

    for row in all_rows:
        if row.status != "paused_human":
            continue
        if only_outbox_id is not None and row.id != only_outbox_id:
            continue

        # 1. Opt-out / closed conversation cancels non-opt-out paused rows
        if row.action_type != "opt-out" and (
            conversation.is_opted_out or conversation.control_mode == "closed"
        ):
            row.status = "cancelled"
            row.last_error = "cancelled_opted_out_or_closed"
            _record_audit(
                session,
                conversation.id,
                "writeback_cancelled_opted_out",
                {"outbox_id": str(row.id), "action_type": row.action_type},
                actor_type="human_agent",
                actor_id=actor_id,
            )
            summary.cancelled += 1
            continue

        # 2. Check if superseded by any newer active/succeeded outbox row
        superseded = any(
            other.id != row.id
            and other.status in _SUPERSEDING_STATUSES
            and _as_utc(other.created_at) > _as_utc(row.created_at)
            for other in all_rows
        )
        if superseded:
            row.status = "cancelled"
            row.last_error = "cancelled_superseded"
            _record_audit(
                session,
                conversation.id,
                "writeback_cancelled_superseded",
                {"outbox_id": str(row.id), "action_type": row.action_type},
                actor_type="human_agent",
                actor_id=actor_id,
            )
            summary.cancelled += 1
            continue

        # 3. Re-validate reattempt IST date window (no Sundays)
        if row.action_type == "reattempt":
            raw_json = crypto.decrypt_text(
                row.payload_enc, associated_data=f"outbox:{row.idempotency_key}"
            )
            payload = json.loads(raw_json)
            try:
                target_d = date.fromisoformat(str(payload.get("date", "")))
            except ValueError:
                target_d = None
            if target_d is None or not validate_reattempt_date(
                target_d, reference_dt=reference_dt
            ).valid:
                row.status = "cancelled"
                row.last_error = "cancelled_expired_date"
                _record_audit(
                    session,
                    conversation.id,
                    "writeback_cancelled_expired_date",
                    {"outbox_id": str(row.id), "action_type": row.action_type},
                    actor_type="human_agent",
                    actor_id=actor_id,
                )
                summary.cancelled += 1
                continue

        # 4. Safe idempotent resume — reuse exact original idempotency_key
        row.status = "pending"
        row.next_retry_at = None
        row.last_error = None
        _record_audit(
            session,
            conversation.id,
            "writeback_resumed_after_release",
            {
                "outbox_id": str(row.id),
                "action_type": row.action_type,
                "idempotency_key": row.idempotency_key,
            },
            actor_type="human_agent",
            actor_id=actor_id,
        )
        summary.resumed += 1

    return summary


class OutboxWorker:
    """Delivers transactional outbox writes with strict locking, leasing, and reconciliation."""

    def __init__(
        self,
        tms_client: TMSClient,
        crypto: PIICryptoService,
        *,
        pincode_validator: PincodeValidator | None = None,
        max_attempts: int = 5,
        dispatch_deadline_seconds: float = 20.0,
        lease_ttl_seconds: int = 90,
        worker_id: str | None = None,
    ) -> None:
        self._tms_client = tms_client
        self._crypto = crypto
        self._pincode_validator = pincode_validator or PincodeValidator(tms_client)
        self._max_attempts = max_attempts
        self._dispatch_deadline = dispatch_deadline_seconds
        self._lease_ttl = timedelta(seconds=lease_ttl_seconds)
        self._worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"

    def recover_expired_leases(
        self,
        session: Session,
        *,
        limit: int = 20,
        now: datetime | None = None,
    ) -> int:
        """Recover expired worker leases obeying strict (conversations -> outbox) order."""
        current = now or datetime.now(timezone.utc)
        # Step 1: UNLOCKED candidate discovery (never lock outbox before conversation!)
        candidates = session.execute(
            select(TmsWritebackOutbox.id, TmsWritebackOutbox.conversation_id)
            .where(
                TmsWritebackOutbox.status.in_(("processing", "dispatching")),
                TmsWritebackOutbox.lease_expires_at.is_not(None),
                TmsWritebackOutbox.lease_expires_at <= current,
            )
            .order_by(TmsWritebackOutbox.created_at.asc())
            .limit(limit)
        ).all()

        recovered = 0
        for outbox_id, convo_id in candidates:
            # Step 2: Lock Level 1 = conversations (SKIP LOCKED), Level 2 = outbox
            convo = lock_conversation(session, convo_id, skip_locked=True)
            if convo is None:
                session.rollback()
                continue
            entry = _lock_outbox_row(session, outbox_id)
            if (
                entry is None
                or entry.status not in ("processing", "dispatching")
                or entry.lease_expires_at is None
                or _as_utc(entry.lease_expires_at) > _as_utc(current)
            ):
                session.rollback()
                continue

            if entry.status == "processing" and entry.dispatch_started_at is None:
                # Confirmed pre-dispatch crash: HTTP never started!
                _clear_lease(entry)
                if entry.attempts >= self._max_attempts:
                    entry.status = "needs_ops"
                    entry.last_error = "pre_dispatch_lease_exhausted"
                    _escalate_conversation_for_tms_error(
                        convo, reason="tms_writeback_failed"
                    )
                else:
                    entry.status = "failed_retryable"
                    entry.next_retry_at = current
                    entry.last_error = "pre_dispatch_lease_recovered"
                _record_audit(
                    session,
                    convo.id,
                    "writeback_pre_dispatch_lease_recovered",
                    {
                        "outbox_id": str(entry.id),
                        "action_type": entry.action_type,
                        "new_status": entry.status,
                    },
                )
            else:
                # Post-dispatch crash ('dispatching'): keep dispatch_attempt_id & dispatch_started_at!
                _clear_lease(entry)
                if entry.action_type == "opt-out":
                    entry.status = "failed_retryable"
                    entry.next_retry_at = current
                    entry.last_error = "opt_out_lease_recovered_retry"
                else:
                    entry.status = "uncertain_dispatch"
                    entry.next_reconcile_at = current + timedelta(seconds=30)
                    entry.last_error = "post_dispatch_lease_expired_uncertain"
                _record_audit(
                    session,
                    convo.id,
                    "writeback_post_dispatch_lease_recovered_uncertain",
                    {
                        "outbox_id": str(entry.id),
                        "action_type": entry.action_type,
                        "dispatch_attempt_id": str(entry.dispatch_attempt_id)
                        if entry.dispatch_attempt_id
                        else None,
                        "new_status": entry.status,
                    },
                )

            session.commit()
            recovered += 1

        return recovered

    async def _dispatch_to_tms(
        self,
        action_type: str,
        awb: str,
        idempotency_key: str,
        payload: dict[str, Any],
    ) -> None:
        if action_type == "reattempt":
            await self._tms_client.schedule_reattempt(
                awb,
                date=str(payload["date"]),
                slot=str(payload["slot"]),
                note=str(payload.get("note", "")),
                idempotency_key=idempotency_key,
            )
        elif action_type == "address":
            pincode = str(payload.get("pincode") or "").strip()
            await self._pincode_validator.require_serviceable(pincode)
            await self._tms_client.update_address(
                awb,
                line1=str(payload["line1"]),
                landmark=str(payload.get("landmark", "")),
                city=str(payload["city"]),
                pincode=pincode,
                idempotency_key=idempotency_key,
            )
        elif action_type == "payment-mode":
            await self._tms_client.switch_to_prepaid(awb, idempotency_key=idempotency_key)
        elif action_type == "rto":
            await self._tms_client.mark_rto(
                awb,
                reason=str(payload.get("reason", "Customer declined delivery")),
                idempotency_key=idempotency_key,
            )
        elif action_type == "opt-out":
            await self._tms_client.opt_out_shipment(awb, idempotency_key=idempotency_key)
        else:
            raise ValueError(f"Unsupported outbox action_type: {action_type}")

    def _finalize_succeeded(
        self,
        session: Session,
        entry: TmsWritebackOutbox,
        ndr_event: NdrEvent,
        convo: Conversation,
        now: datetime,
        *,
        event_type: str = "writeback_succeeded",
    ) -> None:
        entry.status = "succeeded"
        entry.last_http_status = 200
        entry.last_error = None
        entry.completed_at = now
        entry.next_retry_at = None
        entry.next_reconcile_at = None
        _clear_lease(entry)

        convo.outcome_action = _ACTION_TO_OUTCOME.get(entry.action_type, entry.action_type)
        convo.resolved_at = now
        if entry.action_type == "opt-out":
            convo.state = "opted_out"
            convo.control_mode = "closed"
            convo.is_opted_out = True
            opt_out = session.execute(
                select(OptOutRegistry).where(
                    OptOutRegistry.phone_hash == ndr_event.customer_phone_hash
                )
            ).scalar_one_or_none()
            if opt_out is not None:
                opt_out.tms_sync_status = "synced"
        elif convo.control_mode == "ai":
            convo.state = "resolved"
        # Preserve human_active/control_mode if human-owned!
        bump_version(convo)

        _record_audit(
            session,
            convo.id,
            event_type,
            {
                "outbox_id": str(entry.id),
                "action_type": entry.action_type,
                "idempotency_key": entry.idempotency_key,
                "dispatch_attempt_id": str(entry.dispatch_attempt_id)
                if entry.dispatch_attempt_id
                else None,
                "attempts": entry.attempts,
            },
        )

    def _finalize_needs_ops(
        self,
        session: Session,
        entry: TmsWritebackOutbox,
        convo: Conversation,
        ndr_event: NdrEvent,
        *,
        reason: str,
        http_status: int | None,
        error_text: str,
    ) -> None:
        entry.status = "needs_ops"
        entry.last_http_status = http_status
        entry.last_error = error_text
        entry.next_retry_at = None
        _clear_lease(entry)

        if entry.action_type == "opt-out":
            opt_out = session.execute(
                select(OptOutRegistry).where(
                    OptOutRegistry.phone_hash == ndr_event.customer_phone_hash
                )
            ).scalar_one_or_none()
            if opt_out is not None:
                opt_out.tms_sync_status = "failed"
        else:
            _escalate_conversation_for_tms_error(convo, reason=reason)

        _record_audit(
            session,
            convo.id,
            "writeback_needs_ops",
            {
                "outbox_id": str(entry.id),
                "action_type": entry.action_type,
                "idempotency_key": entry.idempotency_key,
                "reason": reason,
                "http_status": http_status,
                "attempts": entry.attempts,
            },
        )

    def finalize_dispatch_result(
        self,
        session: Session,
        *,
        outbox_id: uuid.UUID,
        conversation_id: uuid.UUID,
        lease_token: str,
        dispatch_attempt_id: uuid.UUID,
        outcome: Literal["succeeded", "rate_limited", "client_error", "uncertain_or_server_error", "pincode_error"],
        http_status: int | None = None,
        retry_after: float | None = None,
        error_text: str = "",
        now: datetime | None = None,
    ) -> str:
        """TX 3: Fenced finalize separating lease_token from persistent dispatch_attempt_id."""
        current = now or datetime.now(timezone.utc)

        # Strict lock order: Level 1 = conversations, Level 2 = outbox
        convo = lock_conversation(session, conversation_id)
        if convo is None:
            session.rollback()
            return "missing_conversation"
        entry = _lock_outbox_row(session, outbox_id)
        if entry is None:
            session.rollback()
            return "missing_outbox"
        ndr_event = session.get(NdrEvent, entry.ndr_event_id)
        if ndr_event is None:
            session.rollback()
            return "missing_ndr"

        # Case 1: Normal active-lease completion
        is_active_owner = (
            entry.status == "dispatching"
            and entry.lease_token == lease_token
            and entry.dispatch_attempt_id == dispatch_attempt_id
        )

        # Case 2: Late definitive 2xx after lease recovery cleared lease_token
        if not is_active_owner:
            if (
                outcome == "succeeded"
                and entry.status == "uncertain_dispatch"
                and entry.dispatch_attempt_id == dispatch_attempt_id
            ):
                self._finalize_succeeded(
                    session,
                    entry,
                    ndr_event,
                    convo,
                    current,
                    event_type="writeback_late_confirmed_succeeded",
                )
                session.commit()
                return "late_confirmed_succeeded"

            # Never overwrite operator-resolved cancelled/succeeded or mismatched attempt
            if entry.status in ("cancelled", "succeeded"):
                event_name = "writeback_late_completion_after_resolution"
            else:
                event_name = "writeback_stale_dispatch_attempt_ignored"
            _record_audit(
                session,
                convo.id,
                event_name,
                {
                    "outbox_id": str(entry.id),
                    "action_type": entry.action_type,
                    "current_status": entry.status,
                    "outcome": outcome,
                    "dispatch_attempt_id": str(dispatch_attempt_id),
                },
            )
            session.commit()
            return event_name

        # Apply normal active-lease outcome
        if outcome == "succeeded":
            self._finalize_succeeded(session, entry, ndr_event, convo, current)
            session.commit()
            return "succeeded"

        if outcome == "pincode_error":
            self._finalize_needs_ops(
                session,
                entry,
                convo,
                ndr_event,
                reason=error_text or "pincode_validation_failed",
                http_status=None,
                error_text=error_text or "pincode_validation_failed",
            )
            session.commit()
            return "needs_ops"

        if outcome == "client_error":
            self._finalize_needs_ops(
                session,
                entry,
                convo,
                ndr_event,
                reason="tms_writeback_rejected",
                http_status=http_status,
                error_text=error_text,
            )
            session.commit()
            return "needs_ops"

        if outcome == "rate_limited":
            _clear_lease(entry)
            if entry.attempts >= self._max_attempts:
                self._finalize_needs_ops(
                    session,
                    entry,
                    convo,
                    ndr_event,
                    reason="tms_rate_limit_exhausted",
                    http_status=429,
                    error_text=error_text,
                )
                session.commit()
                return "needs_ops"
            entry.status = "failed_retryable"
            entry.last_http_status = 429
            entry.last_error = error_text
            entry.next_retry_at = current + timedelta(seconds=retry_after or 5.0)
            session.commit()
            return "retried"

        # outcome == "uncertain_or_server_error" (timeout / 5xx / transport drop)
        _clear_lease(entry)
        if entry.action_type == "opt-out":
            # Legal opt-out remains safely retryable with exact same Idempotency-Key
            if entry.attempts >= self._max_attempts:
                self._finalize_needs_ops(
                    session,
                    entry,
                    convo,
                    ndr_event,
                    reason="opt_out_writeback_exhausted",
                    http_status=http_status,
                    error_text=error_text,
                )
                session.commit()
                return "needs_ops"
            entry.status = "failed_retryable"
            entry.last_http_status = http_status
            entry.last_error = error_text
            entry.next_retry_at = current + timedelta(
                seconds=_retry_delay_seconds(entry.attempts)
            )
            session.commit()
            return "retried"

        # Non-opt-out: persistent uncertain_dispatch hold (keep dispatch_attempt_id!)
        entry.status = "uncertain_dispatch"
        entry.last_http_status = http_status
        entry.last_error = error_text or "uncertain_external_outcome"
        entry.next_retry_at = None
        entry.next_reconcile_at = current + timedelta(seconds=30)
        _record_audit(
            session,
            convo.id,
            "writeback_uncertain_dispatch",
            {
                "outbox_id": str(entry.id),
                "action_type": entry.action_type,
                "dispatch_attempt_id": str(dispatch_attempt_id),
                "http_status": http_status,
            },
        )
        session.commit()
        return "uncertain_dispatch"

    async def process_batch(
        self,
        session: Session,
        *,
        limit: int = 10,
        conversation_id: uuid.UUID | None = None,
        outbox_id: uuid.UUID | None = None,
        stop_event: asyncio.Event | None = None,
    ) -> OutboxBatchSummary:
        """Process due outbox items using strict lock order, leases, and deadlines."""
        summary = OutboxBatchSummary()
        summary.recovered = self.recover_expired_leases(session, limit=limit)

        now = datetime.now(timezone.utc)
        # Step 1: UNLOCKED discovery (never lock outbox before conversation!)
        discovery = (
            select(TmsWritebackOutbox.id, TmsWritebackOutbox.conversation_id)
            .where(
                TmsWritebackOutbox.status.in_(("pending", "failed_retryable")),
                or_(
                    TmsWritebackOutbox.next_retry_at.is_(None),
                    TmsWritebackOutbox.next_retry_at <= now,
                ),
            )
            .order_by(TmsWritebackOutbox.created_at.asc())
            .limit(limit)
        )
        if conversation_id is not None:
            discovery = discovery.where(
                TmsWritebackOutbox.conversation_id == conversation_id
            )
        if outbox_id is not None:
            discovery = discovery.where(TmsWritebackOutbox.id == outbox_id)

        candidates = session.execute(discovery).all()

        for cand_outbox_id, cand_convo_id in candidates:
            # Stop claiming NEW candidates during graceful shutdown (never interrupts active dispatch)
            if stop_event is not None and stop_event.is_set():
                break
            now = datetime.now(timezone.utc)
            lease_token = uuid.uuid4().hex

            # --- TX 1: Claim ('processing', dispatch_started_at = NULL) ---
            convo = lock_conversation(session, cand_convo_id, skip_locked=True)
            if convo is None:
                session.rollback()
                continue
            entry = _lock_outbox_row(session, cand_outbox_id)
            if (
                entry is None
                or entry.status not in ("pending", "failed_retryable")
                or (entry.next_retry_at is not None and _as_utc(entry.next_retry_at) > _as_utc(now))
            ):
                session.rollback()
                continue

            if entry.action_type != "opt-out" and convo.control_mode != "ai":
                entry.status = "paused_human"
                entry.last_error = "paused_human_takeover"
                _clear_lease(entry)
                _record_audit(
                    session,
                    convo.id,
                    "writeback_paused_human",
                    {"outbox_id": str(entry.id), "action_type": entry.action_type},
                )
                session.commit()
                summary.paused += 1
                continue

            entry.status = "processing"
            entry.attempts += 1
            entry.lease_owner = self._worker_id
            entry.lease_token = lease_token
            entry.lease_expires_at = now + self._lease_ttl
            entry.dispatch_started_at = None
            entry.dispatch_deadline_at = None
            session.commit()
            summary.claimed += 1

            # --- TX 2: Immediate pre-dispatch ownership recheck + mint dispatch_attempt_id ---
            now = datetime.now(timezone.utc)
            convo = lock_conversation(session, cand_convo_id)
            entry = _lock_outbox_row(session, cand_outbox_id)
            if (
                convo is None
                or entry is None
                or entry.status != "processing"
                or entry.lease_token != lease_token
                or (entry.lease_expires_at is not None and _as_utc(entry.lease_expires_at) <= _as_utc(now))
            ):
                session.rollback()
                continue

            if entry.action_type != "opt-out" and convo.control_mode != "ai":
                entry.status = "paused_human"
                entry.last_error = "paused_human_takeover_before_dispatch"
                _clear_lease(entry)
                _record_audit(
                    session,
                    convo.id,
                    "writeback_paused_human",
                    {"outbox_id": str(entry.id), "action_type": entry.action_type},
                )
                session.commit()
                summary.paused += 1
                continue

            ndr_event = session.get(NdrEvent, entry.ndr_event_id)
            if ndr_event is None:
                entry.status = "needs_ops"
                entry.last_error = "missing_ndr_event"
                _clear_lease(entry)
                session.commit()
                summary.needs_ops += 1
                continue

            dispatch_attempt_id = uuid.uuid4()
            entry.status = "dispatching"
            entry.dispatch_attempt_id = dispatch_attempt_id
            entry.dispatch_started_at = now
            entry.dispatch_deadline_at = now + timedelta(seconds=self._dispatch_deadline)
            entry.lease_expires_at = now + self._lease_ttl

            action_type = entry.action_type
            awb = ndr_event.awb
            idempotency_key = entry.idempotency_key
            raw_json = self._crypto.decrypt_text(
                entry.payload_enc, associated_data=f"outbox:{idempotency_key}"
            )
            payload = json.loads(raw_json)
            session.commit()  # Release ALL DB locks before outbound HTTP!

            # --- Outbound HTTP (bounded genuine overall wall-clock deadline) ---
            outcome: Literal[
                "succeeded",
                "rate_limited",
                "client_error",
                "uncertain_or_server_error",
                "pincode_error",
            ]
            http_status: int | None = None
            retry_after: float | None = None
            error_text = ""

            try:
                await asyncio.wait_for(
                    self._dispatch_to_tms(action_type, awb, idempotency_key, payload),
                    timeout=self._dispatch_deadline,
                )
                outcome = "succeeded"
            except asyncio.TimeoutError:
                outcome = "uncertain_or_server_error"
                error_text = "dispatch_deadline_exceeded"
            except PincodeValidationError as exc:
                outcome = "pincode_error"
                error_text = f"pincode_{exc.reason}"
            except TMSRateLimitError as exc:
                outcome = "rate_limited"
                http_status = 429
                retry_after = exc.retry_after
                error_text = str(exc)
            except TMSClientError as exc:
                outcome = "client_error"
                http_status = exc.status_code
                error_text = str(exc)
            except (TMSServerError, TMSError) as exc:
                outcome = "uncertain_or_server_error"
                http_status = exc.status_code
                error_text = str(exc)

            # --- TX 3: Fenced finalize ---
            final = self.finalize_dispatch_result(
                session,
                outbox_id=cand_outbox_id,
                conversation_id=cand_convo_id,
                lease_token=lease_token,
                dispatch_attempt_id=dispatch_attempt_id,
                outcome=outcome,
                http_status=http_status,
                retry_after=retry_after,
                error_text=error_text,
            )
            if final in ("succeeded", "late_confirmed_succeeded"):
                summary.succeeded += 1
            elif final == "retried":
                summary.retried += 1
            elif final == "uncertain_dispatch":
                summary.uncertain += 1
            elif final == "needs_ops":
                summary.needs_ops += 1

        return summary

    async def reconcile_uncertain_row(
        self,
        session: Session,
        *,
        outbox_id: uuid.UUID,
        conversation_id: uuid.UUID,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Read-only causal reconciliation for a single uncertain_dispatch row."""
        current = now or datetime.now(timezone.utc)

        # Phase 1: locked read of metadata -> release DB lock before GET
        convo = lock_conversation(session, conversation_id)
        if convo is None:
            session.rollback()
            return {"status": "missing_conversation"}
        entry = _lock_outbox_row(session, outbox_id)
        if entry is None or entry.status != "uncertain_dispatch":
            status_val = entry.status if entry else "missing_outbox"
            session.rollback()
            return {"status": status_val, "reconciled": False}
        ndr_event = session.get(NdrEvent, entry.ndr_event_id)
        if ndr_event is None:
            session.rollback()
            return {"status": "missing_ndr", "reconciled": False}

        awb = ndr_event.awb
        action_type = entry.action_type
        dispatch_started_at = entry.dispatch_started_at
        dispatch_attempt_id = entry.dispatch_attempt_id
        payload = json.loads(
            self._crypto.decrypt_text(
                entry.payload_enc, associated_data=f"outbox:{entry.idempotency_key}"
            )
        )
        session.commit()

        # Phase 2: Read-only GET /v1/shipments/{awb} bounded by deadline (zero side effects)
        shipment_resp: dict[str, Any] | None = None
        get_error: str | None = None
        try:
            shipment_resp = await asyncio.wait_for(
                self._tms_client.get_shipment(awb),
                timeout=self._dispatch_deadline,
            )
        except (asyncio.TimeoutError, TMSError) as exc:
            get_error = type(exc).__name__

        # Phase 3: Re-lock (conversations -> outbox) and apply causal result
        current = datetime.now(timezone.utc)
        convo = lock_conversation(session, conversation_id)
        entry = _lock_outbox_row(session, outbox_id)
        if (
            convo is None
            or entry is None
            or entry.status != "uncertain_dispatch"
            or entry.dispatch_attempt_id != dispatch_attempt_id
        ):
            session.rollback()
            return {"status": entry.status if entry else "missing", "reconciled": False}
        ndr_event = session.get(NdrEvent, entry.ndr_event_id)

        entry.reconcile_attempts += 1
        entry.last_reconciled_at = current

        if shipment_resp is not None and ndr_event is not None:
            matched, reason = has_causal_reconciliation_evidence(
                action_type=action_type,
                payload=payload,
                shipment_response=shipment_resp,
                dispatch_started_at=dispatch_started_at,
            )
            if matched:
                self._finalize_succeeded(
                    session,
                    entry,
                    ndr_event,
                    convo,
                    current,
                    event_type="writeback_reconciled_succeeded",
                )
                session.commit()
                return {
                    "status": "succeeded",
                    "reconciled": True,
                    "evidence": reason,
                }
        else:
            reason = f"get_shipment_failed:{get_error}"

        delay = _reconcile_backoff_seconds(entry.reconcile_attempts)
        entry.next_reconcile_at = current + timedelta(seconds=delay)
        _record_audit(
            session,
            convo.id,
            "writeback_reconcile_inconclusive",
            {
                "outbox_id": str(entry.id),
                "action_type": entry.action_type,
                "reason": reason,
                "reconcile_attempts": entry.reconcile_attempts,
            },
        )
        session.commit()
        return {"status": "uncertain_dispatch", "reconciled": False, "evidence": reason}

    async def reconcile_uncertain(
        self,
        session: Session,
        *,
        limit: int = 10,
        now: datetime | None = None,
        stop_event: asyncio.Event | None = None,
    ) -> int:
        """Sweep due uncertain_dispatch rows using unlocked discovery + ordered locking."""
        current = now or datetime.now(timezone.utc)
        candidates = session.execute(
            select(TmsWritebackOutbox.id, TmsWritebackOutbox.conversation_id)
            .where(
                TmsWritebackOutbox.status == "uncertain_dispatch",
                or_(
                    TmsWritebackOutbox.next_reconcile_at.is_(None),
                    TmsWritebackOutbox.next_reconcile_at <= current,
                ),
            )
            .order_by(TmsWritebackOutbox.created_at.asc())
            .limit(limit)
        ).all()

        reconciled = 0
        for outbox_id, convo_id in candidates:
            if stop_event is not None and stop_event.is_set():
                break
            res = await self.reconcile_uncertain_row(
                session, outbox_id=outbox_id, conversation_id=convo_id, now=current
            )
            if res.get("reconciled"):
                reconciled += 1
        return reconciled
