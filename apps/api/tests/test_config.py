"""Configuration loading and production-secret validation tests."""

from __future__ import annotations

import pytest

from app.config import Settings


def test_default_settings_use_mock_llm_and_no_hardcoded_secrets() -> None:
    settings = Settings(_env_file=None)
    assert settings.llm_provider == "mock"
    assert settings.tms_api_key == ""
    assert settings.llm_api_key == ""
    assert settings.pii_encryption_key == ""
    assert settings.pii_hmac_key == ""
    assert settings.tms_max_requests_per_minute == 25
    assert settings.max_reminders == 1
    assert settings.cost_alert_threshold_inr == 10.0


def test_production_requires_security_secrets() -> None:
    settings = Settings(_env_file=None, app_env="production", llm_provider="mock")
    with pytest.raises(ValueError, match="PII_ENCRYPTION_KEY"):
        settings.validate_production_secrets()


def test_production_requires_llm_key_when_not_mock() -> None:
    settings = Settings(
        _env_file=None,
        app_env="production",
        pii_encryption_key="dummy-enc",
        pii_hmac_key="dummy-hmac",
        llm_provider="gemini",
        llm_api_key="",
    )
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        settings.validate_production_secrets()


def test_cors_origins_parsing_and_provider_normalization() -> None:
    settings = Settings(
        _env_file=None,
        llm_provider="  MOCK ",
        log_level="debug",
        cors_origins="http://localhost:3000, https://ops.example.com ",
    )
    assert settings.llm_provider == "mock"
    assert settings.log_level == "DEBUG"
    assert settings.cors_origin_list == [
        "http://localhost:3000",
        "https://ops.example.com",
    ]


def _valid_prod_kwargs(**overrides):
    base = {
        "_env_file": None,
        "app_env": "production",
        "pii_encryption_key": "dummy-enc",
        "pii_hmac_key": "dummy-hmac",
        "llm_provider": "mock",
        "eval_auth_required": True,
        "eval_api_key": "strong-key",
        "ops_operator_credentials_json": (
            '[{"operator_id":"op-1","role":"ops_lead","token_sha256":"' + ("a" * 64) + '"}]'
        ),
        "tms_webhook_enabled": True,
        "tms_webhook_secret": "webhook-secret-placeholder",
        "trust_proxy_headers": True,
        "trusted_proxy_cidrs": "172.30.0.10/32",
        "cors_origins": "https://ops.example.com",
        "domain": "ops.example.com",
        "acme_email": "ops@example.com",
    }
    base.update(overrides)
    return base


def test_staging_and_production_require_eval_auth_and_forbid_wildcard_cors() -> None:
    for env in ("staging", "production"):
        settings_no_eval = Settings(
            **_valid_prod_kwargs(
                app_env=env, eval_auth_required=False, eval_api_key=""
            )
        )
        with pytest.raises(ValueError, match="EVAL_AUTH_REQUIRED"):
            settings_no_eval.validate_production_secrets()

        settings_wildcard = Settings(
            **_valid_prod_kwargs(app_env=env, cors_origins="*")
        )
        with pytest.raises(ValueError, match="CORS_ORIGINS"):
            settings_wildcard.validate_production_secrets()

        settings_http_cors = Settings(
            **_valid_prod_kwargs(app_env=env, cors_origins="http://ops.example.com")
        )
        with pytest.raises(ValueError, match="https://"):
            settings_http_cors.validate_production_secrets()

        Settings(**_valid_prod_kwargs(app_env=env)).validate_production_secrets()


def test_production_requires_operator_creds_and_webhook_secret() -> None:
    # Missing OPS_OPERATOR_CREDENTIALS_JSON in production -> rejected
    with pytest.raises(ValueError, match="OPS_OPERATOR_CREDENTIALS_JSON"):
        Settings(
            **_valid_prod_kwargs(ops_operator_credentials_json="")
        ).validate_production_secrets()

    # Missing TMS_WEBHOOK_SECRET when webhooks enabled -> rejected
    with pytest.raises(ValueError, match="TMS_WEBHOOK_SECRET"):
        Settings(
            **_valid_prod_kwargs(tms_webhook_enabled=True, tms_webhook_secret="")
        ).validate_production_secrets()

    # Polling-only deployment with TMS_WEBHOOK_ENABLED=false allowed without secret
    Settings(
        **_valid_prod_kwargs(tms_webhook_enabled=False, tms_webhook_secret="")
    ).validate_production_secrets()


def test_trust_proxy_headers_requires_non_empty_cidrs() -> None:
    with pytest.raises(ValueError, match="TRUSTED_PROXY_CIDRS"):
        Settings(
            _env_file=None,
            app_env="development",
            trust_proxy_headers=True,
            trusted_proxy_cidrs="",
        ).validate_production_secrets()


def test_invalid_trusted_proxy_cidr_rejected() -> None:
    settings = Settings(_env_file=None, trusted_proxy_cidrs="not-a-cidr")
    with pytest.raises(ValueError, match="TRUSTED_PROXY_CIDRS"):
        settings.validate_production_secrets()


@pytest.mark.parametrize("bad_domain", ["https://ops.example.com", "ops.example.com/path", "ops.example.com:443", "localhost"])
def test_invalid_domain_rejected(bad_domain: str) -> None:
    with pytest.raises(ValueError, match="DOMAIN"):
        Settings(**_valid_prod_kwargs(domain=bad_domain)).validate_production_secrets()


@pytest.mark.parametrize("bad_email", ["not-an-email", "ops@", "@example.com", "ops@localhost"])
def test_invalid_acme_email_rejected(bad_email: str) -> None:
    with pytest.raises(ValueError, match="ACME_EMAIL"):
        Settings(**_valid_prod_kwargs(acme_email=bad_email)).validate_production_secrets()


def test_migration_settings_do_not_require_api_only_secrets_in_production() -> None:
    # Alembic env.py only consumes DATABASE_URL and never invokes validate_production_secrets().
    settings = Settings(
        _env_file=None,
        app_env="production",
        database_url="postgresql+psycopg://postgres:dummy@db:5432/delliq",
    )
    assert settings.app_env == "production"
    assert settings.database_url.endswith("/delliq")
