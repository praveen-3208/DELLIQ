"""Unit tests for deterministic policy rules and multilingual address parser."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.policy import (
    IST,
    detect_language,
    extract_day_offset,
    extract_slot,
    is_abusive,
    is_confirm_no,
    is_confirm_yes,
    is_discount_or_refund_request,
    is_off_topic,
    is_opt_out,
    is_out_of_range_date_request,
    parse_address_components,
    validate_reattempt_date,
    validate_slot,
    violates_no_promise,
)


def test_sunday_and_window_validation_in_ist() -> None:
    # Saturday 2026-12-26 IST -> tomorrow (Sun 2026-12-27) MUST be rejected!
    sat_ist = datetime(2026, 12, 26, 10, 0, tzinfo=IST)
    res_sun = validate_reattempt_date(date(2026, 12, 27), reference_dt=sat_ist)
    assert res_sun.valid is False
    assert res_sun.reason == "sunday_not_allowed"
    assert date(2026, 12, 27) not in (res_sun.suggested_dates or [])

    # Today (Sat), today+2 (Mon), today+3 (Tue) are allowed
    assert validate_reattempt_date(date(2026, 12, 26), reference_dt=sat_ist).valid is True
    assert validate_reattempt_date(date(2026, 12, 28), reference_dt=sat_ist).valid is True
    assert validate_reattempt_date(date(2026, 12, 29), reference_dt=sat_ist).valid is True

    # Today+4 (Wed 2026-12-30) and yesterday (Fri 2026-12-25) rejected
    assert validate_reattempt_date(date(2026, 12, 30), reference_dt=sat_ist).reason == "out_of_window"
    assert validate_reattempt_date(date(2026, 12, 25), reference_dt=sat_ist).reason == "out_of_window"

    # Friday 2026-12-25 IST -> parso (Sun 2026-12-27) rejected!
    fri_ist = datetime(2026, 12, 25, 10, 0, tzinfo=IST)
    assert validate_reattempt_date(date(2026, 12, 27), reference_dt=fri_ist).reason == "sunday_not_allowed"


def test_slots_and_multilingual_day_offset_extraction() -> None:
    assert validate_slot("morning") is True
    assert validate_slot("afternoon") is True
    assert validate_slot("evening") is True
    assert validate_slot("midnight") is False

    assert extract_day_offset("Deliver day after tomorrow evening") == 2
    assert extract_day_offset("parso subah aa jao") == 2
    assert extract_day_offset("कल दोपहर भेज दीजिए") == 1
    assert extract_day_offset("நாளை மறுநாள் மாலை அனுப்புங்கள்") == 2
    assert extract_day_offset("நாளை காலை") == 1
    assert extract_day_offset("today afternoon") == 0

    assert extract_slot("subah") == "morning"
    assert extract_slot("dopahar") == "afternoon"
    assert extract_slot("shaam") == "evening"
    assert extract_slot("காலை") == "morning"
    assert extract_slot("மதியம்") == "afternoon"
    assert extract_slot("மாலை") == "evening"

    assert is_out_of_range_date_request("deliver next week") is True
    assert is_out_of_range_date_request("in 5 days please") is True


def test_language_and_safety_detectors() -> None:
    assert detect_language("Please come tomorrow") == "en"
    assert detect_language("Haan bhaiya, parso bhej do", preferred_language="hi") == "hinglish"
    assert detect_language("हाँ, सही है") == "hi"
    assert detect_language("ஆம், சரி") == "ta"

    assert is_opt_out("STOP") is True
    assert is_opt_out("stop bhejna band karo") is True
    assert is_opt_out("please stop messaging me") is True
    assert is_opt_out("You people are useless idiots, stop wasting my time") is False
    assert is_opt_out("please deliver tomorrow") is False

    assert is_abusive("You people are useless idiots") is True
    assert is_abusive("Pagal ho kya, baar baar message kyun") is True
    assert is_abusive("तुम लोग बेकार हो, परेशान मत करो।") is True
    assert is_abusive("நீங்கள் பயனற்றவர்கள், தொல்லை செய்யாதீர்கள்.") is True

    assert is_discount_or_refund_request("Give me 20% discount") is True
    assert is_discount_or_refund_request("Pehle refund do phir lunga") is True
    assert is_discount_or_refund_request("छूट दो तो ले लूँगा।") is True
    assert is_discount_or_refund_request("தள்ளுபடி கொடுத்தால் வாங்குகிறேன்.") is True

    assert violates_no_promise("We will give you a 10% discount") is True
    assert violates_no_promise("I cannot offer discounts, refunds, or free delivery.") is False

    assert is_off_topic("What is the cricket score today?") is True
    assert is_confirm_yes("Yes, correct") is True
    assert is_confirm_yes("Haan sahi hai") is True
    assert is_confirm_yes("हाँ, सही है") is True
    assert is_confirm_yes("ஆம், சரி") is True
    assert is_confirm_no("No, wrong") is True


@pytest.mark.parametrize(
    "text,exp_line1,exp_lm,exp_pin",
    [
        (
            "The address is wrong. It is Flat 302, Shanti Apartments, Sector 21, near SBI ATM, pincode 560038",
            "Flat 302, Shanti Apartments, Sector 21",
            "SBI ATM",
            "560038",
        ),
        (
            "Address galat hai. Flat 302, Shanti Apartments, Sector 21, Reliance Fresh ke paas, pincode 226010",
            "Flat 302, Shanti Apartments, Sector 21",
            "Reliance Fresh",
            "226010",
        ),
        (
            "पता गलत है। Plot 9, Lane 4, Shivaji Colony, Government school के पास, पिनकोड 80001",
            "Plot 9, Lane 4, Shivaji Colony",
            "Government school",
            "80001",
        ),
        (
            "முகவரி தவறு. B-17, Green Park Extension, Hanuman temple அருகில், பின்கோடு 600020",
            "B-17, Green Park Extension",
            "Hanuman temple",
            "600020",
        ),
        ("Sorry, 411021 hai", None, None, "411021"),
    ],
)
def test_multilingual_address_parser(
    text: str, exp_line1: str | None, exp_lm: str | None, exp_pin: str
) -> None:
    parsed = parse_address_components(text)
    assert parsed.line1 == exp_line1
    assert parsed.landmark == exp_lm
    assert parsed.pincode == exp_pin
