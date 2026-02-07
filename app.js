const API_BASE = "";

const monitorList = document.getElementById("monitorList");
const monitorForm = document.getElementById("monitorForm");
const demoBtn = document.getElementById("demoBtn");
const simulateBtn = document.getElementById("simulateBtn");
const scrollToCreate = document.getElementById("scrollToCreate");
const toggleOverlay = document.getElementById("toggleOverlay");
const exportBtn = document.getElementById("exportBtn");
const changePill = document.getElementById("changePill");
const changeType = document.getElementById("changeType");
const confidence = document.getElementById("confidence");
const lastChecked = document.getElementById("lastChecked");
const heatmap = document.getElementById("heatmap");

let monitors = [];
let selectedId = null;

async function fetchJSON(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });

  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || response.statusText);
  }

  return response.json();
}

async function refreshMonitors(preferSelectedId = null) {
  try {
    monitors = await fetchJSON("/api/monitors");
    if (preferSelectedId) {
      selectedId = preferSelectedId;
    }
    if (!selectedId || !monitors.some((monitor) => monitor.id === selectedId)) {
      selectedId = monitors[0]?.id || null;
    }
    renderMonitors();
  } catch (error) {
    console.warn("Failed to load monitors", error);
  }
}

function formatRelative(timestamp) {
  if (!timestamp) return "—";
  const diff = Date.now() - timestamp;
  const minutes = Math.round(diff / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  return `${days}d ago`;
}

function formatFrequency(value) {
  if (value === "15m") return "Every 15 min";
  if (value === "hourly") return "Hourly";
  return "Daily";
}

function statusLabel(status) {
  if (status === "paused") return "Paused";
  if (status === "alert") return "Alert";
  if (status === "error") return "Error";
  return "Healthy";
}

function statusClass(status) {
  if (status === "alert") return "alert";
  if (status === "error") return "error";
  return "";
}

function renderMonitors() {
  monitorList.innerHTML = "";

  if (!monitors.length) {
    const empty = document.createElement("div");
    empty.className = "monitor-item";
    empty.innerHTML = "<p>No monitors yet. Add one to see live diffs.</p>";
    monitorList.appendChild(empty);
    updateLivePreview(null);
    return;
  }

  monitors.forEach((monitor) => {
    const item = document.createElement("div");
    item.className = "monitor-item" + (monitor.id === selectedId ? " active" : "");
    item.setAttribute("data-id", monitor.id);

    const header = document.createElement("div");
    header.className = "monitor-row";

    const title = document.createElement("div");
    title.innerHTML = `
      <p class="queue-title">${monitor.url.replace(/^https?:\/\//, "")}</p>
      <p class="monitor-meta">${formatFrequency(monitor.frequency)} · ${
      monitor.viewport === "mobile" ? "Mobile" : "Desktop"
    }</p>
    `;

    const status = document.createElement("span");
    status.className = `status ${statusClass(monitor.status)}`.trim();
    status.textContent = statusLabel(monitor.status);

    header.appendChild(title);
    header.appendChild(status);

    const meta = document.createElement("div");
    meta.className = "monitor-meta";
    meta.textContent = `Last check: ${formatRelative(monitor.lastChecked)}`;

    const actions = document.createElement("div");
    actions.className = "monitor-row";

    const runBtn = document.createElement("button");
    runBtn.className = "ghost";
    runBtn.textContent = "Run check";
    runBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      runCheck(monitor.id);
    });

    const pauseBtn = document.createElement("button");
    pauseBtn.className = "ghost";
    pauseBtn.textContent = monitor.status === "paused" ? "Resume" : "Pause";
    pauseBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      togglePause(monitor.id);
    });

    actions.appendChild(runBtn);
    actions.appendChild(pauseBtn);

    item.appendChild(header);
    item.appendChild(meta);

    if (monitor.status === "error" && monitor.lastError) {
      const errorText = document.createElement("div");
      errorText.className = "monitor-meta error";
      errorText.textContent = `Error: ${monitor.lastError}`;
      item.appendChild(errorText);
    }

    item.appendChild(actions);

    item.addEventListener("click", () => {
      selectedId = monitor.id;
      renderMonitors();
    });

    monitorList.appendChild(item);
  });

  const activeMonitor = monitors.find((monitor) => monitor.id === selectedId);
  updateLivePreview(activeMonitor);
}

