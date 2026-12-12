"""SQLite persistence, schema initialization, and atomic hospital operations."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "hospital.db"

JOURNEY_STATES = [
    "NEW_PATIENT",
    "REGISTERED",
    "INTAKE_COMPLETED",
    "APPOINTMENT_BOOKED",
    "PREPARATION_SENT",
    "STAFF_REQUIRED",
    "FOLLOW_UP_PENDING",
]


def get_db_path() -> Path:
    env_path = os.environ.get("AHR_DB_PATH")
    return Path(env_path) if env_path else DEFAULT_DB_PATH


@contextmanager
def db_connection(db_path: Path | None = None):
    path = db_path or get_db_path()
    conn = sqlite3.connect(str(path), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def init_db(db_path: Path | None = None, reset: bool = False) -> None:
    path = db_path or get_db_path()
    if reset and path.exists():
        path.unlink()

    with db_connection(path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS patients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_code TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                phone TEXT UNIQUE NOT NULL,
                dob TEXT NOT NULL,
                preferred_language TEXT NOT NULL DEFAULT 'auto',
                journey_state TEXT NOT NULL DEFAULT 'NEW_PATIENT',
                intake_notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS doctors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                department TEXT NOT NULL,
                qualification TEXT NOT NULL,
                floor_wing TEXT NOT NULL,
                consultation_fee INTEGER NOT NULL,
                available_days TEXT NOT NULL,
                hours TEXT NOT NULL,
                prep_instructions TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doctor_id INTEGER NOT NULL,
                slot_date TEXT NOT NULL,
                slot_time TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'AVAILABLE',
                FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE CASCADE,
                UNIQUE (doctor_id, slot_date, slot_time)
            );

            CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_ref TEXT UNIQUE NOT NULL,
                patient_id INTEGER NOT NULL,
                doctor_id INTEGER NOT NULL,
                slot_id INTEGER NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'BOOKED',
                prep_sent INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE,
                FOREIGN KEY (doctor_id) REFERENCES doctors(id) ON DELETE CASCADE,
                FOREIGN KEY (slot_id) REFERENCES slots(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS calls (
                id TEXT PRIMARY KEY,
                patient_id INTEGER,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                language TEXT NOT NULL DEFAULT 'auto',
                urgency TEXT NOT NULL DEFAULT 'NORMAL',
                escalation_reason TEXT NOT NULL DEFAULT '',
                detected_flags TEXT NOT NULL DEFAULT '[]',
                active_flow TEXT NOT NULL DEFAULT 'IDLE',
                flow_data_json TEXT NOT NULL DEFAULT '{}',
                assigned_staff TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                ended_at TEXT,
                FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                call_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                text TEXT NOT NULL,
                meta_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                FOREIGN KEY (call_id) REFERENCES calls(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS journey_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id INTEGER NOT NULL,
                call_id TEXT,
                from_state TEXT,
                to_state TEXT NOT NULL,
                summary TEXT NOT NULL,
                actor TEXT NOT NULL DEFAULT 'ai',
                created_at TEXT NOT NULL,
                FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                report_code TEXT UNIQUE NOT NULL,
                patient_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                department TEXT NOT NULL,
                summary TEXT NOT NULL,
                file_name TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'PENDING',
                notified INTEGER NOT NULL DEFAULT 0,
                notified_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id INTEGER NOT NULL,
                report_id INTEGER,
                kind TEXT NOT NULL DEFAULT 'REPORT',
                attachment_name TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                is_read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE,
                FOREIGN KEY (report_id) REFERENCES reports(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS otp_verifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id INTEGER NOT NULL,
                call_id TEXT,
                otp_code TEXT NOT NULL,
                verified INTEGER NOT NULL DEFAULT 0,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (patient_id) REFERENCES patients(id) ON DELETE CASCADE
            );
            """
        )
        # Safe migrations for existing SQLite databases
        rep_cols = {r[1] for r in conn.execute("PRAGMA table_info(reports)").fetchall()}
        if "file_name" not in rep_cols:
            conn.execute("ALTER TABLE reports ADD COLUMN file_name TEXT NOT NULL DEFAULT ''")
        notif_cols = {r[1] for r in conn.execute("PRAGMA table_info(notifications)").fetchall()}
        if "kind" not in notif_cols:
            conn.execute("ALTER TABLE notifications ADD COLUMN kind TEXT NOT NULL DEFAULT 'REPORT'")
        if "attachment_name" not in notif_cols:
            conn.execute("ALTER TABLE notifications ADD COLUMN attachment_name TEXT NOT NULL DEFAULT ''")
        _seed_if_empty(conn)
        _seed_reports_if_empty(conn)


