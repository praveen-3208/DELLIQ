"""Abstract LLM provider contract and typed request/response schemas."""

from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

SupportedLanguage = Literal["en", "hi", "hinglish", "ta"]

IntentType = Literal[
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "confirm_yes",
    "confirm_no",
    "opt_out",
    "abusive",
    "off_topic",
    "discount_or_refund_request",
    "clarify",
    "human_request",
]


class LLMProviderError(RuntimeError):
    """Raised when an LLM provider is misconfigured or fails."""


class LLMRequest(BaseModel):
    """PII-redacted input passed to any LLMProvider implementation.

    IMPORTANT: Callers MUST run `redact_for_llm()` before populating `redacted_message`
    and `redacted_history`.
    """

    reason_code: str
    courier_remark: str = ""
    brand: str
    item_name: str = "shipment"
    cod_amount: int
    attempt_no: int = 1
    conversation_state: str = "awaiting_reply"
    preferred_language: str | None = None
    redacted_message: str
    redacted_history: list[dict[str, str]] = Field(default_factory=list)


class LLMResponse(BaseModel):
    """Structured output returned by any LLMProvider implementation."""

    provider: str
    model: str
    detected_language: SupportedLanguage
    intent: IntentType
    day_offset: int | None = Field(default=None, ge=0, le=3)
    slot: Literal["morning", "afternoon", "evening"] | None = None
    needs_human: bool = False
    draft_reply: str
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    input_cost_inr: Decimal = Decimal("0")
    output_cost_inr: Decimal = Decimal("0")
    estimated_cost_inr: Decimal = Decimal("0")


class LLMProvider(ABC):
    """Interface that both MockLLMProvider and future real LLM adapters implement."""

    name: str
    model: str

    @abstractmethod
    async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
        """Analyze one redacted customer turn and return a structured decision."""
