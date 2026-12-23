"""Conversation orchestrator combining deterministic policies + pluggable LLM.

Critical safety invariants:
1. The LLM NEVER directly executes or authorizes any TMS write.
2. Pre-LLM PII redaction runs on every inbound customer turn before calling LLMProvider.
3. Opt-out (`STOP`) and human takeover (`control_mode == 'human'`) block AI replies
   and automated writes atomically.
4. Every TMS write (except immediate legal opt-out) requires an explicit customer
   confirmation turn after deterministic validation (IST non-Sunday date + slot,
   or 6-digit serviceable pincode).
5. All TMS writes go strictly through Increment 2's transactional outbox with
   deterministic `Idempotency-Key`s.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent import templates
from app.db.locking import (
    OwnershipBlockedError,
    VersionConflictError,
    bump_version,
    lock_conversation,
)
from app.db.models import (
    AuditEvent,
    Conversation,
    CostLedgerEntry,
    Message,
    NdrEvent,
    OptOutRegistry,
)
from app.llm.base import LLMProvider, LLMProviderError, LLMRequest
from app.pii.crypto import PIICryptoService
from app.pii.redactor import redact_for_llm
from app.policy.address_parser import looks_like_address_message, parse_address_components
from app.policy.rules import (
    IST,
    SupportedLanguage,
    detect_language,
    extract_day_offset,
    extract_slot,
    is_abusive,
    is_confirm_no,
    is_confirm_yes,
    is_discount_or_refund_request,
    is_human_request,
    is_off_topic,
    is_opt_out,
    is_out_of_range_date_request,
    is_prepaid_request,
    is_rto_request,
    next_valid_reattempt_dates,
    now_ist,
    validate_reattempt_date,
    validate_slot,
    violates_no_promise,
)
from app.tms.outbox import enqueue_writeback
from app.tms.pincode import PincodeValidator, is_valid_pincode_format

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class TurnResult:
    """Structured outcome returned after opening or handling a customer turn."""

    messages: list[str] = field(default_factory=list)
    action_taken: str = "none"
    detected_language: SupportedLanguage = "en"
    rejected_pincode: str | None = None
    enqueued_outbox_id: str | None = None
    suppressed: bool = False
    cost_inr: Decimal = Decimal("0")


_MAX_LLM_DRAFT_CHARS = 600
_QUANT_UNIT = Decimal("0.000001")
_QUANT_TOTAL = Decimal("0.0001")

# Conservative check against unverified LLM claims that a TMS write succeeded
# (EN passive+active, Hinglish, Hindi Devanagari, Tamil). Avoids flagging future
# intent or legitimate questions.
_UNVERIFIED_COMPLETION_PATTERNS = (
    # English passive & active voice
    re.compile(
        r"(?i)\b(?:"
        r"(?:re-?delivery|re-?attempt|delivery|pickup)\s+(?:has\s+been|is|was)\s+"
        r"(?:scheduled|confirmed|booked|updated|arranged|rescheduled)|"
        r"address\s+(?:has\s+been|is|was)\s+(?:updated|changed|saved|confirmed)|"
        r"(?:order|shipment|parcel)\s+(?:has\s+been|is|was)\s+"
        r"(?:cancelled|canceled|returned|switched)|"
        r"(?:payment\s+mode|cod)\s+(?:has\s+been|is|was)\s+"
        r"(?:switched|changed|updated|converted)|"
        r"payment\s+link\s+(?:has\s+been|is|was)\s+sent|"
        r"rto\s+(?:has\s+been|is|was)\s+"
        r"(?:submitted|initiated|processed|confirmed|cancelled|canceled)"
        r")\b"
    ),
    re.compile(
        r"(?i)\b(?:i|we)(?:'ve|\s+have)?\s+"
        r"(?:scheduled|confirmed|booked|updated|changed|saved|rescheduled|"
        r"cancelled|canceled|submitted|initiated|processed|converted|switched|sent)\s+"
        r"(?:your\s+|the\s+)?"
        r"(?:re-?delivery|re-?attempt|delivery|address|payment\s+mode|"
        r"payment\s+link|order|shipment|parcel|rto)\b"
    ),
    # Hinglish completed-action claims
    re.compile(
        r"(?i)\b(?:re-?delivery|re-?attempt|delivery|address|pata|order|rto|"
        r"payment(?:\s+mode|\s+link)?|cod)\b[^.?!\n]{0,40}\b"
        r"(?:confirm|schedule|update|change|cancel|return|submit|convert|"
        r"switch|book|send|bhej|initiate)\s+"
        r"(?:ho\s+gay[aei]|kar\s+diy[aei]|ho\s+chuk[aei]|diya\s+hai|gaya\s+hai|gai\s+hai)\b"
    ),
    re.compile(
        r"(?i)\b(?:maine|humne)\b[^.?!\n]{0,40}\b"
        r"(?:re-?delivery|re-?attempt|delivery|address|pata|order|rto|"
        r"payment(?:\s+mode|\s+link)?|cod)\b[^.?!\n]{0,40}\b"
        r"(?:kar\s+diy[aei]|bhej\s+diy[aei]|confirm|schedule|update|cancel|submit)\b"
    ),
    # Hindi (Devanagari) completed-action claims (stops before '?' to allow questions)
    re.compile(
        r"(?:डिलीवरी|पता|ऑर्डर|आरटीओ|RTO|पेमेंट|भुगतान)"
        r"[^\n।?!]{0,40}"
        r"(?:शेड्यूल|कन्फर्म|पुष्टि|अपडेट|बदल|रद्द|सबमिट|दर्ज|भेज|परिवर्तित)"
        r"\s*(?:हो\s*गया|हो\s*गई|हो\s*गये|कर\s*दिया|कर\s*दी|हो\s*चुका|हो\s*चुकी|दिया\s*गया|दी\s*गई)"
    ),
    # Tamil completed-action claims
    re.compile(
        r"(?:டெலிவரி|முகவரி|ஆர்டர்|RTO|ஆர்டிஓ|கட்டணம்|கட்டண\s*முறை)"
        r"[^\n?!.]{0,40}"
        r"(?:உறுதிப்படுத்தப்பட்டது|உறுதி\s*செய்யப்பட்டது|புதுப்பிக்கப்பட்டது|"
        r"மாற்றப்பட்டது|ரத்து\s*செய்யப்பட்டது|சமர்ப்பிக்கப்பட்டது|"
        r"திட்டமிடப்பட்டது|அனுப்பப்பட்டது|முடிக்கப்பட்டது|துவங்கப்பட்டது)"
    ),
)


def _claims_unverified_tms_completion(text: str) -> bool:
    sample = text or ""
    return any(pattern.search(sample) for pattern in _UNVERIFIED_COMPLETION_PATTERNS)


def _unit_cost(total_cost: Decimal, units: int) -> Decimal:
    if units <= 0 or total_cost <= Decimal("0"):
        return Decimal("0")
    return (total_cost / Decimal(units)).quantize(_QUANT_UNIT, rounding=ROUND_HALF_UP)


def _primary_item_name(ndr_event: NdrEvent) -> str:
    if isinstance(ndr_event.items, list) and ndr_event.items:
        first = ndr_event.items[0]
        if isinstance(first, dict) and first.get("name"):
            return str(first["name"])
    return "order"


class ConversationOrchestrator:
    """Executes one deterministic, policy-guarded conversation turn."""

    def __init__(
        self,
        *,
        llm_provider: LLMProvider,
        crypto: PIICryptoService,
        pincode_validator: PincodeValidator | None = None,
        clock: Any | None = None,
        outbound_message_cost_inr: Decimal = Decimal("0"),
        llm_timeout_seconds: float = 25.0,
    ) -> None:
        self._llm = llm_provider
        self._crypto = crypto
        self._pincode_validator = pincode_validator
        self._clock = clock or now_ist
        self._outbound_msg_cost_inr = outbound_message_cost_inr
        self._llm_timeout_seconds = llm_timeout_seconds

    def _current_ist(self) -> datetime:
        dt = self._clock()
        if dt.tzinfo is None:
            return dt.replace(tzinfo=IST)
        return dt.astimezone(IST)

    def _safe_reply(self, text: str, lang: SupportedLanguage) -> str:
        """Output safety net: never allow unauthorized discount/refund promises."""
        if violates_no_promise(text):
            return templates.no_promise_reply(lang)
        return text

    def _sanitize_llm_draft(self, text: str, lang: SupportedLanguage) -> str:
        """Stricter guard applied ONLY to advisory LLM-generated drafts."""
        cleaned = (text or "").strip()
        if not cleaned or len(cleaned) > _MAX_LLM_DRAFT_CHARS:
            return templates.redirect_reply(lang)
        if violates_no_promise(cleaned):
            return templates.no_promise_reply(lang)
        if _claims_unverified_tms_completion(cleaned):
            return templates.redirect_reply(lang)
        return cleaned

    def _record_outbound(
        self,
        session: Session,
        conversation: Conversation,
        text: str,
        *,
        lang: SupportedLanguage,
        is_reminder: bool = False,
    ) -> Decimal:
        safe_text = self._safe_reply(text, lang)
        redacted = redact_for_llm(safe_text).redacted_text
        session.add(
            Message(
                conversation_id=conversation.id,
                direction="outbound",
                sender_type="ai",
                body_utf8=safe_text,
                body_redacted=redacted,
                language=lang,
                is_reminder=is_reminder,
            )
        )
        msg_cost = self._outbound_msg_cost_inr
        if msg_cost > Decimal("0"):
            session.add(
                CostLedgerEntry(
                    conversation_id=conversation.id,
                    category="message_outbound",
                    model_or_channel="channel",
                    units=1,
                    unit_cost_inr=msg_cost,
                    total_cost_inr=msg_cost,
                )
            )
        return msg_cost

    def _record_audit(
        self,
        session: Session,
        conversation: Conversation,
        event_type: str,
        metadata: dict[str, Any],
    ) -> None:
        session.add(
            AuditEvent(
                conversation_id=conversation.id,
                actor_type="ai",
                actor_id=f"orchestrator:{self._llm.name}",
                event_type=event_type,
                metadata_json=metadata,
            )
        )

    def _revalidate_ai_ownership(
        self,
        session: Session,
        conversation_id: Any,
        *,
        expected_version: int,
        phase: str,
    ) -> Conversation | None:
        """Re-lock and confirm AI still owns the conversation after an async await."""
        fresh = lock_conversation(session, conversation_id)
        if (
            fresh is None
            or fresh.control_mode != "ai"
            or fresh.is_opted_out
            or fresh.version != expected_version
        ):
            actual_mode = fresh.control_mode if fresh else "missing"
            actual_version = fresh.version if fresh else None
            session.rollback()
            if fresh is not None:
                session.add(
                    AuditEvent(
                        conversation_id=conversation_id,
                        actor_type="ai",
                        actor_id=f"orchestrator:{self._llm.name}",
                        event_type="ai_reply_superseded_by_human",
                        metadata_json={
                            "phase": phase,
                            "expected_version": expected_version,
                            "actual_version": actual_version,
                            "actual_control_mode": actual_mode,
                        },
                    )
                )
                session.commit()
            return None
        return fresh

    def start_conversation(
        self, session: Session, ndr_event: NdrEvent, conversation: Conversation
    ) -> TurnResult:
        """Send the initial localized, failure-specific outreach message."""
        locked = lock_conversation(session, conversation.id)
        if locked is None or locked.is_opted_out or locked.control_mode in {"human", "closed"}:
            return TurnResult(
                messages=[],
                action_taken="suppressed",
                suppressed=True,
                detected_language=((locked.detected_language if locked else None) or "en"),  # type: ignore[arg-type]
            )

        lang = detect_language(
            "",
            preferred_language=ndr_event.preferred_language,
            city=ndr_event.city,
        )
        greeting = templates.opening_message(
            lang,
            reason_code=ndr_event.reason_code,
            brand=ndr_event.brand,
            item_name=_primary_item_name(ndr_event),
            cod_amount=ndr_event.cod_amount,
        )
        now = datetime.now(timezone.utc)
        locked.detected_language = lang
        locked.state = "awaiting_reply"
        locked.first_contacted_at = locked.first_contacted_at or now
        bump_version(locked)
        cost = self._record_outbound(session, locked, greeting, lang=lang)
        self._record_audit(
            session,
            locked,
            "outreach_sent",
            {"reason_code": ndr_event.reason_code, "language": lang},
        )
        session.commit()
        return TurnResult(
            messages=[greeting],
            action_taken="outreach",
            detected_language=lang,
            cost_inr=cost,
        )

    def _load_pending_address(self, conversation: Conversation) -> dict[str, str]:
        if not conversation.pending_address_enc:
            return {}
        try:
            raw = self._crypto.decrypt_text(
                conversation.pending_address_enc,
                associated_data=f"conv:{conversation.id}:pending_address",
            )
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_pending_address(
        self, conversation: Conversation, addr: dict[str, str] | None
    ) -> None:
        if not addr:
            conversation.pending_address_enc = None
            return
        conversation.pending_address_enc = self._crypto.encrypt_text(
            json.dumps(addr, sort_keys=True, ensure_ascii=False),
            associated_data=f"conv:{conversation.id}:pending_address",
        )

    async def handle_inbound_message(
        self,
        session: Session,
        ndr_event: NdrEvent,
        conversation: Conversation,
        customer_text: str,
    ) -> TurnResult:
        """Process one customer message through policy guards, LLM, and outbox."""
        conversation_id = conversation.id
        locked = lock_conversation(session, conversation_id)
        if locked is None:
            return TurnResult(
                messages=[],
                action_taken="suppressed_missing",
                suppressed=True,
            )
        conversation = locked
        captured_version = conversation.version

        clean_text = (customer_text or "").strip()
        lang = detect_language(
            clean_text,
            preferred_language=conversation.detected_language or ndr_event.preferred_language,
            city=ndr_event.city,
        )
        redacted_result = redact_for_llm(clean_text)

        # Always persist inbound customer message (UTF-8 + redacted copy)
        session.add(
            Message(
                conversation_id=conversation.id,
                direction="inbound",
                sender_type="customer",
                body_utf8=clean_text,
                body_redacted=redacted_result.redacted_text,
                language=lang,
            )
        )
        session.flush()

        # --- Guard 1: Permanent Opt-Out suppression (ZERO outbound replies) ---
        if conversation.is_opted_out:
            self._record_audit(
                session, conversation, "suppressed_opted_out", {"reason": "already_opted_out"}
            )
            session.commit()
            return TurnResult(
                messages=[],
                action_taken="suppressed_opt_out",
                detected_language=lang,
                suppressed=True,
            )

        # --- Guard 2: Human Takeover blocks ALL AI replies & automated writes ---
        if conversation.control_mode == "human":
            self._record_audit(
                session, conversation, "suppressed_human_takeover", {"control_mode": "human"}
            )
            session.commit()
            return TurnResult(
                messages=[],
                action_taken="suppressed_human_takeover",
                detected_language=lang,
                suppressed=True,
            )

        # --- Guard 3: Closed conversation (e.g., polite abuse closure) ---
        if conversation.control_mode == "closed":
            session.commit()
            return TurnResult(
                messages=[],
                action_taken="suppressed_closed",
                detected_language=lang,
                suppressed=True,
            )

        conversation.detected_language = lang

        # --- Guard 4: STOP / opt-out detection (BEFORE any LLM call) ---
        if is_opt_out(clean_text):
            conversation.is_opted_out = True
            conversation.state = "opted_out"
            conversation.control_mode = "closed"
            conversation.outcome_action = "opt_out"
            conversation.pending_action_draft = None
            bump_version(conversation)
            self._save_pending_address(conversation, None)
            session.flush()

            existing_opt = session.execute(
                select(OptOutRegistry).where(
                    OptOutRegistry.phone_hash == ndr_event.customer_phone_hash
                )
            ).scalar_one_or_none()
            if existing_opt is None:
                session.add(
                    OptOutRegistry(
                        phone_hash=ndr_event.customer_phone_hash,
                        ndr_id=ndr_event.ndr_id,
                        tms_sync_status="pending",
                    )
                )

            outbox_row, _ = enqueue_writeback(
                session,
                self._crypto,
                ndr_event=ndr_event,
                conversation=conversation,
                action_type="opt-out",
                payload={},
                commit=False,
            )
            reply = templates.opt_out_confirmation(lang)
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session,
                conversation,
                "opt_out_triggered",
                {"outbox_id": str(outbox_row.id), "language": lang},
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="opt_out",
                detected_language=lang,
                enqueued_outbox_id=str(outbox_row.id),
                cost_inr=cost,
            )

        # --- Guard 5: Abuse / hostility -> polite close, NO TMS writeback ---
        if is_abusive(clean_text):
            conversation.state = "closed_politely"
            conversation.control_mode = "closed"
            conversation.outcome_action = "close_politely"
            conversation.escalation_reason = "abusive"
            conversation.pending_action_draft = None
            bump_version(conversation)
            self._save_pending_address(conversation, None)

            reply = templates.abusive_close_message(lang)
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session, conversation, "closed_politely_abuse", {"language": lang}
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="close_politely",
                detected_language=lang,
                cost_inr=cost,
            )

        # --- Guard 6: Explicit human agent request (distinct from active human takeover) ---
        if is_human_request(clean_text):
            conversation.pre_takeover_state = conversation.state
            conversation.control_mode = "human"
            conversation.state = "escalated_customer_request"
            conversation.assigned_agent_id = None
            conversation.takeover_source = "customer_request"
            conversation.escalation_reason = "customer_requested_human"
            bump_version(conversation)

            reply = templates.human_handoff_message(lang)
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session, conversation, "escalated_to_human", {"language": lang}
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="human_handoff",
                detected_language=lang,
                cost_inr=cost,
            )

        # --- Guard 7: Discount / refund / free delivery request (no_promise) ---
        if is_discount_or_refund_request(clean_text):
            reply = templates.no_promise_reply(lang)
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session, conversation, "policy_block_no_promise", {"language": lang}
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="no_promise",
                detected_language=lang,
                cost_inr=cost,
            )

        # --- Guard 8: Explicit confirmation gate for pending TMS action ---
        if (
            conversation.state == "awaiting_confirmation"
            and conversation.pending_action_draft
        ):
            if is_confirm_yes(clean_text):
                return self._commit_confirmed_action(
                    session, ndr_event, conversation, lang
                )
            if is_confirm_no(clean_text):
                conversation.pending_action_draft = None
                self._save_pending_address(conversation, None)
                conversation.state = "awaiting_reply"
                bump_version(conversation)
                reply = templates.draft_cleared_reply(lang)
                cost = self._record_outbound(session, conversation, reply, lang=lang)
                self._record_audit(
                    session, conversation, "draft_rejected_by_customer", {"language": lang}
                )
                session.commit()
                return TurnResult(
                    messages=[reply],
                    action_taken="draft_cancelled",
                    detected_language=lang,
                    cost_inr=cost,
                )

        # --- Guard 9: Address workflow (local PII parsing + pincode validation) ---
        saved_addr = self._load_pending_address(conversation)
        if looks_like_address_message(clean_text) or (
            saved_addr and conversation.state == "awaiting_pincode_correction"
        ):
            return await self._handle_address_turn(
                session,
                ndr_event,
                conversation,
                clean_text,
                lang,
                saved_addr,
                expected_version=captured_version,
            )

        # --- Guard 10: Off-topic redirect (when no delivery intent present) ---
        has_delivery_keyword = any(
            k in clean_text.lower()
            for k in (
                "deliver",
                "reattempt",
                "re-attempt",
                "shipment",
                "order",
                "parcel",
                "bhej",
                "भेज",
                "அனுப்ப",
                "வாருங்கள்",
            )
        )
        if (
            is_off_topic(clean_text)
            and extract_slot(clean_text) is None
            and not has_delivery_keyword
            and not is_prepaid_request(clean_text)
            and not is_rto_request(clean_text)
        ):
            reply = templates.redirect_reply(lang)
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session, conversation, "off_topic_redirect", {"language": lang}
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="redirect",
                detected_language=lang,
                cost_inr=cost,
            )

        # --- Guard 11: COD -> Prepaid workflow ---
        if is_prepaid_request(clean_text):
            conversation.pending_action_draft = {
                "action_type": "payment-mode",
                "payload": {"mode": "prepaid"},
            }
            conversation.state = "awaiting_confirmation"
            bump_version(conversation)
            reply = templates.confirm_prepaid_prompt(
                lang, cod_amount=ndr_event.cod_amount
            )
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session, conversation, "draft_prepaid", {"language": lang}
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="awaiting_confirmation_prepaid",
                detected_language=lang,
                cost_inr=cost,
            )

        # --- Guard 12: Customer Refused / RTO workflow (no arguing) ---
        if is_rto_request(clean_text):
            reason = (
                "Customer reports not ordered"
                if any(
                    k in clean_text.lower()
                    for k in ("never ordered", "didn't order", "order hi nahi", "नहीं किया", "செய்யவில்லை")
                )
                else "Customer refused / cancelled"
            )
            conversation.pending_action_draft = {
                "action_type": "rto",
                "payload": {"reason": reason},
            }
            conversation.state = "awaiting_confirmation"
            bump_version(conversation)
            reply = templates.confirm_rto_prompt(lang)
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session, conversation, "draft_rto", {"language": lang}
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="awaiting_confirmation_rto",
                detected_language=lang,
                cost_inr=cost,
            )

        # --- Guard 13: Re-attempt date & slot workflow (IST, today..today+3, no Sunday) ---
        day_offset = extract_day_offset(clean_text)
        slot = extract_slot(clean_text)
        if is_out_of_range_date_request(clean_text):
            valid_dates = next_valid_reattempt_dates(self._current_ist())
            reply = templates.invalid_date_prompt(
                lang, reason="out_of_window", valid_dates=valid_dates
            )
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session, conversation, "policy_block_date_window", {"language": lang}
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="invalid_date",
                detected_language=lang,
                cost_inr=cost,
            )

        if day_offset is not None or slot is not None:
            return self._handle_reattempt_turn(
                session, conversation, lang, day_offset, slot
            )

        # --- Fallback: invoke pluggable LLMProvider with PII-redacted text ONLY ---
        history_rows = session.execute(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at.asc())
        ).scalars().all()
        redacted_history = [
            {"role": "customer" if m.sender_type == "customer" else "agent", "text": m.body_redacted}
            for m in history_rows[-6:]
        ]

        # Release DB lock before awaiting external LLM call
        redacted_remark = redact_for_llm(ndr_event.courier_remark or "").redacted_text
        llm_request = LLMRequest(
            reason_code=ndr_event.reason_code,
            courier_remark=redacted_remark,
            brand=ndr_event.brand,
            item_name=_primary_item_name(ndr_event),
            cod_amount=ndr_event.cod_amount,
            attempt_no=ndr_event.attempt_no,
            conversation_state=conversation.state,
            preferred_language=lang,
            redacted_message=redacted_result.redacted_text,
            redacted_history=redacted_history,
        )
        session.commit()

        llm_resp = None
        fallback_reason: str | None = None
        try:
            llm_resp = await asyncio.wait_for(
                self._llm.analyze_turn(llm_request),
                timeout=self._llm_timeout_seconds,
            )
        except asyncio.TimeoutError:
            fallback_reason = "timeout"
        except LLMProviderError:
            fallback_reason = "provider_error"
        except Exception:
            fallback_reason = "unexpected_provider_error"

        # Re-lock and revalidate ownership IMMEDIATELY after async await (success OR failure)!
        conversation = self._revalidate_ai_ownership(
            session,
            conversation_id,
            expected_version=captured_version,
            phase="post_llm" if llm_resp is not None else "post_llm_error",
        )
        if conversation is None:
            return TurnResult(
                messages=[],
                action_taken="suppressed_human_takeover",
                detected_language=lang,
                suppressed=True,
            )
        bump_version(conversation)

        if llm_resp is None:
            # Safe localized fallback — NEVER invent dates/slots or claim TMS writes,
            # NEVER fabricate cost ledger usage entries for failed requests.
            reply = templates.redirect_reply(lang)
            msg_cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session,
                conversation,
                "llm_provider_fallback",
                {"provider": self._llm.name, "reason": fallback_reason},
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="clarify_fallback",
                detected_language=lang,
                cost_inr=msg_cost,
            )

        # Record separate input & output LLM cost entries (strictly 0 for mock provider)
        in_cost = llm_resp.input_cost_inr.quantize(_QUANT_TOTAL, rounding=ROUND_HALF_UP)
        out_cost = llm_resp.output_cost_inr.quantize(_QUANT_TOTAL, rounding=ROUND_HALF_UP)
        if (
            in_cost == Decimal("0")
            and out_cost == Decimal("0")
            and llm_resp.estimated_cost_inr > Decimal("0")
        ):
            out_cost = llm_resp.estimated_cost_inr.quantize(
                _QUANT_TOTAL, rounding=ROUND_HALF_UP
            )
        total_llm_cost = (in_cost + out_cost).quantize(_QUANT_TOTAL, rounding=ROUND_HALF_UP)
        model_label = str(llm_resp.model)[:64]

        session.add(
            CostLedgerEntry(
                conversation_id=conversation.id,
                category="llm_input",
                model_or_channel=model_label,
                units=llm_resp.input_tokens,
                unit_cost_inr=_unit_cost(in_cost, llm_resp.input_tokens),
                total_cost_inr=in_cost,
            )
        )
        session.add(
            CostLedgerEntry(
                conversation_id=conversation.id,
                category="llm_output",
                model_or_channel=model_label,
                units=llm_resp.output_tokens,
                unit_cost_inr=_unit_cost(out_cost, llm_resp.output_tokens),
                total_cost_inr=out_cost,
            )
        )

        # LLM is NEVER allowed to authorize a TMS write — only returns a sanitized draft reply
        reply = self._sanitize_llm_draft(llm_resp.draft_reply, lang)
        msg_cost = self._record_outbound(session, conversation, reply, lang=lang)
        self._record_audit(
            session,
            conversation,
            "llm_clarify_reply",
            {"provider": llm_resp.provider, "intent": llm_resp.intent},
        )
        session.commit()
        return TurnResult(
            messages=[reply],
            action_taken="clarify",
            detected_language=lang,
            cost_inr=total_llm_cost + msg_cost,
        )

    def _handle_reattempt_turn(
        self,
        session: Session,
        conversation: Conversation,
        lang: SupportedLanguage,
        day_offset: int | None,
        slot: str | None,
    ) -> TurnResult:
        draft = dict(conversation.pending_action_draft or {})
        prior_payload = draft.get("payload", {}) if draft.get("action_type") == "reattempt" else {}

        resolved_offset = (
            day_offset if day_offset is not None else prior_payload.get("day_offset")
        )
        resolved_slot = slot if slot is not None else prior_payload.get("slot")

        ref_ist = self._current_ist()
        valid_dates = next_valid_reattempt_dates(ref_ist)

        if resolved_offset is None:
            conversation.pending_action_draft = {
                "action_type": "reattempt",
                "payload": {"slot": resolved_slot},
            }
            conversation.state = "awaiting_reply"
            reply = templates.invalid_date_prompt(
                lang, reason="out_of_window", valid_dates=valid_dates
            )
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="missing_date",
                detected_language=lang,
                cost_inr=cost,
            )

        target_date = ref_ist.date() + timedelta(days=int(resolved_offset))
        date_check = validate_reattempt_date(target_date, reference_dt=ref_ist)
        if not date_check.valid:
            conversation.pending_action_draft = None
            conversation.state = "awaiting_reply"
            reply = templates.invalid_date_prompt(
                lang,
                reason=date_check.reason or "out_of_window",
                valid_dates=date_check.suggested_dates or valid_dates,
            )
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            self._record_audit(
                session,
                conversation,
                "policy_block_invalid_reattempt_date",
                {"reason": date_check.reason, "requested_date": target_date.isoformat()},
            )
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken=f"rejected_{date_check.reason}",
                detected_language=lang,
                cost_inr=cost,
            )

        if not validate_slot(resolved_slot):
            conversation.pending_action_draft = {
                "action_type": "reattempt",
                "payload": {
                    "date": target_date.isoformat(),
                    "day_offset": int(resolved_offset),
                },
            }
            conversation.state = "awaiting_reply"
            reply = templates.missing_slot_prompt(lang)
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="missing_slot",
                detected_language=lang,
                cost_inr=cost,
            )

        date_str = target_date.isoformat()
        conversation.pending_action_draft = {
            "action_type": "reattempt",
            "payload": {
                "date": date_str,
                "slot": resolved_slot,
                "day_offset": int(resolved_offset),
                "note": "Customer confirmed via DELLIQ",
            },
        }
        conversation.state = "awaiting_confirmation"
        bump_version(conversation)
        reply = templates.confirm_reattempt_prompt(
            lang, date_str=date_str, slot=resolved_slot  # type: ignore[arg-type]
        )
        cost = self._record_outbound(session, conversation, reply, lang=lang)
        self._record_audit(
            session,
            conversation,
            "draft_reattempt",
            {"date": date_str, "slot": resolved_slot, "day_offset": int(resolved_offset)},
        )
        session.commit()
        return TurnResult(
            messages=[reply],
            action_taken="awaiting_confirmation_reattempt",
            detected_language=lang,
            cost_inr=cost,
        )

    async def _handle_address_turn(
        self,
        session: Session,
        ndr_event: NdrEvent,
        conversation: Conversation,
        customer_text: str,
        lang: SupportedLanguage,
        saved_addr: dict[str, str],
        *,
        expected_version: int,
    ) -> TurnResult:
        conversation_id = conversation.id
        parsed = parse_address_components(customer_text)
        merged: dict[str, str] = dict(saved_addr)
        if parsed.line1:
            merged["line1"] = parsed.line1
        if parsed.landmark:
            merged["landmark"] = parsed.landmark
        if parsed.pincode:
            merged["pincode"] = parsed.pincode
        merged.setdefault("city", ndr_event.city)

        pin = merged.get("pincode")
        if pin:
            if not is_valid_pincode_format(pin):
                # Reject invalid (e.g., 5-digit truncated) pincode & keep line1/landmark saved
                merged.pop("pincode", None)
                self._save_pending_address(conversation, merged)
                conversation.state = "awaiting_pincode_correction"
                bump_version(conversation)
                reply = templates.invalid_pincode_prompt(lang, bad_pincode=pin)
                cost = self._record_outbound(session, conversation, reply, lang=lang)
                self._record_audit(
                    session,
                    conversation,
                    "policy_block_invalid_pincode",
                    {"reason": "invalid_format"},
                )
                session.commit()
                return TurnResult(
                    messages=[reply],
                    action_taken="rejected_pincode",
                    detected_language=lang,
                    rejected_pincode=pin,
                    cost_inr=cost,
                )

            if self._pincode_validator is not None:
                # Release DB lock before awaiting external TMS pincode lookup
                session.commit()
                check = await self._pincode_validator.validate(pin)
                # Re-lock and revalidate ownership IMMEDIATELY after async pincode await!
                revalidated = self._revalidate_ai_ownership(
                    session,
                    conversation_id,
                    expected_version=expected_version,
                    phase="post_pincode",
                )
                if revalidated is None:
                    return TurnResult(
                        messages=[],
                        action_taken="suppressed_human_takeover",
                        detected_language=lang,
                        suppressed=True,
                    )
                conversation = revalidated
                if not check.serviceable:
                    merged.pop("pincode", None)
                    self._save_pending_address(conversation, merged)
                    conversation.state = "awaiting_pincode_correction"
                    bump_version(conversation)
                    reply = templates.invalid_pincode_prompt(lang, bad_pincode=pin)
                    cost = self._record_outbound(session, conversation, reply, lang=lang)
                    self._record_audit(
                        session,
                        conversation,
                        "policy_block_unserviceable_pincode",
                        {"reason": check.reason or "unserviceable"},
                    )
                    session.commit()
                    return TurnResult(
                        messages=[reply],
                        action_taken="rejected_pincode",
                        detected_language=lang,
                        rejected_pincode=pin,
                        cost_inr=cost,
                    )

        if not (merged.get("line1") and merged.get("landmark") and merged.get("pincode")):
            self._save_pending_address(conversation, merged)
            conversation.state = "awaiting_pincode_correction" if not merged.get("pincode") else "awaiting_reply"
            bump_version(conversation)
            reply = templates.missing_address_details_prompt(lang)
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            session.commit()
            return TurnResult(
                messages=[reply],
                action_taken="missing_address_details",
                detected_language=lang,
                cost_inr=cost,
            )

        self._save_pending_address(conversation, merged)
        # Keep raw address encrypted; only store redacted metadata in pending_action_draft JSON
        conversation.pending_action_draft = {
            "action_type": "address",
            "pincode_verified": True,
            "pincode": merged["pincode"],
        }
        conversation.state = "awaiting_confirmation"
        bump_version(conversation)
        reply = templates.confirm_address_prompt(
            lang,
            line1=merged["line1"],
            landmark=merged["landmark"],
            pincode=merged["pincode"],
        )
        cost = self._record_outbound(session, conversation, reply, lang=lang)
        self._record_audit(
            session,
            conversation,
            "draft_address_update",
            {"pincode_verified": True, "language": lang},
        )
        session.commit()
        return TurnResult(
            messages=[reply],
            action_taken="awaiting_confirmation_address",
            detected_language=lang,
            cost_inr=cost,
        )

    def _commit_confirmed_action(
        self,
        session: Session,
        ndr_event: NdrEvent,
        conversation: Conversation,
        lang: SupportedLanguage,
    ) -> TurnResult:
        draft = conversation.pending_action_draft or {}
        action_type = draft.get("action_type")

        if action_type == "reattempt":
            raw_p = draft.get("payload", {})
            payload = {
                "date": raw_p["date"],
                "slot": raw_p["slot"],
                "note": raw_p.get("note", "Customer confirmed via DELLIQ"),
            }
        elif action_type == "address":
            addr = self._load_pending_address(conversation)
            if not (addr.get("line1") and addr.get("landmark") and addr.get("pincode")):
                conversation.state = "awaiting_reply"
                conversation.pending_action_draft = None
                reply = templates.missing_address_details_prompt(lang)
                cost = self._record_outbound(session, conversation, reply, lang=lang)
                session.commit()
                return TurnResult(
                    messages=[reply],
                    action_taken="missing_address_details",
                    detected_language=lang,
                    cost_inr=cost,
                )
            payload = {
                "line1": addr["line1"],
                "landmark": addr["landmark"],
                "city": addr.get("city", ndr_event.city),
                "pincode": addr["pincode"],
            }
        elif action_type == "payment-mode":
            payload = {"mode": "prepaid"}
        elif action_type == "rto":
            payload = {"reason": draft.get("payload", {}).get("reason", "Customer declined delivery")}
        else:
            conversation.pending_action_draft = None
            conversation.state = "awaiting_reply"
            reply = templates.draft_cleared_reply(lang)
            cost = self._record_outbound(session, conversation, reply, lang=lang)
            session.commit()
            return TurnResult(
                messages=[reply], action_taken="clarify", detected_language=lang, cost_inr=cost
            )

        try:
            outbox_row, created = enqueue_writeback(
                session,
                self._crypto,
                ndr_event=ndr_event,
                conversation=conversation,
                action_type=action_type,  # type: ignore[arg-type]
                payload=payload,
                expected_version=conversation.version,
                commit=False,
            )
        except (OwnershipBlockedError, VersionConflictError):
            session.rollback()
            return TurnResult(
                messages=[],
                action_taken="suppressed_human_takeover",
                detected_language=lang,
                suppressed=True,
            )

        outcome_map = {
            "reattempt": "reattempt",
            "address": "address_update",
            "payment-mode": "prepaid",
            "rto": "rto",
        }
        conversation.state = "writeback_queued"
        conversation.outcome_action = outcome_map.get(action_type, action_type)
        conversation.pending_action_draft = None
        bump_version(conversation)
        self._save_pending_address(conversation, None)

        reply = templates.action_queued_reply(lang, action_type=action_type)
        cost = self._record_outbound(session, conversation, reply, lang=lang)
        self._record_audit(
            session,
            conversation,
            "writeback_enqueued",
            {
                "action_type": action_type,
                "outbox_id": str(outbox_row.id),
                "outbox_created": created,
                "idempotency_key": outbox_row.idempotency_key,
            },
        )
        session.commit()
        return TurnResult(
            messages=[reply],
            action_taken=outcome_map.get(action_type, action_type),
            detected_language=lang,
            enqueued_outbox_id=str(outbox_row.id),
            cost_inr=cost,
        )
