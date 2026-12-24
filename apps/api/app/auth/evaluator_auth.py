"""Separate read-only evaluator authentication."""

from __future__ import annotations

import hashlib
import hmac

from fastapi import Header, HTTPException, Request, status

from app.auth.operator_auth import (
    _extract_bearer_token,
    _is_transport_allowed,
)
from app.config import get_settings


def require_evaluator(request: Request, authorization: str | None = Header(default=None)) -> dict:
    settings = get_settings()

    if not _is_transport_allowed(request, settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="HTTPS is required for evaluator authentication.",
        )

    expected = (settings.evaluator_token_sha256 or "").strip()

    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Evaluator authentication is not configured.",
        )

    token = _extract_bearer_token(authorization)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer authentication token.",
        )

    provided_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()

    if not hmac.compare_digest(provided_digest, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid evaluator credentials.",
        )

    return {"role": "evaluator"}