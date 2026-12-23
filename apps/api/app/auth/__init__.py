"""Authentication and authorization helpers (scoped to resolve-uncertain in 4.1)."""

from app.auth.operator_auth import (
    ALLOWED_OPERATOR_ROLES,
    RESOLVER_ROLES,
    AuthenticatedOperator,
    OperatorCredential,
    parse_operator_credentials,
    require_eval_api_key,
    require_operator_roles,
    require_ops_agent,
    require_ops_lead,
    require_ops_reader,
    require_uncertain_resolver,
    validate_operator_credentials_startup,
)

__all__ = [
    "ALLOWED_OPERATOR_ROLES",
    "RESOLVER_ROLES",
    "AuthenticatedOperator",
    "OperatorCredential",
    "parse_operator_credentials",
    "require_eval_api_key",
    "require_operator_roles",
    "require_ops_agent",
    "require_ops_lead",
    "require_ops_reader",
    "require_uncertain_resolver",
    "validate_operator_credentials_startup",
]