def _seed_reports_if_empty(conn: sqlite3.Connection) -> None:
    report_count = conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0]
    if report_count > 0:
        return
    now = _now_iso()
    p1 = conn.execute("SELECT id FROM patients WHERE patient_code = 'PAT-1001'").fetchone()
    p3 = conn.execute("SELECT id FROM patients WHERE patient_code = 'PAT-1003'").fetchone()
    if p1:
        conn.execute(
            """
            INSERT INTO reports (report_code, patient_id, title, department, summary, status, notified, notified_at, created_at)
            VALUES ('REP-1001', ?, 'Lipid Profile & Resting ECG', 'Cardiology',
                    'Total Cholesterol 182 mg/dL (Normal), LDL 104 mg/dL, Resting ECG normal sinus rhythm.',
                    'PENDING', 0, NULL, ?)
            """,
            (p1["id"], now),
        )
    if p3:
        cur = conn.execute(
            """
            INSERT INTO reports (report_code, patient_id, title, department, summary, status, notified, notified_at, created_at)
            VALUES ('REP-1002', ?, 'Knee X-Ray & Vitamin D Panel', 'Orthopedics',
                    'Mild medial joint-space narrowing; Vitamin D 28 ng/mL. Continue physiotherapy for 2 weeks.',
                    'COMPLETED', 1, ?, ?)
            """,
            (p3["id"], now, now),
        )
        rep_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO notifications (patient_id, report_id, title, message, is_read, created_at)
            VALUES (?, ?, 'Report Ready: Knee X-Ray & Vitamin D Panel',
                    'Your Orthopedics report REP-1002 is completed. Please verify with OTP to view the results.', 0, ?)
            """,
            (p3["id"], rep_id, now),
        )


def _seed_if_empty(conn: sqlite3.Connection) -> None:
    doctor_count = conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0]
    if doctor_count > 0:
        return

    now = _now_iso()
    today = date.today()

    doctors_seed = [
        (
            "Dr. Kavita Rao",
            "Cardiology",
            "MD, DM (Cardiology)",
            "2nd Floor, East Wing (Room 204)",
            900,
            "Mon-Sat",
            "09:00 AM - 02:00 PM",
            "Please arrive 15 minutes early, bring any prior ECG/echo reports and current medication list, and avoid heavy caffeine 2 hours before cardiac tests.",
        ),
        (
            "Dr. Arjun Mehta",
            "General Medicine",
            "MD (Internal Medicine)",
            "Ground Floor, Central Block (Room 102)",
            500,
            "Mon-Sat",
            "09:00 AM - 05:00 PM",
            "Please arrive 15 minutes early with a valid photo ID and any recent blood test or fever chart.",
        ),
        (
            "Dr. Neha Kulkarni",
            "Orthopedics",
            "MS (Orthopedics)",
            "1st Floor, West Wing (Room 118)",
            750,
            "Mon-Sat",
            "10:00 AM - 04:00 PM",
            "Bring prior X-rays or MRI scans if available and wear comfortable clothing for joint examination.",
        ),
        (
            "Dr. Sameer Verma",
            "Pediatrics",
            "MD (Pediatrics)",
            "1st Floor, North Wing (Room 109)",
            600,
            "Mon-Sun",
            "09:30 AM - 04:30 PM",
            "Please carry the child's immunization card, recent weight record, and current prescriptions.",
        ),
        (
            "Dr. Ananya Iyer",
            "Dermatology",
            "MD (Dermatology)",
            "2nd Floor, West Wing (Room 215)",
            650,
            "Mon-Sat",
            "10:00 AM - 03:00 PM",
            "Avoid applying heavy creams or makeup on the affected area before your consultation.",
        ),
        (
            "Dr. Rajesh Kapoor",
            "ENT",
            "MS (ENT)",
            "1st Floor, East Wing (Room 112)",
            650,
            "Mon-Sat",
            "09:30 AM - 02:30 PM",
            "Bring prior audiometry or sinus scan reports if available, and arrive 15 minutes early.",
        ),
    ]

    doctor_ids: dict[str, int] = {}
    for doc in doctors_seed:
        cur = conn.execute(
            """
            INSERT INTO doctors (name, department, qualification, floor_wing, consultation_fee, available_days, hours, prep_instructions)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            doc,
        )
        doctor_ids[doc[0]] = int(cur.lastrowid)

    slot_times = ["09:30 AM", "10:30 AM", "11:30 AM", "02:00 PM", "03:30 PM"]
    for doc_name, doc_id in doctor_ids.items():
        for day_offset in range(0, 7):
            d_str = (today + timedelta(days=day_offset)).isoformat()
            for t in slot_times:
                conn.execute(
                    "INSERT INTO slots (doctor_id, slot_date, slot_time, status) VALUES (?, ?, ?, 'AVAILABLE')",
                    (doc_id, d_str, t),
                )

    # Seed Demo Returning Patients for Round 1 Journeys
    # Patient 1: Priya Nair (Returning Patient with a booked appointment for Journey 2)
    cur_p1 = conn.execute(
        """
        INSERT INTO patients (patient_code, full_name, phone, dob, preferred_language, journey_state, intake_notes, created_at, updated_at)
        VALUES ('PAT-1001', 'Priya Nair', '9000000001', '1992-03-15', 'en', 'PREPARATION_SENT', 'Routine cardiology follow-up and blood pressure review', ?, ?)
        """,
        (now, now),
    )
    p1_id = int(cur_p1.lastrowid)

    tomorrow_str = (today + timedelta(days=1)).isoformat()
    cardio_id = doctor_ids["Dr. Kavita Rao"]
    p1_slot = conn.execute(
        "SELECT id FROM slots WHERE doctor_id = ? AND slot_date = ? AND slot_time = '10:30 AM'",
        (cardio_id, tomorrow_str),
    ).fetchone()
    if p1_slot:
        conn.execute("UPDATE slots SET status = 'BOOKED' WHERE id = ?", (p1_slot["id"],))
        conn.execute(
            """
            INSERT INTO appointments (booking_ref, patient_id, doctor_id, slot_id, reason, status, prep_sent, created_at, updated_at)
            VALUES ('APT-1001', ?, ?, ?, 'Routine cardiology follow-up', 'BOOKED', 1, ?, ?)
            """,
            (p1_id, cardio_id, p1_slot["id"], now, now),
        )

    for from_s, to_s, summary in [
        (None, "NEW_PATIENT", "Demo returning patient record initialized"),
        ("NEW_PATIENT", "REGISTERED", "Registered Priya Nair (9000000001)"),
        ("REGISTERED", "INTAKE_COMPLETED", "Intake collected: Routine cardiology follow-up"),
        ("INTAKE_COMPLETED", "APPOINTMENT_BOOKED", f"Booked Dr. Kavita Rao (Cardiology) on {tomorrow_str} at 10:30 AM"),
        ("APPOINTMENT_BOOKED", "PREPARATION_SENT", "Cardiology preparation checklist and arrival instructions sent"),
    ]:
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, NULL, ?, ?, ?, 'system', ?)
            """,
            (p1_id, from_s, to_s, summary, now),
        )

    # Patient 2: Rohan Verma (Registered patient with completed intake for Journey 3 / walk-through)
    cur_p2 = conn.execute(
        """
        INSERT INTO patients (patient_code, full_name, phone, dob, preferred_language, journey_state, intake_notes, created_at, updated_at)
        VALUES ('PAT-1002', 'Rohan Verma', '9000000002', '1988-11-04', 'hinglish', 'REGISTERED', 'Previously registered outpatient', ?, ?)
        """,
        (now, now),
    )
    p2_id = int(cur_p2.lastrowid)
    conn.execute(
        """
        INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
        VALUES (?, NULL, 'NEW_PATIENT', 'REGISTERED', 'Registered Rohan Verma (9000000002)', 'system', ?)
        """,
        (p2_id, now),
    )

    # Patient 3: Meera Deshmukh (Completed visit -> FOLLOW_UP_PENDING example)
    cur_p3 = conn.execute(
        """
        INSERT INTO patients (patient_code, full_name, phone, dob, preferred_language, journey_state, intake_notes, created_at, updated_at)
        VALUES ('PAT-1003', 'Meera Deshmukh', '9000000003', '1979-07-22', 'en', 'FOLLOW_UP_PENDING', 'Knee pain orthopedic consultation completed; 2-week physiotherapy follow-up advised', ?, ?)
        """,
        (now, now),
    )
    p3_id = int(cur_p3.lastrowid)
    ortho_id = doctor_ids["Dr. Neha Kulkarni"]
    p3_slot = conn.execute(
        "SELECT id FROM slots WHERE doctor_id = ? AND slot_date = ? AND slot_time = '09:30 AM'",
        (ortho_id, today.isoformat()),
    ).fetchone()
    if p3_slot:
        conn.execute("UPDATE slots SET status = 'BOOKED' WHERE id = ?", (p3_slot["id"],))
        conn.execute(
            """
            INSERT INTO appointments (booking_ref, patient_id, doctor_id, slot_id, reason, status, prep_sent, created_at, updated_at)
            VALUES ('APT-1002', ?, ?, ?, 'Knee pain consultation', 'COMPLETED', 1, ?, ?)
            """,
            (p3_id, ortho_id, p3_slot["id"], now, now),
        )
    conn.execute(
        """
        INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
        VALUES (?, NULL, 'PREPARATION_SENT', 'FOLLOW_UP_PENDING', 'Orthopedic consultation completed; 2-week follow-up pending', 'staff', ?)
        """,
        (p3_id, now),
    )


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def find_patient(
    *,
    patient_id: int | None = None,
    phone: str | None = None,
    patient_code: str | None = None,
    full_name: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    with db_connection(db_path) as conn:
        if patient_id is not None:
            row = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
            return _row_to_dict(row)
        if phone:
            digits = "".join(ch for ch in phone if ch.isdigit())[-10:]
            row = conn.execute("SELECT * FROM patients WHERE phone = ?", (digits,)).fetchone()
            if row:
                return _row_to_dict(row)
        if patient_code:
            row = conn.execute(
                "SELECT * FROM patients WHERE UPPER(patient_code) = UPPER(?)",
                (patient_code.strip(),),
            ).fetchone()
            if row:
                return _row_to_dict(row)
        if full_name:
            row = conn.execute(
                "SELECT * FROM patients WHERE LOWER(full_name) = LOWER(?)",
                (full_name.strip(),),
            ).fetchone()
            if row:
                return _row_to_dict(row)
    return None


def create_patient(
    *,
    full_name: str,
    phone: str,
    dob: str,
    preferred_language: str = "auto",
    intake_notes: str = "",
    call_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    digits = "".join(ch for ch in phone if ch.isdigit())[-10:]
    now = _now_iso()
    with db_connection(db_path) as conn:
        existing = conn.execute("SELECT * FROM patients WHERE phone = ?", (digits,)).fetchone()
        if existing:
            return dict(existing)

        max_num = conn.execute("SELECT COALESCE(MAX(id), 0) FROM patients").fetchone()[0]
        code = f"PAT-{1001 + int(max_num)}"
        cur = conn.execute(
            """
            INSERT INTO patients (patient_code, full_name, phone, dob, preferred_language, journey_state, intake_notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'REGISTERED', ?, ?, ?)
            """,
            (code, full_name.strip(), digits, dob.strip(), preferred_language, intake_notes, now, now),
        )
        pid = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, ?, 'NEW_PATIENT', 'REGISTERED', ?, 'ai', ?)
            """,
            (pid, call_id, f"Registered new patient {full_name.strip()} ({code})", now),
        )
        row = conn.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone()
        return dict(row)


