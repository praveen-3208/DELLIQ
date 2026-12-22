"""Authentication and authorization helpers (scoped to resolve-uncertain in 4.1)."""

from app.auth.operator_auth import (
    ALLOWED_OPERATOR_ROLES,
    RESOLVER_ROLES,
    AuthenticatedOperator,
    OperatorCredential,
    parse_operator_credentials,
    require_uncertain_resolver,
    validate_operator_credentials_startup,
)

__all__ = [
    "ALLOWED_OPERATOR_ROLES",
    "RESOLVER_ROLES",
    "AuthenticatedOperator",
    "OperatorCredential",
    "parse_operator_credentials",
    "require_uncertain_resolver",
    "validate_operator_credentials_startup",
]
