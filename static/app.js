/* Bus Departure Board — WebSocket client */
"use strict";

const _singleStopIndex = (() => {
  const m = location.pathname.match(/^\/stops\/(\d+)$/);
  return m ? parseInt(m[1], 10) : null;
})();
const WS_URL = _singleStopIndex !== null
  ? `ws://${location.host}/ws/${_singleStopIndex}`
  : `ws://${location.host}/ws`;
const RECONNECT_BASE_MS = 1_000;
const RECONNECT_MAX_MS = 30_000;

let socket = null;
let reconnectDelay = RECONNECT_BASE_MS;
let reconnectTimer = null;

// Module-level state for filter tracking
const stopKnownValues = new Map();   // Map<stopName, {lines: Set, directions: Set}>
const latestDepartures = new Map();  // Map<stopName, stopData>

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
  const totalStops = msg.stops.length;
  msg.stops.forEach((stopData, stopIndex) => {
    latestDepartures.set(stopData.stop_name, stopData);
    accumulateValues(stopData);
    const kv = stopKnownValues.get(stopData.stop_name);
    mergeNewValues(stopData.stop_name, kv.lines, kv.directions);
    container.appendChild(renderStop(stopData, stopIndex, totalStops));
  });
}

// ---------------------------------------------------------------------------
// localStorage helpers
// ---------------------------------------------------------------------------
function loadFilters(stopName) {
  try {
    const raw = localStorage.getItem(`busboard.filters.${stopName}`);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function saveFilters(stopName, filters) {
  try {
    localStorage.setItem(`busboard.filters.${stopName}`, JSON.stringify(filters));
  } catch { /* ignore quota errors */ }
}

function getOrInitFilters(stopName) {
  const f = loadFilters(stopName);
  if (!f.lines) f.lines = {};
  if (!f.directions) f.directions = {};
  return f;
}

function mergeNewValues(stopName, lines, dirs) {
  const f = getOrInitFilters(stopName);
  let changed = false;
  for (const l of lines) {
    if (!(l in f.lines)) { f.lines[l] = true; changed = true; }
  }
  for (const d of dirs) {
    if (!(d in f.directions)) { f.directions[d] = true; changed = true; }
  }
  if (changed) saveFilters(stopName, f);
}

// ---------------------------------------------------------------------------
// Value accumulation
// ---------------------------------------------------------------------------
function accumulateValues(stopData) {
  const name = stopData.stop_name;
  if (!stopKnownValues.has(name)) {
    stopKnownValues.set(name, { lines: new Set(), directions: new Set() });
  }
  const kv = stopKnownValues.get(name);
  for (const dep of (stopData.departures || [])) {
    if (dep.line) kv.lines.add(dep.line);
    if (dep.direction) kv.directions.add(dep.direction);
  }
}

// ---------------------------------------------------------------------------
// Render
// ---------------------------------------------------------------------------
function renderStop(stopData, stopIndex, totalStops) {
  const section = document.createElement("section");
  section.className = "stop-section";
  section.dataset.stopIndex = stopIndex;
  section.dataset.stopName = stopData.stop_name;

  // Header wrapper — positioning context for the filter panel
  const headerWrapper = document.createElement("div");
  headerWrapper.className = "header-wrapper";

  const sectionHeader = document.createElement("div");
  sectionHeader.className = "section-header";

  const nameLabel = document.createElement("span");
  nameLabel.className = "stop-name-label";
  nameLabel.textContent = stopData.stop_name;

  const editBtn = document.createElement("button");
  editBtn.className = "icon-btn edit-btn";
  editBtn.textContent = "✎";
  editBtn.title = "Haltestelle umbenennen";
  editBtn.addEventListener("click", () => activateEditMode(section, stopIndex));

  const filterBtn = document.createElement("button");
  filterBtn.className = "icon-btn filter-btn";
  filterBtn.textContent = "⚙";
  filterBtn.title = "Linien/Richtungen filtern";
  filterBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleFilterPanel(section);
  });

  const deleteBtn = document.createElement("button");
  deleteBtn.className = "icon-btn delete-btn";
  deleteBtn.textContent = "×";
  deleteBtn.title = totalStops <= 1
    ? "Letzte Haltestelle kann nicht entfernt werden"
    : "Haltestelle entfernen";
  deleteBtn.disabled = totalStops <= 1;
  deleteBtn.addEventListener("click", () => activateDeleteConfirm(section, stopIndex));

  const weatherWidget = buildWeatherWidget(stopData.weather);
  const holidayBadge = buildHolidayBadge(stopData.school_holiday);

  sectionHeader.appendChild(nameLabel);
  if (weatherWidget) sectionHeader.appendChild(weatherWidget);
  if (holidayBadge) sectionHeader.appendChild(holidayBadge);
  sectionHeader.appendChild(editBtn);
  sectionHeader.appendChild(filterBtn);
  sectionHeader.appendChild(deleteBtn);

  const filterPanel = buildFilterPanel(stopData.stop_name);
  headerWrapper.appendChild(sectionHeader);
  headerWrapper.appendChild(filterPanel);
  section.appendChild(headerWrapper);

  // Departure table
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
  renderDepartures(tbody, stopData);
  table.appendChild(tbody);
  section.appendChild(table);

  return section;
}

