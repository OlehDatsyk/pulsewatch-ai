/* PulseWatch AI - Frontend Application Logic
   Vanilla JS, no build step, no frameworks. Talks to the REST API and
   the /ws/monitoring WebSocket, falling back to REST polling if the
   WebSocket cannot connect. Built by Oleh Datsyk. */

(() => {
  "use strict";

  // ---------------------------------------------------------------------
  // State & constants
  // ---------------------------------------------------------------------
  const API = "/api";
  const state = {
    services: [],
    currentServiceId: null,
    currentIncidentId: null,
    charts: {},
    ws: null,
    wsMode: "connecting", // connecting | live | reconnecting | polling
    pollTimer: null,
    liveFeedEvents: [],
  };

  const STATUS_LABELS = { online: "Online", degraded: "Degraded", offline: "Offline", unknown: "Unknown", paused: "Paused" };

  // ---------------------------------------------------------------------
  // Utilities
  // ---------------------------------------------------------------------
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (s) => (s == null ? "" : String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])));

  function fmtTime(iso) {
    if (!iso) return "-";
    const d = new Date(iso);
    return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  function fmtShortTime(iso) {
    if (!iso) return "-";
    return new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }
  function fmtMs(v) { return v == null ? "-" : `${Math.round(v)} ms`; }
  function fmtDuration(seconds) {
    if (seconds == null) return "-";
    if (seconds < 60) return `${Math.round(seconds)}s`;
    if (seconds < 3600) return `${(seconds / 60).toFixed(1)}m`;
    return `${(seconds / 3600).toFixed(1)}h`;
  }

  async function api(path, opts = {}) {
    const res = await fetch(API + path, {
      headers: opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : undefined,
      ...opts,
    });
    if (!res.ok) {
      let detail = res.statusText;
      try { const j = await res.json(); detail = j.detail || JSON.stringify(j); } catch (e) {}
      const err = new Error(detail);
      err.status = res.status;
      throw err;
    }
    if (res.status === 204) return null;
    const ct = res.headers.get("content-type") || "";
    return ct.includes("application/json") ? res.json() : res.text();
  }
  const apiGet = (path) => api(path);
  const apiPost = (path, body) => api(path, { method: "POST", body: body ? JSON.stringify(body) : undefined });
  const apiPut = (path, body) => api(path, { method: "PUT", body: JSON.stringify(body) });
  const apiDelete = (path) => api(path, { method: "DELETE" });

  function toast(message, tone = "info") {
    const stack = $("#toast-stack");
    const el = document.createElement("div");
    el.className = `toast tt-${tone}`;
    el.textContent = message;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 6000);
  }

  function statusPill(status) {
    return `<span class="status-pill st-${status}"><span class="status-dot"></span>${STATUS_LABELS[status] || status}</span>`;
  }
  function sevBadge(sev) {
    return `<span class="sev-badge sev-${sev}">${sev}</span>`;
  }
  function demoBadge(isDemo) { return isDemo ? ' <span class="demo-badge">DEMO DATA</span>' : ""; }

  // ---------------------------------------------------------------------
  // Theme
  // ---------------------------------------------------------------------
  function initTheme() {
    let theme = "dark";
    try { theme = localStorage.getItem("pulsewatch-theme") || "dark"; } catch (e) {}
    document.documentElement.setAttribute("data-theme", theme);
    updateThemeBtn();
  }
  function toggleTheme() {
    const cur = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", cur);
    try { localStorage.setItem("pulsewatch-theme", cur); } catch (e) {}
    updateThemeBtn();
  }
  function updateThemeBtn() {
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    $("#theme-btn").textContent = isLight ? "☀️" : "🌙";
  }

  // ---------------------------------------------------------------------
  // Navigation
  // ---------------------------------------------------------------------
  const PAGE_META = {
    dashboard: ["Dashboard", "Real-time monitoring overview"],
    live: ["Live Monitor", "Live status grid and event feed"],
    services: ["Services", "Manage monitored services"],
    "service-detail": ["Service Detail", ""],
    alerts: ["Alerts", "Deterministic alert engine output"],
    incidents: ["Incidents", "Incident lifecycle management"],
    "incident-detail": ["Incident Detail", ""],
    logs: ["Logs", "Log ingestion, parsing, and analysis"],
    anomalies: ["Anomalies", "Deterministic latency anomaly detection"],
    "status-history": ["Status History", "Historical status transitions"],
    reports: ["Reports", "Generate and export reports"],
    "ai-providers": ["AI Providers", "Multi-provider AI status and testing"],
    settings: ["Settings", "Effective configuration"],
  };

  function navigate(section, opts = {}) {
    $$(".section").forEach((s) => s.classList.remove("active"));
    $(`#section-${section}`).classList.add("active");
    $$(".nav-item").forEach((n) => n.classList.toggle("active", n.dataset.nav === section));
    const meta = PAGE_META[section] || [section, ""];
    $("#page-title").textContent = meta[0];
    $("#page-sub").textContent = meta[1];
    window.scrollTo(0, 0);

    if (section === "dashboard") refreshDashboard();
    else if (section === "live") refreshLive();
    else if (section === "services") refreshServices();
    else if (section === "alerts") refreshAlerts();
    else if (section === "incidents") refreshIncidents();
    else if (section === "logs") refreshLogsSection();
    else if (section === "anomalies") refreshAnomalies();
    else if (section === "status-history") refreshStatusHistory();
    else if (section === "reports") refreshReports();
    else if (section === "ai-providers") refreshAIProviders();
    else if (section === "settings") refreshSettings();
  }

  $$(".nav-item").forEach((n) => n.addEventListener("click", () => navigate(n.dataset.nav)));

  // ---------------------------------------------------------------------
  // WebSocket + polling fallback
  // ---------------------------------------------------------------------
  function setLiveIndicator(mode) {
    state.wsMode = mode;
    const el = $("#live-indicator");
    const text = $("#live-indicator-text");
    el.className = "live-indicator " + mode;
    text.textContent = mode === "live" ? "LIVE" : mode === "reconnecting" ? "RECONNECTING" : mode === "polling" ? "POLLING" : "CONNECTING";
  }

  function connectWebSocket() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    let ws;
    try {
      ws = new WebSocket(`${proto}//${location.host}/ws/monitoring`);
    } catch (e) {
      startPollingFallback();
      return;
    }
    state.ws = ws;
    let opened = false;

    ws.onopen = () => { opened = true; setLiveIndicator("live"); stopPollingFallback(); };
    ws.onmessage = (evt) => {
      try { handleWSEvent(JSON.parse(evt.data)); } catch (e) { /* ignore malformed */ }
    };
    ws.onclose = () => {
      setLiveIndicator("reconnecting");
      startPollingFallback();
      setTimeout(connectWebSocket, 4000);
    };
    ws.onerror = () => { if (!opened) { ws.close(); } };
  }

  function startPollingFallback() {
    if (state.pollTimer) return;
    setLiveIndicator(state.wsMode === "live" ? "reconnecting" : "polling");
    state.pollTimer = setInterval(() => {
      if (state.wsMode !== "live") setLiveIndicator("polling");
      refreshActiveSection();
      refreshBadges();
    }, 8000);
  }
  function stopPollingFallback() {
    if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
  }

  function refreshActiveSection() {
    const active = $(".section.active");
    if (!active) return;
    const id = active.id.replace("section-", "");
    if (id === "service-detail" && state.currentServiceId) loadServiceDetail(state.currentServiceId, false);
    else navigate(id);
  }

  function pushLiveFeed(label, detail, tone) {
    state.liveFeedEvents.unshift({ label, detail, tone, ts: new Date().toISOString() });
    state.liveFeedEvents = state.liveFeedEvents.slice(0, 60);
    renderLiveFeed();
  }
  function renderLiveFeed() {
    const el = $("#live-feed");
    if (!el) return;
    el.innerHTML = state.liveFeedEvents.map((e) => `
      <div style="padding:8px 0; border-bottom:1px solid var(--border-soft);">
        <div class="flex between"><b class="small">${esc(e.label)}</b><span class="muted small">${fmtShortTime(e.ts)}</span></div>
        <div class="small dim">${esc(e.detail)}</div>
      </div>`).join("") || `<div class="empty-state small">No live events yet.</div>`;
  }

  function handleWSEvent(msg) {
    switch (msg.type) {
      case "connected":
        break;
      case "service_check":
        pushLiveFeed(`Check: ${msg.service_name || "service #" + msg.service_id}`, `${msg.status} | HTTP ${msg.status_code ?? "-"} | ${fmtMs(msg.latency_ms)}`, msg.status);
        break;
      case "service_status_changed":
        pushLiveFeed(`Status changed: ${msg.service_name}`, `${msg.from_status} → ${msg.to_status}`, msg.to_status);
        toast(`${msg.service_name}: ${msg.from_status} → ${msg.to_status}`, msg.to_status === "offline" ? "critical" : msg.to_status === "online" ? "online" : "info");
        break;
      case "alert_created":
        pushLiveFeed(`Alert: ${msg.service_name}`, `${msg.alert_type} (${msg.severity}) - ${msg.message}`, msg.severity);
        toast(`New ${msg.severity} alert: ${msg.message}`, msg.severity);
        break;
      case "incident_created":
        pushLiveFeed(`Incident created: ${msg.service_name}`, msg.title, "critical");
        toast(`New incident: ${msg.title}`, "critical");
        break;
      case "incident_updated":
        pushLiveFeed(`Incident updated`, `#${msg.incident_id} - ${msg.status || ""}`, "info");
        break;
      case "anomaly_detected":
        pushLiveFeed(`Anomaly: ${msg.service_name}`, msg.description, "medium");
        toast(`Anomaly detected on ${msg.service_name}`, "medium");
        break;
      default:
        break;
    }
    refreshBadges();
    const active = $(".section.active");
    if (active) {
      const id = active.id.replace("section-", "");
      if (["dashboard", "live", "alerts", "incidents", "anomalies"].includes(id)) refreshActiveSection();
      if (id === "service-detail" && state.currentServiceId && msg.service_id === state.currentServiceId) loadServiceDetail(state.currentServiceId, false);
    }
  }

  async function refreshBadges() {
    try {
      const [alerts, incidents] = await Promise.all([
        apiGet("/alerts?status=open&limit=200"),
        apiGet("/incidents?limit=200"),
      ]);
      $("#nav-alerts-badge").textContent = alerts.length;
      $("#nav-alerts-badge").classList.toggle("warn", alerts.length > 0);
      const openIncidents = incidents.filter((i) => ["open", "investigating", "monitoring"].includes(i.status));
      $("#nav-incidents-badge").textContent = openIncidents.length;
      $("#nav-incidents-badge").classList.toggle("warn", openIncidents.length > 0);
    } catch (e) { /* ignore */ }
  }

  // ---------------------------------------------------------------------
  // Chart helpers
  // ---------------------------------------------------------------------
  function themeColors() {
    const light = document.documentElement.getAttribute("data-theme") === "light";
    return { grid: light ? "#e7ebf3" : "#1a2436", text: light ? "#4a5573" : "#93a2bd" };
  }
  function upsertChart(key, canvasId, config) {
    if (state.charts[key]) { state.charts[key].destroy(); }
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;
    state.charts[key] = new Chart(ctx, config);
  }
  function baseChartOptions(extra = {}) {
    const c = themeColors();
    return {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { labels: { color: c.text, boxWidth: 10, font: { size: 11 } } } },
      scales: {
        x: { ticks: { color: c.text, font: { size: 10 } }, grid: { color: c.grid } },
        y: { ticks: { color: c.text, font: { size: 10 } }, grid: { color: c.grid } },
      },
      ...extra,
    };
  }

  // ---------------------------------------------------------------------
  // Dashboard
  // ---------------------------------------------------------------------
  async function refreshDashboard() {
    try {
      const [overview, services, alerts, incidents, analytics] = await Promise.all([
        apiGet("/metrics/overview"),
        apiGet("/services"),
        apiGet("/alerts?limit=8"),
        apiGet("/incidents?limit=8"),
        apiGet("/analytics"),
      ]);
      state.services = services;

      $("#dash-cards").innerHTML = [
        ["Total Services", overview.total_services],
        ["Online", overview.online],
        ["Degraded", overview.degraded],
        ["Offline", overview.offline],
        ["Open Alerts", overview.open_alerts],
        ["Open Incidents", overview.open_incidents],
        ["Avg Response Time", overview.avg_response_time_ms != null ? `${Math.round(overview.avg_response_time_ms)}<small> ms</small>` : "<small>no data</small>"],
        ["Checks Today", overview.checks_today],
      ].map(([label, value]) => `<div class="card"><div class="label">${label}</div><div class="value">${value}</div></div>`).join("");

      $("#dash-services-table").innerHTML = services.length ? services.map((s) => `
        <tr class="clickable" onclick="PulseWatch.openService(${s.id})">
          <td>${esc(s.name)}${demoBadge(s.is_demo)}</td><td>${statusPill(s.status)}</td>
          <td>${fmtMs(s.last_latency_ms)}</td><td>${s.last_status_code ?? "-"}</td><td>${fmtShortTime(s.last_check_at)}</td>
        </tr>`).join("") : `<tr class="empty-row"><td colspan="5">No services yet. Add one from the Services tab.</td></tr>`;

      const svcNames = Object.fromEntries(services.map((s) => [s.id, s.name]));
      $("#dash-alerts-table").innerHTML = alerts.length ? alerts.map((a) => `
        <tr><td>${esc(a.service_name || svcNames[a.service_id] || "#" + a.service_id)}</td><td>${esc(a.alert_type)}</td><td>${sevBadge(a.severity)}</td></tr>`).join("")
        : `<tr class="empty-row"><td colspan="3">No alerts.</td></tr>`;

      $("#dash-incidents-table").innerHTML = incidents.length ? incidents.map((i) => `
        <tr class="clickable" onclick="PulseWatch.openIncident(${i.id})"><td>${esc(i.title)}</td><td>${sevBadge(i.severity)}</td><td>${esc(i.status)}</td></tr>`).join("")
        : `<tr class="empty-row"><td colspan="3">No incidents.</td></tr>`;

      const allChecks = [];
      for (const s of services.slice(0, 6)) {
        try {
          const checks = await apiGet(`/services/${s.id}/checks?limit=3`);
          checks.forEach((c) => allChecks.push({ ...c, service_name: s.name }));
        } catch (e) {}
      }
      allChecks.sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
      $("#dash-checks-table").innerHTML = allChecks.slice(0, 10).map((c) => `
        <tr><td>${esc(c.service_name)}</td><td>${fmtShortTime(c.timestamp)}</td><td>${c.status_code ?? "-"}</td><td>${fmtMs(c.response_time_ms)}</td></tr>`).join("")
        || `<tr class="empty-row"><td colspan="4">No checks recorded yet.</td></tr>`;

      // Latency chart: recent checks across first service with data
      let latencyLabels = [], latencyData = [];
      const svcForLatency = services.find((s) => s.last_check_at);
      if (svcForLatency) {
        const checks = await apiGet(`/services/${svcForLatency.id}/checks?limit=30`);
        const rev = checks.slice().reverse();
        latencyLabels = rev.map((c) => fmtShortTime(c.timestamp));
        latencyData = rev.map((c) => c.response_time_ms);
      }
      upsertChart("dashLatency", "chart-latency", {
        type: "line",
        data: { labels: latencyLabels, datasets: [{ label: svcForLatency ? svcForLatency.name : "Latency (ms)", data: latencyData, borderColor: "#3b82f6", backgroundColor: "rgba(59,130,246,0.12)", tension: 0.3, fill: true, pointRadius: 0 }] },
        options: baseChartOptions(),
      });

      upsertChart("checksStatus", "chart-checks-status", {
        type: "doughnut",
        data: { labels: ["Success", "Failed"], datasets: [{ data: [analytics.checks_by_status.success, analytics.checks_by_status.failed], backgroundColor: ["#22c55e", "#ef4444"] }] },
        options: baseChartOptions({ scales: undefined }),
      });

      const sevKeys = Object.keys(analytics.incidents_by_severity);
      upsertChart("incidentsSev", "chart-incidents-sev", {
        type: "bar",
        data: { labels: sevKeys, datasets: [{ label: "Incidents", data: sevKeys.map((k) => analytics.incidents_by_severity[k]), backgroundColor: "#8b5cf6" }] },
        options: baseChartOptions({ plugins: { legend: { display: false } } }),
      });

      upsertChart("checksTime", "chart-checks-time", {
        type: "bar",
        data: { labels: analytics.checks_over_time_24h.map((r) => r.hour), datasets: [{ label: "Checks", data: analytics.checks_over_time_24h.map((r) => r.count), backgroundColor: "#38bdf8" }] },
        options: baseChartOptions({ plugins: { legend: { display: false } } }),
      });

      refreshBadges();
    } catch (e) { console.error(e); }
  }

  // ---------------------------------------------------------------------
  // Live Monitor
  // ---------------------------------------------------------------------
  async function refreshLive() {
    const services = await apiGet("/services");
    state.services = services;
    $("#live-grid-count").textContent = `${services.length} services`;
    $("#live-grid-table").innerHTML = services.length ? services.map((s) => `
      <tr><td>${esc(s.name)}${demoBadge(s.is_demo)}</td><td>${statusPill(s.status)}</td><td>${fmtMs(s.last_latency_ms)}</td><td>${s.consecutive_failures}</td></tr>
    `).join("") : `<tr class="empty-row"><td colspan="4">No services yet.</td></tr>`;
    renderLiveFeed();
  }
  $("#live-feed-clear").addEventListener("click", () => { state.liveFeedEvents = []; renderLiveFeed(); });

  // ---------------------------------------------------------------------
  // Services
  // ---------------------------------------------------------------------
  async function refreshServices() {
    const services = await apiGet("/services");
    state.services = services;
    $("#services-table").innerHTML = services.length ? services.map((s) => `
      <tr>
        <td class="clickable" onclick="PulseWatch.openService(${s.id})">${esc(s.name)}${demoBadge(s.is_demo)}</td>
        <td>${statusPill(s.status)}</td>
        <td class="mono small">${esc(s.url)}</td>
        <td>${esc(s.service_type)}</td>
        <td>${esc(s.importance)}</td>
        <td>${s.check_interval_seconds}s</td>
        <td>${s.enabled ? "✅" : "⏸️"}</td>
        <td class="flex gap-8">
          <button class="btn btn-sm" onclick="PulseWatch.runCheck(${s.id})">Run Check</button>
          <button class="btn btn-sm" onclick="PulseWatch.toggleEnable(${s.id}, ${s.enabled})">${s.enabled ? "Disable" : "Enable"}</button>
          <button class="btn btn-sm" onclick="PulseWatch.editService(${s.id})">Edit</button>
          <button class="btn btn-sm btn-danger" onclick="PulseWatch.deleteService(${s.id})">Delete</button>
        </td>
      </tr>`).join("") : `<tr class="empty-row"><td colspan="8">No services yet. Click "+ Add Service" to start monitoring.</td></tr>`;
  }

  function openServiceModal(service = null) {
    $("#service-modal-title").textContent = service ? "Edit Service" : "Add Service";
    $("#service-id").value = service ? service.id : "";
    $("#service-name").value = service ? service.name : "";
    $("#service-url").value = service ? service.url : "";
    $("#service-description").value = service ? service.description : "";
    $("#service-type").value = service ? service.service_type : "website";
    $("#service-expected-status").value = service ? service.expected_status_code : 200;
    $("#service-importance").value = service ? service.importance : "normal";
    $("#service-interval").value = service ? service.check_interval_seconds : 60;
    $("#service-timeout").value = service ? service.timeout_seconds : 10;
    $("#service-warn-ms").value = service && service.latency_warning_ms != null ? service.latency_warning_ms : "";
    $("#service-crit-ms").value = service && service.latency_critical_ms != null ? service.latency_critical_ms : "";
    $("#service-tags").value = service ? service.tags : "";
    $("#service-auth-name").value = service ? (service.auth_header_name || "") : "";
    $("#service-auth-value").value = "";
    $("#service-auth-value").placeholder = service && service.has_auth_header ? "•••••• (already set - leave blank to keep)" : "Bearer ...";
    $("#service-enabled").checked = service ? service.enabled : true;
    $("#service-modal-backdrop").classList.add("open");
  }
  function closeServiceModal() { $("#service-modal-backdrop").classList.remove("open"); }

  $("#add-service-btn").addEventListener("click", () => openServiceModal(null));
  $("#service-modal-close").addEventListener("click", closeServiceModal);
  $("#service-modal-cancel").addEventListener("click", closeServiceModal);
  $("#service-modal-backdrop").addEventListener("click", (e) => { if (e.target.id === "service-modal-backdrop") closeServiceModal(); });

  $("#service-modal-save").addEventListener("click", async () => {
    const id = $("#service-id").value;
    const payload = {
      name: $("#service-name").value.trim(),
      url: $("#service-url").value.trim(),
      description: $("#service-description").value,
      service_type: $("#service-type").value,
      expected_status_code: parseInt($("#service-expected-status").value) || 200,
      importance: $("#service-importance").value,
      check_interval_seconds: parseInt($("#service-interval").value) || 60,
      timeout_seconds: parseInt($("#service-timeout").value) || 10,
      latency_warning_ms: $("#service-warn-ms").value ? parseInt($("#service-warn-ms").value) : null,
      latency_critical_ms: $("#service-crit-ms").value ? parseInt($("#service-crit-ms").value) : null,
      tags: $("#service-tags").value,
      auth_header_name: $("#service-auth-name").value || null,
      enabled: $("#service-enabled").checked,
    };
    if ($("#service-auth-value").value) payload.auth_header_value = $("#service-auth-value").value;
    if (!payload.name || !payload.url) { toast("Name and URL are required.", "critical"); return; }
    try {
      if (id) await apiPut(`/services/${id}`, payload);
      else await apiPost("/services", payload);
      toast("Service saved.", "online");
      closeServiceModal();
      refreshServices();
    } catch (e) { toast("Failed to save service: " + e.message, "critical"); }
  });

  window.PulseWatch = window.PulseWatch || {};
  PulseWatch.editService = (id) => {
    const s = state.services.find((x) => x.id === id);
    if (s) openServiceModal(s);
  };
  PulseWatch.deleteService = async (id) => {
    if (!confirm("Delete this service and all of its monitoring history?")) return;
    try { await apiDelete(`/services/${id}`); toast("Service deleted.", "info"); refreshServices(); }
    catch (e) { toast("Delete failed: " + e.message, "critical"); }
  };
  PulseWatch.toggleEnable = async (id, currentlyEnabled) => {
    try {
      await apiPost(`/services/${id}/${currentlyEnabled ? "disable" : "enable"}`);
      toast(currentlyEnabled ? "Monitoring disabled." : "Monitoring enabled.", "info");
      refreshServices();
    } catch (e) { toast("Failed: " + e.message, "critical"); }
  };
  PulseWatch.runCheck = async (id) => {
    toast("Running check...", "info");
    try { await apiPost(`/services/${id}/check`); toast("Check complete.", "online"); refreshServices(); }
    catch (e) { toast("Check failed: " + e.message, "critical"); }
  };
  PulseWatch.openService = (id) => { navigate("service-detail"); loadServiceDetail(id, true); };

  $("#load-demo-btn").addEventListener("click", async () => {
    try { await apiPost("/demo/load"); toast("Demo data loaded (labelled DEMO DATA).", "online"); refreshServices(); }
    catch (e) { toast("Failed: " + e.message, "critical"); }
  });

  // ---------------------------------------------------------------------
  // Service Detail
  // ---------------------------------------------------------------------
  async function loadServiceDetail(id, resetScroll) {
    state.currentServiceId = id;
    const [service, metrics1h, metrics24h, checks] = await Promise.all([
      apiGet(`/services/${id}`), apiGet(`/services/${id}/metrics?period=1h`),
      apiGet(`/services/${id}/metrics?period=24h`), apiGet(`/services/${id}/checks?limit=50`),
    ]);
    $("#page-title").textContent = service.name + (service.is_demo ? " (DEMO)" : "");
    $("#page-sub").textContent = service.url;

    $("#detail-cards").innerHTML = [
      ["Current Status", statusPill(service.status)],
      ["Current Response Time", fmtMs(service.last_latency_ms)],
      ["Last Check", fmtShortTime(service.last_check_at)],
      ["HTTP Status", service.last_status_code ?? "-"],
      ["Uptime (24h)", `${metrics24h.uptime_percent}%`],
      ["Failure Count (streak)", service.consecutive_failures],
      ["Avg Latency (24h)", fmtMs(metrics24h.avg_latency_ms)],
      ["P95 Latency (24h)", fmtMs(metrics24h.p95_latency_ms)],
    ].map(([label, value]) => `<div class="card"><div class="label">${label}</div><div class="value" style="font-size:18px;">${value}</div></div>`).join("");

    const rev = checks.slice().reverse();
    upsertChart("detailLatency", "chart-detail-latency", {
      type: "line",
      data: { labels: rev.map((c) => fmtShortTime(c.timestamp)), datasets: [{ label: "Latency (ms)", data: rev.map((c) => c.response_time_ms), borderColor: "#3b82f6", backgroundColor: "rgba(59,130,246,0.12)", fill: true, tension: 0.3, pointRadius: 0 }] },
      options: baseChartOptions(),
    });
    upsertChart("detailAvailability", "chart-detail-availability", {
      type: "bar",
      data: { labels: rev.map((c) => fmtShortTime(c.timestamp)), datasets: [{ label: "Success = 1 / Fail = 0", data: rev.map((c) => (c.success ? 1 : 0)), backgroundColor: rev.map((c) => (c.success ? "#22c55e" : "#ef4444")) }] },
      options: baseChartOptions({ scales: { x: { ticks: { color: themeColors().text, font: { size: 9 } }, grid: { display: false } }, y: { min: 0, max: 1, ticks: { stepSize: 1, color: themeColors().text } } } }),
    });

    $("#detail-checks-table").innerHTML = checks.length ? checks.map((c) => `
      <tr><td>${fmtTime(c.timestamp)}</td><td>${c.status_code ?? "-"}</td><td>${fmtMs(c.response_time_ms)}</td>
      <td>${c.success ? "✅ Success" : "❌ Failed"}</td><td class="small dim">${esc(c.error_message || "")}</td></tr>`).join("")
      : `<tr class="empty-row"><td colspan="5">No checks recorded yet.</td></tr>`;
  }
  $("#back-to-services").addEventListener("click", () => navigate("services"));

  // ---------------------------------------------------------------------
  // Alerts
  // ---------------------------------------------------------------------
  async function refreshAlerts() {
    const status = $("#alerts-status-filter").value;
    const alerts = await apiGet(`/alerts?limit=200${status ? "&status=" + status : ""}`);
    $("#alerts-table").innerHTML = alerts.length ? alerts.map((a) => `
      <tr>
        <td>${esc(a.service_name || "#" + a.service_id)}</td><td>${esc(a.alert_type)}</td><td>${sevBadge(a.severity)}</td>
        <td class="small">${esc(a.message)}</td><td>${esc(a.status)}</td><td class="small">${fmtShortTime(a.created_at)}</td>
        <td>${a.status === "open" ? `<button class="btn btn-sm" onclick="PulseWatch.ackAlert(${a.id})">Acknowledge</button> <button class="btn btn-sm" onclick="PulseWatch.resolveAlert(${a.id})">Resolve</button>` : ""}</td>
      </tr>`).join("") : `<tr class="empty-row"><td colspan="7">No alerts match this filter.</td></tr>`;
  }
  $("#alerts-status-filter").addEventListener("change", refreshAlerts);
  PulseWatch.ackAlert = async (id) => { await apiPut(`/alerts/${id}`, { status: "acknowledged" }); refreshAlerts(); };
  PulseWatch.resolveAlert = async (id) => { await apiPut(`/alerts/${id}`, { status: "resolved" }); refreshAlerts(); toast("Alert resolved.", "online"); };

  // ---------------------------------------------------------------------
  // Incidents
  // ---------------------------------------------------------------------
  async function refreshIncidents() {
    const status = $("#incidents-status-filter").value;
    const incidents = await apiGet(`/incidents?limit=200${status ? "&status=" + status : ""}`);
    $("#incidents-table").innerHTML = incidents.length ? incidents.map((i) => `
      <tr class="clickable" onclick="PulseWatch.openIncident(${i.id})">
        <td>#${i.id}</td><td>${esc(i.title)}</td><td>${esc(i.service_name || "#" + i.service_id)}</td>
        <td>${sevBadge(i.severity)}</td><td>${esc(i.status)}</td><td class="small">${fmtShortTime(i.started_at)}</td><td>${fmtDuration(i.duration_seconds)}</td>
      </tr>`).join("") : `<tr class="empty-row"><td colspan="7">No incidents match this filter.</td></tr>`;
  }
  $("#incidents-status-filter").addEventListener("change", refreshIncidents);
  PulseWatch.openIncident = (id) => { navigate("incident-detail"); loadIncidentDetail(id); };
  $("#back-to-incidents").addEventListener("click", () => navigate("incidents"));

  async function loadIncidentDetail(id) {
    state.currentIncidentId = id;
    const i = await apiGet(`/incidents/${id}`);
    $("#page-title").textContent = `Incident #${i.id}`;
    $("#page-sub").textContent = i.title;
    $("#incident-detail-body").innerHTML = `
      <div class="flex between" style="margin-bottom:8px;">
        <div class="flex gap-8">${sevBadge(i.severity)}<span class="tag-chip">${esc(i.status)}</span></div>
        <div class="small dim">Duration: ${fmtDuration(i.duration_seconds)}</div>
      </div>
      <h3 style="margin:6px 0;">${esc(i.title)}</h3>
      <p class="small dim">Service: ${esc(i.service_name || "#" + i.service_id)} | Started ${fmtTime(i.started_at)} ${i.resolved_at ? "| Resolved " + fmtTime(i.resolved_at) : ""}</p>
      <p class="small">${esc(i.description || "")}</p>
      ${i.root_cause ? `<div class="ai-note"><b>Root cause (hypothesis unless proven):</b>&nbsp;${esc(i.root_cause)}</div>` : ""}
    `;
    $("#incident-notes").value = i.notes || "";
    $("#incident-timeline").innerHTML = i.events.length ? i.events.map((e) => `
      <li><div class="t-type">${esc(e.event_type)}</div><div class="t-desc">${esc(e.description)}</div><div class="t-time">${fmtTime(e.timestamp)}</div></li>
    `).join("") : `<li class="dim small">No timeline events yet.</li>`;
    $("#ai-analysis-container").innerHTML = "";
    $("#resolve-incident-btn").style.display = ["resolved", "closed"].includes(i.status) ? "none" : "inline-flex";
  }

  $("#resolve-incident-btn").addEventListener("click", async () => {
    if (!state.currentIncidentId) return;
    await apiPost(`/incidents/${state.currentIncidentId}/resolve`);
    toast("Incident marked resolved.", "online");
    loadIncidentDetail(state.currentIncidentId);
  });
  $("#save-incident-notes").addEventListener("click", async () => {
    if (!state.currentIncidentId) return;
    await apiPut(`/incidents/${state.currentIncidentId}`, { notes: $("#incident-notes").value });
    toast("Notes saved.", "online");
  });
  $("#analyse-incident-btn").addEventListener("click", async () => {
    if (!state.currentIncidentId) return;
    const container = $("#ai-analysis-container");
    container.innerHTML = `<div class="panel"><div class="panel-body">🤖 Analyzing incident using verified monitoring evidence...</div></div>`;
    try {
      const a = await apiPost(`/incidents/${state.currentIncidentId}/analyse`);
      renderAIIncidentAnalysis(a);
      loadIncidentDetail(state.currentIncidentId);
    } catch (e) {
      container.innerHTML = `<div class="panel"><div class="panel-body"><div class="ai-note">⚠️ ${esc(e.message || "No AI provider configured.")}</div></div></div>`;
    }
  });

  function renderAIIncidentAnalysis(a) {
    const confPct = Math.round((a.confidence || 0) * 100);
    $("#ai-analysis-container").innerHTML = `
      <div class="panel">
        <div class="panel-header"><h2>🤖 AI Incident Analysis</h2><span class="tag-chip">Provider: ${esc(a.provider_used || "unknown")}${a.fallback_used ? " (fallback used)" : ""}</span></div>
        <div class="panel-body">
          <div class="ai-note">This section is AI interpretation, clearly separated from verified monitoring data above. Hypotheses are not proven facts.</div>
          <p><b>Summary:</b> ${esc(a.summary)}</p>
          <p><b>Severity assessment:</b> ${sevBadge(a.severity_assessment)} &nbsp; <b>Investigation priority:</b> ${esc(a.investigation_priority)}</p>
          <p><b>Observed symptoms</b></p><ul>${a.observed_symptoms.map((s) => `<li>${esc(s)}</li>`).join("") || "<li class='dim'>None listed</li>"}</ul>
          <p><b>Hypotheses (not proven facts)</b></p>
          ${a.hypotheses.map((h) => `<div class="evidence-block" style="font-family:inherit; margin-bottom:8px;"><b>${esc(h.description)}</b><div class="confidence-bar"><div style="width:${Math.round(h.confidence*100)}%"></div></div><div class="small dim">Confidence: ${Math.round(h.confidence*100)}% ${h.supporting_evidence.length ? "| Evidence: " + h.supporting_evidence.map(esc).join("; ") : ""}</div></div>`).join("") || "<p class='dim small'>None.</p>"}
          <p><b>Recommended investigation</b></p><ul>${a.recommended_investigation.map((s) => `<li>${esc(s)}</li>`).join("") || "<li class='dim'>None</li>"}</ul>
          <p><b>Recommended mitigation considerations</b></p><ul>${a.recommended_mitigations.map((s) => `<li>${esc(s)}</li>`).join("") || "<li class='dim'>None</li>"}</ul>
          <p><b>Unknowns</b></p><ul>${a.unknowns.map((s) => `<li>${esc(s)}</li>`).join("") || "<li class='dim'>None noted</li>"}</ul>
          <p class="small dim">Overall AI confidence: ${confPct}%</p>
        </div>
      </div>`;
  }

  // ---------------------------------------------------------------------
  // Logs
  // ---------------------------------------------------------------------
  async function refreshLogsSection() {
    const select = $("#log-service-select");
    select.innerHTML = '<option value="">None</option>' + state.services.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
    await Promise.all([refreshLogsTable(), refreshPatternsTable()]);
  }
  async function refreshLogsTable() {
    const search = $("#log-search").value;
    const logs = await apiGet(`/logs?limit=200${search ? "&search=" + encodeURIComponent(search) : ""}`);
    $("#logs-table").innerHTML = logs.length ? logs.map((l) => `
      <tr><td class="small">${fmtShortTime(l.log_timestamp || l.timestamp)}</td><td><span class="sev-badge sev-${l.level === "ERROR" || l.level === "CRITICAL" ? "critical" : l.level === "WARNING" ? "medium" : "informational"}">${esc(l.level)}</span></td>
      <td class="small">${esc(l.source || "-")}</td><td class="small">${esc(l.message).slice(0, 200)}</td></tr>`).join("")
      : `<tr class="empty-row"><td colspan="4">No log entries yet. Ingest logs above.</td></tr>`;
  }
  async function refreshPatternsTable() {
    const patterns = await apiGet("/logs/patterns?limit=50");
    $("#patterns-table").innerHTML = patterns.length ? patterns.map((p) => `
      <tr><td>${esc(p.pattern_type)}</td><td>${p.occurrences}</td><td class="small dim">${esc(p.example_message || "").slice(0, 140)}</td></tr>`).join("")
      : `<tr class="empty-row"><td colspan="3">No patterns detected yet.</td></tr>`;
  }
  $("#log-search").addEventListener("input", () => { clearTimeout(window.__logSearchT); window.__logSearchT = setTimeout(refreshLogsTable, 300); });

  let lastBatchId = null;
  $("#ingest-logs-btn").addEventListener("click", async () => {
    const form = new FormData();
    const text = $("#log-paste").value;
    const file = $("#log-file").files[0];
    const serviceId = $("#log-service-select").value;
    if (!text.trim() && !file) { toast("Paste log text or choose a file first.", "critical"); return; }
    if (text.trim()) form.append("content", text);
    if (serviceId) form.append("service_id", serviceId);
    if (file) form.append("file", file);
    try {
      const result = await api("/logs/upload", { method: "POST", body: form });
      lastBatchId = result.batch_id;
      $("#log-ingest-result").textContent = `Ingested ${result.entries_ingested} lines, detected ${result.patterns_detected} pattern group(s). Levels: ${JSON.stringify(result.level_counts)}`;
      toast("Logs ingested.", "online");
      refreshLogsTable(); refreshPatternsTable();
    } catch (e) { toast("Ingest failed: " + e.message, "critical"); }
  });

  $("#analyse-logs-btn").addEventListener("click", async () => {
    const container = $("#ai-log-analysis-container");
    container.innerHTML = `<div class="panel"><div class="panel-body">🤖 Analyzing log excerpts...</div></div>`;
    try {
      const body = lastBatchId ? { batch_id: lastBatchId, max_lines: 100 } : { max_lines: 100 };
      const a = await apiPost("/logs/analyse", body);
      container.innerHTML = `
        <div class="panel"><div class="panel-header"><h2>🤖 AI Log Analysis</h2><span class="tag-chip">Provider: ${esc(a.provider_used || "unknown")}${a.fallback_used ? " (fallback)" : ""}</span></div>
        <div class="panel-body">
          <div class="ai-note">AI interpretation of deterministically-parsed log data. Not a substitute for the raw entries above.</div>
          <p><b>Summary:</b> ${esc(a.summary)}</p>
          <p><b>Important errors</b></p><ul>${a.important_errors.map((s) => `<li>${esc(s)}</li>`).join("") || "<li class='dim'>None</li>"}</ul>
          <p><b>Likely relationships</b></p><ul>${a.likely_relationships.map((s) => `<li>${esc(s)}</li>`).join("") || "<li class='dim'>None</li>"}</ul>
          <p><b>Potential causes</b></p><ul>${a.potential_causes.map((s) => `<li>${esc(s)}</li>`).join("") || "<li class='dim'>None</li>"}</ul>
          <p><b>Suggested investigation</b></p><ul>${a.suggested_investigation.map((s) => `<li>${esc(s)}</li>`).join("") || "<li class='dim'>None</li>"}</ul>
          <p class="small dim">Confidence: ${Math.round((a.confidence||0)*100)}%</p>
        </div></div>`;
    } catch (e) {
      container.innerHTML = `<div class="panel"><div class="panel-body"><div class="ai-note">⚠️ ${esc(e.message || "No AI provider configured.")}</div></div></div>`;
    }
  });

  // ---------------------------------------------------------------------
  // Anomalies
  // ---------------------------------------------------------------------
  async function refreshAnomalies() {
    const anomalies = await apiGet("/anomalies?limit=100");
    $("#anomalies-table").innerHTML = anomalies.length ? anomalies.map((a) => `
      <tr><td>${esc(a.service_name || "#" + a.service_id)}</td><td class="small">${fmtTime(a.detected_at)}</td><td>${esc(a.method)}</td>
      <td>${fmtMs(a.baseline_value)}</td><td>${fmtMs(a.observed_value)}</td><td>${a.deviation_score}</td>
      <td><button class="btn btn-sm" onclick="PulseWatch.explainAnomaly(${a.id})">🤖 Explain</button></td></tr>`).join("")
      : `<tr class="empty-row"><td colspan="7">No anomalies detected yet.</td></tr>`;
  }
  PulseWatch.explainAnomaly = async (id) => {
    try {
      const r = await apiPost(`/anomalies/${id}/explain`);
      toast(r.explanation, "info");
    } catch (e) { toast(e.message || "No AI provider configured.", "critical"); }
  };

  // ---------------------------------------------------------------------
  // Status History
  // ---------------------------------------------------------------------
  async function refreshStatusHistory() {
    const select = $("#history-service-filter");
    if (select.options.length <= 1) {
      select.innerHTML = '<option value="">All Services</option>' + state.services.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
    }
    const serviceId = select.value;
    const rows = await apiGet(`/status-history?limit=200${serviceId ? "&service_id=" + serviceId : ""}`);
    const names = Object.fromEntries(state.services.map((s) => [s.id, s.name]));
    const demoIds = new Set(state.services.filter((s) => s.is_demo).map((s) => s.id));
    $("#history-table").innerHTML = rows.length ? rows.map((r) => `
      <tr><td class="small">${fmtTime(r.timestamp)}</td><td>${esc(names[r.service_id] || "#" + r.service_id)}${demoIds.has(r.service_id) ? demoBadge(true) : ""}</td>
      <td>${esc(r.from_status || "-")} → ${esc(r.to_status)}</td><td class="small dim">${esc(r.reason || "")}</td></tr>`).join("")
      : `<tr class="empty-row"><td colspan="4">No status transitions recorded yet.</td></tr>`;
  }
  $("#history-service-filter").addEventListener("change", refreshStatusHistory);

  // ---------------------------------------------------------------------
  // Reports
  // ---------------------------------------------------------------------
  $("#report-type").addEventListener("change", async () => {
    const isIncident = $("#report-type").value === "technical_incident";
    $("#report-incident-select-wrap").style.display = isIncident ? "block" : "none";
    if (isIncident) {
      const incidents = await apiGet("/incidents?limit=100");
      $("#report-incident-select").innerHTML = incidents.map((i) => `<option value="${i.id}">#${i.id} - ${esc(i.title)}</option>`).join("");
    }
  });
  async function refreshReports() {
    const reports = await apiGet("/reports?limit=50");
    $("#reports-table").innerHTML = reports.length ? reports.map((r) => `
      <tr><td>${esc(r.title)}</td><td>${esc(r.report_type)}</td><td>${r.generated_by_ai ? "Yes (" + esc(r.ai_provider_used || "") + ")" : "No (deterministic)"}</td><td class="small">${fmtShortTime(r.created_at)}</td>
      <td class="flex gap-8">
        ${["markdown", "txt", "json", "html"].map((f) => `<a class="btn btn-sm" href="${API}/reports/${r.id}/export?format=${f}" target="_blank">${f}</a>`).join("")}
      </td></tr>`).join("") : `<tr class="empty-row"><td colspan="5">No reports generated yet.</td></tr>`;
  }
  $("#generate-report-btn").addEventListener("click", async () => {
    const report_type = $("#report-type").value;
    const payload = { report_type, format: "markdown" };
    if (report_type === "technical_incident") {
      const val = $("#report-incident-select").value;
      if (!val) { toast("Select an incident first.", "critical"); return; }
      payload.incident_id = parseInt(val);
    }
    toast("Generating report...", "info");
    try { await apiPost("/reports/generate", payload); toast("Report generated.", "online"); refreshReports(); }
    catch (e) { toast("Failed: " + e.message, "critical"); }
  });

  // ---------------------------------------------------------------------
  // AI Providers
  // ---------------------------------------------------------------------
  async function refreshAIProviders() {
    const providers = await apiGet("/ai/providers");
    renderProviders(providers);
  }
  function renderProviders(providers) {
    const icons = { openai: "🟢", anthropic: "🟣", gemini: "🔵" };
    const labels = { openai: "OpenAI", anthropic: "Anthropic Claude", gemini: "Google Gemini" };
    $("#provider-grid").innerHTML = providers.map((p) => `
      <div class="provider-card">
        <h3>${icons[p.provider] || "🤖"} ${labels[p.provider] || p.provider}</h3>
        <div class="provider-row"><span>Status</span><b>${p.configured ? "Configured" : "Not Configured"}</b></div>
        <div class="provider-row"><span>Available</span><b>${p.available == null ? "Untested" : (p.available ? "✅ Available" : "❌ Error")}</b></div>
        <div class="provider-row"><span>Model</span><b>${esc(p.model || "-")}</b></div>
        <div class="provider-row"><span>Latency</span><b>${p.latency_ms != null ? Math.round(p.latency_ms) + " ms" : "-"}</b></div>
        ${p.last_error ? `<div class="small" style="color:var(--critical); margin-top:6px;">${esc(p.last_error)}</div>` : ""}
        <div class="form-actions" style="margin-top:10px;"><button class="btn btn-sm" onclick="PulseWatch.testProvider('${p.provider}')">Test ${labels[p.provider]}</button></div>
      </div>`).join("");
  }
  PulseWatch.testProvider = async (name) => {
    toast(`Testing ${name}...`, "info");
    try { await apiPost(`/ai/test/${name}`); toast(`${name} test complete.`, "online"); refreshAIProviders(); }
    catch (e) { toast("Test failed: " + e.message, "critical"); }
  };
  $("#test-all-btn").addEventListener("click", async () => {
    toast("Testing all providers...", "info");
    try { await apiPost("/ai/test-all"); refreshAIProviders(); } catch (e) { toast("Failed: " + e.message, "critical"); }
  });

  // ---------------------------------------------------------------------
  // Settings
  // ---------------------------------------------------------------------
  async function refreshSettings() {
    try {
      const health = await apiGet("/health");
      $("#settings-grid").innerHTML = [
        ["Application", health.application], ["Version", health.version],
        ["Scheduler Running", health.scheduler_running ? "Yes" : "No"],
        ["WebSocket Clients Connected", health.websocket_clients],
      ].map(([k, v]) => `<div class="settings-item"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");
    } catch (e) {}
  }
  $("#settings-theme-btn").addEventListener("click", toggleTheme);

  // ---------------------------------------------------------------------
  // Notifications
  // ---------------------------------------------------------------------
  async function refreshNotifications() {
    try {
      const notifs = await apiGet("/notifications?limit=30");
      const unread = notifs.filter((n) => !n.is_read).length;
      $("#notif-dot").style.display = unread > 0 ? "block" : "none";
      $("#notif-list").innerHTML = notifs.length ? notifs.map((n) => `
        <div class="notif-item ${n.is_read ? "" : "unread"}">
          <div style="flex:1;"><b class="small">${esc(n.title)}</b><div class="small dim">${esc(n.message)}</div><div class="small muted">${fmtShortTime(n.created_at)}</div></div>
        </div>`).join("") : `<div class="empty-state small">No notifications yet.</div>`;
    } catch (e) {}
  }
  $("#notif-btn").addEventListener("click", () => {
    const dd = $("#notif-dropdown");
    dd.classList.toggle("open");
    if (dd.classList.contains("open")) refreshNotifications();
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#notif-dropdown") && !e.target.closest("#notif-btn")) $("#notif-dropdown").classList.remove("open");
  });
  $("#notif-mark-all").addEventListener("click", async () => { await apiPost("/notifications/read-all"); refreshNotifications(); });
  $("#theme-btn").addEventListener("click", toggleTheme);

  // ---------------------------------------------------------------------
  // Init
  // ---------------------------------------------------------------------
  async function init() {
    initTheme();
    try { state.services = await apiGet("/services"); } catch (e) {}
    connectWebSocket();
    refreshDashboard();
    refreshBadges();
    refreshNotifications();
    setInterval(refreshBadges, 20000);
    setInterval(refreshNotifications, 25000);
  }
  init();
})();
