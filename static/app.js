/* Bus Departure Board — WebSocket client */
"use strict";

const WS_URL = `ws://${location.host}/ws`;
const RECONNECT_BASE_MS = 1_000;
const RECONNECT_MAX_MS = 30_000;

let socket = null;
let reconnectDelay = RECONNECT_BASE_MS;
let reconnectTimer = null;

// ---------------------------------------------------------------------------
// Clock
// ---------------------------------------------------------------------------
function updateClock() {
  const now = new Date();
  document.getElementById("clock").textContent =
    now.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

setInterval(updateClock, 1000);
updateClock();

// ---------------------------------------------------------------------------
// WebSocket
// ---------------------------------------------------------------------------
function connect() {
  setStatus("Verbinde …");
  socket = new WebSocket(WS_URL);

  socket.addEventListener("open", () => {
    reconnectDelay = RECONNECT_BASE_MS;
    setStatus("Verbunden");
  });

  socket.addEventListener("message", (event) => {
    try {
      const msg = JSON.parse(event.data);
      handleMessage(msg);
    } catch (err) {
      console.error("Failed to parse WS message:", err);
    }
  });

  socket.addEventListener("close", () => {
    setStatus(`Verbindung getrennt — Neuverbindung in ${Math.round(reconnectDelay / 1000)}s …`);
    scheduleReconnect();
  });

  socket.addEventListener("error", () => {
    socket.close();
  });
}

function scheduleReconnect() {
  if (reconnectTimer !== null) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connect();
  }, reconnectDelay);
  reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_MS);
}

// ---------------------------------------------------------------------------
// Message handling
// ---------------------------------------------------------------------------
function handleMessage(msg) {
  if (msg.type === "departures") {
    renderAllStops(msg);
    const ts = new Date(msg.timestamp);
    document.getElementById("last-update").textContent =
      "Stand: " + ts.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    setStatus("Live");
  } else if (msg.type === "error") {
    setStatus("Fehler: " + msg.message, true);
    console.warn("Server error:", msg.message);
  }
}

function renderAllStops(msg) {
  const container = document.getElementById("stops-container");
  container.innerHTML = "";
  for (const stopData of msg.stops) {
    container.appendChild(renderStop(stopData));
  }
}

function renderStop(stopData) {
  const section = document.createElement("section");
  section.className = "stop-section";

  const h2 = document.createElement("h2");
  h2.className = "section-header";
  h2.textContent = stopData.stop_name;
  section.appendChild(h2);

  const table = document.createElement("table");
  table.className = "departures-table";

  const thead = document.createElement("thead");
  thead.innerHTML = `
    <tr>
      <th class="col-line">Linie</th>
      <th class="col-direction">Richtung</th>
      <th class="col-time">Abfahrt</th>
      <th class="col-delay">Versp.</th>
    </tr>
  `;
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  if (!stopData.departures || stopData.departures.length === 0) {
    const tr = document.createElement("tr");
    tr.className = "no-data-row";
    tr.innerHTML = `<td colspan="4">Keine Abfahrten</td>`;
    tbody.appendChild(tr);
  } else {
    for (const dep of stopData.departures) {
      tbody.appendChild(buildDepRow(dep));
    }
  }
  table.appendChild(tbody);
  section.appendChild(table);

  return section;
}

function buildDepRow(dep) {
  const tr = document.createElement("tr");
  if (dep.cancelled) tr.classList.add("cancelled");

  const scheduledTime = formatTime(dep.scheduled);
  const realtimeTime = dep.realtime ? formatTime(dep.realtime) : scheduledTime;

  // Delay display
  let delayHtml = "";
  if (dep.cancelled) {
    delayHtml = `<span class="delay-cancelled">Ausfall</span>`;
  } else if (dep.delay_minutes > 0) {
    delayHtml = `<span class="delay-late">+${dep.delay_minutes}'</span>`;
  } else if (dep.delay_minutes < 0) {
    delayHtml = `<span class="delay-early">${dep.delay_minutes}'</span>`;
  } else {
    delayHtml = `<span class="delay-ontime">pünktl.</span>`;
  }

  // Time display — show realtime if differs from scheduled
  const timeDisplay = dep.cancelled
    ? `<span class="time-cancelled">${scheduledTime}</span>`
    : dep.delay_minutes !== 0
      ? `<span class="time-delayed">${realtimeTime}</span>`
      : `<span class="time-ontime">${scheduledTime}</span>`;

  tr.innerHTML = `
    <td class="col-line"><span class="line-badge">${escHtml(dep.line)}</span></td>
    <td class="col-direction">${escHtml(dep.direction)}</td>
    <td class="col-time">${timeDisplay}</td>
    <td class="col-delay">${delayHtml}</td>
  `;
  return tr;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function formatTime(isoStr) {
  if (!isoStr) return "--:--";
  try {
    return new Date(isoStr).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "--:--";
  }
}

function escHtml(str) {
  if (!str) return "";
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function setStatus(text, isError = false) {
  const el = document.getElementById("status-text");
  el.textContent = text;
  el.className = isError ? "status-error" : "";
}

// ---------------------------------------------------------------------------
// Start
// ---------------------------------------------------------------------------
connect();
