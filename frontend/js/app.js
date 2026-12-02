// Application Controller: Split-Screen Auth, Sidebar Navigation, Live WebSockets & Drawers

import { authFetch, connectServiceSocket, escapeHtml } from "./api.js";
import { clearSession, DRIVER_API_BASE, getSession, OWNER_API_BASE, setSession } from "./config.js";
import { calculateAndSaveToll, initDriverTollCorridors, renderDriverCoPilot } from "./driver_view.js";
import { invalidateAllMaps } from "./map_view.js";
import { bindOwnerFilterControls, renderOwnerCommandCenter } from "./owner_view.js";

const SECTION_META = {
  "owner-overview": ["Overview", "Fleet predictive health, live map & critical alerts"],
  "owner-map": ["Live Fleet Map", "Full-screen highway corridor telemetry"],
  "owner-vehicles": ["Vehicles & Telemetry", "Searchable fleet roster & vehicle inspector"],
  "owner-alerts": ["Alerts & Dispatch", "Escalated Red Status & roadside dispatch feed"],
  "owner-compliance": ["Compliance", "PUC, RC, Insurance, Fitness & Permit tracking"],
  "owner-drivers": ["Drivers & History", "Attendance, KM accountability & maintenance audit"],
  "driver-overview": ["Co-Pilot Overview", "Live OBD-II thermal telemetry & shift attendance"],
  "driver-route": ["Route A-to-B Nav", "Active corridor tracking & deviation guard"],
  "driver-compliance": ["Docs & Challans", "Pre-trip expiry verification & e-Challan ledger"],
  "driver-tolls": ["Toll Calculator", "NHAI plaza estimates & fuel cost calculator"],
};

let authRole = "owner";
let closeSocket = null;
let activeSection = "owner-overview";

