"""Local deterministic address parser for EN, HI, Hinglish, and TA turns.

Runs strictly INSIDE the backend BEFORE LLM redaction so raw customer addresses
and pincodes are extracted locally without ever being sent to third-party LLMs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Matches any 5- or 6-digit pincode candidate (including invalid truncated 5-digit ones)
_PINCODE_TOKEN_RE = re.compile(r"(?<!\d)([1-9]\d{4,5})(?!\d)")

_LEAD_IN_RE = re.compile(
    r"^(?:"
    r"the\s+address\s+is\s+wrong\.?\s*(?:it\s+is\s+)?|"
    r"house\s+no\.?\s+is\s+missing\.?\s*(?:full\s+address\s*:\s*)?|"
    r"address\s+galat\s+hai\.?\s*|"
    r"ghar\s+ka\s+number\s+missing\s+tha\.?\s*|"
    r"wrong\s+address\.?\s*|"
    r"full\s+address\s*:\s*|"
    r"पता\s+गलत\s+है[।.\s]*|"
    r"घर\s+का\s+नंबर\s+नहीं\s+था[।.\s]*|"
    r"முகவரி\s+தவறு[.\s]*"
    r")+",
    re.IGNORECASE,
)

# Landmark patterns across EN / Hinglish / HI / TA
_LANDMARK_EN_PREFIX_RE = re.compile(
    r"(?:,\s*)?(?:near|landmark\s*[:\-]?|opp(?:osite)?(?:\s+to)?)\s+([^,।]+)",
    re.IGNORECASE,
)
_LANDMARK_HI_SUFFIX_RE = re.compile(
    r"(?:,\s*)([^,।]+?)\s+(?:\bke\s+paas\b|के\s+पास|அருகில்)(?=$|[\s,.:।])",
    re.IGNORECASE,
)
_PIN_LABEL_RE = re.compile(
    r"(?:,\s*)?(?:pincode|pin\s*code|pin|पिनकोड|पिन|பின்கோடு)\s*[:\-]?\s*[1-9]\d{4,5}\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ParsedAddress:
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None

    @property
    def is_complete(self) -> bool:
        return bool(self.line1 and self.landmark and self.pincode)


def parse_address_components(text: str) -> ParsedAddress:
    """Extract `line1`, `landmark`, and `pincode` from a customer message."""
    raw = (text or "").strip()
    if not raw:
        return ParsedAddress()

    pin_match = _PINCODE_TOKEN_RE.search(raw)
    pincode = pin_match.group(1) if pin_match else None

    # Short correction messages like "Sorry, 411021 hai" or "மன்னிக்கவும், 641012"
    cleaned = _LEAD_IN_RE.sub("", raw).strip()
    if len(cleaned) <= 32 and pincode and not re.search(
        r"(?i)\b(?:flat|house|plot|b-\d|sector|lane|road|nagar|colony|extension)\b",
        cleaned,
    ):
        return ParsedAddress(line1=None, landmark=None, pincode=pincode)

    landmark: str | None = None
    working = _PIN_LABEL_RE.sub("", cleaned)

    # Remove bare trailing pincode (e.g. ", 400021")
    if pincode:
        working = re.sub(rf"(?:,\s*)?\b{re.escape(pincode)}\b", "", working)

    # Extract landmark (suffix style first for Hinglish/HI/TA, then prefix style for EN)
    lm_suffix = _LANDMARK_HI_SUFFIX_RE.search(working)
    if lm_suffix:
        landmark = lm_suffix.group(1).strip(" ,.")
        working = working[: lm_suffix.start()] + working[lm_suffix.end() :]
    else:
        lm_prefix = _LANDMARK_EN_PREFIX_RE.search(working)
        if lm_prefix:
            landmark = lm_prefix.group(1).strip(" ,.")
            working = working[: lm_prefix.start()] + working[lm_prefix.end() :]

    line1 = re.sub(r"\s+", " ", working).strip(" ,.:।")
    if not line1 or len(line1) < 4:
        line1 = None

    return ParsedAddress(line1=line1, landmark=landmark, pincode=pincode)


def looks_like_address_message(text: str) -> bool:
    """Detect whether a message is attempting to supply or correct an address."""
    t = (text or "").lower()
    keywords = (
        "address",
        "flat",
        "house",
        "plot",
        "landmark",
        "pincode",
        "pin ",
        "sector",
        "lane",
        "colony",
        "nagar",
        "extension",
        "near ",
        "ke paas",
        "ghar ka number",
        "पता",
        "पिनकोड",
        "के पास",
        "முகவரி",
        "பின்கோடு",
        "அருகில்",
    )
    return any(k in t for k in keywords)
