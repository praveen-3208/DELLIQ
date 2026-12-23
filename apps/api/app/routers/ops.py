"""Ops Command Center read & human-control API endpoints (RBAC-hardened in Increment 5C.2).

Security invariants:
- NEVER exposes raw phone numbers, street addresses, API keys, encryption keys,
  operator bearer tokens, or SHA-256 token digests.
- EVERY `/api/ops/*` endpoint requires fail-closed Bearer authentication & RBAC
  (HTTPS outside loopback dev/test). Operator identity is derived STRICTLY from
  verified backend credentials — caller-supplied `agent_id` is forbidden (HTTP 422).
- Immutable `audit_events` metadata stores structured fields ONLY — NEVER raw
  `operator_note` free text.
- Global lock order everywhere: `conversations` first -> `tms_writeback_outbox`
  second (`ORDER BY id ASC`).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import __version__
from app.auth.operator_auth import (
    AuthenticatedOperator,
    parse_operator_credentials,
    require_ops_agent,
    require_ops_lead,
    require_ops_reader,
    require_uncertain_resolver,
)
from app.config import get_settings
from app.db.locking import VersionConflictError, bump_version, lock_conversation
from app.db.models import (
    AuditEvent,
    Conversation,
    CostLedgerEntry,
    Message,
    NdrEvent,
    OptOutRegistry,
    TmsWritebackOutbox,
)
from app.db.session import check_database_connection, get_db
from app.pii.crypto import PIICryptoError, PIICryptoService
from app.pii.redactor import contains_raw_pii, redact_for_llm
from app.tms.client import TMSClient
from app.tms.outbox import OutboxWorker, resume_paused_outbox_rows
from app.tms.rate_limiter import PriorityRateLimiter

router = APIRouter(prefix="/api/ops", tags=["ops-command-center"])

_RESCUED_ACTIONS = ("reattempt", "address_update", "prepaid")
_REPO_ROOT = Path(__file__).resolve().parents[4]
_DEFAULT_EVAL_REPORT_PATH = _REPO_ROOT / "evals" / "reports" / "latest.json"

_BLOCKING_OUTBOX_STATUSES = ("processing", "dispatching", "uncertain_dispatch")
_SAFE_RESUMABLE_STATES = frozenset(
    {
        "pending_outreach",
        "awaiting_reply",
        "awaiting_confirmation",
        "awaiting_pincode_correction",
        "reminded",
        "writeback_queued",
        "escalated_tms_error",
    }
)

ResolutionType = Literal["mark_applied", "mark_not_applied_cancel"]
ReasonCodeType = Literal[
    "tms_timeline_confirmed",
    "courier_app_confirmed",
    "tms_not_found_after_wait",
    "brand_ops_confirmed",
    "other_verified",
]

_ALLOWED_REASON_CODES: dict[str, frozenset[str]] = {
    "mark_applied": frozenset(
        {
            "tms_timeline_confirmed",
            "courier_app_confirmed",
            "brand_ops_confirmed",
            "other_verified",
        }
    ),
    "mark_not_applied_cancel": frozenset(
        {
            "tms_not_found_after_wait",
            "brand_ops_confirmed",
            "other_verified",
        }
    ),
}


class HumanReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    expected_version: int | None = Field(default=None, ge=1)


class TakeoverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int | None = Field(default=None, ge=1)


class ReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int | None = Field(default=None, ge=1)
    resume_paused_outbox: bool = False


class OutboxActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResolveUncertainRequest(BaseModel):
    """Strict schema for RBAC-protected resolve-uncertain endpoint.

    `agent_id` is intentionally forbidden: identity is derived strictly from
    authenticated backend credentials.
    """

    model_config = ConfigDict(extra="forbid")

    resolution: ResolutionType
    reason_code: ReasonCodeType
    operator_note: str | None = Field(default=None, max_length=160)
    operator_verified_in_tms: bool
    confirm_risk_acknowledged: bool

    @model_validator(mode="after")
    def _validate_consistency_and_confirmations(self) -> ResolveUncertainRequest:
        allowed = _ALLOWED_REASON_CODES[self.resolution]
        if self.reason_code not in allowed:
            raise ValueError(
                f"reason_code '{self.reason_code}' is not allowed for resolution '{self.resolution}'."
            )
        if self.operator_verified_in_tms is not True:
            raise ValueError("operator_verified_in_tms must be true.")
        if self.confirm_risk_acknowledged is not True:
            raise ValueError("confirm_risk_acknowledged must be true.")
        if self.operator_note is not None:
            trimmed = self.operator_note.strip()
            if trimmed:
                redacted = redact_for_llm(trimmed)
                if contains_raw_pii(trimmed) or redacted.had_pii:
                    raise ValueError(
                        "operator_note appears to contain sensitive information; "
                        "remove personal details and retry."
                    )
                self.operator_note = trimmed
            else:
                self.operator_note = None
        return self


def _parse_uuid_or_404(raw_id: str, label: str = "Conversation") -> uuid.UUID:
    try:
        return uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"{label} not found."
        ) from exc


def _get_conversation_or_404(db: Session, conversation_id: str) -> Conversation:
    convo_uuid = _parse_uuid_or_404(conversation_id, "Conversation")
    convo = db.get(Conversation, convo_uuid)
    if convo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found."
        )
    return convo


def _lock_conversation_or_error(
    db: Session, conversation_id: str, *, expected_version: int | None = None
) -> Conversation:
    convo_uuid = _parse_uuid_or_404(conversation_id, "Conversation")
    try:
        convo = lock_conversation(db, convo_uuid, expected_version=expected_version)
    except VersionConflictError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    if convo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found."
        )
    return convo


def _check_blocking_outbox_or_409(db: Session, conversation_id: uuid.UUID) -> None:
    """Block takeover if any non-opt-out write is processing, dispatching, or uncertain.

    CALLER MUST ALREADY HOLD `lock_conversation(db, conversation_id)`.
    Locks outbox rows strictly in `ORDER BY id ASC`.
    """
    stmt = (
        select(TmsWritebackOutbox)
        .where(
            TmsWritebackOutbox.conversation_id == conversation_id,
            TmsWritebackOutbox.action_type != "opt-out",
            TmsWritebackOutbox.status.in_(_BLOCKING_OUTBOX_STATUSES),
        )
        .order_by(TmsWritebackOutbox.id.asc())
    )
    if db.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()

    blocking = list(db.execute(stmt).scalars().all())
    if not blocking:
        return

    statuses = {b.status for b in blocking}
    if "uncertain_dispatch" in statuses:
        detail = (
            "Cannot take over: a previous TMS write has an uncertain external outcome "
            "and may still complete on TMS. Reconcile or explicitly resolve it first."
        )
    elif "dispatching" in statuses:
        detail = (
            "Cannot take over: a TMS write is currently in flight. "
            "Please retry after it completes."
        )
    else:
        detail = (
            "Cannot take over: a TMS write is currently queued for dispatch. "
            "Please retry shortly."
        )
    db.rollback()
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _primary_item_name(ndr: NdrEvent) -> str:
    if isinstance(ndr.items, list) and ndr.items:
        first = ndr.items[0]
        if isinstance(first, dict) and first.get("name"):
            return str(first["name"])
    return "Order item"


def _compute_cost_metrics(db: Session) -> dict[str, Any]:
    settings = get_settings()
    total_cost_raw = db.execute(
        select(func.coalesce(func.sum(CostLedgerEntry.total_cost_inr), 0))
    ).scalar_one()
    total_cost = Decimal(str(total_cost_raw))

    rescued_count = (
        db.execute(
            select(func.count(Conversation.id)).where(
                Conversation.outcome_action.in_(_RESCUED_ACTIONS)
            )
        ).scalar_one()
        or 0
    )

    target = Decimal(str(settings.cost_alert_threshold_inr))
    cost_per_rescued = (
        (total_cost / rescued_count) if rescued_count > 0 else Decimal("0")
    )
    remaining_budget = target - cost_per_rescued

    by_category_rows = db.execute(
        select(
            CostLedgerEntry.category,
            func.coalesce(func.sum(CostLedgerEntry.units), 0),
            func.coalesce(func.sum(CostLedgerEntry.total_cost_inr), 0),
        ).group_by(CostLedgerEntry.category)
    ).all()

    return {
        "total_estimated_cost_inr": float(round(total_cost, 4)),
        "rescued_shipments": int(rescued_count),
        "cost_per_rescued_inr": float(round(cost_per_rescued, 4)),
        "cost_target_inr": float(round(target, 2)),
        "remaining_budget_per_rescue_inr": float(round(remaining_budget, 4)),
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model,
        "is_mock_provider": settings.llm_provider == "mock",
        "by_category": [
            {
                "category": row[0],
                "units": int(row[1]),
                "total_cost_inr": float(round(Decimal(str(row[2])), 4)),
            }
            for row in by_category_rows
        ],
    }


@router.get("/me")
def get_current_operator(
    operator: AuthenticatedOperator = Depends(require_ops_reader),
) -> dict[str, str]:
    """Return authenticated operator identity and role derived from credentials."""
    return {
        "operator_id": operator.operator_id,
        "role": operator.role,
    }


@router.get("/overview")
def get_overview(
    _operator: AuthenticatedOperator = Depends(require_ops_reader),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return real database aggregates for the Rescue Control Tower dashboard."""
    total_ndrs = db.execute(select(func.count(NdrEvent.id))).scalar_one() or 0
    contacted = (
        db.execute(
            select(func.count(Conversation.id)).where(
                Conversation.first_contacted_at.is_not(None)
            )
        ).scalar_one()
        or 0
    )
    rescued = (
        db.execute(
            select(func.count(Conversation.id)).where(
                Conversation.outcome_action.in_(_RESCUED_ACTIONS)
            )
        ).scalar_one()
        or 0
    )
    pending = (
        db.execute(
            select(func.count(Conversation.id)).where(
                Conversation.state.in_(
                    (
                        "pending_outreach",
                        "awaiting_reply",
                        "awaiting_confirmation",
                        "awaiting_pincode_correction",
                        "reminded",
                        "writeback_queued",
                    )
                )
            )
        ).scalar_one()
        or 0
    )
    human_escalations = (
        db.execute(
            select(func.count(Conversation.id)).where(
                or_(
                    Conversation.control_mode == "human",
                    Conversation.state.like("escalated_%"),
                )
            )
        ).scalar_one()
        or 0
    )
    opted_out = (
        db.execute(
            select(func.count(Conversation.id)).where(Conversation.is_opted_out.is_(True))
        ).scalar_one()
        or 0
    )
    rto_count = (
        db.execute(
            select(func.count(Conversation.id)).where(
                Conversation.outcome_action == "rto"
            )
        ).scalar_one()
        or 0
    )

    rescue_pct = round((rescued / contacted) * 100, 2) if contacted > 0 else 0.0

    action_expr = func.coalesce(Conversation.outcome_action, Conversation.state)
    action_rows = db.execute(
        select(action_expr, func.count(Conversation.id)).group_by(action_expr)
    ).all()
    reason_rows = db.execute(
        select(NdrEvent.reason_code, func.count(NdrEvent.id)).group_by(
            NdrEvent.reason_code
        )
    ).all()
    lang_expr = func.coalesce(Conversation.detected_language, "unknown")
    lang_rows = db.execute(
        select(lang_expr, func.count(Conversation.id)).group_by(lang_expr)
    ).all()

    recent_audit = db.execute(
        select(AuditEvent, NdrEvent.awb)
        .outerjoin(Conversation, AuditEvent.conversation_id == Conversation.id)
        .outerjoin(NdrEvent, Conversation.ndr_event_id == NdrEvent.id)
        .order_by(AuditEvent.created_at.desc())
        .limit(12)
    ).all()

    cost = _compute_cost_metrics(db)

    return {
        "data_source": "database",
        "kpis": {
            "total_ndrs": int(total_ndrs),
            "customers_contacted": int(contacted),
            "shipments_rescued": int(rescued),
            "rescue_rate_pct": rescue_pct,
            "pending_conversations": int(pending),
            "human_escalations": int(human_escalations),
            "opted_out_count": int(opted_out),
            "rto_count": int(rto_count),
            "cost_per_rescued_inr": cost["cost_per_rescued_inr"],
            "cost_target_inr": cost["cost_target_inr"],
            "total_estimated_cost_inr": cost["total_estimated_cost_inr"],
            "llm_provider": cost["llm_provider"],
        },
        "action_breakdown": [
            {"name": str(r[0]), "count": int(r[1])} for r in action_rows
        ],
        "failure_categories": [
            {"name": str(r[0]), "count": int(r[1])} for r in reason_rows
        ],
        "language_breakdown": [
            {"name": str(r[0]), "count": int(r[1])} for r in lang_rows
        ],
        "recent_activity": [
            {
                "id": str(ev.id),
                "conversation_id": str(ev.conversation_id) if ev.conversation_id else None,
                "awb": awb,
                "actor_type": ev.actor_type,
                "event_type": ev.event_type,
                "metadata": ev.metadata_json or {},
                "created_at": ev.created_at.isoformat(),
            }
            for ev, awb in recent_audit
        ],
    }


