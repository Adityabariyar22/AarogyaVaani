"""Comprehensive automated tests covering all PRD goals and the 3 patient journeys."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app import create_app
from database import JOURNEY_STATES, get_available_slots, init_db


class PrototypePRDTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_hospital.db"
        self.app = create_app(db_path=self.db_path, reset_db=True)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def _start_call(self, language: str = "auto", patient_phone: str | None = None) -> dict:
        payload = {"language": language}
        if patient_phone:
            payload["patient_phone"] = patient_phone
        res = self.client.post("/api/calls", json=payload)
        self.assertEqual(res.status_code, 201)
        return res.get_json()["call"]

    def _send(self, call_id: str, text: str) -> dict:
        res = self.client.post(f"/api/calls/{call_id}/message", json={"text": text})
        self.assertEqual(res.status_code, 200)
        return res.get_json()

    def test_greeting_never_triggers_false_handoff(self) -> None:
        call = self._start_call()
        out = self._send(call["id"], "hello")
        self.assertEqual(out["call"]["status"], "ACTIVE")
        self.assertIn("new patient", out["reply_text"].lower())

        out2 = self._send(out["call"]["id"], "I wanna book an appointment")
        self.assertEqual(out2["call"]["status"], "ACTIVE")
        self.assertIn("new patient", out2["reply_text"].lower())

    def test_journey_1_new_patient_registration_intake_booking_prep_and_persistence(self) -> None:
        call = self._start_call()
        cid = call["id"]

        r1 = self._send(cid, "Hi, I want to book an appointment")
        self.assertEqual(r1["call"]["status"], "ACTIVE")

        r2 = self._send(cid, "new patient")
        self.assertIn("full name", r2["reply_text"].lower())

        r3 = self._send(cid, "Aarav Sharma")
        self.assertIn("digit by digit", r3["reply_text"].lower())

        # Invalid short phone should prompt digit-by-digit re-entry cleanly
        r_bad_phone = self._send(cid, "12345")
        self.assertIn("10 digits", r_bad_phone["reply_text"].lower())

        # Completing phone registers patient directly without asking for DOB
        r4 = self._send(cid, "9876543210")
        self.assertEqual(r4["call"]["patient"]["full_name"], "Aarav Sharma")
        self.assertEqual(r4["call"]["patient"]["journey_state"], "REGISTERED")
        self.assertIn("department", r4["reply_text"].lower())

        r6 = self._send(cid, "Cardiology")
        self.assertEqual(r6["call"]["patient"]["journey_state"], "INTAKE_COMPLETED")
        self.assertIn("Dr. Kavita Rao", r6["reply_text"])

        r7 = self._send(cid, "first")
        self.assertEqual(r7["call"]["patient"]["journey_state"], "PREPARATION_SENT")
        self.assertIn("confirmed", r7["reply_text"].lower())
        self.assertIn("preparation", r7["reply_text"].lower())

        states_seen = [ev["to_state"] for ev in r7["call"]["journey_events"]]
        for required_state in ["REGISTERED", "INTAKE_COMPLETED", "APPOINTMENT_BOOKED", "PREPARATION_SENT"]:
            self.assertIn(required_state, states_seen)

        # Context retention across a second call!
        call2 = self._start_call()
        r_return = self._send(call2["id"], "Hi, my phone is 9876543210")
        self.assertEqual(r_return["call"]["patient"]["full_name"], "Aarav Sharma")
        self.assertEqual(r_return["call"]["patient"]["journey_state"], "PREPARATION_SENT")
        self.assertIn("APT-", r_return["reply_text"])

    def test_journey_2_returning_patient_faq_and_reschedule(self) -> None:
        call = self._start_call()
        cid = call["id"]

        r1 = self._send(cid, "Hi, I'm Priya Nair, phone 9000000001. Where is Cardiology located, and I need to reschedule my appointment.")
        self.assertEqual(r1["call"]["patient"]["patient_code"], "PAT-1001")
        self.assertIn("2nd Floor", r1["reply_text"])
        self.assertIn("APT-1001", r1["reply_text"])
        self.assertIn("Dr. Kavita Rao", r1["reply_text"])

        old_slot_id = r1["call"]["appointments"][0]["slot_id"]

        # Mid-flow FAQ check without losing reschedule state
        r_faq = self._send(cid, "What documents are required for registration?")
        self.assertIn("photo id", r_faq["reply_text"].lower())
        self.assertEqual(r_faq["call"]["active_flow"], "RESCHEDULE_SELECT_SLOT")

        # Complete reschedule choosing option 2
        r2 = self._send(cid, "second")
        self.assertIn("rescheduled", r2["reply_text"].lower())
        apt = r2["call"]["appointments"][0]
        self.assertEqual(apt["status"], "RESCHEDULED")
        self.assertNotEqual(apt["slot_id"], old_slot_id)

    def test_journey_3_urgent_symptom_detection_and_staff_handoff(self) -> None:
        call = self._start_call(patient_phone="9000000002")
        cid = call["id"]

        r1 = self._send(cid, "I have severe chest pain and difficulty breathing")
        self.assertEqual(r1["call"]["status"], "STAFF_REQUIRED")
        self.assertEqual(r1["call"]["urgency"], "CRITICAL")
        self.assertEqual(r1["call"]["patient"]["journey_state"], "STAFF_REQUIRED")
        self.assertGreaterEqual(len(r1["call"]["detected_flags"]), 2)
        self.assertIn("emergency", r1["reply_text"].lower())

        # Supervisor sees escalation in dashboard
        dash = self.client.get("/api/dashboard").get_json()
        self.assertEqual(dash["metrics"]["escalations_pending"], 1)

        # Staff takes over and sends live reply
        takeover = self.client.post(f"/api/calls/{cid}/takeover", json={"staff_name": "Nurse Maya"})
        self.assertEqual(takeover.status_code, 200)
        self.assertEqual(takeover.get_json()["call"]["status"], "STAFF_CONNECTED")

        reply = self.client.post(
            f"/api/calls/{cid}/staff-reply",
            json={"text": "We have dispatched a wheelchair and cardiac triage team to Gate 1.", "staff_name": "Nurse Maya"},
        )
        self.assertEqual(reply.status_code, 200)
        messages = reply.get_json()["call"]["messages"]
        self.assertTrue(any(m["sender"] == "staff" and "wheelchair" in m["text"] for m in messages))

        # Resolve into FOLLOW_UP_PENDING
        resolved = self.client.post(
            f"/api/calls/{cid}/resolve",
            json={"call_status": "ENDED", "journey_state": "FOLLOW_UP_PENDING", "note": "Treated and scheduled follow-up"},
        )
        self.assertEqual(resolved.status_code, 200)
        self.assertEqual(resolved.get_json()["call"]["patient"]["journey_state"], "FOLLOW_UP_PENDING")

    def test_hinglish_code_switching_and_urgent_hinglish(self) -> None:
        call = self._start_call()
        cid = call["id"]

        r1 = self._send(cid, "Namaste, mujhe hospital timings aur documents ke baare mein batayein")
        self.assertIn("OPD timings", r1["reply_text"])

        r2 = self._send(cid, "Mera number 9000000001 hai, mujhe appointment reschedule karna hai")
        self.assertEqual(r2["call"]["patient"]["full_name"], "Priya Nair")
        self.assertIn("Naye available slots", r2["reply_text"])

        r3 = self._send(cid, "pehla")
        self.assertIn("reschedule ho gayi hai", r3["reply_text"].lower())

        # Hinglish urgent symptom test
        call2 = self._start_call()
        r_urg = self._send(call2["id"], "Mujhe seene mein dard aur saans lene mein dikkat ho rahi hai")
        self.assertEqual(r_urg["call"]["status"], "STAFF_REQUIRED")
        self.assertEqual(r_urg["call"]["urgency"], "CRITICAL")

    def test_duplicate_and_unavailable_slot_prevention(self) -> None:
        # Book a slot via REST API for patient 2 (Rohan Verma, id=2)
        slots = get_available_slots(department="Orthopedics", limit=3, db_path=self.db_path)
        self.assertGreaterEqual(len(slots), 2)
        slot_id = slots[0]["slot_id"]

        ok = self.client.post("/api/appointments", json={"patient_id": 2, "slot_id": slot_id, "reason": "Knee check"})
        self.assertEqual(ok.status_code, 201)

        # Trying to book the same occupied slot again must fail with 409
        dup_slot = self.client.post("/api/appointments", json={"patient_id": 1, "slot_id": slot_id, "reason": "Overlap"})
        self.assertEqual(dup_slot.status_code, 409)

        # Same patient booking same doctor on same date in another slot must also be prevented
        same_day_other = next(
            (s for s in slots[1:] if s["slot_date"] == slots[0]["slot_date"]),
            None,
        )
        if same_day_other:
            dup_doc = self.client.post(
                "/api/appointments",
                json={"patient_id": 2, "slot_id": same_day_other["slot_id"], "reason": "Duplicate same day"},
            )
            self.assertEqual(dup_doc.status_code, 409)

    def test_all_seven_journey_states_supported(self) -> None:
        expected = {
            "NEW_PATIENT",
            "REGISTERED",
            "INTAKE_COMPLETED",
            "APPOINTMENT_BOOKED",
            "PREPARATION_SENT",
            "STAFF_REQUIRED",
            "FOLLOW_UP_PENDING",
        }
        self.assertEqual(set(JOURNEY_STATES), expected)

    def test_single_turn_demo_shortcut_and_ui_routes(self) -> None:
        for path in ("/", "/desk", "/static/styles.css", "/static/patient.js", "/static/desk.js", "/api/health", "/api/kb"):
            with self.client.get(path) as res:
                self.assertEqual(res.status_code, 200, f"GET {path} failed")

        call = self._start_call()
        out = self._send(
            call["id"],
            "Hi, I am a new patient. My name is Aarav Sharma, phone 9876543210, DOB 1995-08-20, and I want to book Cardiology.",
        )
        self.assertEqual(out["call"]["patient"]["full_name"], "Aarav Sharma")
        self.assertEqual(out["call"]["patient"]["journey_state"], "INTAKE_COMPLETED")
        self.assertIn("Dr. Kavita Rao", out["reply_text"])

        out2 = self._send(call["id"], "1")
        self.assertEqual(out2["call"]["patient"]["journey_state"], "PREPARATION_SENT")
        self.assertIn("confirmed", out2["reply_text"].lower())

    def test_reschedule_not_hijacked_by_kb_and_handles_spoken_time(self) -> None:
        call = self._start_call(patient_phone="9000000001")
        cid = call["id"]

        r1 = self._send(cid, "i want to reschedule my appointment")
        self.assertEqual(r1["call"]["active_flow"], "RESCHEDULE_SELECT_SLOT")
        self.assertIn("APT-1001", r1["reply_text"])

        r2 = self._send(cid, "two p m")
        self.assertIn("rescheduled", r2["reply_text"].lower())
        self.assertEqual(r2["call"]["appointments"][0]["status"], "RESCHEDULED")

    def test_new_patient_name_not_overwritten_on_duplicate_phone_or_filler(self) -> None:
        call = self._start_call()
        cid = call["id"]

        self._send(cid, "I want to book an appointment")
        # Filler words in CHOOSE_PATIENT_TYPE must not be stored as a patient name
        r_filler = self._send(cid, "no you need that")
        self.assertEqual(r_filler["call"]["active_flow"], "CHOOSE_PATIENT_TYPE")

        r_new = self._send(cid, "new patient")
        self.assertIn("full name", r_new["reply_text"].lower())

        r_name = self._send(cid, "Kiran Joshi")
        self.assertIn("phone", r_name["reply_text"].lower())

        # Reusing existing patient phone (9000000001) must NOT silently overwrite Kiran Joshi with Priya Nair
        r_dup = self._send(cid, "9000000001")
        self.assertIsNone(r_dup["call"]["patient"])
        self.assertIn("Priya Nair", r_dup["reply_text"])
        self.assertIn("Kiran Joshi", r_dup["reply_text"])

        # Supplying a fresh phone registers Kiran Joshi immediately without DOB
        r_phone = self._send(cid, "9811122233")
        self.assertEqual(r_phone["call"]["patient"]["full_name"], "Kiran Joshi")
        self.assertEqual(r_phone["call"]["patient"]["journey_state"], "REGISTERED")

    def test_devanagari_hindi_recognition_and_booking(self) -> None:
        call = self._start_call()
        cid = call["id"]

        r1 = self._send(cid, "नमस्ते, मुझे नया पेशेंट रजिस्टर करना है")
        self.assertEqual(r1["call"]["language"], "hinglish")
        self.assertEqual(r1["call"]["active_flow"], "REGISTER_PATIENT")
        # Stored patient message must be converted to Roman English/Hinglish text (no Devanagari script)
        patient_msgs = [m["text"] for m in r1["call"]["messages"] if m["sender"] == "patient"]
        self.assertFalse(any("\u0900" <= ch <= "\u097f" for ch in patient_msgs[-1]))
        self.assertIn("namaste", patient_msgs[-1].lower())

        r2 = self._send(cid, "मेरा नाम राहुल है")
        self.assertIn("Rahul", r2["reply_text"])
        self.assertNotIn("राहुल", r2["reply_text"])
        self.assertIn("phone", r2["reply_text"].lower())

        # Devanagari urgent check
        call2 = self._start_call()
        r_urg = self._send(call2["id"], "मुझे सीने में दर्द हो रहा है")
        self.assertEqual(r_urg["call"]["status"], "STAFF_REQUIRED")
        self.assertEqual(r_urg["call"]["urgency"], "CRITICAL")

    def test_admin_report_notification_targeted_and_otp_gated(self) -> None:
        # Admin creates and notifies a completed report for patient 1 (Priya Nair)
        res_rep = self.client.post(
            "/api/reports",
            json={
                "patient_id": 1,
                "title": "Fasting Lipid Profile",
                "department": "Cardiology",
                "summary": "LDL 98 mg/dL, HDL 54 mg/dL — within target range.",
                "notify": True,
                "staff_name": "Admin Desk",
            },
        )
        self.assertEqual(res_rep.status_code, 201)
        rep = res_rep.get_json()["report"]
        self.assertEqual(rep["status"], "COMPLETED")
        self.assertEqual(rep["notified"], 1)

        # Patient 1 call sees notification, NOT report findings before OTP
        c1 = self._start_call(patient_phone="9000000001")
        self.assertTrue(any("Fasting Lipid Profile" in n["title"] for n in c1["notifications"]))
        self.assertFalse(c1["reports_otp_verified"])
        self.assertEqual(c1["reports"], [])

        # Patient 2 must NOT receive Patient 1's notification
        c2 = self._start_call(patient_phone="9000000002")
        self.assertEqual(c2["notifications"], [])

        # Direct reports API must block without OTP
        blocked = self.client.get(f"/api/patients/1/reports?call_id={c1['id']}")
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.get_json()["reports"], [])

        # Request OTP via chat ("check my reports") -> generates active_demo_otp on same call
        r_req = self._send(c1["id"], "check my reports")
        self.assertEqual(r_req["call"]["active_flow"], "VERIFY_REPORT_OTP")
        demo_otp = r_req["call"]["active_demo_otp"]
        self.assertIsNotNone(demo_otp)
        self.assertEqual(len(demo_otp), 6)

        # Wrong OTP is rejected
        r_bad = self._send(c1["id"], "000000")
        self.assertFalse(r_bad["call"]["reports_otp_verified"])
        self.assertEqual(r_bad["call"]["reports"], [])

        # Correct OTP unlocks reports
        r_ok = self._send(c1["id"], demo_otp)
        self.assertTrue(r_ok["call"]["reports_otp_verified"])
        self.assertIn("LDL 98 mg/dL", r_ok["reply_text"])
        self.assertTrue(any("Fasting Lipid Profile" in r["title"] for r in r_ok["call"]["reports"]))

        # A fresh call for the same patient must still require OTP verification
        c1_new = self._start_call(patient_phone="9000000001")
        self.assertFalse(c1_new["reports_otp_verified"])
        self.assertEqual(c1_new["reports"], [])

    def test_cloud_llm_grounded_fallback_and_safety_bypass(self) -> None:
        from unittest.mock import patch
        import io
        import json as _json

        call = self._start_call(patient_phone="9000000001")

        # 1. Urgent symptoms must bypass LLM and escalate deterministically
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}), patch(
            "llm_client.urllib.request.urlopen"
        ) as mock_open:
            r_urg = self._send(call["id"], "I have severe chest pain")
            self.assertEqual(r_urg["call"]["status"], "STAFF_REQUIRED")
            mock_open.assert_not_called()

        # 2. Non-predefined open-ended question triggers grounded Cloud LLM call
        call2 = self._start_call()

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        fake_body = _json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": "We do not have wheelchair fee details listed, **please** ask our front-desk staff."
                        }
                    }
                ]
            }
        ).encode("utf-8")

        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}), patch(
            "llm_client.urllib.request.urlopen", return_value=_FakeResp(fake_body)
        ) as mock_open:
            r_llm = self._send(call2["id"], "Is wheelchair assistance free at the entrance?")
            mock_open.assert_called_once()
            # Markdown asterisks are stripped for clean TTS
            self.assertNotIn("**", r_llm["reply_text"])
            self.assertIn("wheelchair", r_llm["reply_text"].lower())

    def test_spoken_numbers_phone_patient_id_dob_and_otp(self) -> None:
        # 1. Spoken digit-by-digit phone (including ASR homophones) completes registration without DOB
        call = self._start_call()
        self._send(call["id"], "new patient")
        r_name = self._send(call["id"], "Meenakshi Rao")
        self.assertIn("digit by digit", r_name["reply_text"].lower())
        r_phone = self._send(call["id"], "nine ate eight seven six five for three to won")
        self.assertEqual(r_phone["call"]["patient"]["full_name"], "Meenakshi Rao")
        self.assertEqual(r_phone["call"]["patient"]["phone"], "9887654321")

        # 2. Spoken Patient ID without hyphen ("patient id 1001" / "pat 1001") + spoken OTP
        call2 = self._start_call()
        r_id = self._send(call2["id"], "pat 1001")
        self.assertEqual(r_id["call"]["patient"]["patient_code"], "PAT-1001")

        r_otp_req = self._send(call2["id"], "check my reports")
        otp_digits = r_otp_req["call"]["active_demo_otp"]
        word_map = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine"}
        spoken_otp = " ".join(word_map[d] for d in otp_digits)
        r_otp_ok = self._send(call2["id"], spoken_otp)
        self.assertTrue(r_otp_ok["call"]["reports_otp_verified"])

        # 3. Indian comma-formatted phone registration without DOB
        call3 = self._start_call()
        self._send(call3["id"], "new patient")
        self._send(call3["id"], "Vikram Sen")
        r_comma_phone = self._send(call3["id"], "98,76,54,3211")
        self.assertEqual(r_comma_phone["call"]["patient"]["full_name"], "Vikram Sen")
        self.assertEqual(r_comma_phone["call"]["patient"]["phone"], "9876543211")

    def test_explicit_hinglish_mode_forces_roman_hindi_replies(self) -> None:
        call = self._start_call(language="hinglish", patient_phone="9000000001")
        self.assertIn("Namaste Priya Nair", call["messages"][0]["text"])
        self.assertIn("aane wali appointment", call["messages"][0]["text"])
        self.assertFalse(any("\u0900" <= ch <= "\u097f" for ch in call["messages"][0]["text"]))

        # Even when user types short English words like "hello", replies stay in Roman Hinglish
        r1 = self._send(call["id"], "hello")
        self.assertIn("Namaste", r1["reply_text"])
        self.assertFalse(any("\u0900" <= ch <= "\u097f" for ch in r1["reply_text"]))

        r2 = self._send(call["id"], "check my appointment")
        self.assertIn("Aapki appointment", r2["reply_text"])
        self.assertFalse(any("\u0900" <= ch <= "\u097f" for ch in r2["reply_text"]))

        # Mid-call language update endpoint switches call language cleanly
        res_lang = self.client.post(f"/api/calls/{call['id']}/language", json={"language": "en"})
        self.assertEqual(res_lang.status_code, 200)
        self.assertEqual(res_lang.get_json()["call"]["language"], "en")

    def test_admin_per_patient_text_and_report_file_notifications(self) -> None:
        # Option 1: Send custom text notification directly to patient 1
        res_txt = self.client.post(
            "/api/patients/1/notify-text",
            json={"text": "Due to doctor delay, your appointment is rescheduled by 30 mins."},
        )
        self.assertEqual(res_txt.status_code, 201)
        self.assertEqual(res_txt.get_json()["notification"]["kind"], "TEXT")

        # Option 2: Inform about completed test reports with a file name
        res_rep = self.client.post(
            "/api/patients/1/notify-report",
            json={"file_name": "Priya_Blood_Test.pdf"},
        )
        self.assertEqual(res_rep.status_code, 201)
        rep_id = res_rep.get_json()["report"]["id"]

        # Patient 1 sees both notifications, while download remains blocked (403) before OTP
        c1 = self._start_call(patient_phone="9000000001")
        msgs = [n["message"] for n in c1["notifications"]]
        self.assertTrue(any("Due to doctor delay" in m for m in msgs))
        self.assertTrue(any("last appointment" in m.lower() for m in msgs))

        dl_blocked = self.client.get(f"/api/patients/1/reports/{rep_id}/download?call_id={c1['id']}")
        self.assertEqual(dl_blocked.status_code, 403)

        # After OTP verification, report & file download unlock
        otp = self.client.post("/api/patients/1/otp/request", json={"call_id": c1["id"]}).get_json()["demo_otp"]
        self.client.post("/api/patients/1/otp/verify", json={"call_id": c1["id"], "otp": otp})

        dl_ok = self.client.get(f"/api/patients/1/reports/{rep_id}/download?call_id={c1['id']}")
        self.assertEqual(dl_ok.status_code, 200)
        self.assertIn("Priya_Blood_Test.pdf", dl_ok.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
