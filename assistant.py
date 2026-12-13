"""Conversational NLU, safety escalation, and multi-turn hospital reception engine."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from database import (
    add_message,
    book_appointment,
    create_patient,
    find_patient,
    get_available_slots,
    get_call_detail,
    get_patient_appointments,
    get_patient_reports_safe,
    list_doctors,
    request_report_otp,
    reschedule_appointment,
    update_call,
    update_patient_journey,
    verify_report_otp,
)
from knowledge_base import DEPARTMENT_SYNONYMS, search_kb
from llm_client import generate_grounded_reply

URGENT_PATTERNS: list[tuple[str, str]] = [
    (r"\b(chest pain|chest tightness|chest pressure|pain in my chest|heart attack)\b", "Chest pain / cardiac red flag"),
    (r"\b(seene mein dard|seene me dard|seene me bahut dard|chhati mein dard|chest mein dard|chest me dard|dil mein dard|chaati me dard|bahut tez dard)\b", "Chest pain (Hinglish)"),
    (r"(सीने में.*दर्द|छाती में.*दर्द|दिल में.*दर्द|हार्ट अटैक|सीने में भारीपन|सांस लेने में दिक्कत)", "Chest pain (Hindi)"),
    (r"\b(shortness of breath|difficulty breathing|trouble breathing|can'?t breathe|cannot breathe|hard to breathe|gasping)\b", "Severe breathing difficulty"),
    (r"\b(saans lene mein dikkat|saans phool|saans nahi aa|dam ghut)\b", "Breathing distress (Hinglish)"),
    (r"(सांस लेने में दिक्कत|सांस फूल|सांस नहीं आ|दम घुट)", "Breathing distress (Hindi)"),
    (r"\b(unconscious|fainted|fainting|passed out|seizure|seizures|fits|convulsion)\b", "Loss of consciousness / seizure"),
    (r"\b(behosh|chakkar aake gir|daura pad)\b", "Unconsciousness / seizure (Hinglish)"),
    (r"(बेहोश|चक्कर आकर गिर|दौरा पड़)", "Unconsciousness / seizure (Hindi)"),
    (r"\b(heavy bleeding|severe bleeding|bleeding heavily|vomiting blood|coughing blood)\b", "Severe bleeding"),
    (r"\b(bahut khoon|khoon beh|khoon ki ulti)\b", "Severe bleeding (Hinglish)"),
    (r"(बहुत खून|खून बह|खून की उल्टी)", "Severe bleeding (Hindi)"),
    (r"\b(stroke|slurred speech|face drooping|one side weakness|sudden numbness|paralysis|lakwa)\b", "Possible stroke symptoms"),
    (r"\b(throat swelling|tongue swelling|anaphylaxis|severe allergic)\b", "Severe allergic reaction"),
    (r"\b(suicidal|suicide|kill myself|end my life|self harm|overdose)\b", "Mental health / crisis alert"),
    (r"\b(severe burn|road accident|head injury|pregnancy bleeding)\b", "Trauma / obstetric emergency"),
]

STAFF_HANDOFF_PHRASES = [
    "talk to staff",
    "speak to staff",
    "speak with staff",
    "human agent",
    "human staff",
    "real person",
    "talk to human",
    "speak to human",
    "talk to receptionist",
    "transfer to staff",
    "front desk",
    "ask for staff",
    "connect me to staff",
    "connect to staff",
    "staff please",
    "supervisor",
    "staff se baat",
    "insaan se baat",
    "receptionist se baat",
    "स्टाफ से बात",
    "इंसान से बात",
    "रिसेप्शनिस्ट से बात",
    "सुपरवाइजर",
]

HINGLISH_MARKERS = {
    "namaste", "namaskar", "mujhe", "mera", "meri", "mere", "kya", "hai", "hain", "hoon", "hu",
    "karna", "karni", "karwana", "chahiye", "kal", "aaj", "parso", "pehla", "pehle", "doosra", "dusra", "teesra", "tisra",
    "haan", "ji", "nahi", "kahan", "kidhar", "kitna", "batao", "bataiye", "batayein", "dikhao", "badalna", "badal",
    "kripya", "baat", "dard", "seene", "saans", "bukhar", "laana", "milega", "milenge",
    "subah", "shaam", "kar", "do", "baje", "theek", "naya", "purana", "naam", "aur", "kijiye", "dijiye",
    "samay", "madad", "ek", "teen", "char", "paanch",
}

ORDINAL_WORDS: dict[str, int] = {
    "first": 0, "1st": 0, "one": 0, "pehla": 0, "pehle": 0, "ek": 0, "option 1": 0, "पहला": 0, "एक": 0,
    "second": 1, "2nd": 1, "two": 1, "doosra": 1, "dusra": 1, "do": 1, "option 2": 1, "दूसरा": 1, "दो": 1,
    "third": 2, "3rd": 2, "three": 2, "teesra": 2, "tisra": 2, "teen": 2, "option 3": 2, "तीसरा": 2, "तीन": 2,
    "fourth": 3, "4th": 3, "four": 3, "chautha": 3, "char": 3, "option 4": 3, "चौथा": 3, "चार": 3,
    "fifth": 4, "5th": 4, "five": 4, "paanchva": 4, "paanch": 4, "option 5": 4, "पांचवा": 4, "पांच": 4,
}

_DEVANAGARI_DIGIT_TRANS = str.maketrans("०१२३४५६७८९", "0123456789")
_STOP_NAME_WORDS = {
    "no", "yes", "ok", "okay", "yeah", "nope", "need", "want", "that", "this", "it",
    "new", "returning", "patient", "appointment", "doctor", "here", "book", "reschedule",
    "cancel", "help", "please", "urgent", "emergency", "hello", "hi", "hey", "namaste",
    "you", "we", "they", "my", "your", "not", "dont", "don't",
}


_DIGIT_WORDS: dict[str, str] = {
    "zero": "0", "oh": "0", "o": "0", "shunya": "0", "sunya": "0", "suna": "0", "शून्य": "0", "सून्य": "0", "सिफर": "0",
    "one": "1", "ek": "1", "एक": "1",
    "two": "2", "do": "2", "दो": "2",
    "three": "3", "teen": "3", "तीन": "3",
    "four": "4", "char": "4", "chaar": "4", "चार": "4",
    "five": "5", "paanch": "5", "panch": "5", "पांच": "5", "पाँच": "5",
    "six": "6", "chhe": "6", "che": "6", "छह": "6", "छः": "6", "छे": "6",
    "seven": "7", "saat": "7", "सात": "7",
    "eight": "8", "aath": "8", "ath": "8", "आठ": "8",
    "nine": "9", "nau": "9", "no": "9", "नौ": "9",
}

_NUMBER_WORDS: dict[str, int] = {
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
    "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
    "twentieth": 20, "thirtieth": 30,
}

_HINDI_MONTH_TRANS: dict[str, str] = {
    "जनवरी": "January", "janvari": "January",
    "फरवरी": "February", "farvari": "February",
    "मार्च": "March",
    "अप्रैल": "April",
    "मई": "May", "mai": "May",
    "जून": "June",
    "जुलाई": "July",
    "अगस्त": "August",
    "सितंबर": "September", "सितम्बर": "September",
    "अक्टूबर": "October", "अक्तूबर": "October",
    "नवंबर": "November", "नवम्बर": "November",
    "दिसंबर": "December", "दिसम्बर": "December",
}


def _normalize_digits(text: str) -> str:
    return (text or "").translate(_DEVANAGARI_DIGIT_TRANS)


_HI_LOANWORDS: dict[str, str] = {
    "नमस्ते": "namaste", "नमस्कार": "namaskar", "हेलो": "hello", "हाय": "hi", "प्रणाम": "pranam",
    "मैं": "main", "मेरा": "mera", "मेरी": "meri", "मेरे": "mere", "मुझे": "mujhe", "हम": "hum",
    "आप": "aap", "आपका": "aapka", "आपकी": "aapki", "यह": "yeh", "वह": "woh",
    "हूँ": "hoon", "हूं": "hoon", "है": "hai", "हैं": "hain", "हो": "ho", "था": "tha", "रहा": "raha", "रही": "rahi",
    "एक": "ek", "दो": "do", "तीन": "teen", "चार": "char", "पांच": "paanch", "पाँच": "paanch",
    "छह": "chhe", "छः": "chhe", "छे": "chhe", "सात": "saat", "आठ": "aath", "नौ": "nau", "शून्य": "zero",
    "पहला": "pehla", "दूसरा": "doosra", "तीसरा": "teesra", "चौथा": "chautha", "पांचवा": "paanchva",
    "नया": "naya", "नए": "naye", "नई": "nayi", "पुराना": "purana", "नाम": "naam", "में": "mein", "से": "se", "को": "ko", "का": "ka", "की": "ki", "के": "ke", "और": "aur", "पर": "par", "नहीं": "nahi", "हाँ": "haan", "जी": "ji", "कृपया": "kripya",
    "पेशेंट": "patient", "मरीज": "mareez", "रोगी": "rogi", "अपॉइंटमेंट": "appointment", "बुक": "book",
    "रीशेड्यूल": "reschedule", "रजिस्टर": "register", "रजिस्ट्रेशन": "registration", "कैंसल": "cancel",
    "बदलना": "badalna", "बदल": "badal", "करना": "karna", "करनी": "karni", "चाहिए": "chahiye",
    "डॉक्टर": "doctor", "चिकित्सक": "doctor", "रिपोर्ट": "report", "रिपोर्ट्स": "reports", "दिखाओ": "dikhao",
    "बताओ": "batao", "बताइए": "bataiye", "कहाँ": "kahan", "कहां": "kahan", "किधर": "kidhar",
    "समय": "samay", "आज": "aaj", "कल": "kal", "परसों": "parso", "बजे": "baje",
    "सीने": "seene", "छाती": "chhati", "दिल": "dil", "दर्द": "dard", "सांस": "saans", "लेने": "lene", "दिक्कत": "dikkat",
    "बुखार": "bukhar", "सर्दी": "sardi", "खांसी": "khansi", "जुकाम": "jukam", "हड्डी": "haddi", "घुटने": "ghutne",
    "बच्चा": "bacha", "बच्चे": "bache", "त्वचा": "twacha", "कान": "kaan", "नाक": "naak", "गला": "gala",
    "बेहोश": "behosh", "खून": "khoon", "इमरजेंसी": "emergency", "अर्जेंट": "urgent",
    "कार्डियोलॉजी": "cardiology", "ऑर्थोपेडिक्स": "orthopedics", "पीडियाट्रिक्स": "pediatrics", "डर्मेटोलॉजी": "dermatology", "ईएनटी": "ent",
    "स्टाफ": "staff", "रिसेप्शनिस्ट": "receptionist", "सुपरवाइजर": "supervisor", "बात": "baat",
    "फोन": "phone", "नंबर": "number", "दस्तावेज": "document", "दस्तावेज़": "document", "कागज": "kagaz",
    "फीस": "fees", "तैयारी": "prep", "मंजिल": "floor", "फ्लोर": "floor", "ओटीपी": "otp",
    "जनवरी": "january", "फरवरी": "february", "मार्च": "march", "अप्रैल": "april", "मई": "may", "जून": "june",
    "जुलाई": "july", "अगस्त": "august", "सितंबर": "september", "सितम्बर": "september",
    "अक्टूबर": "october", "अक्तूबर": "october", "नवंबर": "november", "नवम्बर": "november",
    "दिसंबर": "december", "दिसम्बर": "december",
}

_HI_CONSONANTS: dict[str, str] = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h",
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f",
}

_HI_VOWELS: dict[str, str] = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e",
}

_HI_MATRAS: dict[str, str] = {
    "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e",
}


def _transliterate_hi_word(word: str) -> str:
    clean = word.strip("।")
    if clean in _HI_LOANWORDS:
        return _HI_LOANWORDS[clean]
    res: list[str] = []
    i = 0
    n = len(clean)
    while i < n:
        ch = clean[i]
        # Handle nukta combined consonant if present
        if i + 1 < n and clean[i + 1] == "़" and (ch + "़") in _HI_CONSONANTS:
            cons = _HI_CONSONANTS[ch + "़"]
            i += 2
        elif ch in _HI_CONSONANTS:
            cons = _HI_CONSONANTS[ch]
            i += 1
        else:
            if ch in _HI_VOWELS:
                res.append(_HI_VOWELS[ch])
            elif ch in ("ं", "ँ"):
                res.append("n")
            elif ch == "ः":
                res.append("h")
            elif ch not in ("्", "़"):
                res.append(ch)
            i += 1
            continue

        if i < n and clean[i] == "्":
            res.append(cons)
            i += 1
        elif i < n and clean[i] in _HI_MATRAS:
            res.append(cons + _HI_MATRAS[clean[i]])
            i += 1
        elif i < n or len(clean) == 1:
            res.append(cons + "a")
        else:
            res.append(cons)
    return "".join(res)


def transliterate_to_hinglish(text: str) -> str:
    """Convert any Devanagari Hindi text into Romanized English/Hinglish text."""
    normalized = _normalize_digits(text or "")
    if not re.search(r"[\u0900-\u097f]", normalized):
        return normalized
    parts = re.findall(r"[\u0900-\u097f]+|[^\u0900-\u097f]+", normalized)
    out = [_transliterate_hi_word(p) if re.search(r"[\u0900-\u097f]", p) else p for p in parts]
    return re.sub(r"\s+", " ", "".join(out).replace("।", ".")).strip()


def _spoken_words_to_digits(text: str) -> str:
    """Convert spoken digit/number sequences (English + Hindi) into digit characters."""
    raw = _normalize_digits(text or "")
    tokens = re.findall(r"[A-Za-z0-9\u0900-\u097f]+|[^\sA-Za-z0-9\u0900-\u097f]+", raw)
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        low = tok.lower()
        # Handle "double <digit>" / "triple <digit>"
        if low in ("double", "डबल") and i + 1 < len(tokens):
            nxt = tokens[i + 1].lower()
            d = _DIGIT_WORDS.get(nxt) or (nxt if len(nxt) == 1 and nxt.isdigit() else None)
            if d:
                out.extend([d, d])
                i += 2
                continue
        if low in ("triple", "ट्रिपल") and i + 1 < len(tokens):
            nxt = tokens[i + 1].lower()
            d = _DIGIT_WORDS.get(nxt) or (nxt if len(nxt) == 1 and nxt.isdigit() else None)
            if d:
                out.extend([d, d, d])
                i += 2
                continue
        # Handle spoken 4-digit years like "nineteen ninety five" or "two thousand five"
        if low in ("nineteen", "eighteen") and i + 1 < len(tokens):
            prefix = "19" if low == "nineteen" else "18"
            nxt = tokens[i + 1].lower()
            if nxt in _NUMBER_WORDS and _NUMBER_WORDS[nxt] >= 20:
                tens = _NUMBER_WORDS[nxt]
                if i + 2 < len(tokens) and tokens[i + 2].lower() in _DIGIT_WORDS:
                    ones = int(_DIGIT_WORDS[tokens[i + 2].lower()])
                    out.append(f"{prefix}{tens + ones:02d}")
                    i += 3
                    continue
                out.append(f"{prefix}{tens:02d}")
                i += 2
                continue
            if nxt in _NUMBER_WORDS or nxt in _DIGIT_WORDS:
                val = _NUMBER_WORDS.get(nxt) or int(_DIGIT_WORDS[nxt])
                out.append(f"{prefix}{val:02d}")
                i += 2
                continue
        if low == "two" and i + 1 < len(tokens) and tokens[i + 1].lower() == "thousand":
            if i + 2 < len(tokens):
                nxt2 = tokens[i + 2].lower()
                if nxt2 in _NUMBER_WORDS:
                    out.append(f"{2000 + _NUMBER_WORDS[nxt2]}")
                    i += 3
                    continue
                if nxt2 in _DIGIT_WORDS:
                    out.append(f"{2000 + int(_DIGIT_WORDS[nxt2])}")
                    i += 3
                    continue
            out.append("2000")
            i += 2
            continue
        if low in _DIGIT_WORDS:
            out.append(_DIGIT_WORDS[low])
        elif low in _NUMBER_WORDS:
            val = _NUMBER_WORDS[low]
            if val >= 20 and i + 1 < len(tokens) and tokens[i + 1].lower() in _DIGIT_WORDS and _DIGIT_WORDS[tokens[i + 1].lower()] != "0":
                ones = int(_DIGIT_WORDS[tokens[i + 1].lower()])
                out.append(str(val + ones))
                i += 2
                continue
            out.append(str(val))
        else:
            out.append(tok)
        i += 1
    return " ".join(out)


def detect_language(text: str, current_lang: str = "auto") -> str:
    if current_lang == "hinglish":
        return "hinglish"
    if current_lang == "en":
        return "en"
    if re.search(r"[\u0900-\u097f]", text or ""):
        return "hinglish"
    tokens = set(re.findall(r"[a-z]+", (text or "").lower()))
    hinglish_hits = len(tokens & HINGLISH_MARKERS)
    if hinglish_hits >= 2 or (hinglish_hits >= 1 and len(tokens) <= 5):
        return "hinglish"
    return "en"


def detect_urgent_symptoms(text: str) -> list[str]:
    lowered = (text or "").lower()
    flags: list[str] = []
    for pattern, label in URGENT_PATTERNS:
        if re.search(pattern, lowered):
            flags.append(label)
    if not flags and not any(w in lowered for w in ["where", "location", "floor", "timing", "timings", "hours", "kahan", "कहाँ", "समय", "?"]):
        if re.search(r"\b(medical emergency|have an emergency|emergency|urgent)\b", lowered) or any(
            p in lowered for p in ["इमरजेंसी", "आपातकाल", "तुरंत मदद"]
        ):
            flags.append("Caller reported urgent / emergency situation")
    return flags


def _wants_staff(text: str) -> bool:
    lowered = (text or "").lower().strip()
    return any(phrase in lowered for phrase in STAFF_HANDOFF_PHRASES)


def _extract_phone(text: str, *, strict_digits_mode: bool = False) -> str | None:
    raw = text or ""
    if strict_digits_mode:
        # Map common ASR digit homophones when caller is explicitly reciting a phone number
        homophones = {
            "won": "1", "to": "2", "too": "2", "tu": "2", "tree": "3", "tin": "3",
            "for": "4", "ate": "8", "ait": "8",
        }
        tokens = re.findall(r"[A-Za-z0-9\u0900-\u097f]+|[^\sA-Za-z0-9\u0900-\u097f]+", raw)
        digit_like = sum(1 for t in tokens if t.isdigit() or t.lower() in _DIGIT_WORDS)
        if digit_like >= 4:
            raw = " ".join(homophones.get(t.lower(), t) for t in tokens)
    converted = _spoken_words_to_digits(raw)
    cleaned = re.sub(r"(\+91[\s\-,.]?)", " ", converted)
    # Match sequences of digits with spaces, commas, dashes, or dots totaling 10 digits
    compact = re.sub(r"(?<=\d)[\s,\-.]+(?=\d)", "", cleaned)
    matches = re.findall(r"\b0?(\d{10})\b", compact)
    if matches:
        return matches[0]
    return None


def _extract_patient_code(text: str) -> str | None:
    converted = _spoken_words_to_digits(text or "")
    compact = re.sub(r"(?<=\d)\s+(?=\d)", "", converted)
    # Match PAT-1001, PAT 1001, P A T 1001, पीएटी 1001, or "patient id/number 1001"
    m = re.search(
        r"(?:\bP\s*A\s*T|\bPAT|\bp8t|\bpet|\bpad|\bbat|पीएटी|patient\s*(?:id|number|no|code)|पेशेंट\s*(?:आईडी|नंबर))[\s\-:#]*(\d{3,6})\b",
        compact,
        re.IGNORECASE,
    )
    if m:
        return f"PAT-{m.group(1)}"
    return None


def _extract_dob(text: str) -> str | None:
    raw = _spoken_words_to_digits(text or "").strip()
    raw = re.sub(r"\s*([-/.])\s*", r"\1", raw)
    for hi_m, en_m in _HINDI_MONTH_TRANS.items():
        raw = re.sub(re.escape(hi_m), en_m, raw, flags=re.IGNORECASE)
    raw = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\b(?:slash|dash|hyphen|बटा|डैश)\b", "-", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*([-/.])\s*", r"\1", raw)

    # YYYY-MM-DD / YYYY/MM/DD / YYYY MM DD
    m = re.search(r"\b(19\d{2}|20[0-2]\d)[-/. ](0?[1-9]|1[0-2])[-/. ](0?[1-9]|[12]\d|3[01])\b", raw)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return d.isoformat()
        except ValueError:
            return None

    # DD-MM-YYYY / DD/MM/YYYY / DD MM YYYY
    m = re.search(r"\b(0?[1-9]|[12]\d|3[01])[-/. ](0?[1-9]|1[0-2])[-/. ](19\d{2}|20[0-2]\d)\b", raw)
    if m:
        try:
            d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            return d.isoformat()
        except ValueError:
            return None

    # Natural month names: "14 May 1998", "May 14, 1998", or "20 August 1995"
    for fmt in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%B %d, %Y", "%b %d, %Y"):
        m2 = re.search(
            r"\b(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})\b",
            raw,
        )
        if m2:
            candidate = re.sub(r"\s+", " ", m2.group(1))
            try:
                return datetime.strptime(candidate, fmt).date().isoformat()
            except ValueError:
                continue
    return None


def _extract_name(text: str, awaiting_name: bool = False) -> str | None:
    raw = (text or "").strip()
    patterns = [
        r"(?:my name is|name is|mera naam|naam)\s+([A-Za-z\u0900-\u097f][A-Za-z\u0900-\u097f.\s]{1,40})",
        r"(?:i am|i'm|this is)\s+([A-Za-z\u0900-\u097f][A-Za-z\u0900-\u097f.\s]{1,40})",
        r"(?:मेरा नाम|नाम)\s+([^\d,।]{1,40})",
    ]
    for pat in patterns:
        for m in re.finditer(pat, raw, re.IGNORECASE):
            candidate = m.group(1)
            # Stop before phone, dob, or trailing clauses
            candidate = re.split(
                r"(?:,|\band\b|\bphone\b|\bmobile\b|\bnumber\b|\bdob\b|\bborn\b|\bmy\b|\bneed\b|\bwant\b|\bbook\b|\breschedule\b|\bfor\b|\bhai\b|\bhoon\b|है|हूँ|\d)",
                candidate,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0].strip(" .,।")
            words = [w for w in candidate.split() if len(w) >= 2]
            if 1 <= len(words) <= 4:
                lower_words = {w.lower() for w in words}
                if not (lower_words & _STOP_NAME_WORDS):
                    return " ".join(w.capitalize() if w.isascii() else w for w in words)

    if awaiting_name:
        cleaned = re.sub(r"^(it's|its|name|naam|mera naam|मेरा नाम|नाम)\s+", "", raw, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s+(hai|hoon|hu|है|हूँ)$", "", cleaned, flags=re.IGNORECASE).strip(" .,।")
        if not any(ch.isdigit() for ch in _normalize_digits(cleaned)):
            words = [w for w in cleaned.split() if re.fullmatch(r"[A-Za-z\u0900-\u097f.\-']+", w)]
            lower_words = {w.lower() for w in words}
            if 1 <= len(words) <= 4 and len(cleaned) <= 45 and not (lower_words & _STOP_NAME_WORDS):
                return " ".join(w.capitalize() if w.isascii() else w for w in words)
    return None


def _extract_department(text: str, db_path: Path | None = None) -> str | None:
    lowered = (text or "").lower()
    for dept, aliases in DEPARTMENT_SYNONYMS.items():
        for alias in aliases:
            if any(ord(c) > 127 for c in alias):
                if alias in lowered:
                    return dept
            elif re.search(rf"\b{re.escape(alias)}\b", lowered):
                return dept
    for doc in list_doctors(db_path=db_path):
        parts = [p for p in doc["name"].lower().replace("dr.", "").split() if len(p) > 2]
        if any(re.search(rf"\b{re.escape(p)}\b", lowered) for p in parts):
            return doc["department"]
    return None


def _extract_preferred_date(text: str) -> str | None:
    lowered = _normalize_digits(text or "").lower()
    today = date.today()
    if re.search(r"\b(today|aaj)\b", lowered) or "आज" in lowered:
        return today.isoformat()
    if re.search(r"\b(tomorrow|kal)\b", lowered) or "कल" in lowered:
        return (today + timedelta(days=1)).isoformat()
    if re.search(r"\b(day after|parso)\b", lowered) or "परसों" in lowered:
        return (today + timedelta(days=2)).isoformat()
    m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", lowered)
    if m:
        return m.group(1)
    return None


def _pick_slot_from_text(text: str, offered_slots: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not offered_slots:
        return None
    lowered = _normalize_digits(text or "").lower().strip()
    # Normalize spoken times such as "two p m", "2 p.m.", "10 30 a.m."
    norm_time_text = lowered.replace("p.m.", "pm").replace("a.m.", "am").replace("p m", "pm").replace("a m", "am")
    for word, digit in (("nine", "9"), ("ten", "10"), ("eleven", "11"), ("twelve", "12"), ("two", "2"), ("three", "3"), ("four", "4")):
        norm_time_text = re.sub(rf"\b{word}\b", digit, norm_time_text)

    # Check exact option number or ordinal words
    for word, idx in ORDINAL_WORDS.items():
        if any(ord(c) > 127 for c in word):
            if word in lowered and 0 <= idx < len(offered_slots):
                return offered_slots[idx]
        elif re.search(rf"\b{re.escape(word)}\b", lowered):
            if 0 <= idx < len(offered_slots):
                return offered_slots[idx]

    m_num = re.fullmatch(r"(?:option\s*)?#?([1-9])\b", lowered)
    if m_num:
        idx = int(m_num.group(1)) - 1
        if 0 <= idx < len(offered_slots):
            return offered_slots[idx]

    # Match time string like "10:30" or "2:00 pm" or "2 pm"
    for slot in offered_slots:
        time_norm = slot["slot_time"].lower().lstrip("0")
        short_time = slot["slot_time"].split()[0].lower().lstrip("0")
        hour_ampm = re.sub(r":00\s+", " ", time_norm)  # "2:00 pm" -> "2 pm"
        if (
            slot["slot_time"].lower() in norm_time_text
            or time_norm in norm_time_text
            or short_time in norm_time_text
            or hour_ampm in norm_time_text
        ):
            return slot

    return None


def _format_slots_list(slots: list[dict[str, Any]], language: str) -> str:
    lines = []
    for idx, s in enumerate(slots, start=1):
        lines.append(
            f"{idx}. {s['slot_date']} at {s['slot_time']} — {s['doctor_name']} ({s['department']}, Rs. {s['consultation_fee']})"
        )
    if language == "hinglish":
        return "\n".join(lines) + "\n\nKripya option number bolein ya type karein (jaise 'first' ya '1')."
    return "\n".join(lines) + "\n\nPlease say or type the option number (for example, '1' or 'first') to confirm."


def _looks_like_greeting(text: str) -> bool:
    lowered = re.sub(r"[.,!?;:\"'।]+", "", (text or "").lower()).strip()
    return lowered in {
        "hi", "hello", "hey", "namaste", "namaskar", "good morning", "good afternoon",
        "good evening", "hii", "hola", "start", "hello there", "hi there",
        "नमस्ते", "नमस्कार", "हेलो", "हाय", "प्रणाम",
    }


def _detect_primary_intent(text: str) -> str | None:
    lowered = (text or "").lower()
    if any(
        neg in lowered
        for neg in [
            "don't want to book", "dont want to book", "do not want to book",
            "don't book", "dont book", "not booking", "no appointment",
            "nahi book", "book nahi", "नहीं बुक", "बुक नहीं",
        ]
    ):
        return None
    if any(
        w in lowered
        for w in [
            "reschedule", "re-schedule", "re schedule", "rescedule", "rescheduled",
            "change my appointment", "change appointment", "move my appointment",
            "shift", "badalna", "badal", "postpone",
            "रीशेड्यूल", "बदलना", "बदल", "समय बदल",
        ]
    ):
        return "reschedule"
    if any(
        w in lowered
        for w in [
            "my appointment", "check appointment", "existing appointment", "when is my",
            "meri appointment", "status", "मेरा अपॉइंटमेंट", "मेरी अपॉइंटमेंट", "अपॉइंटमेंट कब",
        ]
    ):
        return "check_appointment"
    if (
        any(w in lowered for w in ["report", "reports", "test result", "test results", "lab result", "रिपोर्ट", "नतीजे"])
        and not any(w in lowered for w in ["document", "documents", "bring", "carry", "required", "kagaz", "दस्तावेज"])
    ):
        return "check_reports"
    if any(
        w in lowered
        for w in [
            "register", "new patient", "sign up", "naya patient", "naya mareez", "registration",
            "नया पेशेंट", "नया मरीज", "नया रोगी", "रजिस्टर", "रजिस्ट्रेशन",
        ]
    ):
        return "register"
    if any(
        w in lowered
        for w in [
            "book", "appointment", "schedule", "consult", "consultation", "doctor se milna", "slot",
            "बुक", "अपॉइंटमेंट", "दिखाना", "डॉक्टर से मिलना", "स्लॉट",
        ]
    ):
        return "book"
    if any(
        w in lowered
        for w in [
            "returning", "existing patient", "purana patient",
            "पुराना पेशेंट", "पुराना मरीज", "पहले से रजिस्टर्ड",
        ]
    ):
        return "returning"
    return None


def _reply(
    call_id: str,
    text: str,
    *,
    meta: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    clean_text = transliterate_to_hinglish(text)
    add_message(call_id, "ai", clean_text, meta=meta, db_path=db_path)
    return {
        "call": get_call_detail(call_id, db_path=db_path),
        "reply_text": clean_text,
    }


def _escalate_to_staff(
    call: dict[str, Any],
    *,
    urgency: str,
    reason: str,
    flags: list[str],
    language: str,
    db_path: Path | None = None,
) -> dict[str, Any]:
    call_id = call["id"]
    patient_id = call.get("patient_id")
    if patient_id:
        update_patient_journey(
            patient_id,
            "STAFF_REQUIRED",
            f"Escalated ({urgency}): {reason}",
            call_id=call_id,
            actor="ai",
            db_path=db_path,
        )

    update_call(
        call_id,
        status="STAFF_REQUIRED",
        urgency=urgency,
        escalation_reason=reason,
        detected_flags=flags,
        active_flow="STAFF_HANDOFF",
        db_path=db_path,
    )
    add_message(
        call_id,
        "system",
        f"Escalation created ({urgency}): {reason}",
        meta={"flags": flags},
        db_path=db_path,
    )

    if urgency == "CRITICAL":
        if language == "hinglish":
            msg = (
                "Aapke symptoms urgent lag rahe hain. Agar yeh life-threatening emergency hai, kripya turant Emergency Desk (Ground Floor, Wing A) pahuchein ya 108 par call karein. "
                "Maine turant hamare front-desk supervisor ko aapki call aur transcript ke saath alert bhej diya hai — staff abhi connect ho rahe hain."
            )
        else:
            msg = (
                "Your symptoms sound urgent and need immediate clinical attention. If this is a life-threatening emergency, please go straight to Emergency (Ground Floor, Wing A) or call 108 / local emergency services immediately. "
                "I have alerted our front-desk supervisor with your live transcript right now—a staff member is taking over this call."
            )
    else:
        if language == "hinglish":
            msg = "Maine aapki call hamare front-desk staff ko transfer kar di hai. Ek staff member abhi Supervisor Desk se aapse judenge."
        else:
            msg = "I am connecting you to our front-desk staff right away. Your conversation summary is live on the Supervisor Desk, and a staff member will respond here shortly."

    return _reply(call_id, msg, meta={"escalation": True, "urgency": urgency, "flags": flags}, db_path=db_path)


def _llm_or_fallback(
    call_id: str,
    text: str,
    language: str,
    fallback_text: str,
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Use Gemini grounded reply for conversational/non-matching inputs, falling back to rule text."""
    updated_call = update_call(call_id, language=language, db_path=db_path) or get_call_detail(call_id, db_path=db_path)
    llm_out = generate_grounded_reply(updated_call, text, language, db_path=db_path) if updated_call else None
    if llm_out:
        return _reply(
            call_id,
            llm_out["text"],
            meta={
                "llm_grounded": True,
                "llm_provider": llm_out["provider"],
                "llm_model": llm_out["model"],
            },
            db_path=db_path,
        )
    return _reply(call_id, fallback_text, db_path=db_path)


