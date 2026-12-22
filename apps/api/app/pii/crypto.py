"""AES-256-GCM encryption at rest and HMAC-SHA256 deterministic phone hashing.

Ciphertext wire format:
    [1 byte version=0x01] [12 bytes random GCM nonce] [ciphertext + 16-byte GCM tag]
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_FORMAT_VERSION = b"\x01"
_NONCE_LEN = 12
_KEY_LEN_BYTES = 32  # 256-bit key for AES-256-GCM


class PIICryptoError(ValueError):
    """Raised on invalid encryption keys, corrupted blobs, or decryption failures."""


def generate_encryption_key() -> str:
    """Generate a random base64-encoded 32-byte key suitable for PII_ENCRYPTION_KEY."""
    return base64.b64encode(secrets.token_bytes(_KEY_LEN_BYTES)).decode("ascii")


def generate_hmac_key() -> str:
    """Generate a random hex secret suitable for PII_HMAC_KEY."""
    return secrets.token_hex(32)


def _decode_aes_key(raw_key: str) -> bytes:
    if not raw_key or not raw_key.strip():
        raise PIICryptoError("PII_ENCRYPTION_KEY is not configured.")
    key_str = raw_key.strip()
    try:
        key_bytes = base64.b64decode(key_str, validate=True)
    except Exception as exc:
        raise PIICryptoError("PII_ENCRYPTION_KEY must be valid base64.") from exc
    if len(key_bytes) != _KEY_LEN_BYTES:
        raise PIICryptoError(
            f"PII_ENCRYPTION_KEY must decode to exactly {_KEY_LEN_BYTES} bytes "
            f"(got {len(key_bytes)})."
        )
    return key_bytes


def normalize_phone(phone: str) -> str:
    """Normalize an Indian phone number to 10 digits when possible."""
    digits = re.sub(r"\D+", "", phone or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def mask_phone(phone: str) -> str:
    """Return a UI-safe masked representation such as '******1521'."""
    normalized = normalize_phone(phone)
    if len(normalized) < 4:
        return "******"
    return f"{'*' * (len(normalized) - 4)}{normalized[-4:]}"


class PIICryptoService:
    """Application-level AES-256-GCM encryption + HMAC-SHA256 hashing service."""

    def __init__(self, encryption_key_b64: str, hmac_key: str) -> None:
        key_bytes = _decode_aes_key(encryption_key_b64)
        if not hmac_key or not hmac_key.strip():
            raise PIICryptoError("PII_HMAC_KEY is not configured.")
        self._aesgcm = AESGCM(key_bytes)
        self._hmac_key = hmac_key.strip().encode("utf-8")

    def encrypt_text(self, plaintext: str, *, associated_data: str | None = None) -> bytes:
        """Encrypt UTF-8 plaintext using AES-256-GCM with a fresh random 96-bit nonce."""
        nonce = secrets.token_bytes(_NONCE_LEN)
        aad = associated_data.encode("utf-8") if associated_data is not None else None
        ciphertext = self._aesgcm.encrypt(nonce, plaintext.encode("utf-8"), aad)
        return _FORMAT_VERSION + nonce + ciphertext

    def decrypt_text(self, blob: bytes, *, associated_data: str | None = None) -> str:
        """Decrypt AES-256-GCM ciphertext produced by encrypt_text."""
        if not blob or len(blob) < 1 + _NONCE_LEN + 16:
            raise PIICryptoError("Encrypted payload is truncated or empty.")
        if blob[:1] != _FORMAT_VERSION:
            raise PIICryptoError("Unsupported ciphertext format version.")
        nonce = blob[1 : 1 + _NONCE_LEN]
        ciphertext = blob[1 + _NONCE_LEN :]
        aad = associated_data.encode("utf-8") if associated_data is not None else None
        try:
            plaintext = self._aesgcm.decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise PIICryptoError(
                "Decryption failed: authentication tag mismatch."
            ) from exc
        return plaintext.decode("utf-8")

    def hash_phone(self, phone: str) -> str:
        """Compute deterministic HMAC-SHA256 hex digest of a normalized phone number."""
        normalized = normalize_phone(phone)
        if not normalized:
            raise PIICryptoError("Cannot hash an empty phone number.")
        return hmac.new(
            self._hmac_key, normalized.encode("utf-8"), hashlib.sha256
        ).hexdigest()
