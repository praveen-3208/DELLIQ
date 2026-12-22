"""Factory selecting the configured LLMProvider from environment settings."""

from __future__ import annotations

from app.config import Settings, get_settings
from app.llm.base import LLMProvider, LLMProviderError
from app.llm.mock import MockLLMProvider


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    """Instantiate the active LLM provider based on `LLM_PROVIDER`."""
    cfg = settings or get_settings()
    provider = cfg.llm_provider.strip().lower()

    if provider == "mock":
        return MockLLMProvider(model=cfg.llm_model or "mock-deterministic-v1")

    if provider in {"gemini", "openai"}:
        raise LLMProviderError(
            f"LLM_PROVIDER='{provider}' adapter is planned for a later increment. "
            "Set LLM_PROVIDER=mock for Increment 1."
        )

    raise LLMProviderError(
        f"Unsupported LLM_PROVIDER='{provider}'. Expected 'mock' (or future 'gemini'/'openai')."
    )
