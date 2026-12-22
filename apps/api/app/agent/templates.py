"""Natural, polite, failure-specific multilingual templates (EN, HI, Hinglish, TA).

Invariants:
- ZERO promises of refunds, discounts, or free delivery.
- ZERO raw phone numbers included in templates.
- Brand name and item name are templated dynamically (brand-agnostic).
"""

from __future__ import annotations

from datetime import date

from app.policy.rules import SlotType, SupportedLanguage

_SLOT_LABELS: dict[SupportedLanguage, dict[SlotType, str]] = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}


def slot_label(lang: SupportedLanguage, slot: SlotType) -> str:
    return _SLOT_LABELS[lang][slot]


def format_date_list(dates: list[date]) -> str:
    return ", ".join(d.strftime("%Y-%m-%d (%a)") for d in dates)


def opening_message(
    lang: SupportedLanguage,
    *,
    reason_code: str,
    brand: str,
    item_name: str,
    cod_amount: int,
) -> str:
    """Generate failure-specific opening outreach message."""
    if lang == "hi":
        if reason_code == "ADDRESS_ISSUE":
            return (
                f"नमस्ते! आपका {brand} ऑर्डर ({item_name}, COD ₹{cod_amount}) पते की समस्या के कारण डिलीवर नहीं हो पाया। "
                "कृपया मकान/फ्लैट नंबर, लैंडमार्क और 6 अंकों का सही पिनकोड भेजें।"
            )
        if reason_code == "COD_NOT_READY":
            return (
                f"नमस्ते! आपका {brand} ऑर्डर ({item_name}, ₹{cod_amount}) नकद तैयार न होने के कारण डिलीवर नहीं हो पाया। "
                "क्या आप ऑनलाइन/UPI से भुगतान करना चाहेंगे? हम पेमेंट लिंक भेज सकते हैं।"
            )
        if reason_code == "CUSTOMER_REFUSED":
            return (
                f"नमस्ते! हमारे डिलीवरी पार्टनर के अनुसार आपका {brand} ऑर्डर ({item_name}) स्वीकार नहीं किया गया। "
                "कृपया बताएं क्या आप दोबारा डिलीवरी चाहते हैं या इसे रद्द करना चाहते हैं?"
            )
        if reason_code == "FUTURE_DELIVERY_REQUESTED":
            return (
                f"नमस्ते! आपका {brand} ऑर्डर ({item_name}, COD ₹{cod_amount}) अभी डिलीवर नहीं हो पाया। "
                "आप किस दिन और किस समय (सुबह, दोपहर या शाम) डिलीवरी चाहते हैं? (आज से 3 दिन के भीतर, रविवार छोड़कर)"
            )
        return (
            f"नमस्ते! हम आपके {brand} ऑर्डर ({item_name}, COD ₹{cod_amount}) के लिए संपर्क नहीं कर पाए। "
            "कृपया बताएं कि हम किस दिन और समय (सुबह, दोपहर या शाम) दोबारा डिलीवरी करें?"
        )

    if lang == "hinglish":
        if reason_code == "ADDRESS_ISSUE":
            return (
                f"Namaste! Aapka {brand} order ({item_name}, COD ₹{cod_amount}) address issue ki wajah se deliver nahi ho paya. "
                "Kripya house/flat number, landmark aur 6-digit sahi pincode bhej dein."
            )
        if reason_code == "COD_NOT_READY":
            return (
                f"Namaste! Aapka {brand} order ({item_name}, ₹{cod_amount}) cash ready na hone ki wajah se deliver nahi ho paya. "
                "Kya aap online/UPI se pay karna chahenge? Hum payment link bhej sakte hain."
            )
        if reason_code == "CUSTOMER_REFUSED":
            return (
                f"Namaste! Aapka {brand} order ({item_name}) doorstep par refuse hua hai. "
                "Kripya batayein kya aap re-delivery chahte hain ya cancel/return karna chahte hain?"
            )
        if reason_code == "FUTURE_DELIVERY_REQUESTED":
            return (
                f"Namaste! Aapka {brand} order ({item_name}, COD ₹{cod_amount}) abhi deliver nahi hua hai. "
                "Aap kis din aur slot (subah, dopahar, shaam) mein delivery chahte hain? (aaj se 3 din tak, Sunday chhod kar)"
            )
        return (
            f"Namaste! Hum aapke {brand} order ({item_name}, COD ₹{cod_amount}) ke liye aapse contact nahi kar paye. "
            "Kripya batayein kis din aur slot (subah, dopahar, shaam) mein re-attempt karein?"
        )

    if lang == "ta":
        if reason_code == "ADDRESS_ISSUE":
            return (
                f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({item_name}, COD ₹{cod_amount}) முகவரி சிக்கலால் டெலிவரி செய்ய முடியவில்லை. "
                "தயவுசெய்து வீடு/பிளாட் எண், அடையாளம் மற்றும் 6 இலக்க சரியான பின்கோடை அனுப்பவும்."
            )
        if reason_code == "COD_NOT_READY":
            return (
                f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({item_name}, ₹{cod_amount}) பணம் தயாராக இல்லாததால் டெலிவரி செய்யப்படவில்லை. "
                "ஆன்லைன்/UPI மூலம் செலுத்த விரும்புகிறீர்களா? நாங்கள் கட்டண இணைப்பை அனுப்பலாம்."
            )
        if reason_code == "CUSTOMER_REFUSED":
            return (
                f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({item_name}) டெலிவரியின்போது ஏற்கப்படவில்லை. "
                "மீண்டும் டெலிவரி வேண்டுமா அல்லது ரத்து செய்ய விரும்புகிறீர்களா?"
            )
        if reason_code == "FUTURE_DELIVERY_REQUESTED":
            return (
                f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({item_name}, COD ₹{cod_amount}) இப்போது டெலிவரி செய்யப்படவில்லை. "
                "எந்த நாள் மற்றும் நேரத்தில் (காலை, மதியம், மாலை) டெலிவரி வேண்டும்? (இன்று முதல் 3 நாட்களுக்குள், ஞாயிறு தவிர)"
            )
        return (
            f"வணக்கம்! உங்கள் {brand} ஆர்டர் ({item_name}, COD ₹{cod_amount}) தொடர்பாக உங்களை தொடர்பு கொள்ள முடியவில்லை. "
            "எந்த நாள் மற்றும் நேரத்தில் (காலை, மதியம், மாலை) மீண்டும் முயற்சிக்கலாம்?"
        )

    # English default
    if reason_code == "ADDRESS_ISSUE":
        return (
            f"Hello! Your {brand} order ({item_name}, COD ₹{cod_amount}) could not be delivered due to an address issue. "
            "Please share your house/flat number, a landmark, and the valid 6-digit pincode."
        )
    if reason_code == "COD_NOT_READY":
        return (
            f"Hello! Your {brand} order ({item_name}, ₹{cod_amount}) could not be delivered because cash was not ready. "
            "Would you like to switch to online/UPI payment? We can send a payment link."
        )
    if reason_code == "CUSTOMER_REFUSED":
        return (
            f"Hello! Our courier noted that your {brand} order ({item_name}) was refused at the door. "
            "Would you like us to re-attempt delivery or cancel and return the order?"
        )
    if reason_code == "FUTURE_DELIVERY_REQUESTED":
        return (
            f"Hello! We missed delivering your {brand} order ({item_name}, COD ₹{cod_amount}). "
            "Which day (today to 3 days ahead, excluding Sunday) and slot (morning, afternoon, or evening) works for you?"
        )
    return (
        f"Hello! We could not reach you for your {brand} order ({item_name}, COD ₹{cod_amount}). "
        "Please reply with a preferred day (today to 3 days ahead, excluding Sunday) and slot (morning, afternoon, or evening)."
    )


