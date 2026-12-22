"""PII protection package: AES-256-GCM encryption, HMAC-SHA256 hashing, redaction."""

from app.pii.crypto import (
    PIICryptoError,
    PIICryptoService,
    generate_encryption_key,
    generate_hmac_key,
    mask_phone,
    normalize_phone,
)
from app.pii.redactor import (
    RedactionResult,
    contains_raw_pii,
    redact_for_llm,
    redact_log_data,
    redact_text_for_logs,
)

__all__ = [
    "PIICryptoError",
    "PIICryptoService",
    "RedactionResult",
    "contains_raw_pii",
    "generate_encryption_key",
    "generate_hmac_key",
    "mask_phone",
    "normalize_phone",
    "redact_for_llm",
    "redact_log_data",
    "redact_text_for_logs",
]
