"""TMS webhook receiver (`POST /api/webhooks/tms`) for `ndr.created` events.

Note: The TMS webhook can drop events intermittently, so scheduled polling
(app.tms.poller.NdrPoller) remains mandatory as the primary/reconciliation path.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.pii.crypto import PIICryptoError, PIICryptoService
from app.tms.ingestion import ingest_ndr_event

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


def _verify_webhook_auth(
    raw_body: bytes,
    *,
    expected_secret: str,
    header_secret: str | None,
    header_signature: str | None,
) -> None:
    """Fail-closed constant-time webhook authentication.

    Accepts either:
    - `X-TMS-Webhook-Secret: <shared-secret>`
    - `X-TMS-Signature: sha256=<hmac-sha256-hex>` (or raw hex digest)
    """
    if not expected_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TMS_WEBHOOK_SECRET is not configured.",
        )

    if header_secret is not None and hmac.compare_digest(
        header_secret.strip(), expected_secret
    ):
        return

    if header_signature is not None:
        provided = header_signature.strip()
        if provided.lower().startswith("sha256="):
            provided = provided[7:]
        expected_sig = hmac.new(
            expected_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        if hmac.compare_digest(provided.lower(), expected_sig):
            return

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid webhook authentication.",
    )


def _extract_ndr_payload(body: dict[str, Any]) -> dict[str, Any] | None:
    for key in ("data", "ndr", "payload"):
        nested = body.get(key)
        if isinstance(nested, dict) and "ndr_id" in nested:
            return nested
    if "ndr_id" in body and "awb" in body:
        return body
    return None


@router.post("/tms", status_code=status.HTTP_200_OK)
async def receive_tms_webhook(
    request: Request,
    db: Session = Depends(get_db),
    x_tms_webhook_secret: str | None = Header(default=None),
    x_tms_signature: str | None = Header(default=None),
) -> dict[str, Any]:
    """Receive, authenticate, and idempotently ingest `ndr.created` webhook events."""
    settings = get_settings()
    if not settings.tms_webhook_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Webhook endpoint is disabled.",
        )

    raw_body = await request.body()

    _verify_webhook_auth(
        raw_body,
        expected_secret=settings.tms_webhook_secret.strip(),
        header_secret=x_tms_webhook_secret,
        header_signature=x_tms_signature,
    )

    try:
        body = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON webhook payload.",
        ) from exc

    if not isinstance(body, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook payload must be a JSON object.",
        )

    event_name = str(body.get("event") or body.get("type") or "").strip().lower()
    if event_name and event_name != "ndr.created":
        return {"status": "ignored", "event": event_name}

    ndr_payload = _extract_ndr_payload(body)
    if ndr_payload is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing NDR payload for ndr.created webhook.",
        )

    try:
        crypto = PIICryptoService(
            encryption_key_b64=settings.pii_encryption_key,
            hmac_key=settings.pii_hmac_key,
        )
    except PIICryptoError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    try:
        result = ingest_ndr_event(
            db, crypto, ndr_payload, ingest_source="webhook"
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid NDR event fields.",
        ) from exc

    logger.info(
        "Processed ndr.created webhook",
        extra={
            "context": {
                "ndr_id": result.ndr_id,
                "awb": result.awb,
                "created": result.created,
            }
        },
    )
    return {
        "status": "accepted" if result.created else "duplicate",
        "ndr_id": result.ndr_id,
        "awb": result.awb,
    }