@router.get("/shipments")
def list_shipments(
    _operator: AuthenticatedOperator = Depends(require_ops_reader),
    db: Session = Depends(get_db),
    q: str | None = Query(default=None),
    reason_code: str | None = Query(default=None),
    tms_status: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List NDR shipments with PII masked (no phone numbers or street addresses)."""
    stmt = (
        select(NdrEvent, Conversation)
        .outerjoin(Conversation, Conversation.ndr_event_id == NdrEvent.id)
        .order_by(NdrEvent.last_synced_at.desc())
    )
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                NdrEvent.awb.ilike(like),
                NdrEvent.ndr_id.ilike(like),
                NdrEvent.brand.ilike(like),
                NdrEvent.city.ilike(like),
                NdrEvent.customer_name.ilike(like),
            )
        )
    if reason_code:
        stmt = stmt.where(NdrEvent.reason_code == reason_code)
    if tms_status:
        stmt = stmt.where(NdrEvent.tms_status == tms_status)
    if brand:
        stmt = stmt.where(NdrEvent.brand == brand)

    total = (
        db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one() or 0
    )
    rows = db.execute(stmt.offset(offset).limit(limit)).all()

    items = [
        {
            "id": str(ndr.id),
            "ndr_id": ndr.ndr_id,
            "awb": ndr.awb,
            "brand": ndr.brand,
            "reason_code": ndr.reason_code,
            "courier_remark": ndr.courier_remark,
            "attempt_no": ndr.attempt_no,
            "attempted_at": ndr.attempted_at.isoformat(),
            "payment_mode": ndr.payment_mode,
            "cod_amount": ndr.cod_amount,
            "customer_name": ndr.customer_name,
            "preferred_language": ndr.preferred_language,
            "city": ndr.city,
            "pincode": ndr.pincode,
            "item_name": _primary_item_name(ndr),
            "tms_status": ndr.tms_status,
            "ingest_source": ndr.ingest_source,
            "conversation_id": str(convo.id) if convo else None,
            "conversation_state": convo.state if convo else None,
            "control_mode": convo.control_mode if convo else None,
            "takeover_source": convo.takeover_source if convo else None,
            "outcome_action": convo.outcome_action if convo else None,
            "detected_language": convo.detected_language if convo else None,
            "is_opted_out": convo.is_opted_out if convo else False,
            "reminder_count": convo.reminder_count if convo else 0,
        }
        for ndr, convo in rows
    ]
    return {"total": int(total), "limit": limit, "offset": offset, "items": items}


@router.get("/conversations")
def list_conversations(
    _operator: AuthenticatedOperator = Depends(require_ops_reader),
    db: Session = Depends(get_db),
    q: str | None = Query(default=None),
    filter_by: str = Query(default="all", alias="filter"),
    reason_code: str | None = Query(default=None),
    language: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict[str, Any]:
    """List conversations for the Unified Multilingual Inbox (PII-free)."""
    stmt = (
        select(Conversation, NdrEvent)
        .join(NdrEvent, Conversation.ndr_event_id == NdrEvent.id)
        .order_by(Conversation.updated_at.desc())
    )
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                NdrEvent.awb.ilike(like),
                NdrEvent.brand.ilike(like),
                NdrEvent.customer_name.ilike(like),
                NdrEvent.city.ilike(like),
            )
        )
    if reason_code:
        stmt = stmt.where(NdrEvent.reason_code == reason_code)
    if language:
        stmt = stmt.where(Conversation.detected_language == language)

    if filter_by == "needs_human":
        stmt = stmt.where(
            or_(
                Conversation.control_mode == "human",
                Conversation.state.like("escalated_%"),
            )
        )
    elif filter_by == "active":
        stmt = stmt.where(
            Conversation.control_mode == "ai",
            Conversation.state.in_(
                (
                    "pending_outreach",
                    "awaiting_reply",
                    "awaiting_confirmation",
                    "awaiting_pincode_correction",
                    "reminded",
                    "writeback_queued",
                )
            ),
        )
    elif filter_by == "opted_out":
        stmt = stmt.where(Conversation.is_opted_out.is_(True))
    elif filter_by == "resolved":
        stmt = stmt.where(Conversation.state == "resolved")
    elif filter_by == "no_reply":
        stmt = stmt.where(Conversation.outcome_action == "no_reply")
    elif filter_by == "abusive":
        stmt = stmt.where(Conversation.outcome_action == "close_politely")

    rows = db.execute(stmt.limit(limit)).all()
    items = []
    for convo, ndr in rows:
        last_msg = (
            db.execute(
                select(Message)
                .where(Message.conversation_id == convo.id)
                .order_by(Message.created_at.desc())
                .limit(1)
            ).scalar_one_or_none()
        )
        items.append(
            {
                "id": str(convo.id),
                "awb": ndr.awb,
                "ndr_id": ndr.ndr_id,
                "brand": ndr.brand,
                "item_name": _primary_item_name(ndr),
                "customer_name": ndr.customer_name,
                "city": ndr.city,
                "pincode": ndr.pincode,
                "cod_amount": ndr.cod_amount,
                "reason_code": ndr.reason_code,
                "state": convo.state,
                "control_mode": convo.control_mode,
                "assigned_agent_id": convo.assigned_agent_id,
                "takeover_source": convo.takeover_source,
                "detected_language": convo.detected_language or ndr.preferred_language or "en",
                "is_opted_out": convo.is_opted_out,
                "outcome_action": convo.outcome_action,
                "escalation_reason": convo.escalation_reason,
                "reminder_count": convo.reminder_count,
                "last_message": last_msg.body_utf8 if last_msg else None,
                "last_message_at": last_msg.created_at.isoformat() if last_msg else None,
                "updated_at": convo.updated_at.isoformat(),
            }
        )
    return {"total": len(items), "items": items}


@router.get("/conversations/{conversation_id}")
def get_conversation_detail(
    conversation_id: str,
    _operator: AuthenticatedOperator = Depends(require_ops_reader),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return full thread, shipment summary (no raw PII), outbox actions, and audit log."""
    convo = _get_conversation_or_404(db, conversation_id)
    ndr = db.get(NdrEvent, convo.ndr_event_id)
    if ndr is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Associated NDR not found."
        )

    messages = (
        db.execute(
            select(Message)
            .where(Message.conversation_id == convo.id)
            .order_by(Message.created_at.asc())
        )
        .scalars()
        .all()
    )
    outbox = (
        db.execute(
            select(TmsWritebackOutbox)
            .where(TmsWritebackOutbox.conversation_id == convo.id)
            .order_by(TmsWritebackOutbox.created_at.desc())
        )
        .scalars()
        .all()
    )
    audits = (
        db.execute(
            select(AuditEvent)
            .where(AuditEvent.conversation_id == convo.id)
            .order_by(AuditEvent.created_at.desc())
            .limit(30)
        )
        .scalars()
        .all()
    )
    total_cost_raw = db.execute(
        select(func.coalesce(func.sum(CostLedgerEntry.total_cost_inr), 0)).where(
            CostLedgerEntry.conversation_id == convo.id
        )
    ).scalar_one()

    has_in_flight = any(
        o.action_type != "opt-out" and o.status in _BLOCKING_OUTBOX_STATUSES
        for o in outbox
    )

    return {
        "conversation": {
            "id": str(convo.id),
            "state": convo.state,
            "control_mode": convo.control_mode,
            "assigned_agent_id": convo.assigned_agent_id,
            "pre_takeover_state": convo.pre_takeover_state,
            "takeover_source": convo.takeover_source,
            "version": convo.version,
            "detected_language": convo.detected_language,
            "is_opted_out": convo.is_opted_out,
            "reminder_count": convo.reminder_count,
            "outcome_action": convo.outcome_action,
            "escalation_reason": convo.escalation_reason,
            "has_in_flight_write": has_in_flight,
            "first_contacted_at": convo.first_contacted_at.isoformat()
            if convo.first_contacted_at
            else None,
            "reminded_at": convo.reminded_at.isoformat() if convo.reminded_at else None,
            "resolved_at": convo.resolved_at.isoformat() if convo.resolved_at else None,
            "updated_at": convo.updated_at.isoformat(),
            "estimated_cost_inr": float(round(Decimal(str(total_cost_raw)), 4)),
        },
        "shipment": {
            "ndr_id": ndr.ndr_id,
            "awb": ndr.awb,
            "brand": ndr.brand,
            "reason_code": ndr.reason_code,
            "courier_remark": ndr.courier_remark,
            "attempt_no": ndr.attempt_no,
            "attempted_at": ndr.attempted_at.isoformat(),
            "payment_mode": ndr.payment_mode,
            "cod_amount": ndr.cod_amount,
            "customer_name": ndr.customer_name,
            "preferred_language": ndr.preferred_language,
            "city": ndr.city,
            "pincode": ndr.pincode,
            "item_name": _primary_item_name(ndr),
            "tms_status": ndr.tms_status,
            "ingest_source": ndr.ingest_source,
        },
        "messages": [
            {
                "id": str(m.id),
                "direction": m.direction,
                "sender_type": m.sender_type,
                "text": m.body_utf8,
                "language": m.language,
                "is_reminder": m.is_reminder,
                "created_at": m.created_at.isoformat(),
            }
            for m in messages
        ],
        "outbox_actions": [
            {
                "id": str(o.id),
                "action_type": o.action_type,
                "idempotency_key": o.idempotency_key,
                "status": o.status,
                "attempts": o.attempts,
                "last_http_status": o.last_http_status,
                "last_error": o.last_error,
                "lease_expires_at": o.lease_expires_at.isoformat()
                if o.lease_expires_at
                else None,
                "dispatch_attempt_id": str(o.dispatch_attempt_id)
                if o.dispatch_attempt_id
                else None,
                "dispatch_started_at": o.dispatch_started_at.isoformat()
                if o.dispatch_started_at
                else None,
                "reconcile_attempts": o.reconcile_attempts,
                "completed_at": o.completed_at.isoformat() if o.completed_at else None,
                "created_at": o.created_at.isoformat(),
            }
            for o in outbox
        ],
        "audit_events": [
            {
                "id": str(a.id),
                "actor_type": a.actor_type,
                "actor_id": a.actor_id,
                "event_type": a.event_type,
                "metadata": a.metadata_json or {},
                "created_at": a.created_at.isoformat(),
            }
            for a in audits
        ],
    }


