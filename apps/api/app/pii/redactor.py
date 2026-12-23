"""Deterministic pre-LLM and log PII redaction utilities.

Ensures customer phone numbers, emails, pincodes, and raw address details never
enter third-party LLM prompts or application logs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# Indian mobile numbers: optional +91 / 91 / 0 prefix, 10 digits starting with 6-9
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?91[\s\-]?|0)?([6-9]\d{4}[\s\-]?\d{5}|[6-9]\d{2}[\s\-]?\d{3}[\s\-]?\d{4})(?!\d)"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
# 5- or 6-digit Indian pincodes (catches truncated bad pincodes like 41102 too)
_PINCODE_RE = re.compile(r"(?<!\d)[1-8]\d{4,5}(?!\d)")

# Structured address markers observed in English, Hinglish, Hindi, and Tamil
_ADDRESS_PREFIX_RE = re.compile(
    r"(?i)\b(?:flat|house|h\.?\s*no\.?|plot|door|apt|apartment|block|sector|lane|road|"
    r"street|cross|nagar|colony|extension|near|landmark|opp(?:osite)?|behind)\b"
    r"[^.!?\n।]*"
)
_MULTILINGUAL_ADDRESS_RE = re.compile(
    r"(?:(?:पता|मकान|लैंडमार्क|पास)\s*[:\-]?\s*[^.!?\n।]+)|"
    r"(?:(?:முகவரி|அருகில்|பின்கோடு)\s*[:\-]?\s*[^.!?\n]+)"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+")

_SENSITIVE_LOG_KEYS = frozenset(
    {
        "phone",
        "customer_phone",
        "customer_phone_enc",
        "mobile",
        "email",
        "address",
        "address_line1",
        "address_line1_enc",
        "pending_address_enc",
        "line1",
        "landmark",
        "authorization",
        "api_key",
        "tms_api_key",
        "llm_api_key",
        "pii_encryption_key",
        "pii_hmac_key",
        "password",
        "secret",
        "token",
        "operator_token",
        "token_sha256",
        "ops_operator_credentials_json",
        "eval_api_key",
        "x-eval-api-key",
    }
)


@dataclass(slots=True)
class RedactionResult:
    """Sanitized text safe for LLM calls alongside counts of redacted items."""

    redacted_text: str
    redacted_counts: dict[str, int] = field(default_factory=dict)

    @property
    def had_pii(self) -> bool:
        return sum(self.redacted_counts.values()) > 0


def _sub_and_count(pattern: re.Pattern[str], replacement: str, text: str) -> tuple[str, int]:
    count = 0

    def _repl(_match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return replacement

    return pattern.sub(_repl, text), count


def redact_for_llm(text: str) -> RedactionResult:
    """Redact phones, emails, address segments, and pincodes before any LLM call."""
    if not text:
        return RedactionResult(redacted_text="", redacted_counts={})

    counts: dict[str, int] = {}
    sanitized = text

    sanitized, n = _sub_and_count(_EMAIL_RE, "<EMAIL>", sanitized)
    if n:
        counts["email"] = n

    sanitized, n = _sub_and_count(_PHONE_RE, "<PHONE>", sanitized)
    if n:
        counts["phone"] = n

    sanitized, n = _sub_and_count(_ADDRESS_PREFIX_RE, "<ADDR_SEGMENT>", sanitized)
    if n:
        counts["address_segment"] = counts.get("address_segment", 0) + n

    sanitized, n = _sub_and_count(_MULTILINGUAL_ADDRESS_RE, "<ADDR_SEGMENT>", sanitized)
    if n:
        counts["address_segment"] = counts.get("address_segment", 0) + n

    sanitized, n = _sub_and_count(_PINCODE_RE, "<PINCODE>", sanitized)
    if n:
        counts["pincode"] = n

    return RedactionResult(redacted_text=sanitized, redacted_counts=counts)


def contains_raw_pii(text: str) -> bool:
    """Return True if text appears to contain an unredacted phone, email, or pincode."""
    if not text:
        return False
    return bool(
        _EMAIL_RE.search(text)
        or _PHONE_RE.search(text)
        or _PINCODE_RE.search(text)
    )


def redact_text_for_logs(text: str) -> str:
    """Strip PII and bearer secrets from free-form log messages."""
    if not text:
        return text
    out = _BEARER_RE.sub("Bearer <REDACTED>", text)
    return redact_for_llm(out).redacted_text


def redact_log_data(data: Any) -> Any:
    """Recursively redact sensitive keys and string values in structured log dicts."""
    if isinstance(data, dict):
        sanitized: dict[str, Any] = {}
        for key, value in data.items():
            if str(key).strip().lower() in _SENSITIVE_LOG_KEYS:
                sanitized[key] = "<REDACTED>"
            else:
                sanitized[key] = redact_log_data(value)
        return sanitized
    if isinstance(data, list):
        return [redact_log_data(item) for item in data]
    if isinstance(data, str):
        return redact_text_for_logs(data)
    return data