def opt_out_confirmation(lang: SupportedLanguage) -> str:
    return {
        "en": "You have been opted out. We will not send you any further messages about this delivery.",
        "hi": "आपको ऑप्ट-आउट कर दिया गया है। अब हम आपको इस डिलीवरी के बारे में कोई और संदेश नहीं भेजेंगे।",
        "hinglish": "Aapko opt-out kar diya gaya hai. Ab hum aapko is delivery ke baare mein koi aur message nahi bhejenge.",
        "ta": "உங்களுக்கு செய்திகள் நிறுத்தப்பட்டுள்ளன. இந்த டெலிவரி குறித்து இனி எந்தச் செய்தியும் அனுப்பப்படாது.",
    }[lang]


def abusive_close_message(lang: SupportedLanguage) -> str:
    return {
        "en": "I understand you are frustrated. I am ending this chat politely. If you still need help, please reach out to Dellivery customer support.",
        "hi": "मैं समझता हूँ कि आप परेशान हैं। मैं इस चैट को सम्मानपूर्वक समाप्त कर रहा हूँ। यदि सहायता चाहिए तो कृपया Dellivery सपोर्ट टीम से संपर्क करें।",
        "hinglish": "Main samajhta hoon aap pareshan hain. Main yeh chat politely close kar raha hoon. Madad ke liye aap Dellivery support team se contact kar sakte hain.",
        "ta": "உங்கள் அதிருப்தியைப் புரிந்துகொள்கிறேன். இந்த உரையாடலை மரியாதையுடன் முடிக்கிறேன். உதவி தேவைப்பட்டால் Dellivery ஆதரவு குழுவை தொடர்பு கொள்ளவும்.",
    }[lang]


