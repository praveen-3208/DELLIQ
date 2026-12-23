"""Configurable LLM provider factory and MockLLMProvider contract tests."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.config import Settings
from app.llm import (
    LLMProviderError,
    LLMRequest,
    MockLLMProvider,
    OpenAILLMProvider,
    get_llm_provider,
)


def test_factory_returns_mock_provider_by_default() -> None:
    provider = get_llm_provider(Settings(_env_file=None, llm_provider="mock"))
    assert isinstance(provider, MockLLMProvider)
    assert provider.name == "mock"


def test_factory_instantiates_openai_when_configured_and_fails_closed_without_key() -> None:
    with pytest.raises(LLMProviderError, match="LLM_API_KEY"):
        get_llm_provider(
            Settings(_env_file=None, llm_provider="openai", llm_model="gpt-configured")
        )

    provider = get_llm_provider(
        Settings(
            _env_file=None,
            llm_provider="openai",
            llm_model="gpt-configured",
            llm_api_key="sk-test-fake",
        )
    )
    assert isinstance(provider, OpenAILLMProvider)
    assert provider.name == "openai"
    assert provider.model == "gpt-configured"


def test_factory_rejects_unimplemented_gemini_provider_cleanly() -> None:
    with pytest.raises(LLMProviderError, match="later increment"):
        get_llm_provider(Settings(_env_file=None, llm_provider="gemini"))


def test_factory_rejects_unknown_provider() -> None:
    with pytest.raises(LLMProviderError, match="Unsupported LLM_PROVIDER"):
        get_llm_provider(Settings(_env_file=None, llm_provider="unknown-llm"))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message,preferred,expected_lang",
    [
        ("Please deliver tomorrow evening", None, "en"),
        ("हाँ चाहिए, कल शाम भेज दीजिए", None, "hi"),
        ("Haan bhaiya, parso dopahar bhej do", "hi", "hinglish"),
        ("ஆம் வேண்டும், நாளை காலை வாருங்கள்", None, "ta"),
    ],
)
async def test_mock_provider_returns_structured_zero_cost_response(
    message: str, preferred: str | None, expected_lang: str
) -> None:
    provider = MockLLMProvider()
    req = LLMRequest(
        reason_code="CUSTOMER_NOT_REACHABLE",
        brand="boAt",
        item_name="Wireless earbuds",
        cod_amount=649,
        preferred_language=preferred,
        redacted_message=message,
    )
    resp = await provider.analyze_turn(req)
    assert resp.provider == "mock"
    assert resp.detected_language == expected_lang
    assert resp.estimated_cost_inr == Decimal("0")
    assert resp.input_tokens == 0
    assert resp.output_tokens == 0
    assert resp.draft_reply
