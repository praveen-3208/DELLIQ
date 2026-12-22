"""PII encryption, hashing, masking, pre-LLM redaction, and log-redaction tests."""

from __future__ import annotations

import base64
import json
import logging

import pytest

from app.logging_config import PIISafeJSONFormatter
from app.pii.crypto import (
    PIICryptoError,
    PIICryptoService,
    generate_encryption_key,
    generate_hmac_key,
    mask_phone,
    normalize_phone,
)
from app.pii.redactor import contains_raw_pii, redact_for_llm, redact_log_data


def test_aes_gcm_roundtrip_multilingual(crypto_service: PIICryptoService) -> None:
    samples = [
        "9876543210",
        "Flat 302, Shanti Apartments, Sector 21, near SBI ATM",
        "मकान 14, ग्रीन पार्क, नई दिल्ली",
        "பிளாட் 9, அண்ணா சாலை, சென்னை",
    ]
    for sample in samples:
        blob = crypto_service.encrypt_text(sample, associated_data="awb:DLV100")
        assert sample.encode("utf-8") not in blob
        assert crypto_service.decrypt_text(blob, associated_data="awb:DLV100") == sample


def test_aes_gcm_uses_unique_nonces(crypto_service: PIICryptoService) -> None:
    b1 = crypto_service.encrypt_text("9876543210")
    b2 = crypto_service.encrypt_text("9876543210")
    assert b1 != b2
    assert crypto_service.decrypt_text(b1) == "9876543210"
    assert crypto_service.decrypt_text(b2) == "9876543210"


def test_aes_gcm_rejects_tampering_and_wrong_key_and_wrong_aad(
    crypto_service: PIICryptoService,
) -> None:
    blob = bytearray(crypto_service.encrypt_text("secret address", associated_data="a1"))
    blob[-1] ^= 0xFF
    with pytest.raises(PIICryptoError, match="authentication tag"):
        crypto_service.decrypt_text(bytes(blob), associated_data="a1")

    valid_blob = crypto_service.encrypt_text("secret address", associated_data="a1")
    with pytest.raises(PIICryptoError, match="authentication tag"):
        crypto_service.decrypt_text(valid_blob, associated_data="a2")

    other = PIICryptoService(generate_encryption_key(), generate_hmac_key())
    with pytest.raises(PIICryptoError, match="authentication tag"):
        other.decrypt_text(valid_blob, associated_data="a1")


def test_aes_key_validation() -> None:
    short_key = base64.b64encode(b"too-short").decode("ascii")
    with pytest.raises(PIICryptoError, match="32 bytes"):
        PIICryptoService(short_key, "hmac-secret")


def test_hmac_phone_normalization_and_determinism(
    crypto_service: PIICryptoService,
) -> None:
    assert normalize_phone("+91 98765-43210") == "9876543210"
    assert normalize_phone("09876543210") == "9876543210"
    h1 = crypto_service.hash_phone("9876543210")
    h2 = crypto_service.hash_phone("+91 98765 43210")
    h3 = crypto_service.hash_phone("9123456789")
    assert h1 == h2
    assert h1 != h3
    assert len(h1) == 64


def test_mask_phone() -> None:
    assert mask_phone("9167021521") == "******1521"
    assert mask_phone("+91 91670 21521") == "******1521"
    assert mask_phone("12") == "******"


@pytest.mark.parametrize(
    "raw_text,forbidden_substrings",
    [
        (
            "Call me on +91 98765 43210 or mail user@example.com",
            ["98765", "43210", "user@example.com"],
        ),
        (
            "The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
            ["Flat 302", "Shanti Apartments", "SBI ATM", "560038"],
        ),
        (
            "Address galat hai. Flat 302, Shanti Apartments, Sector 21, Reliance Fresh ke paas, pincode 41102",
            ["Flat 302", "Reliance Fresh", "41102"],
        ),
        (
            "முகவரி தவறு. Plot 9, Lane 4, Shivaji Colony, SBI ATM அருகில், பின்கோடு 600020",
            ["Plot 9", "Shivaji Colony", "600020"],
        ),
    ],
)
def test_redact_for_llm_strips_pii(
    raw_text: str, forbidden_substrings: list[str]
) -> None:
    result = redact_for_llm(raw_text)
    assert result.had_pii is True
    assert contains_raw_pii(result.redacted_text) is False
    for secret in forbidden_substrings:
        assert secret not in result.redacted_text


def test_log_redaction_and_json_formatter() -> None:
    data = {
        "awb": "DLV123",
        "phone": "9876543210",
        "address_line1": "Flat 302, MG Road",
        "tms_api_key": "super-secret-key",
        "nested": [{"note": "Retry Bearer abc.def.ghi for 9123456789"}],
    }
    cleaned = redact_log_data(data)
    assert cleaned["awb"] == "DLV123"
    assert cleaned["phone"] == "<REDACTED>"
    assert cleaned["address_line1"] == "<REDACTED>"
    assert cleaned["tms_api_key"] == "<REDACTED>"
    assert "abc.def.ghi" not in cleaned["nested"][0]["note"]
    assert "9123456789" not in cleaned["nested"][0]["note"]

    formatter = PIISafeJSONFormatter()
    record = logging.LogRecord(
        name="delliq.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Outbound call Bearer tok123 for phone 9876543210",
        args=(),
        exc_info=None,
    )
    record.context = {"line1": "House 14, Green Park"}  # type: ignore[attr-defined]
    rendered = formatter.format(record)
    parsed = json.loads(rendered)
    assert "tok123" not in parsed["message"]
    assert "9876543210" not in parsed["message"]
    assert parsed["context"]["line1"] == "<REDACTED>"
