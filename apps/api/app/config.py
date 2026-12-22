"""Environment-driven application configuration.

No API keys, database passwords, or cryptographic secrets are hardcoded.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve repo root .env (DELLIQ/.env) regardless of current working directory
_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_ENV_FILE = _REPO_ROOT / ".env"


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
        description="Active LLM provider ('mock' initially; real adapters added later).",
    )
    llm_model: str = "mock-deterministic-v1"
    llm_api_key: str = ""
    llm_input_cost_per_1k_inr: float = 0.0
    llm_output_cost_per_1k_inr: float = 0.0
    message_outbound_cost_inr: float = 0.0

    # --- TMS Sandbox (wired in Increment 2+) ---
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_max_requests_per_minute: int = Field(default=25, ge=1, le=30)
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

    # --- Operator Auth (scoped to resolve-uncertain endpoint in Increment 4.1) ---
    # Exact JSON array schema:
    # [{"operator_id": "operator-001", "role": "ops_lead", "token_sha256": "<64 lowercase hex>"}]
    ops_operator_credentials_json: str = Field(default="")
    trust_proxy_headers: bool = Field(default=False)

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_provider(cls, value: str) -> str:
        return str(value).strip().lower()

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        return str(value).strip().upper()

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def validate_production_secrets(self) -> None:
        """Fail fast if staging/production starts without required security secrets."""
        if self.app_env in {"staging", "production"}:
            missing = []
            if not self.pii_encryption_key:
                missing.append("PII_ENCRYPTION_KEY")
            if not self.pii_hmac_key:
                missing.append("PII_HMAC_KEY")
            if self.llm_provider != "mock" and not self.llm_api_key:
                missing.append("LLM_API_KEY")
            if missing:
                raise ValueError(
                    f"Missing required environment variables for {self.app_env}: "
                    + ", ".join(missing)
                )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