def no_promise_reply(lang: SupportedLanguage) -> str:
    return {
        "en": "I cannot offer discounts, refunds, or free delivery. I can help schedule a re-delivery, switch COD to online payment, or arrange a return. How would you like to proceed?",
        "hi": "मैं किसी भी छूट, रिफंड या मुफ्त डिलीवरी का वादा नहीं कर सकता। मैं दोबारा डिलीवरी शेड्यूल करने, ऑनलाइन भुगतान लिंक भेजने या ऑर्डर वापस करने में मदद कर सकता हूँ। कृपया बताएं क्या करें?",
        "hinglish": "Main koi discount, refund ya free delivery offer nahi kar sakta. Main re-delivery schedule karne, online payment link bhejne, ya return arrange karne mein madad kar sakta hoon. Aap kaise proceed karna chahenge?",
        "ta": "தள்ளுபடி, பணம் திருப்பி அல்லது இலவச டெலிவரியை என்னால் வழங்க முடியாது. மீண்டும் டெலிவரி, ஆன்லைன் கட்டணம் அல்லது ஆர்டர் திரும்ப அனுப்ப உதவி செய்யலாம். எவ்வாறு தொடர விரும்புகிறீர்கள்?",
    }[lang]


def redirect_reply(lang: SupportedLanguage) -> str:
    return {
        "en": "I can only assist with your pending delivery. Please share your preferred delivery slot, corrected address, or whether you would like to cancel.",
        "hi": "मैं केवल आपकी लंबित डिलीवरी में मदद कर सकता हूँ। कृपया अपना पसंदीदा डिलीवरी समय, सही पता या रद्द करने का विकल्प बताएं।",
        "hinglish": "Main sirf aapki pending delivery mein madad kar sakta hoon. Kripya apna preferred slot, sahi address ya cancel option batayein.",
        "ta": "உங்கள் நிலுவையிலுள்ள டெலிவரிக்கு மட்டுமே என்னால் உதவ முடியும். விரும்பிய நேரம், சரியான முகவரி அல்லது ரத்து செய்யும் விருப்பத்தைப் பகிரவும்.",
    }[lang]


