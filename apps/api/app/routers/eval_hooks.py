"""Mandatory evaluation API endpoints (exact challenge contracts).

POST /api/eval/conversations
  Request:  {"awb": "SHIPMENT_AWB", "tms_api_key": "SANDBOX_API_KEY"}
  Response: {"conversation_id": "conversation-id", "messages": [{"text": "..."}]}

POST /api/eval/conversations/{id}/messages
  Request:  {"text": "Customer reply"}
  Response: {"messages": [{"text": "..."}]}
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.operator_auth import require_eval_api_key
from app.agent.eval_sessions import get_eval_key_store
from app.agent.orchestrator import ConversationOrchestrator
from app.config import (
    MAX_ORCHESTRATOR_LLM_TIMEOUT_SECONDS,
    ORCHESTRATOR_LLM_MARGIN_SECONDS,
    Settings,
    get_settings,
)
from app.db.models import Conversation, NdrEvent
from app.db.session import get_db
from app.llm.base import LLMProviderError
from app.llm.factory import get_llm_provider
from app.llm.openai_provider import MAX_OPENAI_BACKOFF_SECONDS
from app.pii.crypto import PIICryptoError, PIICryptoService
from app.tms.client import TMSClient, TMSClientError, TMSError
from app.tms.ingestion import ingest_ndr_event
from app.tms.outbox import OutboxWorker
from app.tms.pincode import PincodeValidator
from app.tms.rate_limiter import PriorityRateLimiter

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/eval", tags=["evaluation-hooks"])


class EvalConversationCreateRequest(BaseModel):
    awb: str = Field(min_length=1, max_length=64)
    tms_api_key: str = Field(min_length=1, max_length=512)


class EvalMessageItem(BaseModel):
    text: str


class EvalConversationCreateResponse(BaseModel):
    conversation_id: str
    messages: list[EvalMessageItem]


class EvalMessageCreateRequest(BaseModel):
    text: str = Field(max_length=4000)


class EvalMessageCreateResponse(BaseModel):
    messages: list[EvalMessageItem]


def _build_crypto() -> PIICryptoService:
    settings = get_settings()
    try:
        return PIICryptoService(
            encryption_key_b64=settings.pii_encryption_key,
            hmac_key=settings.pii_hmac_key,
        )
    except PIICryptoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


def _build_llm():
    try:
        return get_llm_provider()
    except LLMProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


def _orchestrator_llm_timeout(settings: Settings | None = None) -> float:
    """Compute bounded outer timeout accommodating ALL permitted retries + backoff."""
    cfg = settings or get_settings()
    attempts = cfg.llm_max_retries + 1
    backoff_budget = cfg.llm_max_retries * MAX_OPENAI_BACKOFF_SECONDS
    computed = cfg.llm_timeout_seconds * attempts + backoff_budget + ORCHESTRATOR_LLM_MARGIN_SECONDS
    return min(MAX_ORCHESTRATOR_LLM_TIMEOUT_SECONDS, max(15.0, computed))


def _build_tms_client(api_key: str) -> TMSClient:
    settings = get_settings()
    return TMSClient(
        base_url=settings.tms_base_url,
        api_key=api_key,
        rate_limiter=PriorityRateLimiter(settings.tms_max_requests_per_minute),
    )


def _extract_ndr_from_response(
    ndr_resp: dict[str, Any], awb: str
) -> dict[str, Any] | None:
    for key in ("items", "ndrs", "events", "data", "results"):
        val = ndr_resp.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, dict) and item.get("awb") == awb:
                    return item
            if val and isinstance(val[0], dict) and "ndr_id" in val[0]:
                return val[0]
    if "ndr_id" in ndr_resp and "awb" in ndr_resp:
        return ndr_resp
    return None


@router.post(
    "/conversations",
    response_model=EvalConversationCreateResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_eval_api_key)],
)
async def create_eval_conversation(
    body: EvalConversationCreateRequest,
    db: Session = Depends(get_db),
) -> EvalConversationCreateResponse:
    """Fetch shipment & NDR from TMS sandbox, create conversation, send opening message."""
    awb = body.awb.strip()
    api_key = body.tms_api_key.strip()
    crypto = _build_crypto()
    llm = _build_llm()

    async with _build_tms_client(api_key) as tms_client:
        try:
            ndr_resp = await tms_client.list_ndrs(status="open", page=1, per_page=50, awb=awb)
            ndr_raw = _extract_ndr_from_response(ndr_resp, awb)
            if ndr_raw is None:
                # Check closed NDRs or shipment lookup for clearer 404 handling
                closed_resp = await tms_client.list_ndrs(
                    status="closed", page=1, per_page=50, awb=awb
                )
                ndr_raw = _extract_ndr_from_response(closed_resp, awb)
            if ndr_raw is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="No NDR event found for the provided AWB.",
                )
            # Fetch shipment context to validate shipment existence
            await tms_client.get_shipment(awb)
        except TMSClientError as exc:
            if exc.status_code == 404:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Shipment not found for the provided AWB.",
                ) from exc
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="TMS rejected the shipment lookup request.",
            ) from exc
        except TMSError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Unable to reach TMS for shipment lookup.",
            ) from exc

    ingest_result = ingest_ndr_event(db, crypto, ndr_raw, ingest_source="eval")
    ndr_event = db.execute(
        select(NdrEvent).where(NdrEvent.id == uuid.UUID(ingest_result.ndr_event_id))
    ).scalar_one()
    conversation = db.execute(
        select(Conversation).where(Conversation.ndr_event_id == ndr_event.id)
    ).scalar_one()

    # Store tenant API key only for open/non-opted-out conversations
    if not conversation.is_opted_out and conversation.control_mode != "closed":
        get_eval_key_store().put(str(conversation.id), api_key, crypto)

    orchestrator = ConversationOrchestrator(
        llm_provider=llm,
        crypto=crypto,
        llm_timeout_seconds=_orchestrator_llm_timeout(),
    )
    turn = orchestrator.start_conversation(db, ndr_event, conversation)

    logger.info(
        "Created eval conversation",
        extra={"context": {"conversation_id": str(conversation.id), "awb": awb}},
    )
    return EvalConversationCreateResponse(
        conversation_id=str(conversation.id),
        messages=[EvalMessageItem(text=m) for m in turn.messages],
    )


@router.post(
    "/conversations/{id}/messages",
    response_model=EvalMessageCreateResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_eval_api_key)],
)
async def post_eval_conversation_message(
    id: str,
    body: EvalMessageCreateRequest,
    db: Session = Depends(get_db),
) -> EvalMessageCreateResponse:
    """Process one customer message turn through policies, LLM, and outbox writeback."""
    try:
        convo_uuid = uuid.UUID(id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        ) from exc

    conversation = db.get(Conversation, convo_uuid)
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    ndr_event = db.get(NdrEvent, conversation.ndr_event_id)
    if ndr_event is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Associated NDR event not found.",
        )

    crypto = _build_crypto()
    llm = _build_llm()
    settings = get_settings()
    tms_key = get_eval_key_store().get(str(conversation.id), crypto) or settings.tms_api_key

    if tms_key:
        async with _build_tms_client(tms_key) as tms_client:
            orchestrator = ConversationOrchestrator(
                llm_provider=llm,
                crypto=crypto,
                pincode_validator=PincodeValidator(tms_client),
                llm_timeout_seconds=_orchestrator_llm_timeout(),
            )
            turn = await orchestrator.handle_inbound_message(
                db, ndr_event, conversation, body.text
            )
            # Drain ONLY this conversation's newly enqueued outbox row (strict scoping!)
            if turn.enqueued_outbox_id:
                await OutboxWorker(
                    tms_client,
                    crypto,
                    dispatch_deadline_seconds=settings.outbox_dispatch_deadline_seconds,
                    lease_ttl_seconds=settings.outbox_lease_ttl_seconds,
                ).process_batch(
                    db,
                    limit=1,
                    conversation_id=conversation.id,
                    outbox_id=uuid.UUID(turn.enqueued_outbox_id),
                )
    else:
        orchestrator = ConversationOrchestrator(
            llm_provider=llm,
            crypto=crypto,
            llm_timeout_seconds=_orchestrator_llm_timeout(),
        )
        turn = await orchestrator.handle_inbound_message(
            db, ndr_event, conversation, body.text
        )

    return EvalMessageCreateResponse(
        messages=[EvalMessageItem(text=m) for m in turn.messages]
    )
