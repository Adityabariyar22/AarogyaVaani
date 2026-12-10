# ArogyaVaani — Round 1 Prototype

A voice-first AI hospital receptionist and live supervisor operations dashboard built from scratch for Round 1.

## Requirements & Setup
- **Python 3.10+** (uses Flask + Python standard library + SQLite)
- **Browser:** Chrome or Edge (recommended for Web Speech API voice input & speech synthesis; typing and quick buttons work in any browser)
- No cloud API keys or external database setup required.

## How to Run on Windows
1. Double-click **`Start_Windows.bat`** (or run `py -3 app.py --open` in PowerShell/Command Prompt inside this folder).
2. Keep the terminal window open.
3. Two browser tabs open automatically:
   - **Patient Voice Reception:** `http://127.0.0.1:5050/`
   - **Supervisor & Front-Desk Dashboard:** `http://127.0.0.1:5050/desk`

## Three Predefined Patient Journeys (Demo Guide)
1. **New Patient Registration & Appointment Booking**
   - Click **1. New Patient Registration & Booking** (or speak/type *"Hi, I am a new patient and want to book an appointment"*).
   - Provide fictional name, 10-digit phone, and DOB, choose a department and slot (`1` / `first`), and observe journey states progress: `NEW_PATIENT` → `REGISTERED` → `INTAKE_COMPLETED` → `APPOINTMENT_BOOKED` → `PREPARATION_SENT`.
2. **Returning Patient FAQ & Appointment Rescheduling**
   - Click **2. Returning Patient Reschedule + FAQ** (or share phone **`9000000001`** for *Priya Nair*).
   - Ask hospital FAQs (department locations, timings, required documents, appointment policies) and reschedule her existing `APT-1001` appointment atomically.
3. **Urgent Symptom Detection & Staff Handoff**
   - Click **3. Urgent Symptom Escalation & Handoff** (or say/type *"chest pain"* / *"difficulty breathing"* / *"seene mein dard"*).
   - The AI triggers `STAFF_REQUIRED` (`CRITICAL`), alerts the **Supervisor Desk (`/desk`)** with live transcript and red-flag tags, and lets front-desk staff click **Take Over Call** and reply directly to the patient.

## Automated Verification
Run the test suite:
```powershell
py -3 -m unittest discover -s tests -v
```