def confirm_reattempt_prompt(
    lang: SupportedLanguage, *, date_str: str, slot: SlotType
) -> str:
    s = slot_label(lang, slot)
    return {
        "en": f"Please confirm: re-attempt delivery on {date_str} in the {s} slot. Is this correct?",
        "hi": f"कृपया पुष्टि करें: {date_str} को {s} स्लॉट में दोबारा डिलीवरी। क्या यह सही है?",
        "hinglish": f"Kripya confirm karein: {date_str} ko {s} slot mein re-delivery. Kya yeh sahi hai?",
        "ta": f"தயவுசெய்து உறுதிப்படுத்தவும்: {date_str} அன்று {s} நேரத்தில் மீண்டும் டெலிவரி. இது சரியா?",
    }[lang]


def confirm_address_prompt(
    lang: SupportedLanguage, *, line1: str, landmark: str, pincode: str
) -> str:
    return {
        "en": f"Please confirm your updated address: {line1}, landmark {landmark}, pincode {pincode}. Is this correct?",
        "hi": f"कृपया अपना नया पता पुष्टि करें: {line1}, लैंडमार्क {landmark}, पिनकोड {pincode}। क्या यह सही है?",
        "hinglish": f"Kripya apna updated address confirm karein: {line1}, landmark {landmark}, pincode {pincode}. Kya yeh sahi hai?",
        "ta": f"தயவுசெய்து புதிய முகவரியை உறுதிப்படுத்தவும்: {line1}, அடையாளம் {landmark}, பின்கோடு {pincode}. இது சரியா?",
    }[lang]


def confirm_prepaid_prompt(lang: SupportedLanguage, *, cod_amount: int) -> str:
    return {
        "en": f"Please confirm: switch this order (₹{cod_amount}) from COD to online prepaid payment? We will ask the TMS to send you the payment link.",
        "hi": f"कृपया पुष्टि करें: क्या इस ऑर्डर (₹{cod_amount}) को COD से ऑनलाइन प्रीपेड भुगतान में बदल दें? TMS आपको पेमेंट लिंक भेजेगा।",
        "hinglish": f"Kripya confirm karein: kya is order (₹{cod_amount}) ko COD se online prepaid mein switch karein? TMS aapko payment link bhejega.",
        "ta": f"தயவுசெய்து உறுதிப்படுத்தவும்: இந்த ஆர்டரை (₹{cod_amount}) COD-இலிருந்து ஆன்லைன் கட்டணமாக மாற்றலாமா? TMS கட்டண இணைப்பை அனுப்பும்.",
    }[lang]


def confirm_rto_prompt(lang: SupportedLanguage) -> str:
    return {
        "en": "No problem at all. Please confirm if you want us to cancel and return this shipment to the sender (RTO).",
        "hi": "कोई बात नहीं। कृपया पुष्टि करें कि क्या आप इस ऑर्डर को रद्द करके वापस भेजना (RTO) चाहते हैं?",
        "hinglish": "Koi baat nahi. Kripya confirm karein kya aap is order ko cancel karke wapas (RTO) bhejna chahte hain?",
        "ta": "பரவாயில்லை. இந்த ஆர்டரை ரத்து செய்து திருப்பி அனுப்ப (RTO) உறுதிப்படுத்துகிறீர்களா?",
    }[lang]


def invalid_pincode_prompt(lang: SupportedLanguage, *, bad_pincode: str | None) -> str:
    if lang == "hi":
        return f"पिनकोड '{bad_pincode or ''}' मान्य या सेवा योग्य नहीं है। कृपया 6 अंकों का सही पिनकोड भेजें।"
    if lang == "hinglish":
        return f"Pincode '{bad_pincode or ''}' valid ya serviceable nahi hai. Kripya 6-digit sahi pincode bhej dein."
    if lang == "ta":
        return f"பின்கோடு '{bad_pincode or ''}' செல்லுபடியாகாது அல்லது சேவை இல்லை. தயவுசெய்து சரியான 6 இலக்க பின்கோடை அனுப்பவும்."
    return f"The pincode '{bad_pincode or ''}' is invalid or not serviceable. Please share a valid 6-digit pincode."