function showToast(title, body, isRose = false) {
  const container = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${isRose ? "rose" : ""}`;
  el.innerHTML = `<strong>${escapeHtml(title)}</strong><div style="margin-top:3px;color:var(--text-secondary);">${escapeHtml(body)}</div>`;
  container.prepend(el);
  setTimeout(() => el.remove(), 6000);
}

function setAuthRoleTab(role) {
  authRole = role;
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-auth-role") === role);
  });
  const submitBtn = document.getElementById("login-submit-btn");
  const identInput = document.getElementById("login-identifier");
  if (role === "owner") {
    submitBtn.textContent = "Continue to Owner Command Center";
    identInput.placeholder = "owner@fleetai.com or OWN-1001";
  } else {
    submitBtn.textContent = "Continue to Driver Co-Pilot Portal";
    identInput.placeholder = "driver@fleetai.com or DRV-2001";
  }
}

function switchSection(sectionId) {
  activeSection = sectionId;
  document.querySelectorAll(".page-section").forEach((sec) => {
    sec.classList.toggle("hidden", sec.id !== `sec-${sectionId}`);
  });
  document.querySelectorAll(".nav-item").forEach((item) => {
    item.classList.toggle("active", item.getAttribute("data-section") === sectionId);
  });
  const [title, sub] = SECTION_META[sectionId] || ["Dashboard", ""];
  document.getElementById("page-title").textContent = title;
  document.getElementById("page-subtitle").textContent = sub;

  if (sectionId === "owner-overview" || sectionId === "owner-map") {
    invalidateAllMaps();
  }
}

async function enterAuthenticatedWorkspace(session) {
  document.getElementById("auth-gateway").classList.add("hidden");
  document.getElementById("app-shell").classList.remove("hidden");

  const initials = (session.user.full_name || "U")
    .split(" ")
    .map((p) => p[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
  document.getElementById("profile-avatar").textContent = initials;
  document.getElementById("profile-name").textContent = session.user.full_name;
  document.getElementById("dropdown-fullname").textContent = session.user.full_name;

  if (closeSocket) {
    closeSocket();
    closeSocket = null;
  }

  if (session.role === "owner") {
    document.getElementById("sidebar-role-tag").textContent = "OWNER";
    document.getElementById("dropdown-sub").textContent = `${session.user.login_id} • ${session.user.company_name}`;
    document.getElementById("owner-nav").classList.remove("hidden");
    document.getElementById("driver-nav").classList.add("hidden");
    document.getElementById("owner-reset-btn").classList.remove("hidden");
    document.getElementById("sim-drawer-toggle").classList.add("hidden");
    document.getElementById("sim-drawer").classList.add("hidden");

    switchSection("owner-overview");
    const refreshOwner = () =>
      renderOwnerCommandCenter(refreshOwner, () => switchSection("owner-alerts"));
    await refreshOwner();

    const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${wsProto}//${OWNER_API_BASE ? OWNER_API_BASE.replace(/^https?:\/\//, "") : window.location.host}/ws/owner`;

    closeSocket = connectServiceSocket(
      wsUrl,
      (msg) => {
        if (msg.type === "alert_escalated") {
          showToast(`ALERT ESCALATED: ${msg.data.vehicle_number}`, msg.data.title, msg.data.severity === "red_urgent");
          refreshOwner();
        } else if (msg.type === "attendance_update") {
          showToast("Driver Attendance Synced", `${msg.data.driver_code} -> ${msg.data.status}`);
          refreshOwner();
        } else if (msg.type === "telemetry_snapshot" || msg.type === "trip_update" || msg.type === "owner_alert_resolved") {
          refreshOwner();
        }
      },
      (live) => {
        const pill = document.getElementById("ws-pill");
        pill.className = `sync-pill ${live ? "live" : ""}`;
        document.getElementById("ws-label").textContent = live ? "Owner Live Sync Active" : "Reconnecting...";
      }
    );
  } else {
    document.getElementById("sidebar-role-tag").textContent = "DRIVER";
    document.getElementById("dropdown-sub").textContent = `${session.user.login_id} • ${session.user.assigned_vehicle_number}`;
    document.getElementById("driver-nav").classList.remove("hidden");
    document.getElementById("owner-nav").classList.add("hidden");
    document.getElementById("owner-reset-btn").classList.add("hidden");
    document.getElementById("sim-drawer-toggle").classList.remove("hidden");

    switchSection("driver-overview");
    const refreshDriver = () => renderDriverCoPilot(refreshDriver);
    await initDriverTollCorridors();
    await refreshDriver();
    await calculateAndSaveToll();

    const wsProto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = DRIVER_API_BASE
      ? `ws://${DRIVER_API_BASE.replace(/^https?:\/\//, "")}/ws/driver`
      : `${wsProto}//${window.location.host}/ws/driver`;
    closeSocket = connectServiceSocket(
      wsUrl,
      (msg) => {
        if (msg.type === "driver_telemetry_update" && msg.data?.driver_code === session.user.login_id) {
          if (msg.data.alerts?.length) {
            const top = msg.data.alerts[0];
            showToast(top.title, top.message, top.severity === "red_urgent");
          }
          refreshDriver();
        } else if (msg.type === "attendance_updated" || msg.type === "driver_alert_acknowledged") {
          refreshDriver();
        }
      },
      (live) => {
        const pill = document.getElementById("ws-pill");
        pill.className = `sync-pill ${live ? "live" : ""}`;
        document.getElementById("ws-label").textContent = live ? "Co-Pilot Live Sync Active" : "Reconnecting...";
      }
    );
  }
}

