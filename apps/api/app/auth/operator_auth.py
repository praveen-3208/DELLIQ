"""Fail-closed operator authentication & RBAC for `/api/ops/*` and `/api/eval/*`.

Security guarantees:
- Exact JSON array schema: `[{"operator_id", "role", "token_sha256"}]`.
- Rejects duplicate operator IDs, duplicate digests, unsupported roles, and
  invalid/uppercase/short SHA-256 digests at startup.
- Requires HTTPS for non-loopback requests; HTTP permitted only on strict
  loopback (`localhost`, `127.0.0.1`, `::1`) in development/test (`testclient`
  permitted in `test` only).
- `X-Forwarded-Proto: https` is honored ONLY when `TRUST_PROXY_HEADERS=true`,
  `request.client.host` matches `TRUSTED_PROXY_CIDRS`, and the header is a
  single unambiguous value (`https`) with no conflicting `Forwarded` proto.
- Compares candidate SHA-256 hex digests using constant-time `hmac.compare_digest`.
- Never logs Authorization headers, plaintext tokens, or token digests.
- Empty configuration fails closed with HTTP 503.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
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
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
_TEST_LOOPBACK_HOSTS: frozenset[str] = _LOOPBACK_HOSTS | {"testclient"}
_FORWARDED_PROTO_RE = re.compile(r"(?i)(?:^|[;,]\s*)proto\s*=\s*\"?([a-z]+)\"?")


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


def is_trusted_proxy_https(request: Request, settings: Settings) -> bool:
    """Return True iff request arrived over HTTPS (direct or from pinned trusted proxy).

    Fail-closed rules:
    - Honors `X-Forwarded-Proto` ONLY when `TRUST_PROXY_HEADERS=true`,
      `TRUSTED_PROXY_CIDRS` is non-empty & valid, AND `request.client.host`
      belongs to one of those CIDR networks.
    - Rejects ambiguous/spoofed multi-value `X-Forwarded-Proto` headers
      (multiple header lines or comma-separated lists).
    - Rejects conflicting RFC 7239 `Forwarded` headers specifying non-`https` proto.
    """
    scheme = (request.url.scheme or "").lower()
    if scheme == "https":
        return True

    if not settings.trust_proxy_headers:
        return False

    try:
        networks = settings.trusted_proxy_networks
    except ValueError:
        return False
    if not networks:
        return False

    client_host = (request.client.host if request.client else "").strip()
    if not client_host:
        return False
    try:
        client_ip = ipaddress.ip_address(client_host)
    except ValueError:
        return False
    if not any(client_ip in net for net in networks):
        return False

    xfp_values = request.headers.getlist("x-forwarded-proto")
    if len(xfp_values) != 1:
        return False
    xfp = xfp_values[0].strip().lower()
    if "," in xfp or xfp != "https":
        return False

    # Reject ambiguous or conflicting RFC 7239 Forwarded headers if present
    for fwd_line in request.headers.getlist("forwarded"):
        protos = [m.lower() for m in _FORWARDED_PROTO_RE.findall(fwd_line)]
        if any(p != "https" for p in protos):
            return False

    return True


def _is_transport_allowed(request: Request, settings: Settings) -> bool:
    """Require HTTPS outside loopback development/test environments."""
    if is_trusted_proxy_https(request, settings):
        return True

    # HTTP is permitted ONLY on loopback in development/test
    if settings.app_env not in {"development", "test"}:
        return False

    allowed_hosts = _TEST_LOOPBACK_HOSTS if settings.app_env == "test" else _LOOPBACK_HOSTS
    hostname = (request.url.hostname or "").lower()
    client_host = (request.client.host if request.client else "").lower()
    return hostname in allowed_hosts and client_host in allowed_hosts


def _extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def require_operator_roles(*allowed_roles: OperatorRole):
    """Build a fail-closed HTTPS + Bearer SHA-256 + RBAC FastAPI dependency."""
    allowed_set = frozenset(allowed_roles)
    if not allowed_set or not allowed_set.issubset(ALLOWED_OPERATOR_ROLES):
        raise ValueError("allowed_roles must be a non-empty subset of ALLOWED_OPERATOR_ROLES.")

    def _dependency(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> AuthenticatedOperator:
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
                detail="Operator authentication is not configured; endpoint is disabled.",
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

        if matched.role not in allowed_set:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient role permissions for this operation.",
            )

        return AuthenticatedOperator(
            operator_id=matched.operator_id,
            role=matched.role,
        )

    return _dependency


require_ops_reader = require_operator_roles("ops_agent", "ops_lead", "admin")
require_ops_agent = require_operator_roles("ops_agent", "ops_lead", "admin")
require_ops_lead = require_operator_roles("ops_lead", "admin")
require_uncertain_resolver = require_operator_roles(*sorted(RESOLVER_ROLES))  # type: ignore[arg-type]


def require_eval_api_key(
    request: Request,
    x_eval_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    """Optional env-gated API key guard for `/api/eval/*` (JSON contract unchanged).

    - When `EVAL_API_KEY` is empty and `EVAL_AUTH_REQUIRED` is False: allows requests
      to preserve external challenge-evaluator compatibility.
    - When `EVAL_AUTH_REQUIRED` is True and `EVAL_API_KEY` is empty: fails closed (503).
    - When `EVAL_API_KEY` is configured: enforces HTTPS outside loopback dev/test and
      constant-time comparison against `X-Eval-API-Key` or `Authorization: Bearer`.
    """
    settings = get_settings()
    expected = (settings.eval_api_key or "").strip()
    required = bool(settings.eval_auth_required) or settings.app_env in {
        "staging",
        "production",
    }

    if not expected and not required:
        return

    if not _is_transport_allowed(request, settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="HTTPS is required for evaluation authentication outside loopback development.",
        )

    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="EVAL_API_KEY is not configured; evaluation endpoints are disabled.",
        )

    provided = (x_eval_api_key or "").strip() or _extract_bearer_token(authorization)
    if not provided:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing evaluation API key.",
        )

    provided_digest = hashlib.sha256(provided.encode("utf-8")).hexdigest()
    expected_digest = hashlib.sha256(expected.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(provided_digest, expected_digest):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid evaluation API key.",
        )
