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