function bindEvents() {
  // Login gateway
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => setAuthRoleTab(btn.getAttribute("data-auth-role")));
  });
  document.getElementById("fill-owner-btn").addEventListener("click", () => {
    setAuthRoleTab("owner");
    document.getElementById("login-identifier").value = "owner@fleetai.com";
    document.getElementById("login-password").value = "Owner@2026";
  });
  document.getElementById("fill-driver-btn").addEventListener("click", () => {
    setAuthRoleTab("driver");
    document.getElementById("login-identifier").value = "driver@fleetai.com";
    document.getElementById("login-password").value = "Driver@2026";
  });

  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("login-error");
    errEl.classList.add("hidden");
    const identifier = document.getElementById("login-identifier").value;
    const password = document.getElementById("login-password").value;

    const url = authRole === "owner" ? `${OWNER_API_BASE}/api/owner/auth/login` : `${DRIVER_API_BASE}/api/driver/auth/login`;
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ identifier, password }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Login failed");

      const session = { role: data.user.role, access_token: data.access_token, user: data.user };
      setSession(session);
      await enterAuthenticatedWorkspace(session);
    } catch (err) {
      errEl.textContent = err.message || "Authentication failed";
      errEl.classList.remove("hidden");
    }
  });

  // Sidebar & Profile Dropdown
  document.getElementById("sidebar-collapse-btn").addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("collapsed");
    invalidateAllMaps();
  });

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchSection(btn.getAttribute("data-section")));
  });

  const ddBtn = document.getElementById("profile-dropdown-btn");
  const ddMenu = document.getElementById("profile-dropdown");
  ddBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    ddMenu.classList.toggle("hidden");
  });
  document.addEventListener("click", () => ddMenu.classList.add("hidden"));

  document.getElementById("logout-btn").addEventListener("click", () => {
    clearSession();
    window.location.reload();
  });

  // Owner controls
  const refreshOwnerNow = () => renderOwnerCommandCenter(refreshOwnerNow, () => switchSection("owner-alerts"));
  bindOwnerFilterControls(refreshOwnerNow);
  document.getElementById("owner-reset-btn").addEventListener("click", async () => {
    await authFetch(`${OWNER_API_BASE}/api/owner/reset-demo`, { method: "POST" });
    showToast("Demo Reset", "owner_fleet.db reset to initial baseline.");
    refreshOwnerNow();
  });

  // Driver controls
  const refreshDriverNow = () => renderDriverCoPilot(refreshDriverNow);
  document.getElementById("drv-checkin-btn").addEventListener("click", async () => {
    await authFetch(`${DRIVER_API_BASE}/api/driver/attendance`, {
      method: "POST",
      body: JSON.stringify({ action: "check_in", notes: "Checked in live from Co-Pilot" }),
    });
    showToast("Checked In", "Attendance saved & synced live to Owner Command Center.");
    refreshDriverNow();
  });
  document.getElementById("drv-checkout-btn").addEventListener("click", async () => {
    await authFetch(`${DRIVER_API_BASE}/api/driver/attendance`, {
      method: "POST",
      body: JSON.stringify({ action: "check_out", notes: "Shift completed from Co-Pilot" }),
    });
    showToast("Checked Out", "Attendance updated & synced to Owner.");
    refreshDriverNow();
  });
  document.getElementById("driver-start-trip-btn").addEventListener("click", async () => {
    const corridor_key = document.getElementById("driver-corridor-select").value;
    await authFetch(`${DRIVER_API_BASE}/api/driver/trip/start`, {
      method: "POST",
      body: JSON.stringify({ corridor_key }),
    });
    showToast("Route Updated", `Switched corridor to ${corridor_key}`);
    refreshDriverNow();
  });
  document.getElementById("driver-toll-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await calculateAndSaveToll();
    showToast("Toll Calculated", "Saved trip toll estimate to driver_ops.db.");
  });

  // Sim Studio Drawer
  const simDrawer = document.getElementById("sim-drawer");
  document.getElementById("sim-drawer-toggle").addEventListener("click", () => simDrawer.classList.toggle("hidden"));
  document.getElementById("sim-drawer-close").addEventListener("click", () => simDrawer.classList.add("hidden"));
  document.querySelectorAll("[data-sim-fault]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const scenario = btn.getAttribute("data-sim-fault");
      const res = await authFetch(`${DRIVER_API_BASE}/api/driver/simulate-fault`, {
        method: "POST",
        body: JSON.stringify({ scenario }),
      });
      document.getElementById("sim-drawer-status").textContent = `Published '${scenario}' (${res.status}) -> MQTT -> ML Worker -> Owner`;
      showToast("Sim Studio Triggered", `Injected '${scenario}' via MQTT`, scenario === "overheat");
    });
  });
}

async function init() {
  bindEvents();
  const existing = getSession();
  if (existing?.access_token) {
    try {
      await enterAuthenticatedWorkspace(existing);
    } catch {
      clearSession();
    }
  }
}

init();
