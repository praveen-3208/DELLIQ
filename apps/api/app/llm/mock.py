"""Deterministic zero-cost mock LLM provider for Increment 1 & offline testing.

NOTE: This is intentionally a lightweight stub fulfilling the `LLMProvider` contract.
The full conversation agent, policy engine, and multilingual slot/date logic will be
implemented in Increment 3.
"""

from __future__ import annotations

import re
from decimal import Decimal

from app.llm.base import LLMProvider, LLMRequest, LLMResponse, SupportedLanguage

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_HINGLISH_HINTS = (
    "haan",
    "nahi",
    "kal",
    "parso",
    "bhej",
    "bhai",
    "chahiye",
    "galat",
    "karo",
    "sahi",
    "shaam",
    "subah",
    "dopahar",
)

_DEFAULT_REPLIES: dict[SupportedLanguage, str] = {
    "en": "Thanks for your message regarding your delivery. Please share how you would like to proceed.",
    "hi": "आपकी डिलीवरी से जुड़े संदेश के लिए धन्यवाद। कृपया बताएं कि आप आगे क्या करना चाहते हैं।",
    "hinglish": "Aapke delivery message ke liye shukriya. Kripya batayein aap kaise proceed karna chahte hain.",
    "ta": "உங்கள் டெலிவரி தொடர்பான செய்திக்கு நன்றி. அடுத்து என்ன செய்ய விரும்புகிறீர்கள் என்பதைத் தெரிவிக்கவும்.",
}


def _detect_language(text: str, preferred_language: str | None) -> SupportedLanguage:
    if _TAMIL_RE.search(text):
        return "ta"
    if _DEVANAGARI_RE.search(text):
        return "hi"
    lowered = text.lower()
    if any(word in lowered for word in _HINGLISH_HINTS):
        return "hinglish"
    if preferred_language in ("en", "hi", "hinglish", "ta"):
        return preferred_language  # type: ignore[return-value]
    return "en"


class MockLLMProvider(LLMProvider):
    """Zero-cost deterministic provider enabled via LLM_PROVIDER=mock."""

    def __init__(self, model: str = "mock-deterministic-v1") -> None:
        self.name = "mock"
        self.model = model

    async def analyze_turn(self, request: LLMRequest) -> LLMResponse:
        language = _detect_language(
            request.redacted_message, request.preferred_language
        )
        return LLMResponse(
            provider=self.name,
            model=self.model,
            detected_language=language,
            intent="clarify",
            needs_human=False,
            draft_reply=_DEFAULT_REPLIES[language],
            input_tokens=0,
            output_tokens=0,
            estimated_cost_inr=Decimal("0"),
        )