function renderDepartures(tbody, stopData) {
  tbody.innerHTML = "";
  const filters = getOrInitFilters(stopData.stop_name);

  const visible = (stopData.departures || []).filter(dep => {
    const lineOk = dep.line == null || filters.lines[dep.line] !== false;
    const dirOk = dep.direction == null || filters.directions[dep.direction] !== false;
    return lineOk && dirOk;
  });

  if (visible.length === 0) {
    const tr = document.createElement("tr");
    tr.className = "no-data-row";
    tr.innerHTML = `<td colspan="4">Keine Abfahrten</td>`;
    tbody.appendChild(tr);
  } else {
    for (const dep of visible) {
      tbody.appendChild(buildDepRow(dep));
    }
  }
}

function applyFiltersToSection(stopName) {
  const section = document.querySelector(
    `.stop-section[data-stop-name="${CSS.escape(stopName)}"]`
  );
  if (!section) return;
  const stopData = latestDepartures.get(stopName);
  if (!stopData) return;
  const tbody = section.querySelector(".departures-table tbody");
  if (!tbody) return;
  renderDepartures(tbody, stopData);
}

// ---------------------------------------------------------------------------
// Filter panel
// ---------------------------------------------------------------------------
function buildFilterPanel(stopName) {
  const panel = document.createElement("div");
  panel.className = "filter-panel";
  panel.hidden = true;
  panel.dataset.filterFor = stopName;
  return panel;
}

function populateFilterPanel(panel, stopName) {
  panel.innerHTML = "";
  const kv = stopKnownValues.get(stopName) || { lines: new Set(), directions: new Set() };
  const filters = getOrInitFilters(stopName);

  if (kv.lines.size > 0) {
    const label = document.createElement("div");
    label.className = "filter-section-label";
    label.textContent = "Linien";
    panel.appendChild(label);

    const group = document.createElement("div");
    group.className = "filter-checkbox-group";
    for (const line of [...kv.lines].sort()) {
      group.appendChild(buildCheckbox(stopName, "lines", line, filters.lines[line] !== false));
    }
    panel.appendChild(group);
  }

  if (kv.directions.size > 0) {
    const label = document.createElement("div");
    label.className = "filter-section-label";
    label.textContent = "Richtungen";
    panel.appendChild(label);

    const group = document.createElement("div");
    group.className = "filter-checkbox-group";
    for (const dir of [...kv.directions].sort()) {
      group.appendChild(buildCheckbox(stopName, "directions", dir, filters.directions[dir] !== false));
    }
    panel.appendChild(group);
  }

  if (kv.lines.size === 0 && kv.directions.size === 0) {
    const msg = document.createElement("p");
    msg.style.color = "var(--text-dim)";
    msg.style.fontSize = "0.85rem";
    msg.textContent = "Noch keine Daten empfangen.";
    panel.appendChild(msg);
  }
}

function buildCheckbox(stopName, category, value, checked) {
  const labelEl = document.createElement("label");
  labelEl.className = "filter-checkbox-label";

  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = checked;
  input.addEventListener("change", () => {
    const f = getOrInitFilters(stopName);
    f[category][value] = input.checked;
    saveFilters(stopName, f);
    applyFiltersToSection(stopName);
  });

  labelEl.appendChild(input);
  labelEl.appendChild(document.createTextNode(value));
  return labelEl;
}

function toggleFilterPanel(section) {
  const stopName = section.dataset.stopName;
  const panel = section.querySelector(".filter-panel");
  if (!panel) return;
  const isOpen = !panel.hidden;

  // Close all open panels
  document.querySelectorAll(".filter-panel").forEach(p => { p.hidden = true; });

  if (!isOpen) {
    populateFilterPanel(panel, stopName);
    panel.hidden = false;
  }
}

// Close panels when clicking outside any stop section
document.addEventListener("click", (e) => {
  if (!e.target.closest(".stop-section")) {
    document.querySelectorAll(".filter-panel").forEach(p => { p.hidden = true; });
  }
});