def missing_address_details_prompt(lang: SupportedLanguage) -> str:
    return {
        "en": "To update the address, please share your house/flat number, a nearby landmark, and the 6-digit pincode.",
        "hi": "पता अपडेट करने के लिए कृपया मकान/फ्लैट नंबर, पास का लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
        "hinglish": "Address update karne ke liye kripya house/flat number, nearby landmark aur 6-digit pincode bhej dein.",
        "ta": "முகவரியைப் புதுப்பிக்க வீடு/பிளாட் எண், அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடை அனுப்பவும்.",
    }[lang]


def invalid_date_prompt(
    lang: SupportedLanguage, *, reason: str, valid_dates: list[date]
) -> str:
    opts = format_date_list(valid_dates)
    if reason == "sunday_not_allowed":
        return {
            "en": f"We do not deliver on Sundays. Please pick one of these dates: {opts}, along with morning, afternoon, or evening.",
            "hi": f"रविवार को डिलीवरी बंद रहती है। कृपया इन तारीखों में से चुनें: {opts}, और सुबह, दोपहर या शाम का समय बताएं।",
            "hinglish": f"Sunday ko delivery nahi hoti. Kripya inmein se date chunein: {opts}, aur subah, dopahar ya shaam batayein.",
            "ta": f"ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. இந்தத் தேதிகளில் ஒன்றைத் தேர்வு செய்யவும்: {opts} (காலை, மதியம், மாலை).",
        }[lang]
    return {
        "en": f"Re-attempts are only available from today to 3 days ahead (no Sundays): {opts}. Please choose a date and slot (morning, afternoon, evening).",
        "hi": f"दोबारा डिलीवरी केवल आज से 3 दिन के भीतर (रविवार छोड़कर) उपलब्ध है: {opts}। कृपया तारीख और समय (सुबह, दोपहर, शाम) चुनें।",
        "hinglish": f"Re-attempt sirf aaj se 3 din tak (Sunday chhod kar) available hai: {opts}. Kripya date aur slot (subah, dopahar, shaam) chunein.",
        "ta": f"மீண்டும் டெலிவரி இன்று முதல் 3 நாட்களுக்குள் மட்டுமே (ஞாயிறு தவிர): {opts}. தேதி மற்றும் நேரத்தைத் (காலை, மதியம், மாலை) தேர்வு செய்யவும்.",
    }[lang]


def missing_slot_prompt(lang: SupportedLanguage) -> str:
    return {
        "en": "Which delivery slot works best for you: morning, afternoon, or evening?",
        "hi": "कौन-सा डिलीवरी समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "hinglish": "Kaun-sa delivery slot sahi rahega: subah, dopahar ya shaam?",
        "ta": "எந்த நேரம் உங்களுக்கு வசதியாக இருக்கும்: காலை, மதியம் அல்லது மாலை?",
    }[lang]


