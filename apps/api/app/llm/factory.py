"""Factory selecting the configured LLMProvider from environment settings."""

from __future__ import annotations

from app.config import Settings, get_settings
from app.llm.base import LLMProvider, LLMProviderError
from app.llm.mock import MockLLMProvider
from app.llm.openai_provider import OpenAILLMProvider


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    """Instantiate the active LLM provider based on `LLM_PROVIDER`."""
    cfg = settings or get_settings()
    provider = cfg.llm_provider.strip().lower()

    if provider == "mock":
        return MockLLMProvider(model=cfg.llm_model or "mock-deterministic-v1")

    if provider == "openai":
        return OpenAILLMProvider(
            api_key=cfg.llm_api_key,
            model=cfg.llm_model,
            base_url=cfg.llm_base_url,
            timeout_seconds=cfg.llm_timeout_seconds,
            max_retries=cfg.llm_max_retries,
            max_output_tokens=cfg.llm_max_output_tokens,
            input_cost_per_1k_inr=cfg.llm_input_cost_per_1k_inr,
            output_cost_per_1k_inr=cfg.llm_output_cost_per_1k_inr,
            allow_loopback_http=cfg.app_env in {"development", "test"},
        )

    if provider == "gemini":
        raise LLMProviderError(
            "LLM_PROVIDER='gemini' adapter is planned for a later increment. "
            "Supported values: 'mock', 'openai'."
        )

    raise LLMProviderError(
        f"Unsupported LLM_PROVIDER='{provider}'. Expected 'mock' or 'openai'."
    )