async function addMonitor(formData) {
  const payload = {
    url: formData.get("url"),
    frequency: formData.get("frequency"),
    viewport: formData.get("viewport"),
    selector: formData.get("selector") || "",
    ignore: formData.get("ignore") || "",
    sensitivity: Number(formData.get("sensitivity")),
  };

  try {
    const created = await fetchJSON("/api/monitors", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    monitorForm.reset();
    await refreshMonitors(created.id);
  } catch (error) {
    console.warn("Failed to add monitor", error);
  }
}

async function runCheck(id) {
  try {
    const updated = await fetchJSON(`/api/monitors/${id}/check`, { method: "POST" });
    monitors = monitors.map((monitor) => (monitor.id === updated.id ? updated : monitor));
    renderMonitors();
  } catch (error) {
    console.warn("Check failed", error);
  }
}

async function togglePause(id) {
  try {
    const updated = await fetchJSON(`/api/monitors/${id}/toggle`, { method: "POST" });
    monitors = monitors.map((monitor) => (monitor.id === updated.id ? updated : monitor));
    renderMonitors();
  } catch (error) {
    console.warn("Toggle failed", error);
  }
}

async function updateLivePreview(monitor) {
  if (!monitor) {
    changePill.textContent = "No change";
    changePill.classList.remove("alert");
    changeType.textContent = "None detected";
    confidence.textContent = "0%";
    lastChecked.textContent = "—";
    return;
  }

  if (monitor.status === "alert") {
    changePill.textContent = "Change detected";
    changePill.classList.add("alert");
  } else if (monitor.status === "paused") {
    changePill.textContent = "Paused";
    changePill.classList.remove("alert");
  } else if (monitor.status === "error") {
    changePill.textContent = "Check failed";
    changePill.classList.add("alert");
  } else {
    changePill.textContent = "No change";
    changePill.classList.remove("alert");
  }

  changeType.textContent = monitor.changeType || "None detected";
  confidence.textContent = `${monitor.confidence || 0}%`;
  lastChecked.textContent = formatRelative(monitor.lastChecked);
}

async function loadDemo() {
  try {
    monitors = await fetchJSON("/api/demo", { method: "POST" });
    selectedId = monitors[0]?.id || null;
    renderMonitors();
  } catch (error) {
    console.warn("Failed to load demo", error);
  }
}

monitorForm.addEventListener("submit", (event) => {
  event.preventDefault();
  addMonitor(new FormData(monitorForm));
});

demoBtn.addEventListener("click", () => {
  loadDemo();
});

simulateBtn.addEventListener("click", async () => {
  if (!monitors.length) {
    await loadDemo();
    return;
  }
  for (const monitor of monitors) {
    await runCheck(monitor.id);
  }
});

scrollToCreate.addEventListener("click", () => {
  document.getElementById("create").scrollIntoView({ behavior: "smooth" });
});

toggleOverlay.addEventListener("click", () => {
  heatmap.style.opacity = heatmap.style.opacity === "0" ? "0.7" : "0";
});

exportBtn.addEventListener("click", async () => {
  const active = monitors.find((monitor) => monitor.id === selectedId);
  if (!active) return;
  const summary = {
    url: active.url,
    status: active.status,
    changeType: active.changeType,
    confidence: active.confidence,
    lastChecked: active.lastChecked ? new Date(active.lastChecked).toISOString() : null,
    lastError: active.lastError || null,
  };
  try {
    await navigator.clipboard.writeText(JSON.stringify(summary, null, 2));
    exportBtn.textContent = "Copied diff";
    setTimeout(() => (exportBtn.textContent = "Export diff"), 1800);
  } catch (err) {
    exportBtn.textContent = "Copy failed";
    setTimeout(() => (exportBtn.textContent = "Export diff"), 1800);
  }
});

refreshMonitors();