// ---------------------------------------------------------------------------
// Inline stop rename
// ---------------------------------------------------------------------------
function activateEditMode(section, stopIndex) {
  const sectionHeader = section.querySelector(".section-header");
  const nameLabel = sectionHeader.querySelector(".stop-name-label");
  const editBtn = sectionHeader.querySelector(".edit-btn");
  const filterBtn = sectionHeader.querySelector(".filter-btn");

  const originalName = nameLabel.textContent;

  const input = document.createElement("input");
  input.type = "text";
  input.className = "stop-name-input";
  input.value = originalName;
  sectionHeader.replaceChild(input, nameLabel);

  editBtn.disabled = true;
  filterBtn.disabled = true;

  let submitted = false;

  function clearError() {
    const err = sectionHeader.querySelector(".edit-error");
    if (err) err.remove();
  }

  function restoreLabel() {
    clearError();
    if (sectionHeader.contains(input)) {
      sectionHeader.replaceChild(nameLabel, input);
    }
    editBtn.disabled = false;
    filterBtn.disabled = false;
  }

  function cancelEdit() {
    restoreLabel();
  }

  async function confirmEdit() {
    if (submitted) return;
    const newName = input.value.trim();
    if (!newName || newName === originalName) {
      restoreLabel();
      return;
    }
    submitted = true;
    input.disabled = true;
    clearError();

    try {
      const res = await fetch(`/api/stops/${stopIndex}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: newName }),
      });

      if (res.ok) {
        section.dataset.stopName = newName;
        nameLabel.textContent = newName;
        restoreLabel();
      } else {
        const data = await res.json().catch(() => ({}));
        const errMsg = data.detail || `Fehler ${res.status}`;
        submitted = false;
        input.disabled = false;
        const errEl = document.createElement("span");
        errEl.className = "edit-error";
        errEl.textContent = errMsg;
        sectionHeader.appendChild(errEl);
        input.focus();
      }
    } catch {
      submitted = false;
      input.disabled = false;
      const errEl = document.createElement("span");
      errEl.className = "edit-error";
      errEl.textContent = "Verbindungsfehler";
      sectionHeader.appendChild(errEl);
      input.focus();
    }
  }

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      confirmEdit();
    } else if (e.key === "Escape") {
      cancelEdit();
    }
  });

  input.addEventListener("blur", () => {
    setTimeout(() => {
      if (!input.disabled) {
        confirmEdit();
      }
    }, 150);
  });

  input.focus();
  input.select();
}

// ---------------------------------------------------------------------------
// Delete stop
// ---------------------------------------------------------------------------
function activateDeleteConfirm(section, stopIndex) {
  const sectionHeader = section.querySelector(".section-header");
  const editBtn = sectionHeader.querySelector(".edit-btn");
  const filterBtn = sectionHeader.querySelector(".filter-btn");
  const deleteBtn = sectionHeader.querySelector(".delete-btn");

  editBtn.disabled = true;
  filterBtn.disabled = true;
  deleteBtn.disabled = true;

  const confirmMsg = document.createElement("span");
  confirmMsg.className = "delete-confirm-msg";
  confirmMsg.textContent = "Entfernen?";

  const yesBtn = document.createElement("button");
  yesBtn.className = "icon-btn";
  yesBtn.textContent = "✓";

  const noBtn = document.createElement("button");
  noBtn.className = "icon-btn";
  noBtn.textContent = "✗";

  sectionHeader.appendChild(confirmMsg);
  sectionHeader.appendChild(yesBtn);
  sectionHeader.appendChild(noBtn);

  function restoreHeader() {
    confirmMsg.remove();
    yesBtn.remove();
    noBtn.remove();
    editBtn.disabled = false;
    filterBtn.disabled = false;
    deleteBtn.disabled = false;
  }

  noBtn.addEventListener("click", restoreHeader);

  yesBtn.addEventListener("click", async () => {
    yesBtn.disabled = true;
    noBtn.disabled = true;
    try {
      const res = await fetch(`/api/stops/${stopIndex}`, { method: "DELETE" });
      if (res.ok) {
        section.remove();
        // Server also broadcasts, so remaining sections re-render with correct indices
      } else {
        const data = await res.json().catch(() => ({}));
        confirmMsg.className = "edit-error";
        confirmMsg.textContent = data.detail || `Fehler ${res.status}`;
        yesBtn.remove();
        noBtn.remove();
        editBtn.disabled = false;
        filterBtn.disabled = false;
        deleteBtn.disabled = false;
      }
    } catch {
      confirmMsg.className = "edit-error";
      confirmMsg.textContent = "Verbindungsfehler";
      yesBtn.remove();
      noBtn.remove();
      editBtn.disabled = false;
      filterBtn.disabled = false;
      deleteBtn.disabled = false;
    }
  });
}

// ---------------------------------------------------------------------------
// Add stop bar
// ---------------------------------------------------------------------------
function initAddStopBar() {
  if (_singleStopIndex !== null) return;
  const board = document.getElementById("board");
  const footer = board.querySelector("footer");
  const bar = document.createElement("div");
  bar.id = "add-stop-bar";
  bar.className = "add-stop-bar";
  board.insertBefore(bar, footer);
  resetAddBar();
}

function resetAddBar() {
  const bar = document.getElementById("add-stop-bar");
  if (!bar) return;
  bar.innerHTML = "";
  const btn = document.createElement("button");
  btn.className = "add-stop-btn";
  btn.textContent = "+ Haltestelle hinzufügen";
  btn.addEventListener("click", activateAddMode);
  bar.appendChild(btn);
}

function activateAddMode() {
  const bar = document.getElementById("add-stop-bar");
  bar.innerHTML = "";

  const input = document.createElement("input");
  input.type = "text";
  input.className = "add-stop-input";
  input.placeholder = "Haltestelle eingeben …";

  const confirmBtn = document.createElement("button");
  confirmBtn.className = "icon-btn";
  confirmBtn.textContent = "✓";
  confirmBtn.title = "Hinzufügen";

  const cancelBtn = document.createElement("button");
  cancelBtn.className = "icon-btn";
  cancelBtn.textContent = "✗";
  cancelBtn.title = "Abbrechen";

  bar.appendChild(input);
  bar.appendChild(confirmBtn);
  bar.appendChild(cancelBtn);

  input.focus();

  cancelBtn.addEventListener("click", resetAddBar);
  confirmBtn.addEventListener("click", () => doAddStop(input.value));

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      doAddStop(input.value);
    } else if (e.key === "Escape") {
      resetAddBar();
    }
  });
}

async function doAddStop(rawName) {
  const name = rawName.trim();
  if (!name) return;

  const bar = document.getElementById("add-stop-bar");
  const input = bar.querySelector(".add-stop-input");
  if (!input) return;
  input.disabled = true;

  // Remove any previous error
  const prevErr = bar.querySelector(".edit-error");
  if (prevErr) prevErr.remove();

  try {
    const res = await fetch("/api/stops", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });

    if (res.ok) {
      resetAddBar();
      // DOM will update on next WS broadcast triggered by the server
    } else {
      const data = await res.json().catch(() => ({}));
      input.disabled = false;
      const errEl = document.createElement("span");
      errEl.className = "edit-error";
      errEl.textContent = data.detail || `Fehler ${res.status}`;
      bar.appendChild(errEl);
      input.focus();
    }
  } catch {
    input.disabled = false;
    const errEl = document.createElement("span");
    errEl.className = "edit-error";
    errEl.textContent = "Verbindungsfehler";
    bar.appendChild(errEl);
    input.focus();
  }
}

// ---------------------------------------------------------------------------
// Holiday badge
// ---------------------------------------------------------------------------
function buildHolidayBadge(holiday) {
  if (!holiday) return null;

  const badge = document.createElement("span");
  badge.className = "holiday-badge";
  badge.textContent = "🏖 Schulferien";

  // Tooltip: holiday name + end date formatted as dd.MM.
  let tooltip = holiday.name || "Schulferien";
  if (holiday.end_date) {
    try {
      const end = new Date(holiday.end_date + "T00:00:00");
      const formatted = end.toLocaleDateString("de-DE", {
        timeZone: "Europe/Berlin",
        day: "2-digit",
        month: "2-digit",
      });
      tooltip += ` — bis ${formatted}`;
    } catch { /* leave tooltip without date */ }
  }
  badge.title = tooltip;

  return badge;
}

// ---------------------------------------------------------------------------
// Weather widget
// ---------------------------------------------------------------------------
const WEATHER_ICONS = {
  clear: "☀",
  cloudy: "⛅",
  fog: "≡",
  rain: "🌧",
  snow: "❄",
  thunderstorm: "⛈",
};

function buildWeatherWidget(weather) {
  if (!weather) return null;

  const widget = document.createElement("span");
  widget.className = "weather-widget";

  const icon = WEATHER_ICONS[weather.condition] || "~";
  const temp = weather.temperature_c !== null && weather.temperature_c !== undefined
    ? `${Math.round(weather.temperature_c)}°C`
    : "";

  const iconSpan = document.createElement("span");
  iconSpan.className = "weather-icon";
  iconSpan.textContent = icon;

  const tempSpan = document.createElement("span");
  tempSpan.className = "weather-temp";
  tempSpan.textContent = temp;

  widget.appendChild(iconSpan);
  if (temp) widget.appendChild(tempSpan);

  // Tooltip with more detail
  const precip = weather.precipitation_mm !== null && weather.precipitation_mm !== undefined
    ? `  ${weather.precipitation_mm} mm/h`
    : "";
  widget.title = `${weather.condition}${precip}`;

  return widget;
}

// ---------------------------------------------------------------------------
// Departure row builder
// ---------------------------------------------------------------------------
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
    return new Date(isoStr).toLocaleTimeString("de-DE", {
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "Europe/Berlin",
    });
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
initAddStopBar();
connect();