def process_patient_message(
    call_id: str,
    user_text: str,
    *,
    language_override: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Process one patient utterance (voice transcript or text) and update call + patient state."""
    call = get_call_detail(call_id, db_path=db_path)
    if not call:
        raise ValueError(f"Call {call_id} not found.")

    raw_text = (user_text or "").strip()
    if not raw_text:
        return {"call": call, "reply_text": ""}

    base_lang = language_override if language_override in ("auto", "en", "hinglish") else call.get("language", "auto")
    language = detect_language(raw_text, base_lang)
    text = transliterate_to_hinglish(raw_text)
    add_message(call_id, "patient", text, meta={"detected_language": language}, db_path=db_path)

    # 1. If staff already took over, do not generate AI reply; staff replies directly.
    if call["status"] == "STAFF_CONNECTED":
        return {"call": get_call_detail(call_id, db_path=db_path), "reply_text": ""}

    # 2. If call is awaiting staff handoff, check if patient adds more urgent details or waits.
    if call["status"] == "STAFF_REQUIRED":
        flags = detect_urgent_symptoms(text)
        if flags:
            merged_flags = list(dict.fromkeys(call.get("detected_flags", []) + flags))
            update_call(call_id, detected_flags=merged_flags, urgency="CRITICAL", db_path=db_path)
        wait_msg = (
            "Hamare front-desk staff ko alert mil chuka hai aur woh aapke message dekh rahe hain. Emergency mein kripya 108 call karein ya Ground Floor Wing A pahuchein."
            if language == "hinglish"
            else "Our front-desk staff has been notified and can see your messages live. If this is an acute medical emergency, please call 108 or go to Emergency (Ground Floor, Wing A)."
        )
        return _reply(call_id, wait_msg, db_path=db_path)

    # 3. Always run Urgent Red-Flag Detection first!
    urgent_flags = detect_urgent_symptoms(text)
    if urgent_flags:
        return _escalate_to_staff(
            call,
            urgency="CRITICAL",
            reason="; ".join(urgent_flags),
            flags=urgent_flags,
            language=language,
            db_path=db_path,
        )

    # 4. Explicit human staff request
    if _wants_staff(text):
        return _escalate_to_staff(
            call,
            urgency="URGENT",
            reason="Patient requested front-desk staff assistance",
            flags=["Caller requested human staff"],
            language=language,
            db_path=db_path,
        )

    flow = call.get("active_flow") or "IDLE"
    flow_data: dict[str, Any] = dict(call.get("flow_data") or {})
    patient = call.get("patient")

    # 5. Extract entities opportunistically from any message
    strict_phone_mode = (
        flow_data.get("awaiting") == "phone"
        or flow in ("IDENTIFY_RETURNING", "REGISTER_PATIENT")
    )
    extracted_phone = _extract_phone(text, strict_digits_mode=strict_phone_mode)
    extracted_code = _extract_patient_code(text)
    extracted_dob = _extract_dob(text)
    awaiting_name_now = flow == "REGISTER_PATIENT" and flow_data.get("awaiting") == "full_name"
    extracted_name = _extract_name(text, awaiting_name=awaiting_name_now)
    extracted_dept = _extract_department(text, db_path=db_path)
    extracted_date = _extract_preferred_date(text)
    detected_intent = _detect_primary_intent(text)

    if extracted_dept:
        if flow_data.get("department") and flow_data.get("department") != extracted_dept:
            flow_data.pop("offered_slots", None)
            flow_data.pop("preferred_doctor", None)
            flow_data["_dept_switched"] = True
        flow_data["department"] = extracted_dept
    if extracted_date:
        flow_data["preferred_date"] = extracted_date
    low_msg = text.lower()
    if any(w in low_msg for w in ("morning", "subah", "am")):
        flow_data["preferred_time_of_day"] = "morning"
    elif any(w in low_msg for w in ("afternoon", "dopahar")):
        flow_data["preferred_time_of_day"] = "afternoon"
    elif any(w in low_msg for w in ("evening", "shaam", "pm")):
        flow_data["preferred_time_of_day"] = "evening"
    if detected_intent in ("book", "reschedule") and flow == "IDLE":
        flow_data["pending_intent"] = detected_intent

    # Handle explicit corrections / interruptions ("wait", "changed my mind", "something else", "not that doctor")
    is_reset_phrase = any(
        p in low_msg
        for p in (
            "changed my mind",
            "let's do something else",
            "lets do something else",
            "something else",
            "start over",
            "never mind",
            "nevermind",
            "no, that's wrong",
            "that's wrong",
            "thats wrong",
            "galat hai",
        )
    ) or low_msg.strip() in ("wait", "wait.", "ruko", "stop")
    if is_reset_phrase and not extracted_dept and not extracted_date and detected_intent not in ("book", "reschedule", "check_reports", "check_appointment"):
        update_call(call_id, active_flow="IDLE", flow_data={}, language=language, db_path=db_path)
        reset_msg = (
            "Bilkul, koi baat nahi. Bataiye ab main aapki kya madad kar sakti hoon — naya appointment book karna hai, reschedule karna hai, ya report check karni hai?"
            if language == "hinglish"
            else "No problem at all. What would you like to do instead — book a new appointment, reschedule, or check reports?"
        )
        return _reply(call_id, reset_msg, db_path=db_path)

    if any(p in low_msg for p in ("not that doctor", "different doctor", "another doctor", "doosre doctor")) and flow in ("BOOK_SELECT_SLOT", "RESCHEDULE_SELECT_SLOT"):
        flow_data.pop("preferred_doctor", None)
        flow_data.pop("offered_slots", None)
        if flow == "BOOK_SELECT_SLOT" and patient:
            return _present_booking_slots(
                call_id,
                patient,
                flow_data,
                language,
                prefix="Sure, let's look at other available doctors. " if language != "hinglish" else "Theek hai, doosre doctors ke slots dikhati hoon. ",
                db_path=db_path,
            )

    # Try identifying an existing patient only when explicit Patient ID (PAT-xxxx) is provided
    can_auto_identify = (
        not patient
        and flow != "REGISTER_PATIENT"
        and detected_intent != "register"
        and flow_data.get("pending_intent") != "register"
        and bool(extracted_code)
    )
    if can_auto_identify:
        found = find_patient(
            patient_code=extracted_code,
            db_path=db_path,
        )
        if found:
            patient = found
            update_call(call_id, patient_id=patient["id"], language=language, db_path=db_path)
            add_message(
                call_id,
                "system",
                f"Identified returning patient: {patient['full_name']} ({patient['patient_code']}) • State: {patient['journey_state']}",
                db_path=db_path,
            )
            # Clear registration fields if we just matched a returning patient
            for k in ("reg_name", "reg_phone", "reg_dob", "awaiting", "conflict_phone_patient_id"):
                flow_data.pop(k, None)

            # Decide what to do right after identifying the returning patient
            active_apts = get_patient_appointments(patient["id"], active_only=True, db_path=db_path)
            intent_now = detected_intent or flow_data.get("pending_intent")

            # Also check if the same message asked an FAQ!
            kb_hit = search_kb(text, language=language, db_path=db_path)

            if intent_now == "reschedule" or (not intent_now and active_apts and "reschedule" in text.lower()):
                return _enter_reschedule_flow(call_id, patient, flow_data, language, kb_hit=kb_hit, db_path=db_path)

            if intent_now == "book":
                return _enter_booking_flow(call_id, patient, flow_data, language, user_text=text, kb_hit=kb_hit, db_path=db_path)

            if intent_now == "check_reports":
                return _enter_reports_flow(call_id, patient, flow_data, language, db_path=db_path)

            # Default welcome back for returning patient
            apt_summary = ""
            if active_apts:
                a = active_apts[0]
                if language == "hinglish":
                    apt_summary = (
                        f" Aapki aane wali appointment ({a['booking_ref']}) {a['doctor_name']} ({a['department']}) ke saath "
                        f"{a['slot_date']} ko {a['slot_time']} par hai."
                    )
                else:
                    apt_summary = (
                        f" Your upcoming appointment ({a['booking_ref']}) is with {a['doctor_name']} ({a['department']}) on {a['slot_date']} at {a['slot_time']}."
                    )
            kb_prefix = f"{kb_hit['answer']}\n\n" if kb_hit else ""
            update_call(call_id, active_flow="IDLE", flow_data=flow_data, language=language, db_path=db_path)
            if language == "hinglish":
                msg = (
                    f"{kb_prefix}Swagat hai, {patient['full_name']} ({patient['patient_code']})! "
                    f"Aapka current status {patient['journey_state']} hai.{apt_summary} "
                    "Kya aap naya appointment book karna chahenge, existing appointment reschedule karni hai, ya hospital info poochhni hai?"
                )
            else:
                msg = (
                    f"{kb_prefix}Welcome back, {patient['full_name']} ({patient['patient_code']})! "
                    f"Your current journey status is {patient['journey_state']}.{apt_summary} "
                    "Would you like to book a new appointment, reschedule your visit, or ask a hospital question?"
                )
            return _reply(call_id, msg, db_path=db_path)

    # 6. Check KB / FAQ interrupt anytime (unless user is replying with a slot number, phone, DOB, intake, or booking/reschedule action)
    is_slot_pick = flow in ("BOOK_SELECT_SLOT", "RESCHEDULE_SELECT_SLOT") and _pick_slot_from_text(
        text, flow_data.get("offered_slots", [])
    ) is not None
    explicit_faq_cue = "?" in text or any(
        w in text.lower()
        for w in [
            "where", "kahan", "kidhar", "कहाँ", "कहां", "floor", "wing", "timing", "timings", "hours", "समय",
            "document", "documents", "kagaz", "दस्तावेज", "दस्तावेज़", "policy", "policies", "नियम", "पॉलिसी",
            "fee", "fees", "cost", "फीस", "available", "availability", "doctor schedule", "opd schedule",
            "prep", "preparation", "fasting", "तैयारी",
        ]
    )
    should_skip_kb_for_action = (
        detected_intent in ("book", "reschedule", "register", "check_appointment", "check_reports", "returning")
        and not explicit_faq_cue
    )
    if (
        not is_slot_pick
        and not extracted_phone
        and not extracted_dob
        and not should_skip_kb_for_action
        and flow != "VERIFY_REPORT_OTP"
        and (flow != "BOOK_INTAKE" or explicit_faq_cue)
    ):
        kb_hit = search_kb(text, language=language, db_path=db_path)
        if kb_hit and not (detected_intent in ("book", "reschedule") and extracted_dept):
            follow_hint = ""
            if flow == "REGISTER_PATIENT":
                awaiting = flow_data.get("awaiting")
                if awaiting == "full_name":
                    follow_hint = (
                        "\n\nJab aap registration aage badhana chahein, kripya apna poora naam batayein."
                        if language == "hinglish"
                        else "\n\nWhenever you're ready to continue registration, please share your full name."
                    )
                elif awaiting == "phone":
                    follow_hint = (
                        "\n\nRegistration poora karne ke liye kripya apna 10-digit phone number ek-ek digit bolkar batayein."
                        if language == "hinglish"
                        else "\n\nTo continue registration, please share your 10-digit phone number, speaking digit by digit."
                    )
            elif flow in ("BOOK_SELECT_SLOT", "RESCHEDULE_SELECT_SLOT"):
                follow_hint = (
                    "\n\nConfirm karne ke liye kripya slot option number (1, 2, 3...) bolein ya type karein."
                    if language == "hinglish"
                    else "\n\nWhenever you're ready, please reply with the slot option number (1, 2, 3...) to confirm."
                )
            update_call(call_id, language=language, db_path=db_path)
            return _reply(
                call_id,
                f"{kb_hit['answer']}{follow_hint}",
                meta={"kb_source": kb_hit["title"], "kb_category": kb_hit["category"]},
                db_path=db_path,
            )

    # 7. Active Multi-Turn Flows
    if flow == "VERIFY_REPORT_OTP" and patient:
        if any(w in text.lower() for w in ("resend", "new otp", "another otp", "दोबारा", "dobara", "naya otp")):
            otp_info = request_report_otp(patient["id"], call_id=call_id, db_path=db_path)
            msg = (
                f"Naya verification OTP aapki screen par dikhaya gaya hai ({otp_info['demo_otp']}). Kripya 6-digit OTP batayein ya enter karein."
                if language == "hinglish"
                else f"A fresh verification OTP is shown on your screen ({otp_info['demo_otp']}). Please enter or speak the 6-digit code to unlock your reports."
            )
            return _reply(call_id, msg, db_path=db_path)

        compact_digits = re.sub(r"[\s,\-.]+", "", _spoken_words_to_digits(text))
        m_otp = re.search(r"(\d{6})", compact_digits)
        if m_otp and verify_report_otp(patient["id"], m_otp.group(1), call_id=call_id, db_path=db_path):
            update_call(call_id, active_flow="IDLE", flow_data={}, language=language, db_path=db_path)
            return _reply(call_id, _format_reports_reply(patient, call_id, language, db_path=db_path), db_path=db_path)
        err_otp = (
            "Galat OTP hai. Kripya apni screen par dikhaya gaya 6-digit OTP bolein ya enter karein (ya 'resend OTP' bolein)."
            if language == "hinglish"
            else "Invalid OTP. Please enter or speak the 6-digit OTP displayed on your screen to view your reports (or say 'resend OTP')."
        )
        return _reply(call_id, err_otp, db_path=db_path)

    if flow == "REGISTER_PATIENT":
        return _handle_registration_turn(
            call_id, text, flow_data, language,
            extracted_name=extracted_name,
            extracted_phone=extracted_phone,
            extracted_dob=extracted_dob,
            db_path=db_path,
        )

    if flow == "BOOK_INTAKE" and patient:
        flow_data["reason"] = text
        if not flow_data.get("department"):
            flow_data["department"] = _extract_department(text, db_path=db_path) or "General Medicine"
        update_patient_journey(
            patient["id"],
            "INTAKE_COMPLETED",
            f"Intake captured: {text[:120]} ({flow_data['department']})",
            call_id=call_id,
            actor="ai",
            intake_notes=text,
            db_path=db_path,
        )
        return _present_booking_slots(call_id, patient, flow_data, language, db_path=db_path)

    if flow == "BOOK_SELECT_SLOT" and patient:
        offered = flow_data.get("offered_slots", [])
        chosen = _pick_slot_from_text(text, offered)
        if chosen:
            try:
                apt = book_appointment(
                    patient_id=patient["id"],
                    slot_id=chosen["slot_id"],
                    reason=flow_data.get("reason") or f"{chosen['department']} consultation",
                    call_id=call_id,
                    actor="ai",
                    db_path=db_path,
                )
                update_call(call_id, active_flow="IDLE", flow_data={}, language=language, db_path=db_path)
                add_message(
                    call_id,
                    "system",
                    f"Appointment booked: {apt['booking_ref']} • {apt['doctor_name']} on {apt['slot_date']} at {apt['slot_time']}",
                    db_path=db_path,
                )
                if language == "hinglish":
                    msg = (
                        f"Aapki appointment confirm ho gayi hai! Reference: {apt['booking_ref']}.\n"
                        f"Doctor: {apt['doctor_name']} ({apt['department']}) — {apt['floor_wing']}\n"
                        f"Date & Time: {apt['slot_date']} at {apt['slot_time']}\n\n"
                        f"Preparation instructions: {apt['prep_instructions']} Registration ke liye apna photo ID saath laayein."
                    )
                else:
                    msg = (
                        f"Your appointment is confirmed! Booking reference: {apt['booking_ref']}.\n"
                        f"Doctor: {apt['doctor_name']} ({apt['department']}) — {apt['floor_wing']}\n"
                        f"Date & Time: {apt['slot_date']} at {apt['slot_time']}\n\n"
                        f"Preparation sent: {apt['prep_instructions']} Please carry a valid photo ID."
                    )
                return _reply(call_id, msg, meta={"appointment": apt}, db_path=db_path)
            except ValueError as exc:
                return _reply(call_id, f"{exc}", db_path=db_path)

        # Maybe caller wants a different department, date, or time of day instead
        if extracted_dept or extracted_date or any(w in text.lower() for w in ("morning", "afternoon", "evening", "subah", "shaam")):
            dept_switched = flow_data.pop("_dept_switched", False)
            prefix = ""
            if dept_switched and extracted_dept:
                prefix = (
                    f"Zaroor! {extracted_dept} ke liye slots dekh rahi hoon. "
                    if language == "hinglish"
                    else f"Sure! Let's book {extracted_dept} instead. "
                )
            return _present_booking_slots(call_id, patient, flow_data, language, prefix=prefix, db_path=db_path)

        retry_slot = (
            "Kripya upar diye gaye options mein se number chunein (jaise '1' ya 'pehla'), ya koi doosra department ya din (jaise 'kal') batayein."
            if language == "hinglish"
            else "Please pick an option number from the list above (for example '1' or 'first'), or tell me another department or date (like 'tomorrow')."
        )
        return _llm_or_fallback(call_id, text, language, retry_slot, db_path=db_path)

    if flow == "RESCHEDULE_SELECT_SLOT" and patient:
        offered = flow_data.get("offered_slots", [])
        chosen = _pick_slot_from_text(text, offered)
        if chosen:
            try:
                apt = reschedule_appointment(
                    appointment_id=int(flow_data["reschedule_appointment_id"]),
                    new_slot_id=chosen["slot_id"],
                    call_id=call_id,
                    actor="ai",
                    db_path=db_path,
                )
                update_call(call_id, active_flow="IDLE", flow_data={}, language=language, db_path=db_path)
                add_message(
                    call_id,
                    "system",
                    f"Appointment rescheduled: {apt['booking_ref']} moved to {apt['slot_date']} at {apt['slot_time']}",
                    db_path=db_path,
                )
                if language == "hinglish":
                    msg = (
                        f"Aapki appointment {apt['booking_ref']} reschedule ho gayi hai!\n"
                        f"Naya slot: {apt['slot_date']} at {apt['slot_time']} — {apt['doctor_name']} ({apt['department']}, {apt['floor_wing']}).\n"
                        f"Kripya 15 minute pehle pahuchein."
                    )
                else:
                    msg = (
                        f"Your appointment {apt['booking_ref']} has been rescheduled!\n"
                        f"New time: {apt['slot_date']} at {apt['slot_time']} with {apt['doctor_name']} ({apt['department']}, {apt['floor_wing']}).\n"
                        f"Preparation reminder: {apt['prep_instructions']}"
                    )
                return _reply(call_id, msg, meta={"appointment": apt}, db_path=db_path)
            except ValueError as exc:
                return _reply(call_id, f"{exc}", db_path=db_path)

        if extracted_dept or extracted_date:
            return _enter_reschedule_flow(call_id, patient, flow_data, language, db_path=db_path)

        retry_resched = (
            "Kripya upar diye gaye options mein se ek number bolein (jaise '1' ya 'pehla'), ya apna pasandida din (jaise 'kal') batayein."
            if language == "hinglish"
            else "Please reply with one of the listed option numbers (like '1' or 'first'), or mention a preferred day like 'tomorrow'."
        )
        return _reply(call_id, retry_resched, db_path=db_path)

    # 8. Entry from IDLE / Intent Routing
    if _looks_like_greeting(text):
        update_call(call_id, language=language, db_path=db_path)
        if patient:
            msg = (
                f"Namaste {patient['full_name']}! Kaise madad karoon? Aap appointment book, reschedule, ya hospital info poochh sakte hain."
                if language == "hinglish"
                else f"Hello {patient['full_name']}! How can I help you today? I can help book or reschedule an appointment, or answer hospital questions."
            )
            return _reply(call_id, msg, db_path=db_path)
        msg = (
            "Namaste! Arogya Hospital Reception mein aapka swagat hai. Kya aap naye patient hain ya returning patient? "
            "Aap naya registration, appointment booking, reschedule, ya hospital timings/directions poochh sakte hain."
            if language == "hinglish"
            else "Hello! Welcome to ArogyaVaani. Are you a new patient or a returning patient? "
            "I can help you register, book or reschedule an appointment, or answer hospital FAQs."
        )
        return _reply(call_id, msg, db_path=db_path)

    # Explicit "new patient" or "register" (also accept bare "new" / "naya" when asked new vs returning)
    is_new_choice = detected_intent == "register" or re.search(
        r"\b(new patient|i am new|i'm new|naya patient)\b", text.lower()
    ) or (flow == "CHOOSE_PATIENT_TYPE" and re.fullmatch(r"\s*(new|naya|naya hoon|new one)\s*[.!]?\s*", text.lower()))
    if is_new_choice:
        flow_data.setdefault("pending_intent", "book" if "book" in text.lower() or "appointment" in text.lower() else None)
        return _handle_registration_turn(
            call_id, text, flow_data, language,
            extracted_name=extracted_name,
            extracted_phone=extracted_phone,
            extracted_dob=extracted_dob,
            db_path=db_path,
            just_started=True,
        )

    # Explicit "returning patient" without phone yet
    if detected_intent == "returning" and not patient:
        update_call(call_id, active_flow="IDENTIFY_RETURNING", flow_data=flow_data, language=language, db_path=db_path)
        msg = (
            "Bilkul! Kripya apna 10-digit phone number ek-ek digit bolkar batayein ya Patient ID (jaise PAT-1001) batayein."
            if language == "hinglish"
            else "Of course! Please share your 10-digit registered phone number, speaking digit by digit, or share your Patient ID (for example, PAT-1001)."
        )
        return _reply(call_id, msg, db_path=db_path)

    if detected_intent == "reschedule":
        if not patient:
            flow_data["pending_intent"] = "reschedule"
            update_call(call_id, active_flow="IDENTIFY_RETURNING", flow_data=flow_data, language=language, db_path=db_path)
            msg = (
                "Main aapki appointment reschedule karne mein madad kar sakti hoon. Pehle apna 10-digit registered phone number ek-ek digit bolkar ya Patient ID batayein."
                if language == "hinglish"
                else "I can certainly help reschedule your appointment. Please share your 10-digit registered phone number, speaking digit by digit, or your Patient ID (e.g., PAT-1001) so I can pull up your booking."
            )
            return _reply(call_id, msg, db_path=db_path)
        return _enter_reschedule_flow(call_id, patient, flow_data, language, db_path=db_path)

    if detected_intent == "check_appointment":
        if not patient:
            flow_data["pending_intent"] = "check_appointment"
            update_call(call_id, active_flow="IDENTIFY_RETURNING", flow_data=flow_data, language=language, db_path=db_path)
            msg = (
                "Kripya apna 10-digit registered phone number ek-ek digit bolkar ya Patient ID (jaise PAT-1001) batayein taaki main aapki appointment dekh sakoon."
                if language == "hinglish"
                else "Please share your 10-digit registered phone number, speaking digit by digit, or your Patient ID so I can look up your appointment."
            )
            return _reply(call_id, msg, db_path=db_path)
        apts = get_patient_appointments(patient["id"], active_only=True, db_path=db_path)
        if not apts:
            msg = (
                f"{patient['full_name']}, abhi aapki koi active upcoming appointment nahi hai. Kya aap nayi appointment book karna chahenge?"
                if language == "hinglish"
                else f"{patient['full_name']}, you currently have no active upcoming appointments. Would you like to book one?"
            )
            return _reply(call_id, msg, db_path=db_path)
        a = apts[0]
        msg = (
            f"Aapki appointment {a['booking_ref']} {a['doctor_name']} ({a['department']}) ke saath {a['slot_date']} ko {a['slot_time']} par {a['floor_wing']} mein hai. Kya aap isse reschedule karna chahenge?"
            if language == "hinglish"
            else f"You have appointment {a['booking_ref']} with {a['doctor_name']} ({a['department']}) on {a['slot_date']} at {a['slot_time']} at {a['floor_wing']}. Would you like to reschedule it?"
        )
        return _reply(call_id, msg, db_path=db_path)

    if detected_intent == "check_reports":
        if not patient:
            flow_data["pending_intent"] = "check_reports"
            update_call(call_id, active_flow="IDENTIFY_RETURNING", flow_data=flow_data, language=language, db_path=db_path)
            msg = (
                "Reports dekhne ke liye pehle apna 10-digit registered phone number ek-ek digit bolkar ya Patient ID (jaise PAT-1001) batayein."
                if language == "hinglish"
                else "To check your lab reports, please share your 10-digit registered phone number, speaking digit by digit, or your Patient ID (e.g., PAT-1001) first."
            )
            return _reply(call_id, msg, db_path=db_path)
        return _enter_reports_flow(call_id, patient, flow_data, language, db_path=db_path)

    if detected_intent == "book" or extracted_dept:
        if not patient:
            flow_data["pending_intent"] = "book"
            update_call(call_id, active_flow="CHOOSE_PATIENT_TYPE", flow_data=flow_data, language=language, db_path=db_path)
            if language == "hinglish":
                msg = (
                    "Zaroor, main appointment book karne mein madad karungi. "
                    "Kya aap naye patient hain (new patient) ya pehle se registered hain (returning patient — apna 10-digit phone number ek-ek digit bolkar batayein)?"
                )
            else:
                msg = (
                    "I'd be happy to help you book an appointment. Are you a new patient or a returning patient? "
                    "(If returning, please share your 10-digit phone number digit by digit; if new, say 'new patient' or tell me your full name.)"
                )
            return _reply(call_id, msg, db_path=db_path)
        return _enter_booking_flow(call_id, patient, flow_data, language, user_text=text, db_path=db_path)

    if flow == "CHOOSE_PATIENT_TYPE" and not patient:
        # Caller might have directly given their name after being asked new vs returning
        if extracted_name:
            flow_data["reg_name"] = extracted_name
            return _handle_registration_turn(
                call_id, text, flow_data, language,
                extracted_name=extracted_name,
                extracted_phone=extracted_phone,
                extracted_dob=extracted_dob,
                db_path=db_path,
            )
        msg = (
            "Kripya batayein ki aap naye patient hain ('new patient' bolein) ya returning patient hain toh apna 10-digit phone number ek-ek digit bolkar batayein."
            if language == "hinglish"
            else "Please let me know if you are a 'new patient' (to register) or share your 10-digit phone number digit by digit if you are a returning patient."
        )
        return _reply(call_id, msg, db_path=db_path)

    if flow == "IDENTIFY_RETURNING" and not patient:
        msg = (
            "Mujhe abhi aapka matching patient record nahi mila. Kripya apna 10-digit registered phone number ek-ek digit bolkar batayein ya registration ke liye 'new patient' bolein."
            if language == "hinglish"
            else "I couldn't find a matching patient record yet. Please share your 10-digit registered phone number, speaking digit by digit, or say 'new patient' to register."
        )
        return _llm_or_fallback(call_id, text, language, msg, db_path=db_path)

    # Grounded Cloud LLM fallback for non-predefined open-ended questions
    updated_call = update_call(call_id, language=language, db_path=db_path) or call
    llm_out = generate_grounded_reply(updated_call, text, language, db_path=db_path)
    if llm_out:
        return _reply(
            call_id,
            llm_out["text"],
            meta={
                "llm_grounded": True,
                "llm_provider": llm_out["provider"],
                "llm_model": llm_out["model"],
            },
            db_path=db_path,
        )

    # Deterministic fallback when no LLM API key is configured or API is unavailable
    if language == "hinglish":
        fallback = (
            "Main aapki new patient registration, appointment booking, rescheduling, ya hospital timings/locations/documents ke sawaalon mein madad kar sakti hoon. "
            "Aaj aapko kis cheez mein madad chahiye?"
        )
    else:
        fallback = (
            "I can help you register as a new patient, book or reschedule an appointment, answer questions about hospital timings, locations, or required documents, or connect you to staff. "
            "How would you like to proceed?"
        )
    return _reply(call_id, fallback, db_path=db_path)


def _handle_registration_turn(
    call_id: str,
    text: str,
    flow_data: dict[str, Any],
    language: str,
    *,
    extracted_name: str | None,
    extracted_phone: str | None,
    extracted_dob: str | None,
    db_path: Path | None = None,
    just_started: bool = False,
) -> dict[str, Any]:
    # If caller previously entered a phone belonging to another patient and now confirms "use existing"
    if flow_data.get("conflict_phone_patient_id") and any(
        p in (text or "").lower() for p in ("use existing", "load existing", "existing", "haan", "yes")
    ):
        existing = find_patient(patient_id=int(flow_data["conflict_phone_patient_id"]), db_path=db_path)
        if existing:
            for k in ("reg_name", "reg_phone", "reg_dob", "awaiting", "conflict_phone_patient_id"):
                flow_data.pop(k, None)
            update_call(call_id, patient_id=existing["id"], active_flow="IDLE", flow_data=flow_data, language=language, db_path=db_path)
            add_message(
                call_id,
                "system",
                f"Existing record matched by phone: {existing['full_name']} ({existing['patient_code']})",
                db_path=db_path,
            )
            if flow_data.get("pending_intent") == "book":
                return _enter_booking_flow(call_id, existing, flow_data, language, db_path=db_path)
            if flow_data.get("pending_intent") == "reschedule":
                return _enter_reschedule_flow(call_id, existing, flow_data, language, db_path=db_path)
            msg = (
                f"Aapka purana profile load ho gaya hai: {existing['full_name']} ({existing['patient_code']}). Aaj main aapki kaise madad kar sakti hoon?"
                if language == "hinglish"
                else f"Loaded your existing profile: {existing['full_name']} ({existing['patient_code']}). How can I help you today?"
            )
            return _reply(call_id, msg, db_path=db_path)

    if extracted_name and not flow_data.get("reg_name"):
        flow_data["reg_name"] = extracted_name

    # Check if user entered invalid digits or a phone belonging to an older patient
    if extracted_phone:
        existing = find_patient(phone=extracted_phone, db_path=db_path)
        if existing:
            reg_name = (flow_data.get("reg_name") or "").strip()
            if reg_name and existing["full_name"].strip().lower() != reg_name.lower():
                flow_data["conflict_phone_patient_id"] = existing["id"]
                flow_data["awaiting"] = "phone"
                update_call(call_id, active_flow="REGISTER_PATIENT", flow_data=flow_data, language=language, db_path=db_path)
                msg = (
                    f"Yeh phone number ({extracted_phone}) pehle se {existing['full_name']} ({existing['patient_code']}) ke naam par registered hai. "
                    f"Kripya {reg_name} ke liye koi doosra 10-digit phone number batayein, ya purana profile load karne ke liye 'use existing' bolein."
                    if language == "hinglish"
                    else f"That phone number ({extracted_phone}) is already registered to {existing['full_name']} ({existing['patient_code']}). "
                    f"Please share a different 10-digit phone number to register {reg_name}, or say 'use existing' to load {existing['full_name']}'s profile."
                )
                return _reply(call_id, msg, db_path=db_path)

            for k in ("reg_name", "reg_phone", "reg_dob", "awaiting", "conflict_phone_patient_id"):
                flow_data.pop(k, None)
            update_call(call_id, patient_id=existing["id"], active_flow="IDLE", flow_data=flow_data, language=language, db_path=db_path)
            add_message(
                call_id,
                "system",
                f"Existing record matched by phone: {existing['full_name']} ({existing['patient_code']})",
                db_path=db_path,
            )
            if flow_data.get("pending_intent") == "book":
                return _enter_booking_flow(call_id, existing, flow_data, language, db_path=db_path)
            if flow_data.get("pending_intent") == "reschedule":
                return _enter_reschedule_flow(call_id, existing, flow_data, language, db_path=db_path)
            msg = (
                f"Achhi khabar — aap pehle se {existing['full_name']} ({existing['patient_code']}) ke naam se registered hain! Aaj main aapki kaise madad kar sakti hoon?"
                if language == "hinglish"
                else f"Good news—you are already registered as {existing['full_name']} ({existing['patient_code']})! How can I help you today?"
            )
            return _reply(call_id, msg, db_path=db_path)
        flow_data.pop("conflict_phone_patient_id", None)
        flow_data["reg_phone"] = extracted_phone
    elif flow_data.get("awaiting") == "phone" and not just_started:
        # Validate partial/bad phone input
        digits = "".join(ch for ch in _spoken_words_to_digits(text) if ch.isdigit())
        if digits and len(digits) != 10:
            msg = (
                "Yeh phone number adhoora lag raha hai — kripya apna 10-digit mobile number ek-ek digit bolkar batayein (jaise 9-8-7-6-5-4-3-2-1-0)."
                if language == "hinglish"
                else "That phone number looks incomplete—please speak all 10 digits clearly, digit by digit (for example, 9-8-7-6-5-4-3-2-1-0)."
            )
            return _reply(call_id, msg, db_path=db_path)

    if extracted_dob:
        flow_data["reg_dob"] = extracted_dob

    # Check remaining required fields (Full Name & 10-digit Phone)
    if not flow_data.get("reg_name"):
        flow_data["awaiting"] = "full_name"
        update_call(call_id, active_flow="REGISTER_PATIENT", flow_data=flow_data, language=language, db_path=db_path)
        msg = (
            "Zaroor! Naye patient registration ke liye kripya apna poora naam (full name) batayein."
            if language == "hinglish"
            else "Let's get you registered! Please share your full name (fictional demo name)."
        )
        return _reply(call_id, msg, db_path=db_path)

    if not flow_data.get("reg_phone"):
        flow_data["awaiting"] = "phone"
        update_call(call_id, active_flow="REGISTER_PATIENT", flow_data=flow_data, language=language, db_path=db_path)
        msg = (
            f"Shukriya {flow_data['reg_name']}. Ab apna 10-digit phone number ek-ek digit bolkar batayein (jaise 9-8-7-6-5-4-3-2-1-0)."
            if language == "hinglish"
            else f"Thanks, {flow_data['reg_name']}. Now please share your 10-digit phone number, speaking digit by digit (for example, 9-8-7-6-5-4-3-2-1-0)."
        )
        return _reply(call_id, msg, db_path=db_path)

    # All required registration fields collected -> create patient!
    patient = create_patient(
        full_name=flow_data["reg_name"],
        phone=flow_data["reg_phone"],
        dob=flow_data.get("reg_dob") or "N/A",
        preferred_language=language,
        call_id=call_id,
        db_path=db_path,
    )
    for k in ("reg_name", "reg_phone", "reg_dob", "awaiting", "conflict_phone_patient_id"):
        flow_data.pop(k, None)

    update_call(call_id, patient_id=patient["id"], active_flow="IDLE", flow_data=flow_data, language=language, db_path=db_path)
    add_message(
        call_id,
        "system",
        f"Patient registered: {patient['full_name']} ({patient['patient_code']}) • State: REGISTERED",
        db_path=db_path,
    )

    if flow_data.get("pending_intent") == "book":
        reg_prefix = (
            f"Registration poora ho gaya! Aapka Patient ID hai {patient['patient_code']}.\n\n"
            if language == "hinglish"
            else f"Registration complete! Your Patient ID is {patient['patient_code']}.\n\n"
        )
        return _enter_booking_flow(
            call_id,
            patient,
            flow_data,
            language,
            prefix=reg_prefix,
            db_path=db_path,
        )

    msg = (
        f"Registration complete, {patient['full_name']}! Aapka Patient ID hai {patient['patient_code']}. "
        "Kya aap ab kisi doctor ke saath appointment book karna chahenge?"
        if language == "hinglish"
        else f"Registration complete, {patient['full_name']}! Your Patient ID is {patient['patient_code']}. "
        "Would you like to book an appointment now?"
    )
    return _reply(call_id, msg, db_path=db_path)


def _enter_booking_flow(
    call_id: str,
    patient: dict[str, Any],
    flow_data: dict[str, Any],
    language: str,
    *,
    user_text: str = "",
    kb_hit: dict[str, Any] | None = None,
    prefix: str = "",
    db_path: Path | None = None,
) -> dict[str, Any]:
    kb_prefix = f"{kb_hit['answer']}\n\n" if kb_hit else ""
    if not flow_data.get("department") and not flow_data.get("reason"):
        update_call(call_id, active_flow="BOOK_INTAKE", flow_data=flow_data, language=language, db_path=db_path)
        if language == "hinglish":
            msg = (
                f"{prefix}{kb_prefix}Aap kis department mein ya kis takleef ke liye appointment chahte hain? "
                "(Departments: Cardiology, General Medicine, Orthopedics, Pediatrics, Dermatology, ENT)"
            )
        else:
            msg = (
                f"{prefix}{kb_prefix}Which department or brief reason for visit would you like to book for? "
                "(Available: Cardiology, General Medicine, Orthopedics, Pediatrics, Dermatology, ENT)"
            )
        return _reply(call_id, msg, db_path=db_path)

    # Department was already provided -> complete intake and show slots immediately!
    reason = flow_data.get("reason") or user_text or f"{flow_data.get('department', 'General Medicine')} consultation"
    flow_data["reason"] = reason
    update_patient_journey(
        patient["id"],
        "INTAKE_COMPLETED",
        f"Intake completed: {flow_data.get('department', 'General Medicine')}",
        call_id=call_id,
        actor="ai",
        intake_notes=reason,
        db_path=db_path,
    )
    return _present_booking_slots(call_id, patient, flow_data, language, prefix=f"{prefix}{kb_prefix}", db_path=db_path)


def _present_booking_slots(
    call_id: str,
    patient: dict[str, Any],
    flow_data: dict[str, Any],
    language: str,
    *,
    prefix: str = "",
    db_path: Path | None = None,
) -> dict[str, Any]:
    dept = flow_data.get("department")
    pref_date = flow_data.get("preferred_date")
    slots = get_available_slots(department=dept, slot_date=pref_date, limit=4, db_path=db_path)
    if not slots and pref_date:
        slots = get_available_slots(department=dept, limit=4, db_path=db_path)
    if not slots:
        update_call(call_id, active_flow="IDLE", flow_data={}, language=language, db_path=db_path)
        no_slot_msg = (
            f"{prefix}Maaf kijiye, abhi {dept or 'is department'} ke liye koi open slot available nahi hai. Kya aap koi doosra department check karna chahenge?"
            if language == "hinglish"
            else f"{prefix}Sorry, there are currently no open slots for {dept or 'that selection'}. Would you like to check another department?"
        )
        return _reply(call_id, no_slot_msg, db_path=db_path)

    flow_data["offered_slots"] = slots
    update_call(call_id, active_flow="BOOK_SELECT_SLOT", flow_data=flow_data, language=language, db_path=db_path)
    header = (
        f"{prefix}{dept or 'Doctor'} ke liye yeh slots available hain:\n"
        if language == "hinglish"
        else f"{prefix}Here are the next available {dept or ''} appointment slots:\n"
    )
    return _reply(call_id, header + _format_slots_list(slots, language), meta={"slots": slots}, db_path=db_path)


def _enter_reschedule_flow(
    call_id: str,
    patient: dict[str, Any],
    flow_data: dict[str, Any],
    language: str,
    *,
    kb_hit: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    kb_prefix = f"{kb_hit['answer']}\n\n" if kb_hit else ""
    active_apts = get_patient_appointments(patient["id"], active_only=True, db_path=db_path)
    if not active_apts:
        update_call(call_id, active_flow="IDLE", flow_data={}, language=language, db_path=db_path)
        msg = (
            f"{kb_prefix}{patient['full_name']}, aapki koi active appointment nahi mili. Kya aap naya appointment book karna chahenge?"
            if language == "hinglish"
            else f"{kb_prefix}{patient['full_name']}, I don't see an active upcoming appointment to reschedule. Would you like to book a new one?"
        )
        return _reply(call_id, msg, db_path=db_path)

    apt = active_apts[0]
    pref_date = flow_data.get("preferred_date")
    candidates = get_available_slots(
        doctor_id=apt["doctor_id"],
        slot_date=pref_date,
        limit=6,
        db_path=db_path,
    )
    candidates = [s for s in candidates if s["slot_id"] != apt["slot_id"]][:4]
    if not candidates:
        candidates = [
            s
            for s in get_available_slots(doctor_id=apt["doctor_id"], limit=6, db_path=db_path)
            if s["slot_id"] != apt["slot_id"]
        ][:4]

    flow_data["reschedule_appointment_id"] = apt["id"]
    flow_data["offered_slots"] = candidates
    update_call(call_id, active_flow="RESCHEDULE_SELECT_SLOT", flow_data=flow_data, language=language, db_path=db_path)

    if language == "hinglish":
        header = (
            f"{kb_prefix}Aapki current appointment ({apt['booking_ref']}) {apt['doctor_name']} ({apt['department']}) ke saath "
            f"{apt['slot_date']} at {apt['slot_time']} par hai.\n\nNaye available slots:\n"
        )
    else:
        header = (
            f"{kb_prefix}I found your appointment {apt['booking_ref']} with {apt['doctor_name']} ({apt['department']}) "
            f"currently scheduled on {apt['slot_date']} at {apt['slot_time']}.\n\nHere are alternative available slots:\n"
        )
    return _reply(call_id, header + _format_slots_list(candidates, language), meta={"slots": candidates}, db_path=db_path)


def _format_reports_reply(
    patient: dict[str, Any],
    call_id: str,
    language: str,
    *,
    db_path: Path | None = None,
) -> str:
    safe_data = get_patient_reports_safe(patient["id"], call_id=call_id, db_path=db_path)
    reports = safe_data.get("reports") or []
    if not reports:
        return (
            f"{patient['full_name']}, abhi aapki koi completed report uplabdh nahi hai."
            if language == "hinglish"
            else f"OTP verified! {patient['full_name']}, there are no completed lab reports available yet."
        )
    lines = [
        f"• {r['report_code']} — {r['title']} ({r['department']}): {r['summary']}"
        for r in reports
    ]
    if language == "hinglish":
        return f"OTP verify ho gaya! {patient['full_name']}, aapki completed reports:\n" + "\n".join(lines)
    return f"OTP verified! {patient['full_name']}, here are your completed reports:\n" + "\n".join(lines)


def _enter_reports_flow(
    call_id: str,
    patient: dict[str, Any],
    flow_data: dict[str, Any],
    language: str,
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    safe_data = get_patient_reports_safe(patient["id"], call_id=call_id, db_path=db_path)
    if safe_data["verified"]:
        update_call(call_id, active_flow="IDLE", flow_data={}, language=language, db_path=db_path)
        return _reply(call_id, _format_reports_reply(patient, call_id, language, db_path=db_path), db_path=db_path)

    otp_info = request_report_otp(patient["id"], call_id=call_id, db_path=db_path)
    update_call(call_id, active_flow="VERIFY_REPORT_OTP", flow_data=flow_data, language=language, db_path=db_path)
    if language == "hinglish":
        msg = (
            f"Aapki privacy ke liye reports dekhne se pehle OTP verification zaroori hai. "
            f"Demo OTP aapki screen par dikhaya gaya hai ({otp_info['demo_otp']}). "
            "Kripya 6-digit OTP bolein ya screen par enter karke verify karein."
        )
    else:
        msg = (
            f"For your privacy, viewing lab reports requires OTP verification. "
            f"Your demo OTP is displayed on your screen ({otp_info['demo_otp']}). "
            "Please enter or speak the 6-digit OTP to unlock your reports."
        )
    return _reply(call_id, msg, meta={"otp_requested": True}, db_path=db_path)