def update_patient_journey(
    patient_id: int,
    new_state: str,
    summary: str,
    *,
    call_id: str | None = None,
    actor: str = "ai",
    intake_notes: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    if new_state not in JOURNEY_STATES:
        raise ValueError(f"Unsupported journey state: {new_state}")
    now = _now_iso()
    with db_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
        if not row:
            return None
        old_state = row["journey_state"]
        notes = intake_notes if intake_notes is not None else row["intake_notes"]
        conn.execute(
            "UPDATE patients SET journey_state = ?, intake_notes = ?, updated_at = ? WHERE id = ?",
            (new_state, notes, now, patient_id),
        )
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (patient_id, call_id, old_state, new_state, summary, actor, now),
        )
        updated = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
        return dict(updated)


def list_doctors(department: str | None = None, db_path: Path | None = None) -> list[dict[str, Any]]:
    with db_connection(db_path) as conn:
        if department:
            rows = conn.execute(
                "SELECT * FROM doctors WHERE LOWER(department) LIKE LOWER(?) ORDER BY id",
                (f"%{department.strip()}%",),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM doctors ORDER BY id").fetchall()
        return [dict(r) for r in rows]


def get_available_slots(
    *,
    department: str | None = None,
    doctor_id: int | None = None,
    slot_date: str | None = None,
    limit: int = 8,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    today_str = date.today().isoformat()
    query = """
        SELECT s.id AS slot_id, s.slot_date, s.slot_time, s.status,
               d.id AS doctor_id, d.name AS doctor_name, d.department,
               d.floor_wing, d.consultation_fee, d.prep_instructions
        FROM slots s
        JOIN doctors d ON d.id = s.doctor_id
        WHERE s.status = 'AVAILABLE' AND s.slot_date >= ?
    """
    params: list[Any] = [today_str]
    if department:
        query += " AND LOWER(d.department) LIKE LOWER(?)"
        params.append(f"%{department.strip()}%")
    if doctor_id is not None:
        query += " AND d.id = ?"
        params.append(doctor_id)
    if slot_date:
        query += " AND s.slot_date = ?"
        params.append(slot_date)
    query += " ORDER BY s.slot_date ASC, s.id ASC LIMIT ?"
    params.append(limit)

    with db_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def get_patient_appointments(
    patient_id: int,
    *,
    active_only: bool = False,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    query = """
        SELECT a.*, s.slot_date, s.slot_time,
               d.name AS doctor_name, d.department, d.floor_wing,
               d.consultation_fee, d.prep_instructions
        FROM appointments a
        JOIN slots s ON s.id = a.slot_id
        JOIN doctors d ON d.id = a.doctor_id
        WHERE a.patient_id = ?
    """
    if active_only:
        query += " AND a.status IN ('BOOKED', 'RESCHEDULED')"
    query += " ORDER BY a.id DESC"
    with db_connection(db_path) as conn:
        rows = conn.execute(query, (patient_id,)).fetchall()
        return [dict(r) for r in rows]


def book_appointment(
    *,
    patient_id: int,
    slot_id: int,
    reason: str = "Outpatient consultation",
    call_id: str | None = None,
    actor: str = "ai",
    db_path: Path | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    with db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        patient = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
        if not patient:
            raise ValueError("Patient record not found.")

        slot = conn.execute(
            """
            SELECT s.*, d.name AS doctor_name, d.department, d.floor_wing, d.consultation_fee, d.prep_instructions
            FROM slots s
            JOIN doctors d ON d.id = s.doctor_id
            WHERE s.id = ?
            """,
            (slot_id,),
        ).fetchone()
        if not slot:
            raise ValueError("Selected appointment slot does not exist.")
        if slot["status"] != "AVAILABLE":
            raise ValueError("Selected slot is no longer available. Please choose another time.")

        # Prevent duplicate booking: same patient already booked in same slot or same doctor on same day
        dup = conn.execute(
            """
            SELECT a.booking_ref
            FROM appointments a
            JOIN slots s ON s.id = a.slot_id
            WHERE a.patient_id = ?
              AND a.status IN ('BOOKED', 'RESCHEDULED')
              AND (a.slot_id = ? OR (a.doctor_id = ? AND s.slot_date = ?))
            """,
            (patient_id, slot_id, slot["doctor_id"], slot["slot_date"]),
        ).fetchone()
        if dup:
            raise ValueError(
                f"Duplicate booking prevented: patient already has active appointment {dup['booking_ref']} with {slot['doctor_name']} on {slot['slot_date']}."
            )

        conn.execute("UPDATE slots SET status = 'BOOKED' WHERE id = ?", (slot_id,))
        max_apt = conn.execute("SELECT COALESCE(MAX(id), 0) FROM appointments").fetchone()[0]
        booking_ref = f"APT-{1001 + int(max_apt)}"
        cur = conn.execute(
            """
            INSERT INTO appointments (booking_ref, patient_id, doctor_id, slot_id, reason, status, prep_sent, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'BOOKED', 1, ?, ?)
            """,
            (booking_ref, patient_id, slot["doctor_id"], slot_id, reason, now, now),
        )
        apt_id = int(cur.lastrowid)

        old_state = patient["journey_state"]
        conn.execute(
            "UPDATE patients SET journey_state = 'PREPARATION_SENT', intake_notes = ?, updated_at = ? WHERE id = ?",
            (reason or patient["intake_notes"], now, patient_id),
        )
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, ?, ?, 'APPOINTMENT_BOOKED', ?, ?, ?)
            """,
            (
                patient_id,
                call_id,
                old_state,
                f"Booked {booking_ref} with {slot['doctor_name']} ({slot['department']}) on {slot['slot_date']} at {slot['slot_time']}",
                actor,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, ?, 'APPOINTMENT_BOOKED', 'PREPARATION_SENT', ?, ?, ?)
            """,
            (
                patient_id,
                call_id,
                f"Sent preparation instructions for {slot['department']} visit ({booking_ref})",
                actor,
                now,
            ),
        )

        row = conn.execute(
            """
            SELECT a.*, s.slot_date, s.slot_time,
                   d.name AS doctor_name, d.department, d.floor_wing,
                   d.consultation_fee, d.prep_instructions
            FROM appointments a
            JOIN slots s ON s.id = a.slot_id
            JOIN doctors d ON d.id = a.doctor_id
            WHERE a.id = ?
            """,
            (apt_id,),
        ).fetchone()
        return dict(row)


def reschedule_appointment(
    *,
    appointment_id: int,
    new_slot_id: int,
    call_id: str | None = None,
    actor: str = "ai",
    db_path: Path | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    with db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        apt = conn.execute(
            """
            SELECT a.*, s.slot_date AS old_date, s.slot_time AS old_time, d.name AS old_doctor
            FROM appointments a
            JOIN slots s ON s.id = a.slot_id
            JOIN doctors d ON d.id = a.doctor_id
            WHERE a.id = ?
            """,
            (appointment_id,),
        ).fetchone()
        if not apt:
            raise ValueError("Appointment not found.")
        if apt["status"] not in ("BOOKED", "RESCHEDULED"):
            raise ValueError(f"Appointment {apt['booking_ref']} cannot be rescheduled because it is {apt['status']}.")
        if apt["slot_id"] == new_slot_id:
            raise ValueError("That is already the current appointment slot. Please pick a different time.")

        new_slot = conn.execute(
            """
            SELECT s.*, d.name AS doctor_name, d.department, d.floor_wing, d.consultation_fee, d.prep_instructions
            FROM slots s
            JOIN doctors d ON d.id = s.doctor_id
            WHERE s.id = ?
            """,
            (new_slot_id,),
        ).fetchone()
        if not new_slot:
            raise ValueError("Selected new slot does not exist.")
        if new_slot["status"] != "AVAILABLE":
            raise ValueError("Selected new slot is unavailable. Please choose another available slot.")

        # Prevent duplicate appointment in target doctor/day other than the one being rescheduled
        dup = conn.execute(
            """
            SELECT a.booking_ref
            FROM appointments a
            JOIN slots s ON s.id = a.slot_id
            WHERE a.patient_id = ?
              AND a.id != ?
              AND a.status IN ('BOOKED', 'RESCHEDULED')
              AND a.doctor_id = ?
              AND s.slot_date = ?
            """,
            (apt["patient_id"], appointment_id, new_slot["doctor_id"], new_slot["slot_date"]),
        ).fetchone()
        if dup:
            raise ValueError(
                f"Duplicate booking prevented: patient already has appointment {dup['booking_ref']} with {new_slot['doctor_name']} on {new_slot['slot_date']}."
            )

        conn.execute("UPDATE slots SET status = 'AVAILABLE' WHERE id = ?", (apt["slot_id"],))
        conn.execute("UPDATE slots SET status = 'BOOKED' WHERE id = ?", (new_slot_id,))
        conn.execute(
            "UPDATE appointments SET doctor_id = ?, slot_id = ?, status = 'RESCHEDULED', updated_at = ? WHERE id = ?",
            (new_slot["doctor_id"], new_slot_id, now, appointment_id),
        )

        patient = conn.execute("SELECT * FROM patients WHERE id = ?", (apt["patient_id"],)).fetchone()
        old_state = patient["journey_state"] if patient else "APPOINTMENT_BOOKED"
        conn.execute(
            "UPDATE patients SET journey_state = 'PREPARATION_SENT', updated_at = ? WHERE id = ?",
            (now, apt["patient_id"]),
        )
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, ?, ?, 'PREPARATION_SENT', ?, ?, ?)
            """,
            (
                apt["patient_id"],
                call_id,
                old_state,
                f"Rescheduled {apt['booking_ref']} from {apt['old_date']} {apt['old_time']} to {new_slot['slot_date']} {new_slot['slot_time']} with {new_slot['doctor_name']}",
                actor,
                now,
            ),
        )

        updated = conn.execute(
            """
            SELECT a.*, s.slot_date, s.slot_time,
                   d.name AS doctor_name, d.department, d.floor_wing,
                   d.consultation_fee, d.prep_instructions
            FROM appointments a
            JOIN slots s ON s.id = a.slot_id
            JOIN doctors d ON d.id = a.doctor_id
            WHERE a.id = ?
            """,
            (appointment_id,),
        ).fetchone()
        return dict(updated)


def complete_appointment(appointment_id: int, db_path: Path | None = None) -> dict[str, Any]:
    now = _now_iso()
    with db_connection(db_path) as conn:
        apt = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
        if not apt:
            raise ValueError("Appointment not found.")
        conn.execute("UPDATE appointments SET status = 'COMPLETED', updated_at = ? WHERE id = ?", (now, appointment_id))
        patient = conn.execute("SELECT * FROM patients WHERE id = ?", (apt["patient_id"],)).fetchone()
        old_state = patient["journey_state"] if patient else "PREPARATION_SENT"
        conn.execute(
            "UPDATE patients SET journey_state = 'FOLLOW_UP_PENDING', updated_at = ? WHERE id = ?",
            (now, apt["patient_id"]),
        )
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, NULL, ?, 'FOLLOW_UP_PENDING', ?, 'staff', ?)
            """,
            (
                apt["patient_id"],
                old_state,
                f"Consultation {apt['booking_ref']} completed; follow-up scheduled/pending",
                now,
            ),
        )
        return dict(conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone())


def cancel_appointment(appointment_id: int, db_path: Path | None = None) -> dict[str, Any]:
    now = _now_iso()
    with db_connection(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        apt = conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone()
        if not apt:
            raise ValueError("Appointment not found.")
        conn.execute("UPDATE slots SET status = 'AVAILABLE' WHERE id = ?", (apt["slot_id"],))
        conn.execute("UPDATE appointments SET status = 'CANCELLED', updated_at = ? WHERE id = ?", (now, appointment_id))
        return dict(conn.execute("SELECT * FROM appointments WHERE id = ?", (appointment_id,)).fetchone())


def create_call(
    *,
    patient_id: int | None = None,
    language: str = "auto",
    greeting_text: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    call_id = f"CALL-{uuid.uuid4().hex[:8].upper()}"
    now = _now_iso()
    with db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO calls (id, patient_id, status, language, urgency, escalation_reason, detected_flags, active_flow, flow_data_json, assigned_staff, started_at)
            VALUES (?, ?, 'ACTIVE', ?, 'NORMAL', '', '[]', 'IDLE', '{}', '', ?)
            """,
            (call_id, patient_id, language, now),
        )
        if greeting_text:
            conn.execute(
                "INSERT INTO messages (call_id, sender, text, meta_json, created_at) VALUES (?, 'ai', ?, '{}', ?)",
                (call_id, greeting_text, now),
            )
    return get_call_detail(call_id, db_path=db_path)


def add_message(
    call_id: str,
    sender: str,
    text: str,
    meta: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    with db_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO messages (call_id, sender, text, meta_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (call_id, sender, text, json.dumps(meta or {}), now),
        )
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)


def update_call(
    call_id: str,
    *,
    patient_id: int | None = None,
    status: str | None = None,
    language: str | None = None,
    urgency: str | None = None,
    escalation_reason: str | None = None,
    detected_flags: list[str] | None = None,
    active_flow: str | None = None,
    flow_data: dict[str, Any] | None = None,
    assigned_staff: str | None = None,
    ended_at: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    fields: list[str] = []
    params: list[Any] = []
    if patient_id is not None:
        fields.append("patient_id = ?")
        params.append(patient_id)
    if status is not None:
        fields.append("status = ?")
        params.append(status)
    if language is not None:
        fields.append("language = ?")
        params.append(language)
    if urgency is not None:
        fields.append("urgency = ?")
        params.append(urgency)
    if escalation_reason is not None:
        fields.append("escalation_reason = ?")
        params.append(escalation_reason)
    if detected_flags is not None:
        fields.append("detected_flags = ?")
        params.append(json.dumps(detected_flags))
    if active_flow is not None:
        fields.append("active_flow = ?")
        params.append(active_flow)
    if flow_data is not None:
        fields.append("flow_data_json = ?")
        params.append(json.dumps(flow_data))
    if assigned_staff is not None:
        fields.append("assigned_staff = ?")
        params.append(assigned_staff)
    if ended_at is not None:
        fields.append("ended_at = ?")
        params.append(ended_at)

    if fields:
        params.append(call_id)
        with db_connection(db_path) as conn:
            conn.execute(f"UPDATE calls SET {', '.join(fields)} WHERE id = ?", params)
    return get_call_detail(call_id, db_path=db_path)


def get_call_detail(call_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    with db_connection(db_path) as conn:
        call_row = conn.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
        if not call_row:
            return None
        call = dict(call_row)
        call["detected_flags"] = json.loads(call.get("detected_flags") or "[]")
        call["flow_data"] = json.loads(call.get("flow_data_json") or "{}")

        msgs = conn.execute(
            "SELECT * FROM messages WHERE call_id = ? ORDER BY id ASC",
            (call_id,),
        ).fetchall()
        call["messages"] = [
            {
                "id": m["id"],
                "call_id": m["call_id"],
                "sender": m["sender"],
                "text": m["text"],
                "meta": json.loads(m["meta_json"] or "{}"),
                "created_at": m["created_at"],
            }
            for m in msgs
        ]

        if call["patient_id"]:
            pid = call["patient_id"]
            patient = conn.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone()
            call["patient"] = dict(patient) if patient else None
            events = conn.execute(
                "SELECT * FROM journey_events WHERE patient_id = ? ORDER BY id ASC",
                (pid,),
            ).fetchall()
            call["journey_events"] = [dict(e) for e in events]
            call["appointments"] = get_patient_appointments(pid, db_path=db_path)

            notifs = conn.execute(
                "SELECT * FROM notifications WHERE patient_id = ? ORDER BY id DESC",
                (pid,),
            ).fetchall()
            call["notifications"] = [dict(n) for n in notifs]

            completed_count = conn.execute(
                "SELECT COUNT(*) FROM reports WHERE patient_id = ? AND status = 'COMPLETED'",
                (pid,),
            ).fetchone()[0]
            call["completed_reports_count"] = int(completed_count)

            verified = _is_otp_verified_conn(conn, pid, call_id)
            call["reports_otp_verified"] = verified
            if verified:
                reps = conn.execute(
                    "SELECT * FROM reports WHERE patient_id = ? AND status = 'COMPLETED' ORDER BY id DESC",
                    (pid,),
                ).fetchall()
                call["reports"] = [dict(r) for r in reps]
                call["active_demo_otp"] = None
            else:
                call["reports"] = []
                active_otp = conn.execute(
                    """
                    SELECT otp_code FROM otp_verifications
                    WHERE patient_id = ? AND COALESCE(call_id, '') = COALESCE(?, '')
                      AND verified = 0 AND expires_at >= ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (pid, call_id, _now_iso()),
                ).fetchone()
                call["active_demo_otp"] = active_otp["otp_code"] if active_otp else None
        else:
            call["patient"] = None
            call["journey_events"] = []
            call["appointments"] = []
            call["notifications"] = []
            call["completed_reports_count"] = 0
            call["reports_otp_verified"] = False
            call["reports"] = []
            call["active_demo_otp"] = None

        return call


def _is_otp_verified_conn(conn: sqlite3.Connection, patient_id: int, call_id: str | None) -> bool:
    now = _now_iso()
    if call_id:
        row = conn.execute(
            """
            SELECT 1 FROM otp_verifications
            WHERE patient_id = ? AND call_id = ? AND verified = 1 AND expires_at >= ?
            ORDER BY id DESC LIMIT 1
            """,
            (patient_id, call_id, now),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT 1 FROM otp_verifications
            WHERE patient_id = ? AND verified = 1 AND expires_at >= ?
            ORDER BY id DESC LIMIT 1
            """,
            (patient_id, now),
        ).fetchone()
    return row is not None


def list_reports(patient_id: int | None = None, db_path: Path | None = None) -> list[dict[str, Any]]:
    query = """
        SELECT r.*, p.full_name AS patient_name, p.patient_code, p.phone AS patient_phone
        FROM reports r
        JOIN patients p ON p.id = r.patient_id
    """
    params: list[Any] = []
    if patient_id is not None:
        query += " WHERE r.patient_id = ?"
        params.append(patient_id)
    query += " ORDER BY r.id DESC"
    with db_connection(db_path) as conn:
        return [dict(r) for r in conn.execute(query, params).fetchall()]


def create_report(
    *,
    patient_id: int,
    title: str,
    department: str,
    summary: str,
    complete_and_notify: bool = True,
    staff_name: str = "Front-Desk Supervisor",
    db_path: Path | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    with db_connection(db_path) as conn:
        patient = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
        if not patient:
            raise ValueError("Patient not found.")
        max_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM reports").fetchone()[0]
        code = f"REP-{1001 + int(max_id)}"
        status = "COMPLETED" if complete_and_notify else "PENDING"
        cur = conn.execute(
            """
            INSERT INTO reports (report_code, patient_id, title, department, summary, status, notified, notified_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, NULL, ?)
            """,
            (code, patient_id, title.strip(), department.strip(), summary.strip(), status, now),
        )
        report_id = int(cur.lastrowid)

    if complete_and_notify:
        return notify_completed_report(report_id, staff_name=staff_name, db_path=db_path)

    with db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT r.*, p.full_name AS patient_name, p.patient_code, p.phone AS patient_phone
            FROM reports r JOIN patients p ON p.id = r.patient_id WHERE r.id = ?
            """,
            (report_id,),
        ).fetchone()
        return dict(row)


def notify_completed_report(
    report_id: int,
    *,
    staff_name: str = "Front-Desk Supervisor",
    db_path: Path | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    with db_connection(db_path) as conn:
        rep = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        if not rep:
            raise ValueError("Report not found.")
        patient = conn.execute("SELECT * FROM patients WHERE id = ?", (rep["patient_id"],)).fetchone()
        if not patient:
            raise ValueError("Patient not found.")

        conn.execute(
            "UPDATE reports SET status = 'COMPLETED', notified = 1, notified_at = ? WHERE id = ?",
            (now, report_id),
        )
        notif_title = f"Report Ready: {rep['title']}"
        notif_msg = (
            f"Your {rep['department']} report {rep['report_code']} ({rep['title']}) is completed. "
            "Verify with OTP on this screen or in chat to view your results."
        )
        conn.execute(
            """
            INSERT INTO notifications (patient_id, report_id, title, message, is_read, created_at)
            VALUES (?, ?, ?, ?, 0, ?)
            """,
            (rep["patient_id"], report_id, notif_title, notif_msg, now),
        )
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, NULL, ?, ?, ?, 'staff', ?)
            """,
            (
                rep["patient_id"],
                patient["journey_state"],
                patient["journey_state"],
                f"{staff_name} marked report {rep['report_code']} ({rep['title']}) completed and notified patient",
                now,
            ),
        )

        # Push live system alert into any active calls for this patient
        active_calls = conn.execute(
            "SELECT id FROM calls WHERE patient_id = ? AND status != 'ENDED'",
            (rep["patient_id"],),
        ).fetchall()
        for c in active_calls:
            conn.execute(
                "INSERT INTO messages (call_id, sender, text, meta_json, created_at) VALUES (?, 'system', ?, ?, ?)",
                (
                    c["id"],
                    f"Lab Notification: Your report {rep['report_code']} ({rep['title']}) is ready. Please verify OTP to view it.",
                    json.dumps({"notification": True, "report_id": report_id}),
                    now,
                ),
            )

        updated = conn.execute(
            """
            SELECT r.*, p.full_name AS patient_name, p.patient_code, p.phone AS patient_phone
            FROM reports r JOIN patients p ON p.id = r.patient_id WHERE r.id = ?
            """,
            (report_id,),
        ).fetchone()
        return dict(updated)


def send_patient_text_notification(
    patient_id: int,
    text: str,
    *,
    staff_name: str = "Front-Desk Supervisor",
    db_path: Path | None = None,
) -> dict[str, Any]:
    msg_text = (text or "").strip()
    if not msg_text:
        raise ValueError("Notification text is required.")
    now = _now_iso()
    with db_connection(db_path) as conn:
        patient = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
        if not patient:
            raise ValueError("Patient not found.")
        cur = conn.execute(
            """
            INSERT INTO notifications (patient_id, report_id, kind, attachment_name, title, message, is_read, created_at)
            VALUES (?, NULL, 'TEXT', '', 'Hospital Update', ?, 0, ?)
            """,
            (patient_id, msg_text, now),
        )
        notif_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, NULL, ?, ?, ?, 'staff', ?)
            """,
            (
                patient_id,
                patient["journey_state"],
                patient["journey_state"],
                f"{staff_name} sent notification: {msg_text[:120]}",
                now,
            ),
        )
        active_calls = conn.execute(
            "SELECT id FROM calls WHERE patient_id = ? AND status != 'ENDED'",
            (patient_id,),
        ).fetchall()
        for c in active_calls:
            conn.execute(
                "INSERT INTO messages (call_id, sender, text, meta_json, created_at) VALUES (?, 'system', ?, ?, ?)",
                (
                    c["id"],
                    f"Hospital Notification: {msg_text}",
                    json.dumps({"notification": True, "kind": "TEXT"}),
                    now,
                ),
            )
        row = conn.execute("SELECT * FROM notifications WHERE id = ?", (notif_id,)).fetchone()
        return dict(row)


def send_patient_report_notification(
    patient_id: int,
    file_name: str,
    *,
    staff_name: str = "Front-Desk Supervisor",
    db_path: Path | None = None,
) -> dict[str, Any]:
    clean_file = Path((file_name or "").strip()).name
    if not clean_file:
        raise ValueError("Report file name is required.")
    now = _now_iso()
    with db_connection(db_path) as conn:
        patient = conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()
        if not patient:
            raise ValueError("Patient not found.")
        max_id = conn.execute("SELECT COALESCE(MAX(id), 0) FROM reports").fetchone()[0]
        code = f"REP-{1001 + int(max_id)}"
        summary = f"Your test reports from your last appointment are attached ({clean_file})."
        cur_rep = conn.execute(
            """
            INSERT INTO reports (report_code, patient_id, title, department, summary, file_name, status, notified, notified_at, created_at)
            VALUES (?, ?, ?, 'Lab / Diagnostics', ?, ?, 'COMPLETED', 1, ?, ?)
            """,
            (code, patient_id, clean_file, summary, clean_file, now, now),
        )
        report_id = int(cur_rep.lastrowid)

        notif_msg = (
            "Your test reports from your last appointment are ready. "
            "Verify with OTP on this screen or in chat to view and access your report file."
        )
        cur_notif = conn.execute(
            """
            INSERT INTO notifications (patient_id, report_id, kind, attachment_name, title, message, is_read, created_at)
            VALUES (?, ?, 'REPORT', ?, 'Completed Test Reports Available', ?, 0, ?)
            """,
            (patient_id, report_id, clean_file, notif_msg, now),
        )
        notif_id = int(cur_notif.lastrowid)

        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, NULL, ?, ?, ?, 'staff', ?)
            """,
            (
                patient_id,
                patient["journey_state"],
                patient["journey_state"],
                f"{staff_name} sent completed test report notification ({clean_file})",
                now,
            ),
        )
        active_calls = conn.execute(
            "SELECT id FROM calls WHERE patient_id = ? AND status != 'ENDED'",
            (patient_id,),
        ).fetchall()
        for c in active_calls:
            conn.execute(
                "INSERT INTO messages (call_id, sender, text, meta_json, created_at) VALUES (?, 'system', ?, ?, ?)",
                (
                    c["id"],
                    "Lab Notification: Your test reports from your last appointment are ready. Please verify with OTP to view.",
                    json.dumps({"notification": True, "kind": "REPORT", "report_id": report_id}),
                    now,
                ),
            )

        rep_row = conn.execute(
            """
            SELECT r.*, p.full_name AS patient_name, p.patient_code, p.phone AS patient_phone
            FROM reports r JOIN patients p ON p.id = r.patient_id WHERE r.id = ?
            """,
            (report_id,),
        ).fetchone()
        notif_row = conn.execute("SELECT * FROM notifications WHERE id = ?", (notif_id,)).fetchone()
        return {"report": dict(rep_row), "notification": dict(notif_row)}


def get_patient_report_by_id_safe(
    patient_id: int,
    report_id: int,
    *,
    call_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    with db_connection(db_path) as conn:
        if not _is_otp_verified_conn(conn, patient_id, call_id):
            return None
        row = conn.execute(
            """
            SELECT r.*, p.full_name AS patient_name, p.patient_code
            FROM reports r JOIN patients p ON p.id = r.patient_id
            WHERE r.id = ? AND r.patient_id = ? AND r.status = 'COMPLETED'
            """,
            (report_id, patient_id),
        ).fetchone()
        return dict(row) if row else None


def request_report_otp(
    patient_id: int,
    *,
    call_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    now_dt = datetime.now().replace(microsecond=0)
    now = now_dt.isoformat()
    expires = (now_dt + timedelta(minutes=10)).isoformat()
    otp_code = f"{secrets.randbelow(900000) + 100000}"

    with db_connection(db_path) as conn:
        patient = conn.execute("SELECT id, full_name, patient_code FROM patients WHERE id = ?", (patient_id,)).fetchone()
        if not patient:
            raise ValueError("Patient not found.")
        conn.execute(
            """
            DELETE FROM otp_verifications
            WHERE patient_id = ? AND COALESCE(call_id, '') = COALESCE(?, '') AND verified = 0
            """,
            (patient_id, call_id),
        )
        conn.execute(
            """
            INSERT INTO otp_verifications (patient_id, call_id, otp_code, verified, expires_at, created_at)
            VALUES (?, ?, ?, 0, ?, ?)
            """,
            (patient_id, call_id, otp_code, expires, now),
        )
    return {
        "patient_id": patient_id,
        "call_id": call_id,
        "demo_otp": otp_code,
        "expires_at": expires,
    }


def verify_report_otp(
    patient_id: int,
    otp_code: str,
    *,
    call_id: str | None = None,
    db_path: Path | None = None,
) -> bool:
    code = "".join(ch for ch in str(otp_code or "") if ch.isdigit())
    if len(code) != 6:
        return False
    now = _now_iso()
    with db_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id FROM otp_verifications
            WHERE patient_id = ? AND COALESCE(call_id, '') = COALESCE(?, '')
              AND otp_code = ? AND verified = 0 AND expires_at >= ?
            ORDER BY id DESC LIMIT 1
            """,
            (patient_id, call_id, code, now),
        ).fetchone()
        if not row:
            return False
        conn.execute("UPDATE otp_verifications SET verified = 1 WHERE id = ?", (row["id"],))
        conn.execute("UPDATE notifications SET is_read = 1 WHERE patient_id = ?", (patient_id,))
        return True