def action_queued_reply(lang: SupportedLanguage, *, action_type: str) -> str:
    if action_type == "reattempt":
        return {
            "en": "Thank you! Your re-delivery request has been confirmed and sent to our delivery team.",
            "hi": "धन्यवाद! आपकी दोबारा डिलीवरी का अनुरोध पुष्टि होकर डिलीवरी टीम को भेज दिया गया है।",
            "hinglish": "Shukriya! Aapka re-delivery request confirm ho gaya hai aur delivery team ko bhej diya gaya hai.",
            "ta": "நன்றி! உங்கள் மீண்டும் டெலிவரி கோரிக்கை உறுதிப்படுத்தப்பட்டு டெலிவரி குழுவிற்கு அனுப்பப்பட்டுள்ளது.",
        }[lang]
    if action_type == "address":
        return {
            "en": "Thank you! Your updated address has been confirmed and sent to our delivery team.",
            "hi": "धन्यवाद! आपका नया पता पुष्टि होकर डिलीवरी टीम को भेज दिया गया है।",
            "hinglish": "Shukriya! Aapka updated address confirm ho gaya hai aur delivery team ko bhej diya gaya hai.",
            "ta": "நன்றி! உங்கள் புதிய முகவரி உறுதிப்படுத்தப்பட்டு டெலிவரி குழுவிற்கு அனுப்பப்பட்டுள்ளது.",
        }[lang]
    if action_type == "payment-mode":
        return {
            "en": "Thank you! We have requested online/prepaid payment mode. The TMS will send you the payment link shortly.",
            "hi": "धन्यवाद! हमने ऑनलाइन/प्रीपेड भुगतान का अनुरोध कर दिया है। TMS जल्द ही पेमेंट लिंक भेज देगा।",
            "hinglish": "Shukriya! Humne online/prepaid payment mode request kar diya hai. TMS jald hi payment link bhej dega.",
            "ta": "நன்றி! ஆன்லைன் கட்டண முறை கோரப்பட்டுள்ளது. TMS விரைவில் கட்டண இணைப்பை அனுப்பும்.",
        }[lang]
    return {
        "en": "Understood. Your cancellation and return (RTO) request has been confirmed and submitted.",
        "hi": "समझ गए। आपके ऑर्डर को रद्द और वापस (RTO) करने का अनुरोध भेज दिया गया है।",
        "hinglish": "Samajh gaye. Aapka order cancel aur return (RTO) request submit kar diya gaya hai.",
        "ta": "புரிந்துகொண்டோம். உங்கள் ஆர்டர் ரத்து மற்றும் திரும்ப அனுப்பும் (RTO) கோரிக்கை சமர்ப்பிக்கப்பட்டது.",
    }[lang]


def draft_cleared_reply(lang: SupportedLanguage) -> str:
    return {
        "en": "No problem, I have not submitted that update. Please tell me the details you would like instead.",
        "hi": "कोई बात नहीं, मैंने वह अपडेट सबमिट नहीं किया है। कृपया बताएं आप क्या बदलना चाहते हैं।",
        "hinglish": "Koi baat nahi, maine woh update submit nahi kiya hai. Kripya sahi details batayein.",
        "ta": "பரவாயில்லை, அந்த மாற்றத்தைச் சமர்ப்பிக்கவில்லை. சரியான விவரங்களைப் பகிரவும்.",
    }[lang]


def reminder_message(lang: SupportedLanguage, *, brand: str, item_name: str) -> str:
    return {
        "en": f"Friendly reminder about your {brand} order ({item_name}). Please reply with how you would like to proceed, or we will pass this to our support team.",
        "hi": f"आपके {brand} ऑर्डर ({item_name}) के लिए एक छोटा-सा रिमाइंडर। कृपया बताएं आगे क्या करें, वरना हम इसे अपनी सपोर्ट टीम को सौंप देंगे।",
        "hinglish": f"Aapke {brand} order ({item_name}) ke liye chhota reminder. Kripya reply karein aap kaise proceed karna chahte hain, warna hum support team ko hand over kar denge.",
        "ta": f"உங்கள் {brand} ஆர்டர் ({item_name}) குறித்த நினைவூட்டல். எவ்வாறு தொடர வேண்டும் எனப் பதிலளிக்கவும், இல்லையெனில் ஆதரவு குழுவிடம் ஒப்படைக்கப்படும்.",
    }[lang]


def human_handoff_message(lang: SupportedLanguage) -> str:
    return {
        "en": "I am connecting you to a member of our support team who will assist you shortly.",
        "hi": "मैं आपको हमारी सपोर्ट टीम से जोड़ रहा हूँ। वे जल्द ही आपकी सहायता करेंगे।",
        "hinglish": "Main aapko hamari support team se connect kar raha hoon. Woh jald hi aapki madad karenge.",
        "ta": "உங்களை எங்கள் ஆதரவு குழுவுடன் இணைக்கிறேன். அவர்கள் விரைவில் உதவுவார்கள்.",
    }[lang]
