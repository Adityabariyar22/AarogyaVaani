(() => {
  const JOURNEY_STATES = [
    "NEW_PATIENT",
    "REGISTERED",
    "INTAKE_COMPLETED",
    "APPOINTMENT_BOOKED",
    "PREPARATION_SENT",
    "STAFF_REQUIRED",
    "FOLLOW_UP_PENDING",
  ];

  const stateLabels = {
    NEW_PATIENT: "1. NEW_PATIENT",
    REGISTERED: "2. REGISTERED",
    INTAKE_COMPLETED: "3. INTAKE_COMPLETED",
    APPOINTMENT_BOOKED: "4. APPOINTMENT_BOOKED",
    PREPARATION_SENT: "5. PREPARATION_SENT",
    STAFF_REQUIRED: "6. STAFF_REQUIRED (Escalation)",
    FOLLOW_UP_PENDING: "7. FOLLOW_UP_PENDING",
  };

  let currentCall = null;
  let renderedMessageCount = 0;
  let lastSpokenMsgId = 0;
  let micEnabled = false;
  let recognition = null;
  let recognitionActive = false;
  let recognitionRestartTimer = null;
  let recognitionStartWatchdog = null;
  let recognitionErrorFallbackTimer = null;
  let pendingTeardownRec = null;
  let pendingTeardownTimer = null;
  let recognitionErrorCount = 0;
  let recognitionLangOverride = null;
  let interimCaption = "";
  let micNotice = "";
  let phoneSpeechBuffer = "";
  let phoneFlushTimer = null;
  let isSpeaking = false;
  let isProcessing = false;
  let speechSessionId = 0;
  let activeUtterance = null;
  let ttsStartTimer = null;
  let ttsWatchdogTimer = null;
  let ttsMaxTimer = null;
  let pollTimer = null;
  let pollInFlight = false;
  let waveLoopId = null;
  let speechActivityTarget = 0;
  let speechActivityLevel = 0;

  // DOM refs
  const statusPill = document.getElementById("call-status-pill");
  const micOrbBtn = document.getElementById("mic-orb-btn");
  const waveBarsEl = document.getElementById("wave-bars");
  const voiceCaption = document.getElementById("voice-caption");
  const toggleMicBtn = document.getElementById("toggle-mic-btn");
  const interruptBtn = document.getElementById("interrupt-btn");
  const newCallBtn = document.getElementById("new-call-btn");
  const endCallBtn = document.getElementById("end-call-btn");
  const langSelect = document.getElementById("lang-select");
  const ttsToggle = document.getElementById("tts-toggle");
  const bargeinToggle = document.getElementById("bargein-toggle");
  const slowToggle = document.getElementById("slow-toggle");
  const chatMessages = document.getElementById("chat-messages");
  const chatForm = document.getElementById("chat-form");
  const chatInput = document.getElementById("chat-input");
  const sendBtn = document.getElementById("send-btn");
  const askStaffBtn = document.getElementById("ask-staff-btn");
  const callIdLabel = document.getElementById("call-id-label");
  const escalationBanner = document.getElementById("escalation-banner");
  const escalationBannerText = document.getElementById("escalation-banner-text");
  const patientCodeTag = document.getElementById("patient-code-tag");
  const patientSummary = document.getElementById("patient-summary");
  const journeyStateList = document.getElementById("journey-state-list");
  const activeAppointmentBox = document.getElementById("active-appointment-box");
  const reportsPanel = document.getElementById("reports-panel");
  const journeyTimeline = document.getElementById("journey-timeline");
  const navEscalationBadge = document.getElementById("nav-escalation-badge");
  let lastReportsSignature = "";

  // Create wave bars
  const waveBars = [];
  for (let i = 0; i < 16; i++) {
    const bar = document.createElement("div");
    bar.className = "wave-bar";
    waveBarsEl.appendChild(bar);
    waveBars.push(bar);
  }

  function animateWave(level) {
    waveBars.forEach((bar, i) => {
      const factor = Math.sin((Date.now() / 130) + i * 0.65) * 0.5 + 0.5;
      const h = Math.max(5, Math.round(5 + level * 24 * (0.4 + 0.6 * factor)));
      bar.style.height = `${h}px`;
      bar.style.background = level > 0.16 ? "#6ee7b7" : "rgba(183, 228, 199, 0.45)";
    });
  }

  function startWaveLoop() {
    if (waveLoopId) return;
    const step = () => {
      let target = 0;
      if (isSpeaking) {
        target = 0.42;
      } else if (micEnabled && recognitionActive) {
        target = Math.max(0.14, speechActivityTarget);
      }
      speechActivityLevel += (target - speechActivityLevel) * 0.25;
      if (speechActivityTarget > 0) {
        speechActivityTarget = Math.max(0, speechActivityTarget - 0.015);
      }
      animateWave(speechActivityLevel);

      if (isSpeaking || (micEnabled && recognitionActive) || speechActivityLevel > 0.02) {
        waveLoopId = requestAnimationFrame(step);
      } else {
        waveLoopId = null;
        animateWave(0);
      }
    };
    waveLoopId = requestAnimationFrame(step);
  }

  function setStatusUI() {
    if (!currentCall) return;
    const callStatus = currentCall.status;
    statusPill.className = "status-pill";
    micOrbBtn.className = "mic-orb";

    if (callStatus === "ENDED") {
      statusPill.textContent = "Call Ended";
      voiceCaption.textContent = "Call ended — click New Call to start again";
    } else if (isSpeaking) {
      statusPill.textContent = "Speaking";
      statusPill.classList.add("speaking");
      micOrbBtn.classList.add("speaking");
      if (interimCaption) {
        voiceCaption.textContent = interimCaption;
      } else if (bargeinToggle.checked && micEnabled) {
        voiceCaption.textContent = "AI is speaking (speak anytime to interrupt)";
      } else {
        voiceCaption.textContent = "AI is speaking (click Interrupt AI to stop)";
      }
    } else if (isProcessing) {
      statusPill.textContent = "Thinking...";
      voiceCaption.textContent = "Checking hospital records...";
    } else if (callStatus === "STAFF_REQUIRED") {
      statusPill.textContent = "Staff Required";
      statusPill.classList.add("staff-required");
      micOrbBtn.classList.add("escalated");
      if (interimCaption) {
        voiceCaption.textContent = interimCaption;
      } else if (micNotice) {
        voiceCaption.textContent = micNotice;
      } else if (micEnabled && recognitionActive) {
        voiceCaption.textContent = "Escalated — mic still listening if you want to add details";
      } else {
        voiceCaption.textContent = "Escalated — front-desk staff alerted on Supervisor Desk";
      }
    } else if (callStatus === "STAFF_CONNECTED") {
      statusPill.textContent = "Staff Connected";
      statusPill.classList.add("staff-connected");
      if (interimCaption) {
        voiceCaption.textContent = interimCaption;
      } else if (micNotice) {
        voiceCaption.textContent = micNotice;
      } else if (micEnabled && recognitionActive) {
        voiceCaption.textContent = "Staff connected — mic listening in chat";
      } else {
        voiceCaption.textContent = "Front-desk staff is connected in chat";
      }
    } else if (micEnabled) {
      if (recognitionActive) {
        statusPill.textContent = "Listening";
        statusPill.classList.add("listening");
        micOrbBtn.classList.add("active");
        const defaultListenMsg = expectingPhoneInput()
          ? "Listening for 10-digit phone number — speak digit by digit..."
          : "Listening... speak naturally in English or Hinglish";
        voiceCaption.textContent = interimCaption || micNotice || defaultListenMsg;
      } else {
        statusPill.textContent = "Mic Ready";
        micOrbBtn.classList.add("active");
        voiceCaption.textContent = micNotice || "Starting microphone listener...";
      }
    } else {
      statusPill.textContent = "Ready";
      voiceCaption.textContent = micNotice || "Call active — enable mic or type below";
    }
    interruptBtn.disabled = !isSpeaking;
    startWaveLoop();
  }

  function clearTtsTimers() {
    if (ttsStartTimer) {
      clearTimeout(ttsStartTimer);
      ttsStartTimer = null;
    }
    if (ttsWatchdogTimer) {
      clearInterval(ttsWatchdogTimer);
      ttsWatchdogTimer = null;
    }
    if (ttsMaxTimer) {
      clearTimeout(ttsMaxTimer);
      ttsMaxTimer = null;
    }
  }

  function expectingPhoneInput() {
    if (!currentCall || currentCall.status === "ENDED") return false;
    const awaiting = currentCall.flow_data && currentCall.flow_data.awaiting;
    return awaiting === "phone" || currentCall.active_flow === "IDENTIFY_RETURNING";
  }

  function countSpokenDigits(text) {
    const wordMap = {
      zero: "0", oh: "0", o: "0", shunya: "0", sunya: "0",
      one: "1", ek: "1", won: "1",
      two: "2", do: "2", to: "2", too: "2", tu: "2",
      three: "3", teen: "3", tree: "3", tin: "3",
      four: "4", char: "4", chaar: "4", for: "4",
      five: "5", paanch: "5", panch: "5",
      six: "6", chhe: "6", che: "6",
      seven: "7", saat: "7",
      eight: "8", aath: "8", ath: "8", ate: "8",
      nine: "9", nau: "9",
    };
    const tokens = String(text || "").toLowerCase().split(/\s+/);
    let count = 0;
    for (let i = 0; i < tokens.length; i++) {
      const tok = tokens[i].replace(/[^a-z0-9]/g, "");
      if (!tok) continue;
      if (tok === "double" && i + 1 < tokens.length) {
        const nxt = tokens[i + 1].replace(/[^a-z0-9]/g, "");
        if (/^\d$/.test(nxt) || wordMap[nxt]) { count += 2; i++; continue; }
      }
      if (tok === "triple" && i + 1 < tokens.length) {
        const nxt = tokens[i + 1].replace(/[^a-z0-9]/g, "");
        if (/^\d$/.test(nxt) || wordMap[nxt]) { count += 3; i++; continue; }
      }
      if (/^\d+$/.test(tok)) count += tok.length;
      else if (wordMap[tok]) count += 1;
    }
    return count;
  }

  function clearPhoneBuffer() {
    phoneSpeechBuffer = "";
    if (phoneFlushTimer) {
      clearTimeout(phoneFlushTimer);
      phoneFlushTimer = null;
    }
  }

  function clearRecognitionTimers() {
    if (phoneFlushTimer) {
      clearTimeout(phoneFlushTimer);
      phoneFlushTimer = null;
    }
    if (recognitionRestartTimer) {
      clearTimeout(recognitionRestartTimer);
      recognitionRestartTimer = null;
    }
    if (recognitionStartWatchdog) {
      clearTimeout(recognitionStartWatchdog);
      recognitionStartWatchdog = null;
    }
    if (recognitionErrorFallbackTimer) {
      clearTimeout(recognitionErrorFallbackTimer);
      recognitionErrorFallbackTimer = null;
    }
  }

  function finishSpeaking() {
    speechSessionId++;
    clearTtsTimers();
    activeUtterance = null;
    if (!isSpeaking) return;
    isSpeaking = false;
    setStatusUI();
    console.log("[Mic/STT] AI finished speaking; resuming recognition");
    ensureRecognitionState(280);
  }

  function stopSpeaking() {
    speechSessionId++;
    clearTtsTimers();
    activeUtterance = null;
    if ("speechSynthesis" in window) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }
    isSpeaking = false;
    setStatusUI();
    ensureRecognitionState(250);
  }

  function markTeardownComplete(rec) {
    if (pendingTeardownRec && pendingTeardownRec !== rec) return;
    pendingTeardownRec = null;
    if (pendingTeardownTimer) {
      clearTimeout(pendingTeardownTimer);
      pendingTeardownTimer = null;
    }
    if (canRecognizeNow() && !recognition && !recognitionActive && !recognitionRestartTimer) {
      scheduleRecognitionRestart(120);
    }
  }

  function detachRecognition(useGracefulStop = false) {
    clearRecognitionTimers();
    interimCaption = "";
    speechActivityTarget = 0;

    if (recognition) {
      const oldRec = recognition;
      recognition = null;
      recognitionActive = false;

      // Track teardown so a new SpeechRecognition session never collides with an ending one
      pendingTeardownRec = oldRec;
      if (pendingTeardownTimer) {
        clearTimeout(pendingTeardownTimer);
      }
      pendingTeardownTimer = setTimeout(() => {
        markTeardownComplete(oldRec);
      }, 450);

      oldRec.onresult = null;
      oldRec.onerror = null;
      oldRec.onstart = null;
      oldRec.onaudiostart = null;
      oldRec.onsoundstart = null;
      oldRec.onspeechstart = null;
      oldRec.onspeechend = null;
      oldRec.onsoundend = null;
      oldRec.onaudioend = null;
      oldRec.onend = () => {
        markTeardownComplete(oldRec);
      };

      try {
        if (useGracefulStop) oldRec.stop();
        else oldRec.abort();
      } catch (_) {
        markTeardownComplete(oldRec);
      }
    }
  }

  function canRecognizeNow() {
    if (!micEnabled || !currentCall || currentCall.status === "ENDED") return false;
    if (isProcessing) return false;
    if (isSpeaking && !bargeinToggle.checked) return false;
    return true;
  }

  function ensureRecognitionState(delayMs = 250) {
    if (!canRecognizeNow()) {
      if (isSpeaking && !bargeinToggle.checked) {
        detachRecognition();
      }
      return;
    }
    if (!recognition && !recognitionActive) {
      scheduleRecognitionRestart(delayMs);
    }
  }

  function scheduleRecognitionRestart(delayMs = 280) {
    if (recognitionRestartTimer) {
      clearTimeout(recognitionRestartTimer);
      recognitionRestartTimer = null;
    }
    if (!canRecognizeNow()) return;

    recognitionRestartTimer = setTimeout(() => {
      recognitionRestartTimer = null;
      startRecognition();
    }, delayMs);
  }

  // Liveness watchdog: guarantees mic never stays silently dead when it should be listening
  setInterval(() => {
    if (
      canRecognizeNow() &&
      !recognition &&
      !recognitionActive &&
      !recognitionRestartTimer &&
      !pendingTeardownRec
    ) {
      console.log("[Mic/STT] Liveness watchdog: restarting idle recognizer");
      startRecognition();
    }
  }, 2000);

  function splitSpeechChunks(text) {
    const clean = text.replace(/\n+/g, ". ").replace(/\s+/g, " ").trim();
    if (!clean) return [];
    const sentences = clean.match(/[^.!?]+[.!?]*\s*/g) || [clean];
    const chunks = [];
    let current = "";
    for (const part of sentences) {
      const trimmed = part.trim();
      if (!trimmed) continue;
      if ((current + " " + trimmed).trim().length <= 150) {
        current = (current + " " + trimmed).trim();
      } else {
        if (current) chunks.push(current);
        if (trimmed.length <= 150) {
          current = trimmed;
        } else {
          // Split overly long clauses on commas/spaces so Chromium never hits the ~15s TTS cutoff
          const words = trimmed.split(/\s+/);
          let buf = "";
          for (const w of words) {
            if ((buf + " " + w).trim().length > 140 && buf) {
              chunks.push(buf.trim());
              buf = w;
            } else {
              buf = (buf + " " + w).trim();
            }
          }
          current = buf;
        }
      }
    }
    if (current) chunks.push(current);
    return chunks;
  }

  function devanagariToHinglish(text) {
    if (!text || !/[\u0900-\u097f]/.test(text)) return text || "";
    const digitsMap = { "०": "0", "१": "1", "२": "2", "३": "3", "४": "4", "५": "5", "६": "6", "७": "7", "८": "8", "९": "9" };
    const normalized = text.replace(/[०-९]/g, (d) => digitsMap[d] || d);
    const loanwords = {
      "नमस्ते": "namaste", "नमस्कार": "namaskar", "हेलो": "hello", "हाय": "hi",
      "मैं": "main", "मेरा": "mera", "मेरी": "meri", "मेरे": "mere", "मुझे": "mujhe",
      "हूँ": "hoon", "हूं": "hoon", "है": "hai", "हैं": "hain", "नहीं": "nahi", "हाँ": "haan",
      "एक": "ek", "दो": "do", "तीन": "teen", "चार": "char", "पांच": "paanch", "पाँच": "paanch",
      "छह": "chhe", "सात": "saat", "आठ": "aath", "नौ": "nau", "शून्य": "zero",
      "नया": "naya", "नए": "naye", "पुराना": "purana", "नाम": "naam", "में": "mein", "से": "se", "को": "ko",
      "पेशेंट": "patient", "अपॉइंटमेंट": "appointment", "बुक": "book", "रीशेड्यूल": "reschedule",
      "रजिस्टर": "register", "रजिस्ट्रेशन": "registration", "करना": "karna", "करनी": "karni", "चाहिए": "chahiye",
      "डॉक्टर": "doctor", "रिपोर्ट": "report", "रिपोर्ट्स": "reports", "दिखाओ": "dikhao", "कहाँ": "kahan",
      "आज": "aaj", "कल": "kal", "परसों": "parso", "सीने": "seene", "दर्द": "dard", "सांस": "saans",
      "इमरजेंसी": "emergency", "अर्जेंट": "urgent", "कार्डियोलॉजी": "cardiology", "फोन": "phone", "नंबर": "number",
    };
    const cons = {
      "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
      "ञ": "ny", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d",
      "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r",
      "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h",
      "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f",
    };
    const vowels = { "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o" };
    const matras = { "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ॉ": "o" };
    const convWord = (w) => {
      const clean = w.replace(/।/g, "");
      if (loanwords[clean]) return loanwords[clean];
      let out = "";
      for (let i = 0; i < clean.length; ) {
        const ch = clean[i];
        let c = null;
        if (i + 1 < clean.length && clean[i + 1] === "़" && cons[ch + "़"]) {
          c = cons[ch + "़"];
          i += 2;
        } else if (cons[ch]) {
          c = cons[ch];
          i += 1;
        } else {
          if (vowels[ch]) out += vowels[ch];
          else if (ch === "ं" || ch === "ँ") out += "n";
          else if (ch === "ः") out += "h";
          else if (ch !== "्" && ch !== "़") out += ch;
          i += 1;
          continue;
        }
        if (i < clean.length && clean[i] === "्") {
          out += c;
          i += 1;
        } else if (i < clean.length && matras[clean[i]]) {
          out += c + matras[clean[i]];
          i += 1;
        } else if (i < clean.length || clean.length === 1) {
          out += c + "a";
        } else {
          out += c;
        }
      }
      return out;
    };
    return normalized.replace(/[\u0900-\u097f]+/g, (m) => convWord(m)).replace(/\s+/g, " ").trim();
  }

  function getDesiredSpeechLang() {
    if (recognitionLangOverride) return recognitionLangOverride;
    return langSelect.value === "hinglish" ? "hi-IN" : "en-IN";
  }

  function selectPreferredVoice(targetLang = "en-IN") {
    const voices = window.speechSynthesis.getVoices() || [];
    const pickBest = (langRegex, preferredNames) => {
      const matching = voices.filter((v) => langRegex.test(v.lang));
      for (const name of preferredNames) {
        const hit = matching.find((v) => v.name.toLowerCase().includes(name));
        if (hit) return hit;
      }
      return matching.find((v) => /natural|online|google/i.test(v.name)) || matching[0] || null;
    };

    if (/^hi/i.test(targetLang)) {
      return (
        pickBest(/hi-IN/i, ["swara", "google", "madhur", "kalpana", "hemant"]) ||
        pickBest(/en-IN/i, ["neerja", "prabhat", "google", "heera", "ravi"]) ||
        voices[0] ||
        null
      );
    }
    return (
      pickBest(/en-IN/i, ["neerja", "prabhat", "google", "heera", "ravi"]) ||
      pickBest(/en-/i, ["aria", "jenny", "google", "natural"]) ||
      voices[0] ||
      null
    );
  }

  function speakText(text) {
    if (!ttsToggle.checked || !("speechSynthesis" in window) || !text) return;

    const chunks = splitSpeechChunks(text);
    if (chunks.length === 0) return;

    const sessionId = ++speechSessionId;
    clearTtsTimers();

    const wasBusy = window.speechSynthesis.speaking || window.speechSynthesis.pending;
    try { window.speechSynthesis.cancel(); } catch (_) {}

    // Pause recognition cleanly while AI speaks unless hands-free barge-in is enabled
    if (!bargeinToggle.checked) {
      detachRecognition();
    }

    isSpeaking = true;
    setStatusUI();

    const isHindiMode = langSelect.value === "hinglish" || (currentCall && currentCall.language === "hinglish");
    const ttsLang = isHindiMode ? "hi-IN" : "en-IN";
    const voice = selectPreferredVoice(ttsLang);
    let chunkIdx = 0;

    const speakNextChunk = () => {
      if (sessionId !== speechSessionId || !isSpeaking) return;
      if (chunkIdx >= chunks.length) {
        finishSpeaking();
        return;
      }

      const chunkText = chunks[chunkIdx++];
      const utter = new SpeechSynthesisUtterance(chunkText);
      utter.lang = voice && voice.lang ? voice.lang : ttsLang;
      utter.rate = slowToggle.checked ? 0.85 : 1.02;
      if (voice) utter.voice = voice;

      // Keep strong module reference so Chromium GC cannot drop utter.onend
      activeUtterance = utter;

      let settled = false;
      const settleChunk = (hadError = false, errorCode = "") => {
        if (settled) return;
        settled = true;
        if (ttsWatchdogTimer) {
          clearInterval(ttsWatchdogTimer);
          ttsWatchdogTimer = null;
        }
        if (ttsMaxTimer) {
          clearTimeout(ttsMaxTimer);
          ttsMaxTimer = null;
        }
        if (sessionId !== speechSessionId || !isSpeaking) return;

        if (hadError) {
          if (errorCode === "not-allowed") {
            try { window.speechSynthesis.cancel(); } catch (_) {}
          }
          finishSpeaking();
          return;
        }
        speakNextChunk();
      };

      let sawSpeakingTrue = false;
      utter.onstart = () => {
        if (activeUtterance === utter) sawSpeakingTrue = true;
      };
      utter.onend = () => {
        if (activeUtterance === utter) settleChunk(false);
      };
      utter.onerror = (ev) => {
        if (activeUtterance === utter) settleChunk(true, ev && ev.error ? ev.error : "");
      };

      const startedAt = Date.now();
      ttsWatchdogTimer = setInterval(() => {
        if (sessionId !== speechSessionId || !isSpeaking || activeUtterance !== utter) {
          clearTtsTimers();
          return;
        }
        if (window.speechSynthesis.paused) {
          try { window.speechSynthesis.resume(); } catch (_) {}
        }
        const synthBusy = window.speechSynthesis.speaking || window.speechSynthesis.pending;
        if (window.speechSynthesis.speaking) {
          sawSpeakingTrue = true;
        } else if (sawSpeakingTrue && !synthBusy) {
          // Browser finished speaking even if onend didn't fire
          settleChunk(false);
        } else if (!sawSpeakingTrue && Date.now() - startedAt > 2200) {
          // Autoplay-blocked or stalled before starting: clear queue and restore mic
          try { window.speechSynthesis.cancel(); } catch (_) {}
          finishSpeaking();
        }
      }, 200);

      const maxChunkMs = Math.max(4500, chunkText.length * 115 + 2500);
      ttsMaxTimer = setTimeout(() => {
        if (sessionId === speechSessionId && isSpeaking && activeUtterance === utter) {
          try { window.speechSynthesis.cancel(); } catch (_) {}
          finishSpeaking();
        }
      }, maxChunkMs);

      try {
        window.speechSynthesis.speak(utter);
      } catch (_) {
        finishSpeaking();
      }
    };

    // Brief pause after cancel() prevents Chromium's synchronous cancel()+speak() race
    if (wasBusy) {
      ttsStartTimer = setTimeout(() => {
        ttsStartTimer = null;
        speakNextChunk();
      }, 70);
    } else {
      speakNextChunk();
    }
  }

  function startRecognition() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      micNotice = "Voice recognition unavailable in this browser — use Chrome or Edge or type below";
      setStatusUI();
      return;
    }
    if (!canRecognizeNow()) return;
    if (recognitionActive) return;

    if (pendingTeardownRec) {
      // Wait for previous session teardown to finish before starting a fresh recognizer
      scheduleRecognitionRestart(160);
      return;
    }

    detachRecognition();

    const rec = new SpeechRec();
    rec.lang = getDesiredSpeechLang();
    rec.interimResults = true;
    rec.continuous = true;
    recognition = rec;

    recognitionStartWatchdog = setTimeout(() => {
      if (recognition === rec && !recognitionActive) {
        detachRecognition();
        scheduleRecognitionRestart(400);
      }
    }, 3500);

    let stableResetTimer = null;
    let turnBuffer = "";
    let turnFlushTimer = null;
    rec.onstart = () => {
      if (recognition !== rec) return;
      console.log("[Mic/STT] Recognition started (lang=" + rec.lang + ", continuous=" + rec.continuous + ")");
      if (recognitionStartWatchdog) {
        clearTimeout(recognitionStartWatchdog);
        recognitionStartWatchdog = null;
      }
      recognitionActive = true;
      micNotice = "";
      setStatusUI();
      stableResetTimer = setTimeout(() => {
        if (recognition === rec && recognitionActive) {
          recognitionErrorCount = 0;
        }
      }, 1500);
    };

    rec.onsoundstart = () => {
      if (recognition === rec) speechActivityTarget = 0.45;
    };

    rec.onspeechstart = () => {
      if (recognition === rec) {
        recognitionErrorCount = 0;
        speechActivityTarget = 0.78;
        if (isSpeaking && bargeinToggle.checked) {
          console.log("[Mic/STT] Speech started during AI playback; stopping AI speech");
          stopSpeaking();
        }
      }
    };

    rec.onspeechend = () => {
      if (recognition === rec) speechActivityTarget = 0.2;
    };

    rec.onresult = (event) => {
      if (recognition !== rec) return;
      recognitionErrorCount = 0;
      speechActivityTarget = 0.85;

      let finalTranscript = "";
      let interimTranscript = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const chunk = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalTranscript += chunk;
        } else {
          interimTranscript += chunk;
        }
      }
      const cleanInterim = devanagariToHinglish(interimTranscript.trim());
      if (cleanInterim) {
        if (expectingPhoneInput() && phoneSpeechBuffer) {
          const preview = `${phoneSpeechBuffer} ${cleanInterim}`.trim();
          const cnt = countSpokenDigits(preview);
          interimCaption = `Heard digits: "${preview}" (${Math.min(10, cnt)}/10)`;
        } else {
          interimCaption = `Heard: "${cleanInterim}"`;
        }
        setStatusUI();
        if (isSpeaking && bargeinToggle.checked && cleanInterim.length >= 2) {
          console.log("[Mic/STT] Barge-in detected; stopping AI speech");
          stopSpeaking();
        }
      }
      const cleanFinal = devanagariToHinglish(finalTranscript.trim());
      if (cleanFinal) {
        if (expectingPhoneInput() && (countSpokenDigits(cleanFinal) > 0 || phoneSpeechBuffer)) {
          phoneSpeechBuffer = `${phoneSpeechBuffer} ${cleanFinal}`.trim();
          const totalDigits = countSpokenDigits(phoneSpeechBuffer);
          interimCaption = `Heard digits: "${phoneSpeechBuffer}" (${Math.min(10, totalDigits)}/10)`;
          setStatusUI();
          if (phoneFlushTimer) clearTimeout(phoneFlushTimer);
          const flushDelay = totalDigits >= 10 ? 350 : 2100;
          phoneFlushTimer = setTimeout(() => {
            phoneFlushTimer = null;
            const payload = phoneSpeechBuffer.trim();
            clearPhoneBuffer();
            if (stableResetTimer) clearTimeout(stableResetTimer);
            interimCaption = "";
            if (isSpeaking) stopSpeaking();
            detachRecognition(true);
            if (payload) sendMessage(payload);
          }, flushDelay);
        } else {
          clearPhoneBuffer();
          turnBuffer = `${turnBuffer} ${cleanFinal}`.trim();
          if (turnFlushTimer) clearTimeout(turnFlushTimer);
          turnFlushTimer = setTimeout(() => {
            turnFlushTimer = null;
            const payload = turnBuffer.trim();
            turnBuffer = "";
            if (stableResetTimer) clearTimeout(stableResetTimer);
            interimCaption = "";
            if (isSpeaking) stopSpeaking();
            detachRecognition(true);
            if (payload) sendMessage(payload);
          }, 650);
        }
      }
    };

    rec.onerror = (ev) => {
      if (recognition !== rec) return;
      if (stableResetTimer) {
        clearTimeout(stableResetTimer);
        stableResetTimer = null;
      }
      if (recognitionStartWatchdog) {
        clearTimeout(recognitionStartWatchdog);
        recognitionStartWatchdog = null;
      }
      recognitionActive = false;
      interimCaption = "";

      const err = ev && ev.error ? ev.error : "unknown";
      console.warn("[Mic/STT] Recognition error:", err);
      if (err === "not-allowed" || err === "service-not-allowed") {
        micEnabled = false;
        toggleMicBtn.textContent = "Enable Mic";
        micNotice = "Microphone permission blocked — please allow mic or type below";
        detachRecognition();
        setStatusUI();
        return;
      }

      if (err === "language-not-supported" && !recognitionLangOverride) {
        recognitionErrorCount++;
        if (recognitionErrorCount >= 2) {
          recognitionLangOverride = "en-IN";
        }
      } else if (err === "no-speech") {
        // Normal silence timeout; restart cleanly without escalating errors
        recognitionErrorCount = 0;
      } else {
        recognitionErrorCount++;
        if (err === "audio-capture") {
          micNotice = "Reclaiming microphone for speech input...";
        } else if (err === "network") {
          micNotice = "Speech service connection interrupted — retrying...";
        } else if (err === "aborted") {
          micNotice = "Voice listener interrupted — restarting...";
        }
        setStatusUI();
      }

      // Fallback in case the browser omits onend after an error
      if (recognitionErrorFallbackTimer) {
        clearTimeout(recognitionErrorFallbackTimer);
      }
      recognitionErrorFallbackTimer = setTimeout(() => {
        recognitionErrorFallbackTimer = null;
        if (recognition === rec) {
          recognition = null;
          recognitionActive = false;
          try { rec.abort(); } catch (_) {}
          const backoff = err === "no-speech" ? 250 : Math.min(2500, 350 * Math.min(recognitionErrorCount, 7));
          scheduleRecognitionRestart(backoff);
        }
      }, 450);
    };

    rec.onend = () => {
      if (recognition !== rec) return;
      console.log("[Mic/STT] Recognition ended (canRecognizeNow=" + canRecognizeNow() + ")");
      if (stableResetTimer) {
        clearTimeout(stableResetTimer);
        stableResetTimer = null;
      }
      if (recognitionStartWatchdog) {
        clearTimeout(recognitionStartWatchdog);
        recognitionStartWatchdog = null;
      }
      if (recognitionErrorFallbackTimer) {
        clearTimeout(recognitionErrorFallbackTimer);
        recognitionErrorFallbackTimer = null;
      }
      recognition = null;
      recognitionActive = false;
      interimCaption = "";
      speechActivityTarget = 0;
      setStatusUI();

      if (canRecognizeNow()) {
        const delay = recognitionErrorCount > 0 ? Math.min(2500, 350 * Math.min(recognitionErrorCount, 7)) : 250;
        scheduleRecognitionRestart(delay);
      }
    };

    try {
      rec.start();
    } catch (e) {
      console.warn("[Mic/STT] rec.start() threw:", e && e.message ? e.message : e);
      if (recognitionStartWatchdog) {
        clearTimeout(recognitionStartWatchdog);
        recognitionStartWatchdog = null;
      }
      recognition = null;
      recognitionActive = false;
      scheduleRecognitionRestart(450);
    }
  }

  function enableMicrophone() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      alert("Browser Speech Recognition requires Chrome or Edge. You can still type messages below.");
      return;
    }
    micEnabled = true;
    recognitionErrorCount = 0;
    micNotice = "";
    toggleMicBtn.textContent = "Mute Mic";
    setStatusUI();
    if (canRecognizeNow()) {
      startRecognition();
    }
  }

  function disableMicrophone() {
    micEnabled = false;
    recognitionErrorCount = 0;
    micNotice = "";
    interimCaption = "";
    clearPhoneBuffer();
    toggleMicBtn.textContent = "Enable Mic";
    detachRecognition();
    setStatusUI();
  }

  function renderCall(call, speakNewMessages = false) {
    const prevCount = renderedMessageCount;
    const prevStatus = currentCall ? currentCall.status : null;
    currentCall = call;

    callIdLabel.textContent = `${call.id} • Started ${call.started_at.replace("T", " ")}`;

    // Escalation / staff banner
    if (call.status === "STAFF_REQUIRED") {
      escalationBanner.className = "chat-banner urgent show";
      escalationBannerText.textContent = `STAFF REQUIRED (${call.urgency}): ${call.escalation_reason || "Handoff requested"} — Waiting for Supervisor Desk takeover.`;
    } else if (call.status === "STAFF_CONNECTED") {
      escalationBanner.className = "chat-banner staff show";
      escalationBannerText.textContent = `Connected to ${call.assigned_staff || "Front-Desk Staff"} — Staff is replying live.`;
    } else {
      escalationBanner.className = "chat-banner";
    }

    // Messages
    const msgs = call.messages || [];
    if (msgs.length !== prevCount || prevStatus !== call.status) {
      chatMessages.innerHTML = "";
      msgs.forEach((m) => {
        const row = document.createElement("div");
        row.className = `msg-row ${m.sender}`;

        if (m.sender !== "system") {
          const meta = document.createElement("div");
          meta.className = "msg-meta";
          const who =
            m.sender === "patient"
              ? "Patient"
              : m.sender === "staff"
              ? (m.meta && m.meta.staff_name ? m.meta.staff_name : "Front-Desk Staff")
              : "AI Receptionist";
          const time = (m.created_at || "").slice(11, 19);
          meta.textContent = `${who} · ${time}`;
          row.appendChild(meta);
        }

        const bubble = document.createElement("div");
        bubble.className = "msg-bubble";
        bubble.textContent = m.text;
        row.appendChild(bubble);
        chatMessages.appendChild(row);
      });
      chatMessages.scrollTop = chatMessages.scrollHeight;

      if (speakNewMessages) {
        const unspoken = msgs.filter(
          (m) => (m.sender === "ai" || m.sender === "staff") && Number(m.id || 0) > lastSpokenMsgId
        );
        if (unspoken.length > 0) {
          const latest = unspoken[unspoken.length - 1];
          lastSpokenMsgId = Number(latest.id || lastSpokenMsgId);
          speakText(latest.text);
        }
      } else if (msgs.length > 0) {
        lastSpokenMsgId = Math.max(lastSpokenMsgId, ...msgs.map((m) => Number(m.id || 0)));
      }
      renderedMessageCount = msgs.length;
    }

    // Patient context & journey
    const p = call.patient;
    const currentState = p ? p.journey_state : call.status === "STAFF_REQUIRED" ? "STAFF_REQUIRED" : "NEW_PATIENT";

    if (p) {
      patientCodeTag.textContent = p.patient_code;
      patientCodeTag.className = "tag REGISTERED";
      patientSummary.innerHTML = `
        <h4>${escapeHtml(p.full_name)}</h4>
        <div class="meta-line">Phone: ${escapeHtml(p.phone)}${p.dob && p.dob !== "N/A" ? ` • DOB: ${escapeHtml(p.dob)}` : ""}</div>
        <div class="meta-line">Current State: <strong>${escapeHtml(p.journey_state)}</strong></div>
      `;
    } else {
      patientCodeTag.textContent = "NEW_PATIENT";
      patientCodeTag.className = "tag";
      patientSummary.innerHTML = `
        <h4>New / Unidentified Caller</h4>
        <div class="meta-line">Say "new patient" to register, or share phone 9000000001 to load Priya Nair's record.</div>
      `;
    }

    // Render 7 Journey States
    const reachedStates = new Set((call.journey_events || []).map((e) => e.to_state));
    reachedStates.add(currentState);
    if (currentState === "PREPARATION_SENT") {
      ["NEW_PATIENT", "REGISTERED", "INTAKE_COMPLETED", "APPOINTMENT_BOOKED"].forEach((s) => reachedStates.add(s));
    }

    journeyStateList.innerHTML = "";
    JOURNEY_STATES.forEach((st) => {
      const div = document.createElement("div");
      div.className = "state-step";
      if (st === "STAFF_REQUIRED") div.classList.add("urgent");
      if (st === currentState) {
        div.classList.add("current");
      } else if (reachedStates.has(st)) {
        div.classList.add("reached");
      }
      div.innerHTML = `<span>${stateLabels[st]}</span><span>${st === currentState ? "ACTIVE" : reachedStates.has(st) ? "✓" : ""}</span>`;
      journeyStateList.appendChild(div);
    });

    // Active appointment card
    const activeApt = (call.appointments || []).find((a) => a.status === "BOOKED" || a.status === "RESCHEDULED");
    if (activeApt) {
      activeAppointmentBox.classList.remove("hidden");
      activeAppointmentBox.innerHTML = `
        <strong>Upcoming Appointment (${escapeHtml(activeApt.booking_ref)})</strong><br/>
        ${escapeHtml(activeApt.doctor_name)} (${escapeHtml(activeApt.department)})<br/>
        <strong>${escapeHtml(activeApt.slot_date)} at ${escapeHtml(activeApt.slot_time)}</strong><br/>
        <span class="meta-line">${escapeHtml(activeApt.floor_wing)} • Status: ${escapeHtml(activeApt.status)}</span>
      `;
    } else {
      activeAppointmentBox.classList.add("hidden");
      activeAppointmentBox.innerHTML = "";
    }

    // Notifications & OTP-Gated Reports Panel
    if (reportsPanel) {
      const notifs = call.notifications || [];
      const reports = call.reports || [];
      const sig = JSON.stringify({
        pid: p ? p.id : null,
        nCount: notifs.length,
        nTop: notifs[0] ? notifs[0].id : null,
        verified: !!call.reports_otp_verified,
        otp: call.active_demo_otp || null,
        rCount: reports.length,
        cCount: call.completed_reports_count || 0,
      });

      if (sig !== lastReportsSignature) {
        lastReportsSignature = sig;
        if (!p) {
          reportsPanel.innerHTML = `<div class="meta-line">Identify yourself (phone or Patient ID) to receive report notifications and view reports.</div>`;
        } else {
          let html = "";
          if (notifs.length > 0) {
            html += `<div style="margin-bottom:8px;">`;
            notifs.slice(0, 3).forEach((n) => {
              html += `
                <div style="padding:6px 8px; border-radius:8px; background:#eff6ff; border:1px solid #bfdbfe; margin-bottom:6px; font-size:12px;">
                  <strong>${escapeHtml(n.title)}</strong><br/>
                  <span class="meta-line">${escapeHtml(n.message)}</span>
                </div>
              `;
            });
            html += `</div>`;
          } else {
            html += `<div class="meta-line" style="margin-bottom:8px;">No report notifications yet.</div>`;
          }

          if (call.reports_otp_verified) {
            html += `<div style="margin-bottom:6px;"><span class="tag ACTIVE">OTP Verified ✓</span></div>`;
            if (reports.length === 0) {
              html += `<div class="meta-line">No completed reports available yet.</div>`;
            } else {
              reports.forEach((r) => {
                const fileBadge = r.file_name
                  ? `<div style="margin-top:4px;"><a class="btn btn-sm" href="/api/patients/${p.id}/reports/${r.id}/download?call_id=${encodeURIComponent(call.id)}" download="${escapeHtml(r.file_name)}">Download ${escapeHtml(r.file_name)}</a></div>`
                  : "";
                html += `
                  <div style="padding:8px; border-radius:8px; background:#f0fdf4; border:1px solid #bbf7d0; margin-top:6px; font-size:12px;">
                    <strong>${escapeHtml(r.report_code)} — ${escapeHtml(r.title)}</strong> (${escapeHtml(r.department)})<br/>
                    <span>${escapeHtml(r.summary)}</span>
                    ${fileBadge}
                  </div>
                `;
              });
            }
          } else {
            const cCount = call.completed_reports_count || 0;
            html += `<div class="meta-line" style="margin-bottom:8px;">Completed reports available: <strong>${cCount}</strong> (locked until OTP verification).</div>`;
            if (call.active_demo_otp) {
              html += `
                <div style="padding:8px; border-radius:8px; background:#fffbeb; border:1px solid #fde68a; margin-bottom:8px; font-size:12px;">
                  <strong>Demo OTP (same screen):</strong> <span style="font-size:15px; font-weight:800; letter-spacing:0.08em;">${escapeHtml(call.active_demo_otp)}</span>
                </div>
                <form id="otp-verify-form" style="display:flex; gap:6px; align-items:center;">
                  <input id="otp-code-input" type="text" inputmode="numeric" maxlength="6" placeholder="Enter 6-digit OTP" style="flex:1; padding:6px 8px; border:1px solid var(--border); border-radius:8px; font-size:12px;" />
                  <button class="btn btn-primary btn-sm" type="submit">Verify</button>
                </form>
                <div id="otp-error-msg" class="meta-line" style="color:var(--danger); margin-top:4px;"></div>
              `;
            } else {
              html += `<button id="request-otp-btn" class="btn btn-primary btn-sm" type="button">Request OTP to Check Reports</button>`;
            }
          }

          reportsPanel.innerHTML = html;

          const reqOtpBtn = document.getElementById("request-otp-btn");
          if (reqOtpBtn) {
            reqOtpBtn.addEventListener("click", async () => {
              const res = await fetch(`/api/patients/${p.id}/otp/request`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ call_id: call.id }),
              });
              const data = await res.json();
              if (data.call) renderCall(data.call, false);
            });
          }

          const otpForm = document.getElementById("otp-verify-form");
          if (otpForm) {
            otpForm.addEventListener("submit", async (e) => {
              e.preventDefault();
              const input = document.getElementById("otp-code-input");
              const errEl = document.getElementById("otp-error-msg");
              const otp = input ? input.value.trim() : "";
              const res = await fetch(`/api/patients/${p.id}/otp/verify`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ call_id: call.id, otp }),
              });
              const data = await res.json();
              if (!res.ok) {
                if (errEl) errEl.textContent = data.error || "Invalid OTP";
                return;
              }
              if (data.call) renderCall(data.call, false);
            });
          }
        }
      }
    }

    // Timeline
    const events = call.journey_events || [];
    if (events.length === 0) {
      journeyTimeline.innerHTML = `<div class="meta-line">State transitions will appear here automatically.</div>`;
    } else {
      journeyTimeline.innerHTML = "";
      events.slice().reverse().forEach((ev) => {
        const item = document.createElement("div");
        item.className = "timeline-item";
        item.innerHTML = `
          <strong>${escapeHtml(ev.to_state)}</strong> — ${escapeHtml(ev.summary)}
          <time>${escapeHtml((ev.created_at || "").replace("T", " "))} (${escapeHtml(ev.actor)})</time>
        `;
        journeyTimeline.appendChild(item);
      });
    }

    const ended = call.status === "ENDED";
    chatInput.disabled = ended;
    sendBtn.disabled = ended;
    askStaffBtn.disabled = ended || call.status === "STAFF_REQUIRED" || call.status === "STAFF_CONNECTED";
    endCallBtn.disabled = ended;

    setStatusUI();
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function startNewCall(patientPhone = null, initialUserMessage = null) {
    stopSpeaking();
    detachRecognition();
    renderedMessageCount = 0;
    lastSpokenMsgId = 0;
    isProcessing = true;
    setStatusUI();
    try {
      const res = await fetch("/api/calls", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          language: langSelect.value,
          patient_phone: patientPhone,
        }),
      });
      if (!res.ok) return;
      const data = await res.json();
      if (data.call) {
        renderCall(data.call, !initialUserMessage);
      }
    } finally {
      isProcessing = false;
      setStatusUI();
    }
    if (initialUserMessage) {
      await sendMessage(initialUserMessage);
    } else {
      ensureRecognitionState(250);
    }
  }

  async function sendMessage(text) {
    if (!currentCall || !text.trim() || currentCall.status === "ENDED" || isProcessing) return;
    detachRecognition(true);
    isProcessing = true;
    setStatusUI();
    chatInput.value = "";
    try {
      const res = await fetch(`/api/calls/${currentCall.id}/message`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, language: langSelect.value }),
      });
      if (!res.ok) return;
      const data = await res.json();
      if (data.call) {
        renderCall(data.call, true);
      }
    } catch (_) {
      // Network hiccup: restore listening state cleanly in finally
    } finally {
      isProcessing = false;
      setStatusUI();
      ensureRecognitionState(250);
    }
  }

  async function pollUpdates() {
    if (pollInFlight) return;
    pollInFlight = true;
    try {
      const polledCallId = currentCall ? currentCall.id : null;
      if (polledCallId && !isProcessing) {
        const res = await fetch(`/api/calls/${polledCallId}`);
        if (res.ok && !isProcessing && currentCall && currentCall.id === polledCallId) {
          const data = await res.json();
          if (data.call && !isProcessing && currentCall && currentCall.id === polledCallId) {
            renderCall(data.call, true);
          }
        }
      }
      const dashRes = await fetch("/api/dashboard");
      if (dashRes.ok) {
        const dash = await dashRes.json();
        const pending = dash.metrics.escalations_pending || 0;
        if (pending > 0) {
          navEscalationBadge.textContent = String(pending);
          navEscalationBadge.classList.remove("hidden");
        } else {
          navEscalationBadge.classList.add("hidden");
        }
      }
    } catch (_) {}
    finally {
      pollInFlight = false;
    }
  }

  // Event listeners
  chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = chatInput.value.trim();
    if (val) sendMessage(val);
  });

  document.querySelectorAll(".chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const msg = btn.getAttribute("data-text");
      if (msg) sendMessage(msg);
    });
  });

  toggleMicBtn.addEventListener("click", () => {
    if (micEnabled) disableMicrophone();
    else enableMicrophone();
  });

  micOrbBtn.addEventListener("click", () => {
    if (isSpeaking) stopSpeaking();
    else if (micEnabled) disableMicrophone();
    else enableMicrophone();
  });

  interruptBtn.addEventListener("click", stopSpeaking);

  ttsToggle.addEventListener("change", () => {
    if (!ttsToggle.checked && isSpeaking) {
      stopSpeaking();
    }
  });

  bargeinToggle.addEventListener("change", () => {
    if (isSpeaking) {
      ensureRecognitionState(150);
    }
  });

  langSelect.addEventListener("change", async () => {
    recognitionLangOverride = null;
    if (currentCall && currentCall.id && currentCall.status !== "ENDED") {
      try {
        const res = await fetch(`/api/calls/${currentCall.id}/language`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ language: langSelect.value }),
        });
        if (res.ok) {
          const data = await res.json();
          if (data.call) currentCall = data.call;
        }
      } catch (_) {}
    }
    if (micEnabled && recognitionActive) {
      detachRecognition(true);
      ensureRecognitionState(200);
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      ensureRecognitionState(250);
    }
  });

  newCallBtn.addEventListener("click", () => startNewCall());

  endCallBtn.addEventListener("click", async () => {
    if (!currentCall) return;
    stopSpeaking();
    disableMicrophone();
    const res = await fetch(`/api/calls/${currentCall.id}/end`, { method: "POST" });
    const data = await res.json();
    if (data.call) renderCall(data.call, false);
  });

  askStaffBtn.addEventListener("click", async () => {
    if (!currentCall) return;
    const res = await fetch(`/api/calls/${currentCall.id}/request-staff`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: "Patient clicked Request Staff button" }),
    });
    const data = await res.json();
    if (data.call) renderCall(data.call, true);
  });

  // 3 Predefined Demo Journey buttons
  document.getElementById("demo-j1-btn").addEventListener("click", () => {
    startNewCall(null, "Hi, I am a new patient. My name is Aarav Sharma, phone 9876543210, and I want to book Cardiology.");
  });

  document.getElementById("demo-j2-btn").addEventListener("click", () => {
    startNewCall(null, "Hi, I'm Priya Nair, phone 9000000001. Where is Cardiology located, and can I reschedule my appointment?");
  });

  document.getElementById("demo-j3-btn").addEventListener("click", () => {
    startNewCall("9000000002", "I am having severe chest pain and difficulty breathing right now.");
  });

  // Init
  if ("speechSynthesis" in window) {
    window.speechSynthesis.getVoices();
    if ("onvoiceschanged" in window.speechSynthesis) {
      window.speechSynthesis.onvoiceschanged = () => window.speechSynthesis.getVoices();
    }
  }
  startNewCall();
  pollTimer = setInterval(pollUpdates, 1300);
})();