def get_patient_reports_safe(
    patient_id: int,
    *,
    call_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    with db_connection(db_path) as conn:
        verified = _is_otp_verified_conn(conn, patient_id, call_id)
        notifs = [
            dict(n)
            for n in conn.execute(
                "SELECT * FROM notifications WHERE patient_id = ? ORDER BY id DESC",
                (patient_id,),
            ).fetchall()
        ]
        completed_count = conn.execute(
            "SELECT COUNT(*) FROM reports WHERE patient_id = ? AND status = 'COMPLETED'",
            (patient_id,),
        ).fetchone()[0]
        reports = (
            [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM reports WHERE patient_id = ? AND status = 'COMPLETED' ORDER BY id DESC",
                    (patient_id,),
                ).fetchall()
            ]
            if verified
            else []
        )
        return {
            "verified": verified,
            "completed_reports_count": int(completed_count),
            "notifications": notifs,
            "reports": reports,
        }


def get_dashboard_snapshot(db_path: Path | None = None) -> dict[str, Any]:
    with db_connection(db_path) as conn:
        calls = conn.execute(
            """
            SELECT c.*, p.full_name AS patient_name, p.patient_code, p.phone AS patient_phone, p.journey_state
            FROM calls c
            LEFT JOIN patients p ON p.id = c.patient_id
            ORDER BY
                CASE c.status
                    WHEN 'STAFF_REQUIRED' THEN 0
                    WHEN 'STAFF_CONNECTED' THEN 1
                    WHEN 'ACTIVE' THEN 2
                    ELSE 3
                END,
                c.started_at DESC
            """
        ).fetchall()
        call_list = []
        for c in calls:
            item = dict(c)
            item["detected_flags"] = json.loads(item.get("detected_flags") or "[]")
            last_msg = conn.execute(
                "SELECT sender, text, created_at FROM messages WHERE call_id = ? ORDER BY id DESC LIMIT 1",
                (c["id"],),
            ).fetchone()
            item["last_message"] = dict(last_msg) if last_msg else None
            call_list.append(item)

        patients = conn.execute("SELECT * FROM patients ORDER BY updated_at DESC, id DESC").fetchall()
        patient_list = []
        for p in patients:
            p_dict = dict(p)
            events = conn.execute(
                "SELECT * FROM journey_events WHERE patient_id = ? ORDER BY id DESC LIMIT 8",
                (p["id"],),
            ).fetchall()
            p_dict["recent_events"] = [dict(e) for e in events]
            p_dict["appointments"] = get_patient_appointments(p["id"], db_path=db_path)
            patient_list.append(p_dict)

        appointments = conn.execute(
            """
            SELECT a.*, p.full_name AS patient_name, p.patient_code, p.phone AS patient_phone,
                   s.slot_date, s.slot_time, d.name AS doctor_name, d.department, d.floor_wing
            FROM appointments a
            JOIN patients p ON p.id = a.patient_id
            JOIN slots s ON s.id = a.slot_id
            JOIN doctors d ON d.id = a.doctor_id
            ORDER BY s.slot_date ASC, a.id DESC
            """
        ).fetchall()

        doctors = conn.execute("SELECT * FROM doctors ORDER BY id ASC").fetchall()
        doctor_list = []
        today_str = date.today().isoformat()
        for d in doctors:
            d_dict = dict(d)
            avail = conn.execute(
                "SELECT COUNT(*) FROM slots WHERE doctor_id = ? AND status = 'AVAILABLE' AND slot_date >= ?",
                (d["id"], today_str),
            ).fetchone()[0]
            d_dict["available_slots_count"] = int(avail)
            doctor_list.append(d_dict)

        state_counts = {s: 0 for s in JOURNEY_STATES}
        for p in patient_list:
            st = p["journey_state"]
            state_counts[st] = state_counts.get(st, 0) + 1

        metrics = {
            "total_calls": len(call_list),
            "active_calls": sum(1 for c in call_list if c["status"] in ("ACTIVE", "STAFF_REQUIRED", "STAFF_CONNECTED")),
            "escalations_pending": sum(1 for c in call_list if c["status"] == "STAFF_REQUIRED"),
            "staff_connected": sum(1 for c in call_list if c["status"] == "STAFF_CONNECTED"),
            "registered_patients": len(patient_list),
            "total_appointments": len(appointments),
            "booked_appointments": sum(1 for a in appointments if a["status"] in ("BOOKED", "RESCHEDULED")),
            "journey_state_counts": state_counts,
        }

        reports = conn.execute(
            """
            SELECT r.*, p.full_name AS patient_name, p.patient_code, p.phone AS patient_phone
            FROM reports r
            JOIN patients p ON p.id = r.patient_id
            ORDER BY r.id DESC
            """
        ).fetchall()

        return {
            "metrics": metrics,
            "calls": call_list,
            "patients": patient_list,
            "appointments": [dict(a) for a in appointments],
            "doctors": doctor_list,
            "reports": [dict(r) for r in reports],
        }


