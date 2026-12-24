"""Environment-driven application configuration.

No API keys, database passwords, or cryptographic secrets are hardcoded.
"""

from __future__ import annotations

import ipaddress
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve repo root .env (DELLIQ/.env) regardless of current working directory
_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_ENV_FILE = _REPO_ROOT / ".env"


_LOOPBACK_LLM_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
_DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$"
)
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")

# Single source of truth for bounded synchronous LLM attempt/retry limits
MAX_LLM_TIMEOUT_SECONDS: float = 30.0
MAX_LLM_RETRIES: int = 3
MAX_LLM_BACKOFF_SECONDS: float = 4.0
ORCHESTRATOR_LLM_MARGIN_SECONDS: float = 2.0
# Exact mathematical worst case: 30s * (3 + 1) + 3 * 4s + 2s = 134.0s
MAX_ORCHESTRATOR_LLM_TIMEOUT_SECONDS: float = (
    MAX_LLM_TIMEOUT_SECONDS * (MAX_LLM_RETRIES + 1)
    + MAX_LLM_RETRIES * MAX_LLM_BACKOFF_SECONDS
    + ORCHESTRATOR_LLM_MARGIN_SECONDS
)


def validate_llm_base_url(raw_url: str, *, allow_loopback_http: bool) -> str:
    """Validate LLM_BASE_URL: HTTPS required outside loopback dev/test."""
    cleaned = str(raw_url or "").strip().rstrip("/")
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()

    if scheme not in {"https", "http"} or not host:
        raise ValueError("LLM_BASE_URL must be a valid https:// or loopback http:// URL.")
    if parsed.username or parsed.password:
        raise ValueError("LLM_BASE_URL must not contain embedded credentials.")
    if parsed.query or parsed.fragment:
        raise ValueError("LLM_BASE_URL must not contain query parameters or fragments.")
    if scheme == "http":
        if not (allow_loopback_http and host in _LOOPBACK_LLM_HOSTS):
            raise ValueError(
                "LLM_BASE_URL must use https:// outside loopback development/test environments."
            )
    return cleaned


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=(str(_DEFAULT_ENV_FILE), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application ---
    app_name: str = "DELLIQ – Intelligent Delivery Rescue"
    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_debug: bool = False
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    log_level: str = "INFO"

    # --- Database ---
    # Supplied via DATABASE_URL environment variable (no embedded real credentials).
    database_url: str = Field(
        default="postgresql+psycopg://localhost:5432/delliq",
        description="SQLAlchemy database URL (PostgreSQL in pilot/production).",
    )
    db_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    db_pool_timeout_seconds: float = Field(default=10.0, gt=0, le=60.0)
    db_statement_timeout_ms: int = Field(default=30000, ge=1000, le=300000)

    # --- PII Protection ---
    # Kept empty by default; must be configured via env before encrypting real PII.
    pii_encryption_key: str = Field(
        default="",
        description="Base64-encoded 32-byte key for AES-256-GCM encryption.",
    )
    pii_hmac_key: str = Field(
        default="",
        description="Secret key for deterministic HMAC-SHA256 phone hashing.",
    )

    # --- LLM Provider ---
    llm_provider: str = Field(
        default="mock",
        description="Active LLM provider ('mock' default; 'openai' supported via Responses API).",
    )
    llm_model: str = "mock-deterministic-v1"
    llm_api_key: str = ""
    llm_base_url: str = Field(
        default="https://api.openai.com/v1",
        description="Base URL for OpenAI-compatible Responses API.",
    )
    llm_timeout_seconds: float = Field(default=10.0, gt=0, le=MAX_LLM_TIMEOUT_SECONDS)
    llm_max_retries: int = Field(default=1, ge=0, le=MAX_LLM_RETRIES)
    llm_max_output_tokens: int = Field(default=250, ge=32, le=1000)
    llm_input_cost_per_1k_inr: float = Field(default=0.0, ge=0.0)
    llm_output_cost_per_1k_inr: float = Field(default=0.0, ge=0.0)
    message_outbound_cost_inr: float = Field(default=0.0, ge=0.0)

    # --- TMS Sandbox (wired in Increment 2+) ---
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_max_requests_per_minute: int = Field(default=25, ge=1, le=30)
    tms_webhook_enabled: bool = Field(default=True)
    tms_webhook_secret: str = ""

    # --- Operational Policies (wired in Increment 3+) ---
    timezone: str = "Asia/Kolkata"
    reminder_delay_minutes: int = Field(default=20, ge=1)
    handoff_delay_minutes: int = Field(default=20, ge=1)
    max_reminders: int = Field(default=1, ge=0, le=1)
    cost_alert_threshold_inr: float = Field(default=10.0, gt=0)

    # --- Increment 4.1 Outbox Lease & Dispatch Deadlines ---
    outbox_dispatch_deadline_seconds: float = Field(default=20.0, gt=0, le=60.0)
    outbox_lease_ttl_seconds: int = Field(default=90, ge=30, le=600)

    # --- Phase 6.1 Background Worker Resilience ---
    worker_heartbeat_path: str = Field(default="/tmp/delliq-worker-heartbeat.json")
    worker_max_backoff_seconds: float = Field(default=300.0, ge=1.0, le=3600.0)
    worker_heartbeat_interval_seconds: float = Field(default=15.0, ge=1.0, le=60.0)

    # --- Operator Auth (protects all /api/ops/* endpoints in Increment 5C.2) ---
    # Exact JSON array schema:
    # [{"operator_id": "operator-001", "role": "ops_lead", "token_sha256": "<64 lowercase hex>"}]
    ops_operator_credentials_json: str = Field(default="")
    trust_proxy_headers: bool = Field(default=False)
    # Comma-separated IP/CIDR allowlist of trusted reverse proxies (empty = trust NO proxy).
    trusted_proxy_cidrs: str = Field(default="")

    # --- Optional Evaluation Hook Auth (REQUIRED in staging/production) ---
    eval_api_key: str = Field(default="")
    eval_auth_required: bool = Field(default=False)
    # --- Separate read-only Evaluator Login ---
    evaluator_token_sha256: str = Field(default="")

    # --- Optional Production Reverse-Proxy Metadata (enforced on proxy in prod Compose) ---
    domain: str = Field(default="")
    acme_email: str = Field(default="")

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_provider(cls, value: str) -> str:
        return str(value).strip().lower()

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        return str(value).strip().upper()

    @field_validator("llm_base_url", mode="before")
    @classmethod
    def _validate_llm_base_url(cls, value: str) -> str:
        cleaned = str(value).strip().rstrip("/")
        parsed = urlparse(cleaned)
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").lower()
        if scheme not in {"https", "http"} or not host:
            raise ValueError("LLM_BASE_URL must be a valid https:// or http:// URL.")
        if parsed.username or parsed.password:
            raise ValueError("LLM_BASE_URL must not contain embedded credentials.")
        if parsed.query or parsed.fragment:
            raise ValueError("LLM_BASE_URL must not contain query parameters or fragments.")
        return cleaned

    def validate_llm_config(self) -> None:
        """Fail fast if LLM_PROVIDER=openai is enabled without required key/model/HTTPS."""
        if self.llm_provider == "openai":
            if not self.llm_api_key.strip():
                raise ValueError(
                    "Missing required environment variable LLM_API_KEY for LLM_PROVIDER=openai."
                )
            model = self.llm_model.strip()
            if not model or model == "mock-deterministic-v1":
                raise ValueError(
                    "Set LLM_MODEL to a supported OpenAI model when LLM_PROVIDER=openai."
                )
            validate_llm_base_url(
                self.llm_base_url,
                allow_loopback_http=self.app_env in {"development", "test"},
            )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def trusted_proxy_networks(
        self,
    ) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        """Parse comma-separated TRUSTED_PROXY_CIDRS into IPv4/IPv6 networks."""
        raw = (self.trusted_proxy_cidrs or "").strip()
        if not raw:
            return ()
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for entry in raw.split(","):
            cidr = entry.strip()
            if not cidr:
                continue
            try:
                networks.append(ipaddress.ip_network(cidr, strict=False))
            except ValueError as exc:
                raise ValueError(
                    f"Invalid IP or CIDR entry '{cidr}' in TRUSTED_PROXY_CIDRS."
                ) from exc
        return tuple(networks)

    def validate_production_secrets(self) -> None:
        """Fail fast if staging/production starts without required security secrets/policy."""
        # Always validate CIDR syntax when configured
        networks = self.trusted_proxy_networks
        if self.trust_proxy_headers and not networks:
            raise ValueError(
                "TRUSTED_PROXY_CIDRS must be non-empty when TRUST_PROXY_HEADERS=true."
            )

        if self.domain.strip() and not _DOMAIN_RE.match(self.domain.strip()):
            raise ValueError("DOMAIN must be a bare fully qualified hostname (no scheme/path/port).")
        if self.acme_email.strip() and not _EMAIL_RE.match(self.acme_email.strip()):
            raise ValueError("ACME_EMAIL must be a valid email address.")

        if self.app_env in {"staging", "production"}:
            missing = []
            if not self.pii_encryption_key:
                missing.append("PII_ENCRYPTION_KEY")
            if not self.pii_hmac_key:
                missing.append("PII_HMAC_KEY")
            if self.llm_provider != "mock" and not self.llm_api_key:
                missing.append("LLM_API_KEY")
            if not self.eval_auth_required:
                missing.append("EVAL_AUTH_REQUIRED=true")
            if not (self.eval_api_key or "").strip():
                missing.append("EVAL_API_KEY")
            if self.app_env == "production":
                if not (self.ops_operator_credentials_json or "").strip():
                    missing.append("OPS_OPERATOR_CREDENTIALS_JSON")
                if self.tms_webhook_enabled and not (self.tms_webhook_secret or "").strip():
                    missing.append("TMS_WEBHOOK_SECRET")
            if missing:
                raise ValueError(
                    f"Missing required environment variables for {self.app_env}: "
                    + ", ".join(missing)
                )

            origins = self.cors_origin_list
            if "*" in origins:
                raise ValueError(
                    f"Wildcard CORS_ORIGINS='*' is forbidden in {self.app_env}."
                )
            for origin in origins:
                parsed = urlparse(origin)
                if parsed.scheme.lower() != "https" or not parsed.hostname:
                    raise ValueError(
                        f"CORS_ORIGINS entries must use https:// in {self.app_env}: '{origin}'."
                    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
