"""Zero-dependency Cloud LLM client (Gemini / Groq / OpenAI-compatible) with hospital grounding."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from database import list_doctors
from knowledge_base import KB_ARTICLES

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv_once() -> None:
    env_path = BASE_DIR / ".env"
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


def get_llm_config() -> dict[str, str] | None:
    """Resolve active Cloud LLM provider config from environment / .env."""
    _load_dotenv_once()

    custom_key = os.environ.get("LLM_API_KEY", "").strip()
    custom_url = os.environ.get("LLM_BASE_URL", "").strip()
    custom_model = os.environ.get("LLM_MODEL", "").strip()
    if custom_key and custom_url:
        return {
            "provider": "custom",
            "api_key": custom_key,
            "base_url": custom_url.rstrip("/"),
            "model": custom_model or "gemini-2.5-flash-lite",
        }

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gemini_key:
        return {
            "provider": "gemini",
            "api_key": gemini_key,
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "model": custom_model or "gemini-2.5-flash-lite",
        }

    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key:
        return {
            "provider": "groq",
            "api_key": groq_key,
            "base_url": "https://api.groq.com/openai/v1",
            "model": custom_model or "llama-3.3-70b-versatile",
        }

    return None


def _build_system_prompt(
    call: dict[str, Any],
    language: str,
    *,
    db_path: Path | None = None,
) -> str:
    doctors = list_doctors(db_path=db_path)
    doc_lines = [
        f"- {d['name']} ({d['department']}, {d['qualification']}): {d['floor_wing']}, "
        f"{d['available_days']} {d['hours']}, Fee Rs. {d['consultation_fee']}. Prep: {d['prep_instructions']}"
        for d in doctors
    ]
    kb_lines = [f"- [{a['category']}] {a['title']}: {a['answer_en']}" for a in KB_ARTICLES]

    patient = call.get("patient")
    if patient:
        apts = call.get("appointments") or []
        active_apt = next((a for a in apts if a["status"] in ("BOOKED", "RESCHEDULED")), None)
        apt_txt = (
            f"Upcoming appointment {active_apt['booking_ref']} with {active_apt['doctor_name']} "
            f"({active_apt['department']}) on {active_apt['slot_date']} at {active_apt['slot_time']}."
            if active_apt
            else "No active upcoming appointment."
        )
        patient_ctx = (
            f"Identified patient: {patient['full_name']} ({patient['patient_code']}), "
            f"journey state: {patient['journey_state']}. {apt_txt}"
        )
    else:
        patient_ctx = "Caller is not yet identified (NEW_PATIENT)."

    lang_instruction = (
        "Reply STRICTLY in Hindi written in Roman/English letters (Hinglish, e.g., 'Namaste! Main aapki madad kar sakti hoon.'). "
        "NEVER reply in full English and NEVER output Devanagari/Hindi script."
        if language == "hinglish"
        else "Reply in clear, warm English."
    )

    return (
        "You are ArogyaVaani, an Autonomous Hospital Receptionist voice assistant.\n"
        "Strict rules:\n"
        "1. Keep responses concise (2-3 short sentences), plain text only (no markdown asterisks, bullet lists, or emojis) because they are spoken aloud via TTS.\n"
        "2. Ground all hospital facts (doctors, departments, fees, floor/wing locations, timings, policies) strictly in the Approved Hospital Data below. If a detail is not in the data (e.g., parking, ambulance charge, billing dispute), say you don't have that exact detail and offer to connect them to front-desk staff ('talk to staff').\n"
        "3. Never diagnose medical conditions or prescribe medicine. If the caller describes worrying or worsening symptoms, advise urgent clinical review or going to Emergency (Ground Floor, Wing A) / calling 108, and offer front-desk staff escalation.\n"
        "4. Never reveal or fabricate lab report contents; lab reports require OTP verification on screen or via 'check my reports'.\n"
        "5. You can help callers register as a new patient, book or reschedule appointments, check OTP-gated reports, answer hospital FAQs, or escalate to staff.\n"
        f"6. {lang_instruction}\n\n"
        f"Current Call Context:\n- {patient_ctx}\n- Active flow: {call.get('active_flow', 'IDLE')}\n\n"
        "Doctors & Departments:\n" + "\n".join(doc_lines) + "\n\n"
        "Approved Knowledge Base:\n" + "\n".join(kb_lines)
    )


def _clean_tts_reply(text: str) -> str:
    cleaned = re.sub(r"[*_`#]+", "", text or "")
    cleaned = re.sub(r"\s*\n+\s*", " ", cleaned).strip()
    return cleaned


def generate_grounded_reply(
    call: dict[str, Any],
    user_text: str,
    language: str,
    *,
    db_path: Path | None = None,
    timeout_seconds: float = 12.0,
) -> dict[str, str] | None:
    """Call configured Cloud LLM for open-ended queries, returning {'text', 'provider', 'model'} or None."""
    cfg = get_llm_config()
    if not cfg:
        return None

    system_prompt = _build_system_prompt(call, language, db_path=db_path)

    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    history = [m for m in (call.get("messages") or []) if m.get("sender") in ("patient", "ai", "staff")][-8:]
    for m in history:
        role = "user" if m["sender"] == "patient" else "assistant"
        content = (m.get("text") or "").strip()
        if content:
            messages.append({"role": role, "content": content})

    if not history or history[-1].get("text", "").strip() != user_text.strip():
        messages.append({"role": "user", "content": user_text.strip()})

    models_to_try = [cfg["model"]]
    if cfg["provider"] == "gemini":
        for fallback_model in ("gemini-flash-latest", "gemini-2.5-flash-lite", "gemini-3-flash-preview"):
            if fallback_model not in models_to_try:
                models_to_try.append(fallback_model)

    for model_name in models_to_try:
        payload = json.dumps(
            {
                "model": model_name,
                "messages": messages,
                "temperature": 0.3,
                "max_tokens": 600,
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            url=f"{cfg['base_url']}/chat/completions",
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {cfg['api_key']}",
                "User-Agent": "AutonomousHospitalReceptionist/1.0",
            },
        )

        try:
            with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            if not choices:
                continue
            reply = _clean_tts_reply((choices[0].get("message") or {}).get("content") or "")
            if not reply:
                continue
            return {
                "text": reply,
                "provider": cfg["provider"],
                "model": model_name,
            }
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 429, 503):
                continue
            return None
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            return None

    return None
