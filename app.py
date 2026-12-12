"""Flask backend, Mock Hospital APIs, and launcher for Autonomous Hospital Receptionist."""

from __future__ import annotations

import argparse
import os
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

from assistant import process_patient_message
from database import (
    JOURNEY_STATES,
    add_message,
    book_appointment,
    cancel_appointment,
    complete_appointment,
    create_call,
    create_patient,
    create_report,
    delay_appointment,
    find_patient,
    get_available_slots,
    get_call_detail,
    get_dashboard_snapshot,
    get_next_doctor_slots_for_appointment,
    get_notifications_by_lookup,
    get_patient_appointments,
    get_patient_report_by_id_safe,
    get_patient_reports_safe,
    init_db,
    list_doctors,
    list_reports,
    notify_completed_report,
    patient_reschedule_delayed_appointment,
    request_report_otp,
    reschedule_appointment,
    send_patient_report_notification,
    send_patient_text_notification,
    update_call,
    update_patient_journey,
    verify_report_otp,
)
from knowledge_base import list_all_kb_articles, search_kb
from llm_client import get_llm_config

BASE_DIR = Path(__file__).resolve().parent


def create_app(db_path: Path | None = None, reset_db: bool = False) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static"),
    )
    app.config["DB_PATH"] = db_path
    init_db(db_path=db_path, reset=reset_db)

    def _db() -> Path | None:
        return app.config.get("DB_PATH")

    @app.get("/")
    def patient_page():
        return render_template("patient.html")

    @app.get("/desk")
    def desk_page():
        return render_template("desk.html")

    @app.get("/api/health")
    def health():
        llm_cfg = get_llm_config()
        return jsonify(
            {
                "status": "ok",
                "service": "ArogyaVaani",
                "llm_enabled": llm_cfg is not None,
                "llm_provider": llm_cfg["provider"] if llm_cfg else None,
                "llm_model": llm_cfg["model"] if llm_cfg else None,
            }
        )

    # ── Call & Conversational Session APIs ──────────────────────────────────
    @app.post("/api/calls")
    def start_call():
        payload = request.get_json(silent=True) or {}
        language = payload.get("language", "auto")
        patient_phone = payload.get("patient_phone")
        patient = find_patient(phone=patient_phone, db_path=_db()) if patient_phone else None

        if patient:
            apts = get_patient_appointments(patient["id"], active_only=True, db_path=_db())
            apt_note = ""
            if apts:
                a = apts[0]
                if language == "hinglish":
                    apt_note = (
                        f" Aapki aane wali appointment {a['booking_ref']} {a['doctor_name']} ({a['department']}) ke saath "
                        f"{a['slot_date']} ko {a['slot_time']} par hai."
                    )
                else:
                    apt_note = (
                        f" I see your upcoming appointment {a['booking_ref']} with {a['doctor_name']} ({a['department']}) "
                        f"on {a['slot_date']} at {a['slot_time']}."
                    )
            greeting = (
                f"Namaste {patient['full_name']}! Arogya Hospital Reception mein swagat hai.{apt_note} "
                "Kya aap appointment reschedule karna chahte hain, naya slot book karna hai, ya kuch poochhna hai?"
                if language == "hinglish"
                else f"Hello {patient['full_name']}! Welcome back to ArogyaVaani.{apt_note} "
                "How can I help you today—would you like to reschedule, book a new visit, or ask a hospital question?"
            )
        else:
            greeting = (
                "Namaste! Arogya Hospital Reception mein aapka swagat hai. Kya aap naye patient hain ya returning patient? "
                "Boliye ya type kijiye — main registration, appointment booking, rescheduling ya hospital info mein madad kar sakti hoon."
                if language == "hinglish"
                else "Hello! Welcome to ArogyaVaani. Are you a new patient or a returning patient? "
                "Speak or type anytime—I can register you, book or reschedule an appointment, or answer hospital questions."
            )

        call = create_call(
            patient_id=patient["id"] if patient else None,
            language=language,
            greeting_text=greeting,
            db_path=_db(),
        )
        return jsonify({"call": call}), 201

    @app.get("/api/calls/<call_id>")
    def fetch_call(call_id: str):
        call = get_call_detail(call_id, db_path=_db())
        if not call:
            return jsonify({"error": "Call not found"}), 404
        return jsonify({"call": call})

    @app.post("/api/calls/<call_id>/message")
    def send_patient_message(call_id: str):
        payload = request.get_json(silent=True) or {}
        text = (payload.get("text") or "").strip()
        lang_mode = payload.get("language")
        if not text:
            return jsonify({"error": "Message text is required"}), 400
        try:
            result = process_patient_message(call_id, text, language_override=lang_mode, db_path=_db())
            return jsonify(result)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.post("/api/calls/<call_id>/language")
    def update_call_language(call_id: str):
        call = get_call_detail(call_id, db_path=_db())
        if not call:
            return jsonify({"error": "Call not found"}), 404
        payload = request.get_json(silent=True) or {}
        lang = payload.get("language", "auto")
        if lang not in ("auto", "en", "hinglish"):
            return jsonify({"error": "Invalid language mode"}), 400
        updated = update_call(call_id, language=lang, db_path=_db())
        return jsonify({"call": updated})

    @app.post("/api/calls/<call_id>/request-staff")
    def request_staff_handoff(call_id: str):
        call = get_call_detail(call_id, db_path=_db())
        if not call:
            return jsonify({"error": "Call not found"}), 404
        payload = request.get_json(silent=True) or {}
        reason = (payload.get("reason") or "Caller clicked Request Front-Desk Staff").strip()
        if call.get("patient_id"):
            update_patient_journey(
                call["patient_id"],
                "STAFF_REQUIRED",
                reason,
                call_id=call_id,
                actor="patient",
                db_path=_db(),
            )
        update_call(
            call_id,
            status="STAFF_REQUIRED",
            urgency="URGENT",
            escalation_reason=reason,
            detected_flags=list(dict.fromkeys(call.get("detected_flags", []) + ["Manual staff handoff request"])),
            active_flow="STAFF_HANDOFF",
            db_path=_db(),
        )
        add_message(call_id, "system", f"Handoff requested: {reason}", db_path=_db())
        staff_msg = (
            "Maine Supervisor Desk par hamare front-desk staff ko alert bhej diya hai. Ek team member abhi call take over karke yahin jawab denge."
            if call.get("language") == "hinglish"
            else "I have notified our front-desk staff on the Supervisor Desk. A team member will take over and respond here shortly."
        )
        add_message(call_id, "ai", staff_msg, db_path=_db())
        return jsonify({"call": get_call_detail(call_id, db_path=_db())})

    @app.post("/api/calls/<call_id>/end")
    def end_call(call_id: str):
        call = get_call_detail(call_id, db_path=_db())
        if not call:
            return jsonify({"error": "Call not found"}), 404
        now = datetime.now().replace(microsecond=0).isoformat()
        add_message(call_id, "system", "Call ended by user.", db_path=_db())
        updated = update_call(call_id, status="ENDED", ended_at=now, db_path=_db())
        return jsonify({"call": updated})

    # ── Supervisor & Front-Desk Staff APIs ──────────────────────────────────
    @app.get("/api/dashboard")
    def dashboard():
        return jsonify(get_dashboard_snapshot(db_path=_db()))

    @app.post("/api/calls/<call_id>/takeover")
    def staff_takeover(call_id: str):
        call = get_call_detail(call_id, db_path=_db())
        if not call:
            return jsonify({"error": "Call not found"}), 404
        payload = request.get_json(silent=True) or {}
        staff_name = (payload.get("staff_name") or "Front-Desk Supervisor").strip()
        update_call(call_id, status="STAFF_CONNECTED", assigned_staff=staff_name, db_path=_db())
        add_message(call_id, "system", f"{staff_name} joined the call.", db_path=_db())
        return jsonify({"call": get_call_detail(call_id, db_path=_db())})

    @app.post("/api/calls/<call_id>/staff-reply")
    def staff_reply(call_id: str):
        call = get_call_detail(call_id, db_path=_db())
        if not call:
            return jsonify({"error": "Call not found"}), 404
        payload = request.get_json(silent=True) or {}
        text = (payload.get("text") or "").strip()
        staff_name = (payload.get("staff_name") or call.get("assigned_staff") or "Front-Desk Staff").strip()
        if not text:
            return jsonify({"error": "Reply text is required"}), 400
        if call["status"] != "STAFF_CONNECTED":
            update_call(call_id, status="STAFF_CONNECTED", assigned_staff=staff_name, db_path=_db())
            add_message(call_id, "system", f"{staff_name} took over the call.", db_path=_db())
        add_message(call_id, "staff", text, meta={"staff_name": staff_name}, db_path=_db())
        return jsonify({"call": get_call_detail(call_id, db_path=_db())})

    @app.post("/api/calls/<call_id>/resolve")
    def resolve_handoff(call_id: str):
        call = get_call_detail(call_id, db_path=_db())
        if not call:
            return jsonify({"error": "Call not found"}), 404
        payload = request.get_json(silent=True) or {}
        next_call_status = payload.get("call_status", "ACTIVE")
        next_journey_state = payload.get("journey_state")
        note = (payload.get("note") or "Resolved by front-desk supervisor").strip()

        if call.get("patient_id") and next_journey_state in JOURNEY_STATES:
            update_patient_journey(
                call["patient_id"],
                next_journey_state,
                note,
                call_id=call_id,
                actor="staff",
                db_path=_db(),
            )
        ended_at = datetime.now().replace(microsecond=0).isoformat() if next_call_status == "ENDED" else None
        update_call(
            call_id,
            status=next_call_status,
            active_flow="IDLE",
            flow_data={},
            ended_at=ended_at,
            db_path=_db(),
        )
        add_message(call_id, "system", f"Handoff resolved ({next_call_status}): {note}", db_path=_db())
        return jsonify({"call": get_call_detail(call_id, db_path=_db())})

    # ── Mock Hospital APIs (Patients, Doctors, Slots, Appointments, KB) ─────
    @app.get("/api/doctors")
    def api_doctors():
        dept = request.args.get("department")
        return jsonify({"doctors": list_doctors(department=dept, db_path=_db())})

    @app.get("/api/slots")
    def api_slots():
        dept = request.args.get("department")
        doc_id = request.args.get("doctor_id", type=int)
        slot_date = request.args.get("date")
        limit = request.args.get("limit", default=20, type=int)
        slots = get_available_slots(
            department=dept,
            doctor_id=doc_id,
            slot_date=slot_date,
            limit=limit,
            db_path=_db(),
        )
        return jsonify({"slots": slots})

    @app.get("/api/patients")
    def api_list_patients():
        snap = get_dashboard_snapshot(db_path=_db())
        return jsonify({"patients": snap["patients"]})

    @app.post("/api/patients")
    def api_create_patient():
        payload = request.get_json(silent=True) or {}
        full_name = (payload.get("full_name") or "").strip()
        phone = (payload.get("phone") or "").strip()
        dob = (payload.get("dob") or "N/A").strip() or "N/A"
        lang = (payload.get("preferred_language") or "auto").strip()
        digits = "".join(ch for ch in phone if ch.isdigit())
        if not full_name or len(digits) != 10:
            return jsonify({"error": "full_name and 10-digit phone are required"}), 400
        patient = create_patient(
            full_name=full_name,
            phone=digits,
            dob=dob,
            preferred_language=lang,
            db_path=_db(),
        )
        return jsonify({"patient": patient}), 201

    @app.get("/api/patients/<int:patient_id>")
    def api_get_patient(patient_id: int):
        patient = find_patient(patient_id=patient_id, db_path=_db())
        if not patient:
            return jsonify({"error": "Patient not found"}), 404
        patient["appointments"] = get_patient_appointments(patient_id, db_path=_db())
        return jsonify({"patient": patient})

    @app.post("/api/patients/<int:patient_id>/journey")
    def api_update_journey(patient_id: int):
        payload = request.get_json(silent=True) or {}
        state = payload.get("journey_state")
        summary = (payload.get("summary") or f"Journey state updated to {state}").strip()
        if state not in JOURNEY_STATES:
            return jsonify({"error": f"Invalid state. Expected one of {JOURNEY_STATES}"}), 400
        updated = update_patient_journey(patient_id, state, summary, actor="staff", db_path=_db())
        if not updated:
            return jsonify({"error": "Patient not found"}), 404
        return jsonify({"patient": updated})

    @app.get("/api/appointments")
    def api_list_appointments():
        patient_id = request.args.get("patient_id", type=int)
        if patient_id:
            return jsonify({"appointments": get_patient_appointments(patient_id, db_path=_db())})
        snap = get_dashboard_snapshot(db_path=_db())
        return jsonify({"appointments": snap["appointments"]})

    @app.post("/api/appointments")
    def api_book_appointment():
        payload = request.get_json(silent=True) or {}
        patient_id = payload.get("patient_id")
        slot_id = payload.get("slot_id")
        reason = (payload.get("reason") or "Outpatient consultation").strip()
        if not patient_id or not slot_id:
            return jsonify({"error": "patient_id and slot_id are required"}), 400
        try:
            apt = book_appointment(patient_id=int(patient_id), slot_id=int(slot_id), reason=reason, actor="api", db_path=_db())
            return jsonify({"appointment": apt}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 409

    @app.post("/api/appointments/<int:appointment_id>/reschedule")
    def api_reschedule_appointment(appointment_id: int):
        payload = request.get_json(silent=True) or {}
        new_slot_id = payload.get("new_slot_id")
        if not new_slot_id:
            return jsonify({"error": "new_slot_id is required"}), 400
        try:
            apt = reschedule_appointment(appointment_id=appointment_id, new_slot_id=int(new_slot_id), actor="api", db_path=_db())
            return jsonify({"appointment": apt})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 409

    @app.post("/api/appointments/<int:appointment_id>/complete")
    def api_complete_appointment(appointment_id: int):
        try:
            apt = complete_appointment(appointment_id, db_path=_db())
            return jsonify({"appointment": apt})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.post("/api/appointments/<int:appointment_id>/cancel")
    def api_cancel_appointment(appointment_id: int):
        try:
            apt = cancel_appointment(appointment_id, db_path=_db())
            return jsonify({"appointment": apt})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    # ── Reports, Notifications & OTP Verification APIs ─────────────────────
    @app.get("/api/reports")
    def api_list_reports():
        patient_id = request.args.get("patient_id", type=int)
        return jsonify({"reports": list_reports(patient_id=patient_id, db_path=_db())})

    @app.post("/api/reports")
    def api_create_report():
        payload = request.get_json(silent=True) or {}
        patient_id = payload.get("patient_id")
        title = (payload.get("title") or "").strip()
        department = (payload.get("department") or "General Medicine").strip()
        summary = (payload.get("summary") or "").strip()
        notify = bool(payload.get("notify", True))
        staff_name = (payload.get("staff_name") or "Front-Desk Supervisor").strip()
        if not patient_id or not title or not summary:
            return jsonify({"error": "patient_id, title, and summary are required"}), 400
        try:
            rep = create_report(
                patient_id=int(patient_id),
                title=title,
                department=department,
                summary=summary,
                complete_and_notify=notify,
                staff_name=staff_name,
                db_path=_db(),
            )
            return jsonify({"report": rep}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.post("/api/reports/<int:report_id>/notify")
    def api_notify_report(report_id: int):
        payload = request.get_json(silent=True) or {}
        staff_name = (payload.get("staff_name") or "Front-Desk Supervisor").strip()
        try:
            rep = notify_completed_report(report_id, staff_name=staff_name, db_path=_db())
            return jsonify({"report": rep})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.post("/api/patients/<int:patient_id>/otp/request")
    def api_request_report_otp(patient_id: int):
        payload = request.get_json(silent=True) or {}
        call_id = payload.get("call_id")
        try:
            otp_info = request_report_otp(patient_id, call_id=call_id, db_path=_db())
            call = get_call_detail(call_id, db_path=_db()) if call_id else None
            return jsonify({**otp_info, "call": call})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.post("/api/patients/<int:patient_id>/otp/verify")
    def api_verify_report_otp(patient_id: int):
        payload = request.get_json(silent=True) or {}
        call_id = payload.get("call_id")
        otp_code = (payload.get("otp") or "").strip()
        ok = verify_report_otp(patient_id, otp_code, call_id=call_id, db_path=_db())
        if not ok:
            return jsonify({"verified": False, "error": "Invalid or expired 6-digit OTP."}), 400
        safe_data = get_patient_reports_safe(patient_id, call_id=call_id, db_path=_db())
        call = get_call_detail(call_id, db_path=_db()) if call_id else None
        return jsonify({**safe_data, "call": call})

    @app.get("/api/notifications/lookup")
    def api_lookup_notifications():
        query = (request.args.get("q") or "").strip()
        if not query:
            return jsonify({"error": "Enter a Phone Number or Patient ID (e.g., PAT-1006)."}), 400
        result = get_notifications_by_lookup(query, db_path=_db())
        if not result:
            return jsonify({"error": "No patient found for that Phone Number or Patient ID."}), 404
        return jsonify(result)

    @app.post("/api/appointments/<int:appointment_id>/delay")
    def api_delay_appointment(appointment_id: int):
        payload = request.get_json(silent=True) or {}
        delay_text = (payload.get("delay_text") or "").strip()
        staff_name = (payload.get("staff_name") or "Front-Desk Supervisor").strip()
        if not delay_text:
            return jsonify({"error": "Expected delay is required."}), 400
        try:
            res = delay_appointment(appointment_id, delay_text, staff_name=staff_name, db_path=_db())
            return jsonify(res), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.get("/api/appointments/<int:appointment_id>/next-slots")
    def api_next_slots_for_appointment(appointment_id: int):
        try:
            res = get_next_doctor_slots_for_appointment(appointment_id, limit=4, db_path=_db())
            return jsonify(res)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.post("/api/appointments/<int:appointment_id>/patient-reschedule")
    def api_patient_reschedule_appointment(appointment_id: int):
        payload = request.get_json(silent=True) or {}
        new_date = (payload.get("slot_date") or "").strip()
        new_time = (payload.get("slot_time") or "").strip()
        slot_id = payload.get("slot_id")
        if not new_date or not new_time:
            return jsonify({"error": "slot_date and slot_time are required."}), 400
        try:
            updated = patient_reschedule_delayed_appointment(
                appointment_id,
                new_date,
                new_time,
                new_slot_id=int(slot_id) if slot_id else None,
                db_path=_db(),
            )
            return jsonify({"appointment": updated})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/patients/<int:patient_id>/notify-text")
    def api_notify_patient_text(patient_id: int):
        payload = request.get_json(silent=True) or {}
        text = (payload.get("text") or "").strip()
        staff_name = (payload.get("staff_name") or "Front-Desk Supervisor").strip()
        if not text:
            return jsonify({"error": "Notification text is required"}), 400
        try:
            notif = send_patient_text_notification(
                patient_id,
                text,
                staff_name=staff_name,
                db_path=_db(),
            )
            return jsonify({"notification": notif}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.post("/api/patients/<int:patient_id>/notify-report")
    def api_notify_patient_report(patient_id: int):
        payload = request.get_json(silent=True) or {}
        file_name = (payload.get("file_name") or "").strip()
        staff_name = (payload.get("staff_name") or "Front-Desk Supervisor").strip()
        if not file_name:
            return jsonify({"error": "Report file name is required"}), 400
        try:
            result = send_patient_report_notification(
                patient_id,
                file_name,
                staff_name=staff_name,
                db_path=_db(),
            )
            return jsonify(result), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.get("/api/patients/<int:patient_id>/reports/<int:report_id>/download")
    def api_download_patient_report(patient_id: int, report_id: int):
        call_id = request.args.get("call_id")
        rep = get_patient_report_by_id_safe(patient_id, report_id, call_id=call_id, db_path=_db())
        if not rep:
            return jsonify({"error": "OTP verification required or report not found."}), 403
        download_name = rep.get("file_name") or f"{rep['report_code']}.txt"
        body = (
            f"ArogyaVaani Hospital — Verified Patient Report\n"
            f"Patient: {rep['patient_name']} ({rep['patient_code']})\n"
            f"Report Code: {rep['report_code']}\n"
            f"File: {download_name}\n"
            f"Department: {rep['department']}\n"
            f"Summary: {rep['summary']}\n"
        )
        return Response(
            body,
            mimetype="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{download_name}"'},
        )

    @app.get("/api/patients/<int:patient_id>/reports")
    def api_get_patient_reports(patient_id: int):
        call_id = request.args.get("call_id")
        safe_data = get_patient_reports_safe(patient_id, call_id=call_id, db_path=_db())
        if not safe_data["verified"]:
            return jsonify({**safe_data, "error": "OTP verification required to access reports."}), 403
        return jsonify(safe_data)

    @app.get("/api/kb")
    def api_kb():
        return jsonify(list_all_kb_articles(db_path=_db()))

    @app.get("/api/kb/search")
    def api_kb_search():
        q = request.args.get("q", "")
        lang = request.args.get("language", "en")
        hit = search_kb(q, language=lang, db_path=_db())
        return jsonify({"match": hit})

    @app.post("/api/demo/reset")
    def api_reset_demo():
        init_db(db_path=_db(), reset=True)
        return jsonify({"status": "reset", "message": "Demo database restored with fresh synthetic records."})

    return app


def _open_browsers(port: int) -> None:
    time.sleep(1.1)
    webbrowser.open(f"http://127.0.0.1:{port}/")
    time.sleep(0.3)
    webbrowser.open(f"http://127.0.0.1:{port}/desk")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Autonomous Hospital Receptionist Round 1 Prototype")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "5050")))
    parser.add_argument("--open", action="store_true", help="Open Patient UI and Supervisor Desk in browser")
    parser.add_argument("--reset-db", action="store_true", help="Reset and re-seed demo SQLite database")
    args = parser.parse_args()

    app = create_app(reset_db=args.reset_db)

    print("=" * 64)
    print("  ArogyaVaani — Round 1 Prototype")
    print(f"  Patient Voice UI   : http://{args.host}:{args.port}/")
    print(f"  Supervisor Desk    : http://{args.host}:{args.port}/desk")
    print("  Press CTRL+C to stop the server.")
    print("=" * 64)

    if args.open:
        threading.Thread(target=_open_browsers, args=(args.port,), daemon=True).start()

    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