@router.post("/conversations/{conversation_id}/takeover")
def takeover_conversation(
    conversation_id: str,
    body: TakeoverRequest,
    operator: AuthenticatedOperator = Depends(require_ops_agent),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Atomically switch conversation to human control (blocks if non-opt-out write is in flight)."""
    convo = _lock_conversation_or_error(
        db, conversation_id, expected_version=body.expected_version
    )
    if convo.is_opted_out or convo.control_mode == "closed":
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot take over an opted-out or closed conversation.",
        )
    if convo.state == "resolved":
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot take over an already-resolved conversation.",
        )

    _check_blocking_outbox_or_409(db, convo.id)

    # Preserve original pre_takeover_state when transitioning AI -> HUMAN or claiming auto-escalation
    if convo.control_mode == "ai":
        convo.pre_takeover_state = convo.state
    convo.control_mode = "human"
    convo.state = "human_active"
    convo.assigned_agent_id = operator.operator_id
    convo.takeover_source = "manual"
    bump_version(convo)

    db.add(
        AuditEvent(
            conversation_id=convo.id,
            actor_type="human_agent",
            actor_id=operator.operator_id,
            event_type="human_takeover",
            metadata_json={
                "new_version": convo.version,
                "pre_takeover_state": convo.pre_takeover_state,
                "operator_role": operator.role,
            },
        )
    )
    db.commit()
    return {
        "conversation_id": str(convo.id),
        "control_mode": convo.control_mode,
        "state": convo.state,
        "assigned_agent_id": convo.assigned_agent_id,
        "takeover_source": convo.takeover_source,
        "pre_takeover_state": convo.pre_takeover_state,
        "version": convo.version,
    }


@router.post("/conversations/{conversation_id}/release")
def release_conversation(
    conversation_id: str,
    body: ReleaseRequest,
    operator: AuthenticatedOperator = Depends(require_ops_agent),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return human-controlled conversation to AI safely without destroying workflow state."""
    convo = _lock_conversation_or_error(
        db, conversation_id, expected_version=body.expected_version
    )
    if convo.is_opted_out or convo.control_mode == "closed":
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot release an opted-out or closed conversation back to AI.",
        )
    if convo.state == "resolved":
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot release an already-resolved conversation back to AI.",
        )

    restored_state = (
        convo.pre_takeover_state
        if convo.pre_takeover_state in _SAFE_RESUMABLE_STATES
        else ("reminded" if convo.reminder_count >= 1 else "awaiting_reply")
    )
    convo.control_mode = "ai"
    convo.state = restored_state
    convo.pre_takeover_state = None
    convo.assigned_agent_id = None
    convo.takeover_source = None
    bump_version(convo)

    resume_summary = {"resumed": 0, "cancelled": 0}
    if body.resume_paused_outbox:
        if operator.role not in {"ops_lead", "admin"}:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient role. ops_lead or admin is required to resume paused outbox entries.",
            )
        settings = get_settings()
        try:
            crypto = PIICryptoService(
                encryption_key_b64=settings.pii_encryption_key,
                hmac_key=settings.pii_hmac_key,
            )
        except PIICryptoError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
            ) from exc
        res = resume_paused_outbox_rows(
            db, crypto, conversation=convo, actor_id=operator.operator_id
        )
        resume_summary = {"resumed": res.resumed, "cancelled": res.cancelled}

    db.add(
        AuditEvent(
            conversation_id=convo.id,
            actor_type="human_agent",
            actor_id=operator.operator_id,
            event_type="released_to_ai",
            metadata_json={
                "new_version": convo.version,
                "restored_state": restored_state,
                "resume_paused_outbox": body.resume_paused_outbox,
                "operator_role": operator.role,
                **resume_summary,
            },
        )
    )
    db.commit()
    return {
        "conversation_id": str(convo.id),
        "control_mode": convo.control_mode,
        "state": convo.state,
        "assigned_agent_id": convo.assigned_agent_id,
        "version": convo.version,
        "outbox_resume": resume_summary,
    }


