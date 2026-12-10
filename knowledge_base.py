"""Approved Hospital Knowledge Base (KB) for grounded FAQ retrieval."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from database import list_doctors

KB_ARTICLES: list[dict[str, Any]] = [
    {
        "id": "kb-timings",
        "category": "Hospital Timings",
        "title": "OPD, Emergency, Pharmacy & Lab Timings",
        "keywords": [
            "timing", "timings", "hours", "open", "close", "opd", "pharmacy",
            "lab", "diagnostic", "blood test", "visiting", "emergency",
            "samay", "kab khulta", "kab tak", "baje", "waqt", "time",
            "समय", "कब खुलता", "कब तक", "बजे", "ओपीडी", "फार्मेसी", "लैब"
        ],
        "answer_en": (
            "Outpatient (OPD) hours are Monday to Saturday, 9:00 AM to 5:00 PM (Pediatrics is also open Sundays 9:30 AM to 4:30 PM). "
            "Emergency & Trauma care and the 24x7 Pharmacy operate round the clock. "
            "Diagnostic Lab sample collection runs daily from 7:00 AM to 7:00 PM, and inpatient visiting hours are 4:00 PM to 7:00 PM."
        ),
        "answer_hinglish": (
            "OPD timings Monday se Saturday subah 9:00 AM se shaam 5:00 PM tak hain (Pediatrics Sunday 9:30 AM - 4:30 PM bhi open hai). "
            "Emergency aur Pharmacy 24x7 khule rehte hain. Lab sample collection roz 7:00 AM se 7:00 PM tak hota hai."
        ),
    },
    {
        "id": "kb-locations",
        "category": "Department Locations",
        "title": "Hospital Floors & Department Directory",
        "keywords": [
            "location", "locations", "where", "floor", "wing", "room", "direction", "directions",
            "find", "kahan", "kidhar", "kis floor", "address", "building", "elevator", "situated",
            "कहाँ", "कहां", "किधर", "मंजिल", "फ्लोर", "कमरा", "पता"
        ],
        "answer_en": (
            "Ground Floor: Reception, Emergency (Wing A), Pharmacy, and General Medicine (Central Block, Room 102). "
            "1st Floor: Pediatrics (North Wing, Room 109), ENT (East Wing, Room 112), and Orthopedics (West Wing, Room 118). "
            "2nd Floor: Cardiology (East Wing, Room 204) and Dermatology (West Wing, Room 215). Elevators are near the Central Atrium."
        ),
        "answer_hinglish": (
            "Ground Floor par Reception, Emergency (Wing A), Pharmacy aur General Medicine (Room 102) hain. "
            "1st Floor par Pediatrics (Room 109), ENT (Room 112) aur Orthopedics (Room 118) hain. "
            "2nd Floor par Cardiology (East Wing, Room 204) aur Dermatology (Room 215) hain."
        ),
    },
    {
        "id": "kb-documents",
        "category": "Registration & Documents",
        "title": "Documents Required for Registration & Visits",
        "keywords": [
            "document", "documents", "id", "aadhaar", "pan", "passport", "card",
            "insurance", "tpa", "bring", "required", "carry", "registration",
            "kagaz", "kya laana", "kya chahiye", "proof", "photo id",
            "दस्तावेज", "दस्तावेज़", "कागज", "आधार", "कार्ड", "क्या लाना", "क्या चाहिए"
        ],
        "answer_en": (
            "For patient registration and check-in, please bring: (1) a valid government photo ID (Aadhaar, Passport, Driving License, or Voter ID), "
            "(2) any previous prescriptions, discharge summaries, or diagnostic/lab reports, and "
            "(3) your health insurance / TPA card if using cashless coverage. (Note: In this demo, use fictional details only.)"
        ),
        "answer_hinglish": (
            "Registration aur check-in ke liye kripya laayein: (1) ek valid government photo ID (jaise Aadhaar ya Driving License), "
            "(2) purane prescriptions ya lab reports (agar hain), aur (3) health insurance/TPA card agar applicable ho. "
            "(Demo ke liye sirf fictional details use karein.)"
        ),
    },
    {
        "id": "kb-policies",
        "category": "Appointment Policies",
        "title": "Arrival, Rescheduling & Cancellation Policy",
        "keywords": [
            "policy", "policies", "rule", "rules", "late", "early", "cancel",
            "cancellation", "reschedule policy", "rescheduling policy", "walk-in", "walk in", "refund", "miss",
            "niyam", "pehle aana", "late ho", "fees", "fee", "charge", "kitna paisa",
            "नियम", "पॉलिसी", "फीस", "चार्ज", "कितना पैसा", "कैंसल"
        ],
        "answer_en": (
            "Please arrive 15 minutes before your scheduled slot for vitals and desk check-in. "
            "Appointments can be rescheduled free of charge up to 2 hours before the slot time. "
            "Slots held more than 20 minutes past the appointment time may be released to walk-in patients."
        ),
        "answer_hinglish": (
            "Kripya apne slot se 15 minute pehle pahuchein. Appointment slot se 2 ghante pehle tak free reschedule ho sakta hai. "
            "20 minute se zyada late hone par slot walk-in patients ko diya ja sakta hai."
        ),
    },
    {
        "id": "kb-doctors",
        "category": "Doctor Availability",
        "title": "Consultants, Departments & Fees",
        "keywords": [
            "doctor", "doctors", "specialist", "availability", "doctor schedule", "opd schedule", "fee", "fees",
            "charges", "cost", "consultant", "kavita", "arjun", "neha", "sameer", "ananya", "rajesh",
            "kaun", "milega", "milenge", "kitne baje",
            "डॉक्टर", "चिकित्सक", "कौन", "मिलेंगे", "उपलब्ध"
        ],
        "answer_en": (
            "Our outpatient consultants include Dr. Kavita Rao (Cardiology, Rs. 900, Mon-Sat 9 AM-2 PM), "
            "Dr. Arjun Mehta (General Medicine, Rs. 500, Mon-Sat 9 AM-5 PM), "
            "Dr. Neha Kulkarni (Orthopedics, Rs. 750, Mon-Sat 10 AM-4 PM), "
            "Dr. Sameer Verma (Pediatrics, Rs. 600, Mon-Sun 9:30 AM-4:30 PM), "
            "Dr. Ananya Iyer (Dermatology, Rs. 650, Mon-Sat 10 AM-3 PM), and "
            "Dr. Rajesh Kapoor (ENT, Rs. 650, Mon-Sat 9:30 AM-2:30 PM)."
        ),
        "answer_hinglish": (
            "Hamare doctors: Dr. Kavita Rao (Cardiology, Rs. 900), Dr. Arjun Mehta (General Medicine, Rs. 500), "
            "Dr. Neha Kulkarni (Orthopedics, Rs. 750), Dr. Sameer Verma (Pediatrics, Rs. 600), "
            "Dr. Ananya Iyer (Dermatology, Rs. 650), aur Dr. Rajesh Kapoor (ENT, Rs. 650)."
        ),
    },
    {
        "id": "kb-preparation",
        "category": "Visit Preparation",
        "title": "Preparation Before Your Consultation",
        "keywords": [
            "prepare", "preparation", "prep", "fasting", "empty stomach", "khali pet",
            "ecg", "x-ray", "checkup", "instructions", "before visit",
            "तैयारी", "खाली पेट", "निर्देश"
        ],
        "answer_en": (
            "Arrive 15 minutes early, carry your photo ID and current medication list, and bring relevant old scans/reports "
            "(ECG for Cardiology, X-ray/MRI for Orthopedics, immunization card for Pediatrics). "
            "Avoid heavy caffeine 2 hours before cardiac evaluations."
        ),
        "answer_hinglish": (
            "Slot se 15 minute pehle aayein, photo ID aur chal rahi dawaiyon ki list saath laayein. "
            "Purane ECG/X-ray/lab reports zaroor rakhein. Cardiac checkup se 2 ghante pehle heavy coffee/caffeine avoid karein."
        ),
    },
]

DEPARTMENT_SYNONYMS: dict[str, list[str]] = {
    "Cardiology": ["cardiology", "cardiologist", "heart", "cardiac", "bp", "blood pressure", "dil", "कार्डियोलॉजी", "दिल", "हृदय"],
    "General Medicine": ["general medicine", "physician", "general", "fever", "cold", "cough", "bukhar", "zukam", "medicine", "जनरल मेडिसिन", "बुखार", "सर्दी", "खांसी", "जुकाम"],
    "Orthopedics": ["orthopedics", "orthopedic", "ortho", "bone", "joint", "knee", "back pain", "haddi", "ghutna", "ऑर्थोपेडिक्स", "हड्डी", "जोड़", "घुटने", "कमर दर्द"],
    "Pediatrics": ["pediatrics", "pediatrician", "child", "baby", "kid", "bacha", "bachon", "पीडियाट्रिक्स", "बच्चा", "बच्चे", "बच्चों"],
    "Dermatology": ["dermatology", "dermatologist", "skin", "rash", "acne", "allergy", "twacha", "chamdi", "डर्मेटोलॉजी", "त्वचा", "चमड़ी", "एलर्जी"],
    "ENT": ["ent", "ear", "nose", "throat", "sinus", "kaan", "naak", "gala", "ईएनटी", "कान", "नाक", "गला"],
}


def list_all_kb_articles(db_path: Path | None = None) -> list[dict[str, Any]]:
    doctors = list_doctors(db_path=db_path)
    return {
        "articles": KB_ARTICLES,
        "doctors": doctors,
    }


def search_kb(query: str, language: str = "en", db_path: Path | None = None) -> dict[str, Any] | None:
    """Return the highest-scoring grounded KB answer, or None if not an FAQ query."""
    text = (query or "").lower().strip()
    if not text:
        return None

    # Check if asking specifically about a department or doctor location/hours/fee
    doctors = list_doctors(db_path=db_path)
    matched_dept = None
    for dept, aliases in DEPARTMENT_SYNONYMS.items():
        if any(re.search(rf"\b{re.escape(a)}\b", text) for a in aliases):
            matched_dept = dept
            break

    matched_doc = None
    for doc in doctors:
        parts = [p for p in doc["name"].lower().replace("dr.", "").split() if len(p) > 2]
        if any(re.search(rf"\b{re.escape(p)}\b", text) for p in parts):
            matched_doc = doc
            break

    is_info_question = any(
        w in text
        for w in [
            "where", "location", "floor", "wing", "room", "kahan", "kidhar", "कहाँ", "कहां", "किधर", "मंजिल", "फ्लोर",
            "timing", "timings", "hours", "open", "close", "samay", "kab", "baje", "समय", "कब", "बजे",
            "document", "documents", "id", "aadhaar", "bring", "carry", "kagaz", "chahiye", "दस्तावेज", "दस्तावेज़", "कागज", "आधार",
            "policy", "policies", "rule", "cancel", "late", "fee", "fees", "cost", "charge", "kitna", "नियम", "पॉलिसी", "फीस", "चार्ज",
            "availability", "available", "doctor schedule", "opd schedule", "doctor", "doctors", "डॉक्टर",
            "prep", "preparation", "fasting", "तैयारी", "खाली पेट",
            "tell me about", "info", "information", "faq", "help", "visiting", "pharmacy", "lab", "emergency"
        ]
    ) or "?" in text

    if (matched_doc or matched_dept) and is_info_question and not any(
        w in text for w in ["book", "appointment", "reschedule", "re-schedule", "rescedule", "schedule an", "slot", "mila", "karna hai", "बुक", "रीशेड्यूल", "बदलना"]
    ):
        target_doc = matched_doc or next((d for d in doctors if d["department"] == matched_dept), None)
        if target_doc:
            if language == "hinglish":
                ans = (
                    f"{target_doc['name']} ({target_doc['department']}) {target_doc['floor_wing']} mein baith-te hain. "
                    f"Availability: {target_doc['available_days']}, {target_doc['hours']}. "
                    f"Consultation fee: Rs. {target_doc['consultation_fee']}."
                )
            else:
                ans = (
                    f"{target_doc['name']} ({target_doc['department']}, {target_doc['qualification']}) is located at "
                    f"{target_doc['floor_wing']}. Schedule: {target_doc['available_days']}, {target_doc['hours']}. "
                    f"Consultation fee is Rs. {target_doc['consultation_fee']}."
                )
            return {
                "article_id": f"doctor-{target_doc['id']}",
                "category": "Doctor & Department Info",
                "title": f"{target_doc['name']} — {target_doc['department']}",
                "answer": ans,
            }

    best_score = 0
    best_article = None
    tokens = set(re.findall(r"[a-z0-9\u0900-\u097f]+", text))
    for art in KB_ARTICLES:
        score = 0
        for kw in art["keywords"]:
            if " " in kw:
                if kw in text:
                    score += 3
            elif kw in tokens or (any(ord(c) > 127 for c in kw) and kw in text):
                score += 2
        if score > best_score:
            best_score = score
            best_article = art

    if best_article and (best_score >= 2 or (best_score >= 1 and is_info_question)):
        answer = best_article["answer_hinglish"] if language == "hinglish" else best_article["answer_en"]
        return {
            "article_id": best_article["id"],
            "category": best_article["category"],
            "title": best_article["title"],
            "answer": answer,
        }

    return None
