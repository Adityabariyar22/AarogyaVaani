(() => {
  let snapshot = null;
  let selectedCallId = null;
  let activeTab = "calls";
  let patientFilter = "";

  const kpiActive = document.getElementById("kpi-active-calls");
  const kpiEscalations = document.getElementById("kpi-escalations");
  const kpiPatients = document.getElementById("kpi-patients");
  const kpiAppointments = document.getElementById("kpi-appointments");
  const deskEscalationBadge = document.getElementById("desk-escalation-badge");
  const journeyBreakdown = document.getElementById("journey-breakdown");

  const callQueueList = document.getElementById("call-queue-list");
  const selectedCallTitle = document.getElementById("selected-call-title");
  const selectedCallMeta = document.getElementById("selected-call-meta");
  const selectedCallFlags = document.getElementById("selected-call-flags");
  const deskTranscript = document.getElementById("desk-transcript");
  const takeoverBtn = document.getElementById("takeover-btn");
  const resolveFollowupBtn = document.getElementById("resolve-followup-btn");
  const resolveAiBtn = document.getElementById("resolve-ai-btn");
  const deskEndCallBtn = document.getElementById("desk-end-call-btn");
  const staffReplyForm = document.getElementById("staff-reply-form");
  const staffReplyInput = document.getElementById("staff-reply-input");
  const staffSendBtn = document.getElementById("staff-send-btn");

  const patientsTableBody = document.getElementById("patients-table-body");
  const patientSearchInput = document.getElementById("patient-search-input");
  const appointmentsTableBody = document.getElementById("appointments-table-body");
  const doctorsGrid = document.getElementById("doctors-grid");
  const kbArticlesList = document.getElementById("kb-articles-list");
  const reportsTableBody = document.getElementById("reports-table-body");
  const createReportForm = document.getElementById("create-report-form");
  const reportPatientSelect = document.getElementById("report-patient-select");
  const reportDeptSelect = document.getElementById("report-dept-select");
  const reportTitleInput = document.getElementById("report-title-input");
  const reportSummaryInput = document.getElementById("report-summary-input");
  const patientNotifyModal = document.getElementById("patient-notify-modal");
  const notifyModalTitle = document.getElementById("notify-modal-title");
  const notifyModalSub = document.getElementById("notify-modal-sub");
  const closeNotifyModalBtn = document.getElementById("close-notify-modal-btn");
  const notifyOptTextBtn = document.getElementById("notify-opt-text-btn");
  const notifyOptReportBtn = document.getElementById("notify-opt-report-btn");
  const patientTextNotifyForm = document.getElementById("patient-text-notify-form");
  const patientTextNotifyInput = document.getElementById("patient-text-notify-input");
  const patientReportNotifyForm = document.getElementById("patient-report-notify-form");
  const patientReportFileInput = document.getElementById("patient-report-file-input");
  const notifyModalStatus = document.getElementById("notify-modal-status");
  let notifyTargetPatientId = null;

  function esc(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderMetrics(metrics) {
    kpiActive.textContent = String(metrics.active_calls || 0);
    kpiEscalations.textContent = String(metrics.escalations_pending || 0);
    kpiPatients.textContent = String(metrics.registered_patients || 0);
    kpiAppointments.textContent = String(metrics.booked_appointments || 0);

    if (metrics.escalations_pending > 0) {
      deskEscalationBadge.textContent = String(metrics.escalations_pending);
      deskEscalationBadge.classList.remove("hidden");
    } else {
      deskEscalationBadge.classList.add("hidden");
    }

    journeyBreakdown.innerHTML = "";
    const counts = metrics.journey_state_counts || {};
    Object.entries(counts).forEach(([state, count]) => {
      const span = document.createElement("span");
      span.className = `tag ${state}`;
      span.textContent = `${state}: ${count}`;
      journeyBreakdown.appendChild(span);
    });
  }

  function renderCallQueue(calls) {
    if (!calls.length) {
      callQueueList.innerHTML = `<div class="meta-line">No calls yet. Open Patient Reception to start a call.</div>`;
      return;
    }

    // Auto-select highest priority call if none selected
    if (!selectedCallId || !calls.some((c) => c.id === selectedCallId)) {
      selectedCallId = calls[0].id;
    }

    callQueueList.innerHTML = "";
    calls.forEach((c) => {
      const div = document.createElement("div");
      div.className = "call-item";
      if (c.id === selectedCallId) div.classList.add("selected");
      if (c.urgency === "CRITICAL" || c.status === "STAFF_REQUIRED") div.classList.add("critical");

      const who = c.patient_name ? `${c.patient_name} (${c.patient_code})` : "Unidentified Caller";
      const preview = c.last_message ? c.last_message.text.slice(0, 72) : "No messages yet";
      div.innerHTML = `
        <div style="display:flex; justify-content:space-between; align-items:center; gap:6px; margin-bottom:4px;">
          <strong style="font-size:13px;">${esc(who)}</strong>
          <span class="tag ${esc(c.status)}">${esc(c.status)}</span>
        </div>
        <div style="display:flex; gap:6px; align-items:center; margin-bottom:4px;">
          <span class="meta-line">${esc(c.id)}</span>
          ${c.urgency !== "NORMAL" ? `<span class="tag ${esc(c.urgency)}">${esc(c.urgency)}</span>` : ""}
          ${c.journey_state ? `<span class="tag ${esc(c.journey_state)}">${esc(c.journey_state)}</span>` : ""}
        </div>
        <div class="meta-line">${esc(preview)}</div>
      `;
      div.addEventListener("click", () => {
        selectedCallId = c.id;
        renderCallQueue(calls);
        loadSelectedCall();
      });
      callQueueList.appendChild(div);
    });
  }

  async function loadSelectedCall() {
    if (!selectedCallId) return;
    const res = await fetch(`/api/calls/${selectedCallId}`);
    if (!res.ok) return;
    const data = await res.json();
    const call = data.call;
    if (!call) return;

    const who = call.patient ? `${call.patient.full_name} (${call.patient.patient_code} • ${call.patient.phone})` : "Unidentified Caller";
    selectedCallTitle.textContent = `${call.id} — ${who}`;
    selectedCallMeta.textContent = `Status: ${call.status} • Urgency: ${call.urgency} • Flow: ${call.active_flow}`;

    selectedCallFlags.innerHTML = "";
    if (call.escalation_reason) {
      const r = document.createElement("span");
      r.className = "tag CRITICAL";
      r.textContent = `Reason: ${call.escalation_reason}`;
      selectedCallFlags.appendChild(r);
    }
    (call.detected_flags || []).forEach((f) => {
      const tag = document.createElement("span");
      tag.className = "tag URGENT";
      tag.textContent = f;
      selectedCallFlags.appendChild(tag);
    });

    deskTranscript.innerHTML = "";
    (call.messages || []).forEach((m) => {
      const row = document.createElement("div");
      row.className = `msg-row ${m.sender}`;
      if (m.sender !== "system") {
        const meta = document.createElement("div");
        meta.className = "msg-meta";
        const label =
          m.sender === "patient"
            ? "Patient"
            : m.sender === "staff"
            ? (m.meta && m.meta.staff_name ? m.meta.staff_name : "Front-Desk Staff")
            : "AI Receptionist";
        meta.textContent = `${label} · ${(m.created_at || "").slice(11, 19)}`;
        row.appendChild(meta);
      }
      const bubble = document.createElement("div");
      bubble.className = "msg-bubble";
      bubble.textContent = m.text;
      row.appendChild(bubble);
      deskTranscript.appendChild(row);
    });
    deskTranscript.scrollTop = deskTranscript.scrollHeight;

    const isEnded = call.status === "ENDED";
    takeoverBtn.disabled = isEnded || call.status === "STAFF_CONNECTED";
    resolveFollowupBtn.disabled = isEnded || !call.patient_id;
    resolveAiBtn.disabled = isEnded || call.status === "ACTIVE";
    deskEndCallBtn.disabled = isEnded;
    staffReplyInput.disabled = isEnded;
    staffSendBtn.disabled = isEnded;
  }

  function renderPatients(patients) {
    const q = patientFilter.trim().toLowerCase();
    const filtered = patients.filter((p) => {
      if (!q) return true;
      return (
        p.full_name.toLowerCase().includes(q) ||
        p.phone.includes(q) ||
        p.patient_code.toLowerCase().includes(q)
      );
    });

    patientsTableBody.innerHTML = "";
    filtered.forEach((p) => {
      const tr = document.createElement("tr");
      const apt = (p.appointments || []).find((a) => a.status === "BOOKED" || a.status === "RESCHEDULED") || (p.appointments || [])[0];
      const aptText = apt
        ? `${apt.booking_ref}: ${apt.doctor_name} (${apt.slot_date} ${apt.slot_time}) [${apt.status}]`
        : "None";
      const ev = (p.recent_events || [])[0];
      const evText = ev ? `${ev.to_state}: ${ev.summary}` : "—";

      tr.innerHTML = `
        <td><strong>${esc(p.patient_code)}</strong></td>
        <td>
          <strong>${esc(p.full_name)}</strong><br/>
          <span class="meta-line">${esc(p.phone)}${p.dob && p.dob !== "N/A" ? ` • DOB ${esc(p.dob)}` : ""}</span>
        </td>
        <td><span class="tag ${esc(p.journey_state)}">${esc(p.journey_state)}</span></td>
        <td>${esc(aptText)}</td>
        <td class="meta-line">${esc(evText)}</td>
        <td>
          <button class="btn btn-primary btn-sm patient-notify-btn" data-id="${p.id}" data-name="${esc(p.full_name)}" data-code="${esc(p.patient_code)}" data-phone="${esc(p.phone)}" type="button">
            Notify
          </button>
        </td>
      `;
      patientsTableBody.appendChild(tr);
    });

    document.querySelectorAll(".patient-notify-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        openPatientNotifyModal({
          id: Number(btn.getAttribute("data-id")),
          name: btn.getAttribute("data-name"),
          code: btn.getAttribute("data-code"),
          phone: btn.getAttribute("data-phone"),
        });
      });
    });
  }

  function setNotifyMode(mode) {
    if (!patientTextNotifyForm || !patientReportNotifyForm) return;
    if (mode === "text") {
      patientTextNotifyForm.classList.remove("hidden");
      patientReportNotifyForm.classList.add("hidden");
      notifyOptTextBtn.classList.add("btn-primary");
      notifyOptReportBtn.classList.remove("btn-primary");
    } else {
      patientTextNotifyForm.classList.add("hidden");
      patientReportNotifyForm.classList.remove("hidden");
      notifyOptTextBtn.classList.remove("btn-primary");
      notifyOptReportBtn.classList.add("btn-primary");
    }
    notifyModalStatus.textContent = "";
  }

  function openPatientNotifyModal(patient) {
    if (!patientNotifyModal) return;
    notifyTargetPatientId = patient.id;
    notifyModalTitle.textContent = `Notify ${patient.name}`;
    notifyModalSub.textContent = `${patient.code} • ${patient.phone}`;
    patientTextNotifyInput.value = "";
    patientReportFileInput.value = "";
    notifyModalStatus.textContent = "";
    setNotifyMode("text");
    patientNotifyModal.style.display = "flex";
  }

  function closePatientNotifyModal() {
    if (!patientNotifyModal) return;
    notifyTargetPatientId = null;
    patientNotifyModal.style.display = "none";
  }

  function renderAppointments(appointments, doctors) {
    doctorsGrid.innerHTML = "";
    doctors.forEach((d) => {
      const card = document.createElement("div");
      card.className = "patient-summary";
      card.style.marginBottom = "0";
      card.innerHTML = `
        <h4>${esc(d.name)}</h4>
        <div class="meta-line"><strong>${esc(d.department)}</strong> • ${esc(d.floor_wing)}</div>
        <div class="meta-line">${esc(d.available_days)} (${esc(d.hours)}) • Rs. ${esc(d.consultation_fee)}</div>
        <div style="margin-top:6px;"><span class="tag ACTIVE">${d.available_slots_count} Open Slots</span></div>
      `;
      doctorsGrid.appendChild(card);
    });

    appointmentsTableBody.innerHTML = "";
    appointments.forEach((a) => {
      const tr = document.createElement("tr");
      const canAct = a.status === "BOOKED" || a.status === "RESCHEDULED";
      tr.innerHTML = `
        <td><strong>${esc(a.booking_ref)}</strong></td>
        <td>${esc(a.patient_name)}<br/><span class="meta-line">${esc(a.patient_code)} • ${esc(a.patient_phone)}</span></td>
        <td>${esc(a.doctor_name)}<br/><span class="meta-line">${esc(a.department)}</span></td>
        <td>${esc(a.slot_date)}<br/><span class="meta-line">${esc(a.slot_time)}</span></td>
        <td><span class="tag ${esc(a.status)}">${esc(a.status)}</span></td>
        <td>
          ${canAct ? `
            <button class="btn btn-sm complete-apt-btn" data-id="${a.id}">Complete Visit</button>
            <button class="btn btn-sm delay-apt-btn" data-id="${a.id}" data-ref="${esc(a.booking_ref)}">Delay</button>
            <button class="btn btn-sm btn-danger-outline cancel-apt-btn" data-id="${a.id}">Cancel</button>
          ` : `<span class="meta-line">—</span>`}
        </td>
      `;
      appointmentsTableBody.appendChild(tr);
    });

    document.querySelectorAll(".complete-apt-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-id");
        await fetch(`/api/appointments/${id}/complete`, { method: "POST" });
        refreshDashboard();
      });
    });

    document.querySelectorAll(".cancel-apt-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-id");
        await fetch(`/api/appointments/${id}/cancel`, { method: "POST" });
        refreshDashboard();
      });
    });

    document.querySelectorAll(".delay-apt-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-id");
        const ref = btn.getAttribute("data-ref") || "this appointment";
        const delayText = window.prompt(`Enter expected delay for ${ref} (e.g., "30 minutes" or "1 hour"):`);
        if (!delayText || !delayText.trim()) return;
        const res = await fetch(`/api/appointments/${id}/delay`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ delay_text: delayText.trim() }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          alert(err.error || "Failed to send delay notification.");
          return;
        }
        refreshDashboard();
      });
    });
  }

  async function loadKbArticles() {
    const res = await fetch("/api/kb");
    if (!res.ok) return;
    const data = await res.json();
    kbArticlesList.innerHTML = "";
    (data.articles || []).forEach((art) => {
      const box = document.createElement("div");
      box.className = "patient-summary";
      box.style.marginBottom = "0";
      box.innerHTML = `
        <span class="tag ACTIVE" style="margin-bottom:6px;">${esc(art.category)}</span>
        <h4>${esc(art.title)}</h4>
        <p style="font-size:13px; margin:6px 0 8px;">${esc(art.answer_en)}</p>
        <div class="meta-line"><strong>Hinglish:</strong> ${esc(art.answer_hinglish)}</div>
      `;
      kbArticlesList.appendChild(box);
    });
  }

  function renderReports(reports, patients) {
    if (!reportsTableBody || !reportPatientSelect) return;

    const prevSelectedPatient = reportPatientSelect.value;
    reportPatientSelect.innerHTML = "";
    patients.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = String(p.id);
      opt.textContent = `${p.full_name} (${p.patient_code} • ${p.phone})`;
      reportPatientSelect.appendChild(opt);
    });
    if (prevSelectedPatient && patients.some((p) => String(p.id) === prevSelectedPatient)) {
      reportPatientSelect.value = prevSelectedPatient;
    }

    reportsTableBody.innerHTML = "";
    if (!reports.length) {
      reportsTableBody.innerHTML = `<tr><td colspan="6" class="meta-line">No lab reports yet.</td></tr>`;
      return;
    }

    reports.forEach((r) => {
      const tr = document.createElement("tr");
      const statusTag = r.status === "COMPLETED" ? "ACTIVE" : "PENDING";
      const notifLabel = r.notified ? `Notified (${(r.notified_at || "").slice(11, 19)})` : "Not Notified";
      tr.innerHTML = `
        <td><strong>${esc(r.report_code)}</strong></td>
        <td>${esc(r.patient_name)}<br/><span class="meta-line">${esc(r.patient_code)} • ${esc(r.patient_phone)}</span></td>
        <td><strong>${esc(r.title)}</strong><br/><span class="meta-line">${esc(r.department)}</span></td>
        <td class="meta-line">${esc(r.summary)}</td>
        <td>
          <span class="tag ${statusTag}">${esc(r.status)}</span><br/>
          <span class="meta-line">${esc(notifLabel)}</span>
        </td>
        <td>
          <button class="btn btn-sm ${r.notified ? "" : "btn-primary"} notify-report-btn" data-id="${r.id}">
            ${r.notified ? "Re-send Notification" : "Complete & Notify"}
          </button>
        </td>
      `;
      reportsTableBody.appendChild(tr);
    });

    document.querySelectorAll(".notify-report-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = btn.getAttribute("data-id");
        await fetch(`/api/reports/${id}/notify`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ staff_name: "Front-Desk Supervisor" }),
        });
        await refreshDashboard();
      });
    });
  }

  async function refreshDashboard() {
    try {
      const res = await fetch("/api/dashboard");
      if (!res.ok) return;
      snapshot = await res.json();
      renderMetrics(snapshot.metrics);
      renderCallQueue(snapshot.calls || []);
      renderPatients(snapshot.patients || []);
      renderAppointments(snapshot.appointments || [], snapshot.doctors || []);
      renderReports(snapshot.reports || [], snapshot.patients || []);
      await loadSelectedCall();
    } catch (_) {}
  }

  // Tab switching
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeTab = btn.getAttribute("data-tab");
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
      document.getElementById(`tab-${activeTab}`).classList.remove("hidden");
    });
  });

  patientSearchInput.addEventListener("input", () => {
    patientFilter = patientSearchInput.value;
    if (snapshot) renderPatients(snapshot.patients || []);
  });

  takeoverBtn.addEventListener("click", async () => {
    if (!selectedCallId) return;
    await fetch(`/api/calls/${selectedCallId}/takeover`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ staff_name: "Front-Desk Supervisor" }),
    });
    await refreshDashboard();
  });

  staffReplyForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = staffReplyInput.value.trim();
    if (!selectedCallId || !text) return;
    staffReplyInput.value = "";
    await fetch(`/api/calls/${selectedCallId}/staff-reply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, staff_name: "Front-Desk Supervisor" }),
    });
    await refreshDashboard();
  });

  resolveFollowupBtn.addEventListener("click", async () => {
    if (!selectedCallId) return;
    await fetch(`/api/calls/${selectedCallId}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        call_status: "ENDED",
        journey_state: "FOLLOW_UP_PENDING",
        note: "Escalation handled by supervisor; clinical follow-up scheduled",
      }),
    });
    await refreshDashboard();
  });

  resolveAiBtn.addEventListener("click", async () => {
    if (!selectedCallId) return;
    await fetch(`/api/calls/${selectedCallId}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        call_status: "ACTIVE",
        note: "Returned call back to AI receptionist",
      }),
    });
    await refreshDashboard();
  });

  deskEndCallBtn.addEventListener("click", async () => {
    if (!selectedCallId) return;
    await fetch(`/api/calls/${selectedCallId}/end`, { method: "POST" });
    await refreshDashboard();
  });

  document.getElementById("reset-demo-btn").addEventListener("click", async () => {
    if (!confirm("Reset the demo database back to the initial 3 seeded patients and fresh slots?")) return;
    await fetch("/api/demo/reset", { method: "POST" });
    selectedCallId = null;
    await refreshDashboard();
  });

  if (createReportForm) {
    createReportForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const patientId = Number(reportPatientSelect.value);
      const title = reportTitleInput.value.trim();
      const department = reportDeptSelect.value;
      const summary = reportSummaryInput.value.trim();
      if (!patientId || !title || !summary) return;
      await fetch("/api/reports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          patient_id: patientId,
          title,
          department,
          summary,
          notify: true,
          staff_name: "Front-Desk Supervisor",
        }),
      });
      reportTitleInput.value = "";
      reportSummaryInput.value = "";
      await refreshDashboard();
    });
  }

  if (closeNotifyModalBtn) {
    closeNotifyModalBtn.addEventListener("click", closePatientNotifyModal);
  }
  if (patientNotifyModal) {
    patientNotifyModal.addEventListener("click", (e) => {
      if (e.target === patientNotifyModal) closePatientNotifyModal();
    });
  }
  if (notifyOptTextBtn) {
    notifyOptTextBtn.addEventListener("click", () => setNotifyMode("text"));
  }
  if (notifyOptReportBtn) {
    notifyOptReportBtn.addEventListener("click", () => setNotifyMode("report"));
  }
  if (patientTextNotifyForm) {
    patientTextNotifyForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = patientTextNotifyInput.value.trim();
      if (!notifyTargetPatientId || !text) return;
      const res = await fetch(`/api/patients/${notifyTargetPatientId}/notify-text`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, staff_name: "Front-Desk Supervisor" }),
      });
      if (res.ok) {
        notifyModalStatus.style.color = "var(--primary)";
        notifyModalStatus.textContent = "Text notification sent to patient!";
        patientTextNotifyInput.value = "";
        await refreshDashboard();
      } else {
        notifyModalStatus.style.color = "var(--danger)";
        notifyModalStatus.textContent = "Failed to send notification.";
      }
    });
  }
  if (patientReportNotifyForm) {
    patientReportNotifyForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fileName = patientReportFileInput.value.trim();
      if (!notifyTargetPatientId || !fileName) return;
      const res = await fetch(`/api/patients/${notifyTargetPatientId}/notify-report`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_name: fileName, staff_name: "Front-Desk Supervisor" }),
      });
      if (res.ok) {
        notifyModalStatus.style.color = "var(--primary)";
        notifyModalStatus.textContent = `Report notification sent for "${fileName}"!`;
        patientReportFileInput.value = "";
        await refreshDashboard();
      } else {
        notifyModalStatus.style.color = "var(--danger)";
        notifyModalStatus.textContent = "Failed to send report notification.";
      }
    });
  }

  loadKbArticles();
  refreshDashboard();
  setInterval(refreshDashboard, 1800);
})();