def get_notifications_by_lookup(
    identifier: str,
    *,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Look up a patient by patient_code (e.g. PAT-1006) or phone and return their notifications."""
    query = (identifier or "").strip()
    if not query:
        return None
    with db_connection(db_path) as conn:
        patient = conn.execute(
            """
            SELECT id, patient_code, full_name, phone, journey_state
            FROM patients
            WHERE UPPER(patient_code) = UPPER(?) OR phone = ?
            LIMIT 1
            """,
            (query, query),
        ).fetchone()
        if not patient:
            return None
        rows = conn.execute(
            """
            SELECT id, kind, attachment_name, title, message, is_read, created_at
            FROM notifications
            WHERE patient_id = ?
            ORDER BY id DESC
            LIMIT 25
            """,
            (patient["id"],),
        ).fetchall()
        return {
            "patient": dict(patient),
            "notifications": [dict(r) for r in rows],
        }


def delay_appointment(
    appointment_id: int,
    delay_text: str,
    *,
    staff_name: str = "Front-Desk Supervisor",
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Record an appointment delay, notify the patient, and log a journey event."""
    delay_clean = (delay_text or "").strip()
    if not delay_clean:
        raise ValueError("Expected delay is required.")
    now = _now_iso()
    with db_connection(db_path) as conn:
        apt = conn.execute(
            """
            SELECT a.*, d.name AS doctor_name, d.department, p.journey_state, s.slot_date, s.slot_time
            FROM appointments a
            JOIN doctors d ON d.id = a.doctor_id
            JOIN patients p ON p.id = a.patient_id
            LEFT JOIN slots s ON s.id = a.slot_id
            WHERE a.id = ?
            """,
            (appointment_id,),
        ).fetchone()
        if not apt:
            raise ValueError("Appointment not found.")

        meta = json.dumps({
            "appointment_id": apt["id"],
            "booking_ref": apt["booking_ref"],
            "doctor_id": apt["doctor_id"],
            "doctor_name": apt["doctor_name"],
            "slot_date": apt["slot_date"],
            "slot_time": apt["slot_time"],
            "delay_text": delay_clean,
        })
        msg = (
            f"Your appointment {apt['booking_ref']} with {apt['doctor_name']} "
            f"({apt['slot_date']} at {apt['slot_time']}) is delayed by {delay_clean}. "
            f"You may wait or reschedule to another available slot."
        )
        cur = conn.execute(
            """
            INSERT INTO notifications (patient_id, report_id, kind, attachment_name, title, message, is_read, created_at)
            VALUES (?, NULL, 'APPOINTMENT_DELAYED', ?, 'Appointment Delayed', ?, 0, ?)
            """,
            (apt["patient_id"], meta, msg, now),
        )
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, NULL, ?, ?, ?, 'staff', ?)
            """,
            (
                apt["patient_id"],
                apt["journey_state"],
                apt["journey_state"],
                f"{staff_name} marked {apt['booking_ref']} delayed by {delay_clean} and notified patient",
                now,
            ),
        )
        return {
            "notification_id": int(cur.lastrowid),
            "appointment_id": apt["id"],
            "booking_ref": apt["booking_ref"],
            "delay_text": delay_clean,
            "message": msg,
        }


def get_next_doctor_slots_for_appointment(
    appointment_id: int,
    *,
    limit: int = 4,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Return the next available slots for the same doctor as the given appointment."""
    with db_connection(db_path) as conn:
        apt = conn.execute(
            """
            SELECT a.*, d.name AS doctor_name, d.department, s.slot_date, s.slot_time
            FROM appointments a
            JOIN doctors d ON d.id = a.doctor_id
            LEFT JOIN slots s ON s.id = a.slot_id
            WHERE a.id = ?
            """,
            (appointment_id,),
        ).fetchone()
        if not apt:
            raise ValueError("Appointment not found.")

    slots = get_available_slots(doctor_id=apt["doctor_id"], db_path=db_path)
    filtered = [
        s for s in slots
        if not (s["slot_date"] == apt["slot_date"] and s["slot_time"] == apt["slot_time"])
    ]
    return {
        "appointment_id": apt["id"],
        "booking_ref": apt["booking_ref"],
        "doctor_id": apt["doctor_id"],
        "doctor_name": apt["doctor_name"],
        "department": apt["department"],
        "slots": filtered[:limit],
    }


