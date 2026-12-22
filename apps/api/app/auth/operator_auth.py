"""Fail-closed operator authentication & RBAC for `resolve-uncertain`.

Scope limitation:
- Protects `POST /api/ops/conversations/{id}/outbox/{outbox_id}/resolve-uncertain` ONLY.
- Existing `/api/ops/*` endpoints remain outside this auth scope until full
  platform authentication is implemented.

Security guarantees:
- Exact JSON array schema: `[{"operator_id", "role", "token_sha256"}]`.
- Rejects duplicate operator IDs, duplicate digests, unsupported roles, and
  invalid/uppercase/short SHA-256 digests at startup.
- Requires HTTPS for non-loopback requests; HTTP permitted only on localhost /
  127.0.0.1 / ::1 in development or test environments.
- Compares candidate SHA-256 hex digests using constant-time `hmac.compare_digest`.
- Never logs Authorization headers, plaintext tokens, or token digests.
- Empty configuration fails closed with HTTP 503.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from typing import Literal

from fastapi import Header, HTTPException, Request, status

from app.config import Settings, get_settings

OperatorRole = Literal["ops_agent", "ops_lead", "admin"]
ALLOWED_OPERATOR_ROLES: frozenset[str] = frozenset({"ops_agent", "ops_lead", "admin"})
RESOLVER_ROLES: frozenset[str] = frozenset({"ops_lead", "admin"})

_REQUIRED_KEYS: frozenset[str] = frozenset({"operator_id", "role", "token_sha256"})
_SHA256_LOWER_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_OPERATOR_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,120}$")
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


@dataclass(frozen=True, slots=True)
class OperatorCredential:
    operator_id: str
    role: OperatorRole
    token_sha256: str


@dataclass(frozen=True, slots=True)
class AuthenticatedOperator:
    operator_id: str
    role: OperatorRole
    auth_method: str = "bearer_token_sha256"


def parse_operator_credentials(raw_json: str) -> list[OperatorCredential]:
    """Parse and strictly validate OPS_OPERATOR_CREDENTIALS_JSON.

    Returns an empty list when unconfigured (blank string). Raises ValueError on
    any malformed, duplicate, or invalid entry.
    """
    text = (raw_json or "").strip()
    if not text:
        return []

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("OPS_OPERATOR_CREDENTIALS_JSON must be valid JSON.") from exc

    if not isinstance(parsed, list):
        raise ValueError("OPS_OPERATOR_CREDENTIALS_JSON must be a JSON array.")

    credentials: list[OperatorCredential] = []
    seen_ids: set[str] = set()
    seen_digests: set[str] = set()

    for idx, entry in enumerate(parsed):
        if not isinstance(entry, dict):
            raise ValueError(f"Operator credential entry [{idx}] must be an object.")
        keys = set(entry.keys())
        if keys != _REQUIRED_KEYS:
            raise ValueError(
                f"Operator credential entry [{idx}] must contain exact keys: "
                "operator_id, role, token_sha256."
            )

        raw_id = entry.get("operator_id")
        raw_role = entry.get("role")
        raw_digest = entry.get("token_sha256")

        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(f"Operator credential entry [{idx}] has blank operator_id.")
        operator_id = raw_id.strip()
        if not _OPERATOR_ID_RE.match(operator_id):
            raise ValueError(
                f"Operator credential entry [{idx}] has invalid operator_id characters."
            )
        if operator_id in seen_ids:
            raise ValueError(
                f"Duplicate operator_id '{operator_id}' in OPS_OPERATOR_CREDENTIALS_JSON."
            )

        if not isinstance(raw_role, str) or raw_role not in ALLOWED_OPERATOR_ROLES:
            raise ValueError(
                f"Operator credential entry [{idx}] has unsupported role."
            )

        if not isinstance(raw_digest, str) or not _SHA256_LOWER_HEX_RE.match(raw_digest):
            raise ValueError(
                f"Operator credential entry [{idx}] token_sha256 must be a "
                "64-character lowercase hex digest."
            )
        if raw_digest in seen_digests:
            raise ValueError(
                f"Duplicate token_sha256 digest detected at entry [{idx}]."
            )

        seen_ids.add(operator_id)
        seen_digests.add(raw_digest)
        credentials.append(
            OperatorCredential(
                operator_id=operator_id,
                role=raw_role,  # type: ignore[arg-type]
                token_sha256=raw_digest,
            )
        )

    return credentials


def validate_operator_credentials_startup(settings: Settings | None = None) -> None:
    """Validate operator credential JSON eagerly during FastAPI startup."""
    cfg = settings or get_settings()
    parse_operator_credentials(cfg.ops_operator_credentials_json)


def _is_transport_allowed(request: Request, settings: Settings) -> bool:
    """Require HTTPS outside loopback development/test environments."""
    scheme = (request.url.scheme or "").lower()
    if scheme == "https":
        return True

    # Honor X-Forwarded-Proto: https ONLY if explicitly running behind a trusted proxy
    if settings.trust_proxy_headers:
        xfp = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if xfp == "https":
            return True

    # HTTP is permitted ONLY on loopback in development/test
    if settings.app_env not in {"development", "test"}:
        return False

    hostname = (request.url.hostname or "").lower()
    client_host = (request.client.host if request.client else "").lower()
    return hostname in _LOOPBACK_HOSTS and client_host in _LOOPBACK_HOSTS


def _extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def require_uncertain_resolver(
    request: Request,
    authorization: str | None = Header(default=None),
) -> AuthenticatedOperator:
    """FastAPI dependency enforcing fail-closed HTTPS + Bearer auth + ops_lead/admin RBAC."""
    settings = get_settings()

    if not _is_transport_allowed(request, settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="HTTPS is required for operator authentication outside loopback development.",
        )

    try:
        credentials = parse_operator_credentials(settings.ops_operator_credentials_json)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operator authentication configuration is invalid.",
        ) from exc

    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Operator authentication is not configured; resolve-uncertain is disabled.",
        )

    token = _extract_bearer_token(authorization)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer authentication token.",
        )

    candidate_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    matched: OperatorCredential | None = None
    for cred in credentials:
        # Always compare every entry in constant time without early exit
        if hmac.compare_digest(candidate_digest, cred.token_sha256):
            matched = cred

    if matched is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid operator authentication credentials.",
        )

    if matched.role not in RESOLVER_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient role. ops_lead or admin is required to resolve uncertain dispatches.",
        )

    return AuthenticatedOperator(
        operator_id=matched.operator_id,
        role=matched.role,
    )