@router.post("/conversations/{conversation_id}/messages")
def send_human_message(
    conversation_id: str,
    body: HumanReplyRequest,
    operator: AuthenticatedOperator = Depends(require_ops_agent),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Send an outbound human ops reply (blocks opted-out, closed, and in-flight writes)."""
    convo = _lock_conversation_or_error(
        db, conversation_id, expected_version=body.expected_version
    )
    if convo.is_opted_out:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Customer has opted out (STOP). Outbound messaging is permanently blocked.",
        )
    if convo.control_mode == "closed":
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conversation is closed. Outbound messaging is blocked.",
        )

    clean_text = body.text.strip()
    if not clean_text:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Message text cannot be empty.",
        )

    if convo.control_mode != "human":
        if convo.state == "resolved":
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot take over an already-resolved conversation via reply.",
            )
        _check_blocking_outbox_or_409(db, convo.id)
        convo.pre_takeover_state = convo.state
        convo.control_mode = "human"
        convo.state = "human_active"
        convo.assigned_agent_id = operator.operator_id
        convo.takeover_source = "reply"
        bump_version(convo)

    msg = Message(
        conversation_id=convo.id,
        direction="outbound",
        sender_type="human_agent",
        body_utf8=clean_text,
        body_redacted=redact_for_llm(clean_text).redacted_text,
        language=convo.detected_language,
    )
    db.add(msg)
    db.add(
        AuditEvent(
            conversation_id=convo.id,
            actor_type="human_agent",
            actor_id=operator.operator_id,
            event_type="human_reply_sent",
            metadata_json={"control_mode": convo.control_mode, "operator_role": operator.role},
        )
    )
    db.commit()
    db.refresh(msg)
    return {
        "id": str(msg.id),
        "conversation_id": str(convo.id),
        "control_mode": convo.control_mode,
        "version": convo.version,
        "direction": msg.direction,
        "sender_type": msg.sender_type,
        "text": msg.body_utf8,
        "created_at": msg.created_at.isoformat(),
    }


@router.post("/conversations/{conversation_id}/outbox/{outbox_id}/resume")
def resume_single_paused_outbox(
    conversation_id: str,
    outbox_id: str,
    _body: OutboxActionRequest = OutboxActionRequest(),
    operator: AuthenticatedOperator = Depends(require_ops_lead),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Explicitly resume or cancel-if-superseded a single paused_human outbox entry (ops_lead/admin)."""
    convo = _lock_conversation_or_error(db, conversation_id)
    oid = _parse_uuid_or_404(outbox_id, "Outbox entry")
    settings = get_settings()
    try:
        crypto = PIICryptoService(
            encryption_key_b64=settings.pii_encryption_key,
            hmac_key=settings.pii_hmac_key,
        )
    except PIICryptoError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    summary = resume_paused_outbox_rows(
        db, crypto, conversation=convo, only_outbox_id=oid, actor_id=operator.operator_id
    )
    db.commit()
    return {"outbox_id": outbox_id, "resumed": summary.resumed, "cancelled": summary.cancelled}


@router.post("/conversations/{conversation_id}/outbox/{outbox_id}/cancel")
def cancel_outbox_entry(
    conversation_id: str,
    outbox_id: str,
    _body: OutboxActionRequest = OutboxActionRequest(),
    operator: AuthenticatedOperator = Depends(require_ops_lead),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Cancel a cancellable outbox entry (ops_lead/admin; never cancels processing/dispatching/succeeded)."""
    convo = _lock_conversation_or_error(db, conversation_id)
    oid = _parse_uuid_or_404(outbox_id, "Outbox entry")

    stmt = (
        select(TmsWritebackOutbox)
        .where(
            TmsWritebackOutbox.id == oid,
            TmsWritebackOutbox.conversation_id == convo.id,
        )
    )
    if db.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    row = db.execute(stmt).scalar_one_or_none()
    if row is None:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Outbox entry not found.")

    if row.status not in ("paused_human", "pending", "failed_retryable"):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel outbox entry in status '{row.status}'.",
        )

    row.status = "cancelled"
    row.last_error = "cancelled_by_operator"
    db.add(
        AuditEvent(
            conversation_id=convo.id,
            actor_type="human_agent",
            actor_id=operator.operator_id,
            event_type="writeback_cancelled_by_operator",
            metadata_json={
                "outbox_id": str(row.id),
                "action_type": row.action_type,
                "operator_role": operator.role,
            },
        )
    )
    db.commit()
    return {"outbox_id": str(row.id), "status": row.status}


@router.post("/conversations/{conversation_id}/outbox/{outbox_id}/reconcile")
async def reconcile_outbox_entry(
    conversation_id: str,
    outbox_id: str,
    _operator: AuthenticatedOperator = Depends(require_ops_agent),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Trigger one immediate read-only causal GET /v1/shipments/{awb} reconciliation check."""
    convo_uuid = _parse_uuid_or_404(conversation_id, "Conversation")
    oid = _parse_uuid_or_404(outbox_id, "Outbox entry")
    settings = get_settings()
    if not settings.tms_api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS_API_KEY is not configured.",
        )
    try:
        crypto = PIICryptoService(
            encryption_key_b64=settings.pii_encryption_key,
            hmac_key=settings.pii_hmac_key,
        )
    except PIICryptoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    async with TMSClient(
        base_url=settings.tms_base_url,
        api_key=settings.tms_api_key,
        rate_limiter=PriorityRateLimiter(settings.tms_max_requests_per_minute),
        max_retries=0,
    ) as tms_client:
        worker = OutboxWorker(
            tms_client,
            crypto,
            dispatch_deadline_seconds=settings.outbox_dispatch_deadline_seconds,
            lease_ttl_seconds=settings.outbox_lease_ttl_seconds,
        )
        return await worker.reconcile_uncertain_row(
            db, outbox_id=oid, conversation_id=convo_uuid
        )


@router.post("/conversations/{conversation_id}/outbox/{outbox_id}/resolve-uncertain")
def resolve_uncertain_outbox_entry(
    conversation_id: str,
    outbox_id: str,
    body: ResolveUncertainRequest,
    operator: AuthenticatedOperator = Depends(require_uncertain_resolver),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """RBAC-protected (ops_lead/admin, HTTPS outside loopback) uncertain write resolution.

    - Operator identity is derived strictly from verified Bearer credentials.
    - Raw `operator_note` is NEVER persisted in immutable `audit_events.metadata`.
    """
    convo = _lock_conversation_or_error(db, conversation_id)
    oid = _parse_uuid_or_404(outbox_id, "Outbox entry")

    stmt = select(TmsWritebackOutbox).where(
        TmsWritebackOutbox.id == oid,
        TmsWritebackOutbox.conversation_id == convo.id,
    )
    if db.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    row = db.execute(stmt).scalar_one_or_none()
    if row is None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Outbox entry not found."
        )
    if row.status != "uncertain_dispatch":
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Outbox entry is in status '{row.status}', not 'uncertain_dispatch'.",
        )

    now = datetime.now(timezone.utc)
    if body.resolution == "mark_applied":
        row.status = "succeeded"
        row.completed_at = now
        row.last_error = None
        row.next_reconcile_at = None
        convo.outcome_action = {
            "reattempt": "reattempt",
            "address": "address_update",
            "payment-mode": "prepaid",
            "rto": "rto",
            "opt-out": "opt_out",
        }.get(row.action_type, row.action_type)
        convo.resolved_at = now
        if convo.control_mode == "ai":
            convo.state = "resolved"
        bump_version(convo)
    else:
        row.status = "cancelled"
        row.last_error = f"operator_cancelled:{body.reason_code}"
        row.next_reconcile_at = None
        bump_version(convo)

    # Immutable audit event: strictly structured fields, ZERO raw operator_note
    db.add(
        AuditEvent(
            conversation_id=convo.id,
            actor_type="human_agent",
            actor_id=operator.operator_id,
            event_type="writeback_uncertain_operator_resolved",
            metadata_json={
                "outbox_id": str(row.id),
                "action_type": row.action_type,
                "dispatch_attempt_id": str(row.dispatch_attempt_id)
                if row.dispatch_attempt_id
                else None,
                "resolution": body.resolution,
                "reason_code": body.reason_code,
                "operator_role": operator.role,
                "auth_method": operator.auth_method,
                "operator_verified_in_tms": True,
                "confirm_risk_acknowledged": True,
                "has_operator_note": body.operator_note is not None,
                "resolved_at": now.isoformat(),
            },
        )
    )
    db.commit()
    return {
        "outbox_id": str(row.id),
        "status": row.status,
        "resolution": body.resolution,
        "reason_code": body.reason_code,
        "resolved_by": operator.operator_id,
        "operator_role": operator.role,
        "resolved_at": now.isoformat(),
    }


