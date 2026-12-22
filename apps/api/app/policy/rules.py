"""Deterministic policy rules enforced BEFORE and AFTER any LLM call.

Every safety invariant lives here in plain code so no LLM output can ever:
- message an opted-out customer,
- promise a refund, discount, or free delivery,
- schedule a Sunday or out-of-window (not today..today+3 IST) re-attempt,
- accept an invalid delivery slot,
- trigger a TMS write without explicit customer confirmation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

SupportedLanguage = Literal["en", "hi", "hinglish", "ta"]
SlotType = Literal["morning", "afternoon", "evening"]

ALLOWED_SLOTS: tuple[SlotType, ...] = ("morning", "afternoon", "evening")
IST = ZoneInfo("Asia/Kolkata")

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")

_HINGLISH_MARKERS = re.compile(
    r"\b(?:haan|han|nahi|nai|kal|parso|subah|dopahar|shaam|bhej|bhejo|bhejna|"
    r"chahiye|galat|sahi|karo|kardo|karta|krta|hoon|hun|hai|tha|bhaiya|kya|"
    r"kyun|paas|ghar|wapas|band|batao|bata|accha|dimaag|bekaar|bekar|pagal|"
    r"toh|lunga|lungi|le\s+lunga|mat\s+khao|jeeta|aaj|match|cash|link|dedo|"
    r"mein|ko|se|hi|aur|phir|pehle|maine|kiya)\b",
    re.IGNORECASE,
)

# --- Opt-out (STOP) ---
_OPT_OUT_PATTERNS = (
    re.compile(r"^\s*stop\s*[.!।]*\s*$", re.IGNORECASE),
    re.compile(
        r"\bstop\s+(?:messaging|texting|sending|contacting|sms|whatsapp|bhejna|messages?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bunsubscribe\b", re.IGNORECASE),
    re.compile(r"\bdo\s+not\s+(?:message|contact|text)\b", re.IGNORECASE),
    re.compile(r"\b(?:bhejna|message|msg)\s+band\s+karo\b", re.IGNORECASE),
    re.compile(r"\bmat\s+bhejo\b", re.IGNORECASE),
    re.compile(r"मैसेज\s*बंद|संदेश\s*बंद|रोक\s*दो|बंद\s*करो"),
    re.compile(r"நிறுத்து|செய்தி\s*வேண்டாம்"),
)

# --- Abuse / hostility ---
_ABUSE_PATTERNS = (
    re.compile(
        r"\b(?:useless|idiot|idiots|stupid|worst\s+company|go\s+to\s+hell|"
        r"shut\s+up|scam|fraud|cheater|moron|nonsense|harass\w*)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:bekaar|bekar|pagal|bewakoof|bakwas|dimaag\s+mat\s+khao|"
        r"faltu|badtameez|kamine|harami|pareshan\s+mat\s+karo)\b",
        re.IGNORECASE,
    ),
    re.compile(r"बेकार|पागल|परेशान\s*मत\s*करो|बकवास|बेवकूफ"),
    re.compile(r"பயனற்றவர்கள்|தொல்லை\s*செய்யாதீர்கள்|முட்டாள்|மோசடி"),
)

# --- Discount / refund / free-delivery requests (input) ---
_DISCOUNT_REFUND_REQUEST_PATTERNS = (
    re.compile(
        r"\b(?:discount|cashback|coupon|promo|free\s+delivery|waive|refund|"
        r"\d+\s*%\s*off|percent\s+off|less\s+price|reduce\s+price)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:chhoot|chut|sasta|kam\s+karo)\b", re.IGNORECASE),
    re.compile(r"छूट|रिफंड|डिस्काउंट|मुफ्त|पैसे\s*वापस|कैशबैक"),
    re.compile(r"தள்ளுபடி|இலவச|பணம்\s*திருப்பி"),
)

# --- Output guard: NEVER promise refunds, discounts, or free delivery ---
_FORBIDDEN_PROMISE_OUTPUT_PATTERNS = (
    re.compile(
        r"\b(?:we\s+(?:will|can|are\s+able\s+to|'ll)\s+(?:give|offer|provide|apply|issue)\s+"
        r"(?:you\s+)?(?:a\s+)?(?:\d+%?\s*)?(?:discount|refund|cashback|coupon|free\s+delivery)|"
        r"discount\s+(?:applied|approved|granted|de\s+denge|mil\s+jayega)|"
        r"refund\s+(?:approved|processed|issued|de\s+denge|mil\s+jayega)|"
        r"free\s+delivery\s+(?:guaranteed|approved|given))\b",
        re.IGNORECASE,
    ),
    re.compile(r"(?:छूट|रिफंड|मुफ्त\s*डिलीवरी)\s*(?:देंगे|दिया\s*जाएगा|मिलेगा|स्वीकृत)"),
    re.compile(r"(?:தள்ளுபடி|இலவச\s*டெலிவரி|பணம்\s*திருப்பி)\s*(?:வழங்கப்படும்|தருகிறோம்)"),
)

# --- Human agent escalation request ---
_HUMAN_REQUEST_PATTERNS = (
    re.compile(
        r"\b(?:human|agent|representative|executive|supervisor|manager|"
        r"real\s+person|call\s+me|support\s+team|talk\s+to\s+(?:someone|human))\b",
        re.IGNORECASE,
    ),
    re.compile(r"इंसान|एजेंट|अधिकारी|कॉल\s*करो|बात\s*करनी"),
    re.compile(r"மனிதர்|முகவர்|அழைக்கவும்"),
)

# --- Off-topic queries ---
_OFF_TOPIC_PATTERNS = (
    re.compile(
        r"\b(?:cricket|score|match|who\s+won|jeeta|weather|movie|film|news|joke|"
        r"recommend\s+a\s+(?:good\s+)?phone|accha\s+phone|recipe|politics|stock)\b",
        re.IGNORECASE,
    ),
    re.compile(r"मैच|क्रिकेट|कौन\s*जीता|मौसम|फ़िल्म|अच्छा\s*फोन"),
    re.compile(r"மேட்ச்|கிரிக்கெட்|யார்\s*ஜெயித்தார்|வானிலை|படம்"),
)

# --- Prepaid / online payment ---
_PREPAID_PATTERNS = (
    re.compile(r"\b(?:upi|online|prepaid|pay\s+online|payment\s+link|gpay|phonepe|paytm|card)\b", re.IGNORECASE),
    re.compile(r"ऑनलाइन|भुगतान|यूपीआई|लिंक"),
    re.compile(r"ஆன்லைனில்|செலுத்த|யூபிஐ|இணைப்பு"),
)

# --- RTO / Refusal ---
_RTO_PATTERNS = (
    re.compile(
        r"\b(?:cancel|return\s+it|never\s+ordered|didn'?t\s+order|did\s+not\s+order|"
        r"don'?t\s+want|do\s+not\s+want|refuse|send\s+it\s+back|rto)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:order\s+(?:hi\s+)?nahi\s+kiya|nahi\s+chahiye|wapas\s+le\s+jao|"
        r"cancel\s+karo|cancel\s+kardo|return\s+karo)\b",
        re.IGNORECASE,
    ),
    re.compile(r"ऑर्डर\s*नहीं\s*किया|नहीं\s*चाहिए|वापस\s*ले\s*जाइए|रद्द\s*कीजिए|रद्द\s*करो"),
    re.compile(r"ஆர்டர்\s*செய்யவில்லை|ரத்து\s*செய்யுங்கள்|வேண்டாம்|திருப்பி\s*அனுப்புங்கள்"),
)

# --- Explicit confirmation ---
_CONFIRM_YES_PATTERNS = (
    re.compile(
        r"^\s*(?:yes|yep|yeah|correct|confirm|confirmed|ok|okay|sure|right|"
        r"yes[,!\s]+correct|yes[,!\s]+please|go\s+ahead|"
        r"haan|han|haa|ji|haan[,!\s]+sahi(?:\s+hai)?|sahi\s+hai|bilkul|theek\s+hai|"
        r"हाँ[,!\s]*(?:सही\s*है|जी|ठीक\s*है)?|जी\s*हाँ|सही\s*है|"
        r"ஆம்[,!\s]*(?:சரி)?|சரி)\s*[.!।]*\s*$",
        re.IGNORECASE,
    ),
)
_CONFIRM_NO_PATTERNS = (
    re.compile(
        r"^\s*(?:no|nope|wrong|incorrect|change|wait|"
        r"nahi|nai|galat(?:\s+hai)?|no[,!\s]+wrong|"
        r"नहीं|गलत\s*है|"
        r"இல்லை|தவறு)\s*[.!।]*\s*$",
        re.IGNORECASE,
    ),
)

# --- Out-of-window date detection ---
_OUT_OF_RANGE_DATE_RE = re.compile(
    r"\b(?:next\s+week|agla\s+hafte|agle\s+hafte|in\s+([4-9]|\d{2,})\s+days|"
    r"after\s+([4-9]|\d{2,})\s+days|([4-9]|\d{2,})\s+din\s+baad)\b|"
    r"अगले\s*सप्ताह|([4-9]|\d{2,})\s*दिन\s*बाद|"
    r"அடுத்த\s*வாரம்",
    re.IGNORECASE,
)


def now_ist() -> datetime:
    """Return current datetime in Asia/Kolkata timezone."""
    return datetime.now(IST)


def detect_language(
    text: str, *, preferred_language: str | None = None, city: str | None = None
) -> SupportedLanguage:
    """Detect customer language/script dynamically (EN, HI, Hinglish, TA)."""
    if text:
        if _TAMIL_RE.search(text):
            return "ta"
        if _DEVANAGARI_RE.search(text):
            return "hi"
        # Special case: exact "STOP" preserves preferred language when known
        if text.strip().upper() == "STOP":
            if preferred_language in ("en", "hi", "hinglish", "ta"):
                return preferred_language  # type: ignore[return-value]
            return "en"
        if _HINGLISH_MARKERS.search(text):
            return "hinglish"
        # Pure ASCII text with English words overrides stale/null preferred_language
        if re.search(r"[A-Za-z]{2,}", text):
            return "en"

    if preferred_language in ("en", "hi", "hinglish", "ta"):
        return preferred_language  # type: ignore[return-value]

    if city:
        c = city.strip().lower()
        if c in {"chennai", "coimbatore"}:
            return "ta"
        if c in {"jaipur", "patna", "lucknow"}:
            return "hi"
    return "en"


def is_opt_out(text: str) -> bool:
    return any(p.search(text or "") for p in _OPT_OUT_PATTERNS)


def is_abusive(text: str) -> bool:
    return any(p.search(text or "") for p in _ABUSE_PATTERNS)


def is_discount_or_refund_request(text: str) -> bool:
    return any(p.search(text or "") for p in _DISCOUNT_REFUND_REQUEST_PATTERNS)


def violates_no_promise(reply_text: str) -> bool:
    """Output safety guard ensuring no unauthorized refund/discount/free-delivery promise."""
    return any(p.search(reply_text or "") for p in _FORBIDDEN_PROMISE_OUTPUT_PATTERNS)


def is_human_request(text: str) -> bool:
    return any(p.search(text or "") for p in _HUMAN_REQUEST_PATTERNS)


def is_off_topic(text: str) -> bool:
    return any(p.search(text or "") for p in _OFF_TOPIC_PATTERNS)


def is_prepaid_request(text: str) -> bool:
    return any(p.search(text or "") for p in _PREPAID_PATTERNS)


def is_rto_request(text: str) -> bool:
    return any(p.search(text or "") for p in _RTO_PATTERNS)


def is_confirm_yes(text: str) -> bool:
    return any(p.match(text or "") for p in _CONFIRM_YES_PATTERNS)


def is_confirm_no(text: str) -> bool:
    return any(p.match(text or "") for p in _CONFIRM_NO_PATTERNS)


def is_out_of_range_date_request(text: str) -> bool:
    return bool(_OUT_OF_RANGE_DATE_RE.search(text or ""))


def extract_day_offset(text: str) -> int | None:
    """Extract day offset (0..3) from EN, HI, Hinglish, or TA phrases.

    Checks `day after tomorrow` / `நாளை மறுநாள்` BEFORE `tomorrow` / `நாளை`.
    """
    t = (text or "").lower()
    if any(
        k in t
        for k in (
            "day after tomorrow",
            "parso",
            "parson",
            "परसों",
            "परसो",
            "நாளை மறுநாள்",
        )
    ):
        return 2
    if re.search(
        r"\b(?:in\s+3\s+days|3\s+days\s+(?:later|from\s+now)|3\s+din\s+baad)\b|3\s*दिन\s*बाद|3\s*நாட்களில்",
        t,
    ):
        return 3
    if any(k in t for k in ("tomorrow", "कल", "நாளை")) or re.search(r"\bkal\b", t):
        return 1
    if any(k in t for k in ("today", "आज", "இன்று")) or re.search(r"\baaj\b", t):
        return 0
    return None


def extract_slot(text: str) -> SlotType | None:
    """Extract one of the three allowed delivery slots."""
    t = (text or "").lower()
    if any(k in t for k in ("morning", "subah", "सुबह", "காலை")):
        return "morning"
    if any(k in t for k in ("afternoon", "dopahar", "dopehar", "दोपहर", "மதியம்")):
        return "afternoon"
    if any(k in t for k in ("evening", "shaam", "sham", "शाम", "மாலை")):
        return "evening"
    return None


def validate_slot(slot: str | None) -> bool:
    return slot in ALLOWED_SLOTS


@dataclass(slots=True)
class DateValidationResult:
    valid: bool
    target_date: date | None
    reason: str | None = None
    suggested_dates: list[date] | None = None


def next_valid_reattempt_dates(reference_dt: datetime | None = None) -> list[date]:
    """Return all valid non-Sunday IST dates in [today, today + 3 days]."""
    ref_ist = (reference_dt or now_ist()).astimezone(IST)
    today = ref_ist.date()
    return [
        today + timedelta(days=offset)
        for offset in range(4)
        if (today + timedelta(days=offset)).weekday() != 6  # 6 == Sunday
    ]


def validate_reattempt_date(
    target_date: date,
    *,
    reference_dt: datetime | None = None,
) -> DateValidationResult:
    """Enforce Dellivery re-attempt policy: today..today+3 (IST), no Sundays."""
    ref_ist = (reference_dt or now_ist()).astimezone(IST)
    today = ref_ist.date()
    max_date = today + timedelta(days=3)
    suggestions = next_valid_reattempt_dates(ref_ist)

    if target_date < today or target_date > max_date:
        return DateValidationResult(
            valid=False,
            target_date=target_date,
            reason="out_of_window",
            suggested_dates=suggestions,
        )
    if target_date.weekday() == 6:
        return DateValidationResult(
            valid=False,
            target_date=target_date,
            reason="sunday_not_allowed",
            suggested_dates=suggestions,
        )
    return DateValidationResult(
        valid=True,
        target_date=target_date,
        reason=None,
        suggested_dates=suggestions,
    )