def patient_reschedule_delayed_appointment(
    appointment_id: int,
    new_date: str,
    new_time: str,
    *,
    new_slot_id: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Reschedule a delayed appointment on behalf of the patient and mark delay notifications handled."""
    if not new_slot_id:
        with db_connection(db_path) as conn:
            row = conn.execute(
                """
                SELECT s.id
                FROM appointments a
                JOIN slots s ON s.doctor_id = a.doctor_id
                WHERE a.id = ? AND s.slot_date = ? AND s.slot_time = ? AND s.is_booked = 0
                LIMIT 1
                """,
                (appointment_id, new_date, new_time),
            ).fetchone()
            if not row:
                raise ValueError("Selected slot is no longer available.")
            new_slot_id = int(row["id"])

    updated = reschedule_appointment(
        appointment_id=appointment_id,
        new_slot_id=new_slot_id,
        actor="patient",
        db_path=db_path,
    )
    now = _now_iso()
    with db_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE notifications
            SET is_read = 1, kind = 'APPOINTMENT_RESCHEDULED', title = 'Appointment Rescheduled',
                message = ?
            WHERE patient_id = ? AND kind = 'APPOINTMENT_DELAYED'
            """,
            (
                f"You rescheduled {updated['booking_ref']} with {updated['doctor_name']} to {new_date} at {new_time}.",
                updated["patient_id"],
            ),
        )
        patient = conn.execute("SELECT journey_state FROM patients WHERE id = ?", (updated["patient_id"],)).fetchone()
        state = patient["journey_state"] if patient else "PREPARATION_SENT"
        conn.execute(
            """
            INSERT INTO journey_events (patient_id, call_id, from_state, to_state, summary, actor, created_at)
            VALUES (?, NULL, ?, ?, ?, 'patient', ?)
            """,
            (
                updated["patient_id"],
                state,
                state,
                f"Patient rescheduled delayed {updated['booking_ref']} to {new_date} {new_time}",
                now,
            ),
        )
    return updated