@router.get("/evaluations/latest")
def get_latest_evaluation_report(
    _operator: AuthenticatedOperator = Depends(require_ops_reader),
) -> dict[str, Any]:
    """Return the actual generated report from evals/reports/latest.json."""
    if not _DEFAULT_EVAL_REPORT_PATH.exists():
        return {"available": False, "report": None}
    try:
        report = json.loads(_DEFAULT_EVAL_REPORT_PATH.read_text(encoding="utf-8"))
        return {"available": True, "report": report}
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to parse evaluation report.",
        ) from exc


@router.get("/cost")
def get_cost_monitor(
    _operator: AuthenticatedOperator = Depends(require_ops_reader),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return real cost_ledger unit economics versus the INR 10 target."""
    return _compute_cost_metrics(db)


@router.get("/system")
def get_system_status(
    _operator: AuthenticatedOperator = Depends(require_ops_lead),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return safe system health, outbox counts, and configuration booleans (no secrets)."""
    settings = get_settings()
    db_ok, db_err = check_database_connection()

    outbox_rows = db.execute(
        select(TmsWritebackOutbox.status, func.count(TmsWritebackOutbox.id)).group_by(
            TmsWritebackOutbox.status
        )
    ).all()
    outbox_counts = {str(r[0]): int(r[1]) for r in outbox_rows}
    opt_out_count = db.execute(select(func.count(OptOutRegistry.phone_hash))).scalar_one() or 0

    try:
        auth_configured = len(parse_operator_credentials(settings.ops_operator_credentials_json)) > 0
    except ValueError:
        auth_configured = False

    return {
        "service": settings.app_name,
        "version": __version__,
        "environment": settings.app_env,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "database": {"connected": db_ok, "error": db_err},
        "llm": {
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "api_key_configured": bool(settings.llm_api_key),
        },
        "tms": {
            "base_url": settings.tms_base_url,
            "max_requests_per_minute": settings.tms_max_requests_per_minute,
            "api_key_configured": bool(settings.tms_api_key),
            "webhook_secret_configured": bool(settings.tms_webhook_secret),
        },
        "security": {
            "pii_encryption_configured": bool(settings.pii_encryption_key),
            "pii_hmac_configured": bool(settings.pii_hmac_key),
            "operator_auth_configured": auth_configured,
        },
        "policies": {
            "timezone": settings.timezone,
            "reminder_delay_minutes": settings.reminder_delay_minutes,
            "handoff_delay_minutes": settings.handoff_delay_minutes,
            "max_reminders": settings.max_reminders,
            "cost_alert_threshold_inr": settings.cost_alert_threshold_inr,
            "outbox_dispatch_deadline_seconds": settings.outbox_dispatch_deadline_seconds,
            "outbox_lease_ttl_seconds": settings.outbox_lease_ttl_seconds,
        },
        "outbox_counts": outbox_counts,
        "opt_out_registry_count": int(opt_out_count),
    }
