// Owner Command Center Renderer (Sidebar sections, Leaflet Maps, Risk Bars & Inspector Drawer)

import { authFetch, escapeHtml } from "./api.js";
import { OWNER_API_BASE } from "./config.js";
import { renderLeafletFleetMap } from "./map_view.js";

const ownerUiState = {
  vehicleSearch: "",
  vehicleStatus: "all",
  docSearch: "",
  docStatus: "all",
  latestOverview: null,
  latestCompliance: null,
};

function healthBadge(s) {
  if (s === "red") return `<span class="badge badge-rose">RED URGENT</span>`;
  if (s === "amber") return `<span class="badge badge-amber">WARNING</span>`;
  return `<span class="badge badge-emerald">HEALTHY</span>`;
}

function docBadge(s) {
  if (s === "expired") return `<span class="badge badge-rose">EXPIRED</span>`;
  if (s === "expiring_soon") return `<span class="badge badge-amber">EXPIRING SOON</span>`;
  return `<span class="badge badge-emerald">VALID</span>`;
}

function riskBarHtml(score) {
  const val = Math.max(0, Math.min(100, Number(score || 0)));
  const color = val >= 78 ? "var(--rose)" : val >= 45 ? "var(--amber)" : "var(--emerald)";
  return `
    <div class="risk-bar-wrap">
      <div class="risk-track"><div class="risk-fill" style="width:${val}%;background:${color};"></div></div>
      <span class="mono" style="font-size:0.78rem;color:${color};font-weight:600;">${val.toFixed(0)}/100</span>
    </div>
  `;
}

export function openVehicleInspector(v) {
  const drawer = document.getElementById("vehicle-drawer");
  const backdrop = document.getElementById("drawer-backdrop");
  const badge = document.getElementById("drawer-status-badge");
  badge.className = `badge ${v.health_status === "red" ? "badge-rose" : v.health_status === "amber" ? "badge-amber" : "badge-emerald"}`;
  badge.textContent = v.health_status === "red" ? "RED URGENT" : v.health_status === "amber" ? "WARNING" : "HEALTHY";

  document.getElementById("drawer-vehicle-plate").textContent = v.vehicle_number;
  document.getElementById("drawer-vehicle-sub").textContent = `${v.model} (${v.axle_type}) • ${v.driver_name || "Unassigned"} (${v.driver_phone || ""})`;

  document.getElementById("drawer-body").innerHTML = `
    <div class="drawer-stat-grid">
      <div class="drawer-stat"><span>Engine Heat</span><strong>${Number(v.engine_temp_c).toFixed(1)} &deg;C</strong></div>
      <div class="drawer-stat"><span>Coolant Temp</span><strong>${Number(v.coolant_temp_c).toFixed(1)} &deg;C</strong></div>
      <div class="drawer-stat"><span>Oil Pressure</span><strong>${Number(v.oil_pressure_psi).toFixed(1)} PSI</strong></div>
      <div class="drawer-stat"><span>Battery / Speed</span><strong>${Number(v.battery_voltage).toFixed(1)}V &bull; ${Number(v.speed_kmh).toFixed(0)} km/h</strong></div>
    </div>

    <div class="card" style="padding:12px;background:#0c0c0e;">
      <div class="kpi-top-row"><span>ML PREDICTIVE RISK &amp; RUL</span><span class="mono">${v.estimated_rul_hours}h RUL</span></div>
      <div style="margin:8px 0;">${riskBarHtml(v.risk_score)}</div>
      <div style="font-size:0.8rem;color:var(--text-secondary);">${escapeHtml(v.recommendation)}</div>
    </div>

    <div class="card" style="padding:12px;background:#0c0c0e;">
      <div class="kpi-top-row"><span>ACTIVE ROUTE A &rarr; B</span><span class="mono">${escapeHtml(v.active_job_code || "--")}</span></div>
      <div style="margin-top:6px;font-weight:600;font-size:0.84rem;">${escapeHtml(v.origin_name || "--")} &rarr; ${escapeHtml(v.destination_name || "--")}</div>
      <div style="margin-top:4px;font-size:0.78rem;color:${v.off_route ? "#fb7185" : "var(--text-muted)"};">
        Corridor Deviation: <span class="mono">${Number(v.route_deviation_km || 0).toFixed(2)} km</span> ${v.off_route ? "(OFF ROUTE)" : "(On Corridor)"}
      </div>
    </div>

    <div class="card" style="padding:12px;background:#0c0c0e;">
      <div class="kpi-top-row" style="margin-bottom:8px;"><span>COMPLIANCE SNAPSHOT</span><span class="mono">${v.doc_warnings} warn</span></div>
      ${(v.documents || [])
        .map(
          (d) => `
          <div style="display:flex;justify-content:space-between;align-items:center;padding:4px 0;font-size:0.78rem;border-bottom:1px solid var(--border-subtle);">
            <span class="mono">${escapeHtml(d.doc_type)}</span>
            <span class="mono" style="color:var(--text-muted);">${escapeHtml(d.expiry_date)}</span>
            ${docBadge(d.status)}
          </div>
        `
        )
        .join("")}
    </div>
  `;

  backdrop.classList.remove("hidden");
  drawer.classList.remove("hidden");
}

function renderAlertsList(container, alerts, onRefresh) {
  if (!alerts.length) {
    container.innerHTML = `<p class="card-desc">No active escalated alerts. All vehicles operating within safe parameters.</p>`;
    return;
  }
  container.innerHTML = alerts
    .map(
      (a) => `
      <div class="alert-row-card sev-${escapeHtml(a.severity)}">
        <div class="alert-head-line">
          <span class="mono" style="font-weight:700;font-size:0.86rem;">${escapeHtml(a.vehicle_number)}</span>
          <span class="badge ${a.severity === "red_urgent" ? "badge-rose" : "badge-amber"}">${escapeHtml(a.severity === "red_urgent" ? "RED URGENT" : "WARNING")}</span>
        </div>
        <div style="font-weight:600;font-size:0.84rem;margin-bottom:4px;">${escapeHtml(a.title)}</div>
        <p class="alert-summary">${escapeHtml(a.message)}</p>
        <div class="alert-foot-line">
          <a class="call-link" href="tel:${escapeHtml(a.driver_phone || "")}">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/></svg>
            ${escapeHtml(a.driver_name || a.driver_code || "--")} <span class="mono">${escapeHtml(a.driver_phone || "")}</span>
          </a>
          <button class="btn btn-outline btn-sm resolve-alert-btn" data-id="${a.id}">Resolve &amp; Dispatch</button>
        </div>
      </div>
    `
    )
    .join("");

  container.querySelectorAll(".resolve-alert-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await authFetch(`${OWNER_API_BASE}/api/owner/alerts/${btn.getAttribute("data-id")}/resolve`, { method: "POST" });
      onRefresh();
    });
  });
}

function renderVehiclesTable() {
  const overview = ownerUiState.latestOverview;
  if (!overview) return;
  const q = ownerUiState.vehicleSearch.toLowerCase();
  const st = ownerUiState.vehicleStatus;

  const filtered = overview.vehicles.filter((v) => {
    const matchStatus = st === "all" || v.health_status === st;
    const text = `${v.vehicle_number} ${v.model} ${v.driver_name || ""} ${v.origin_name || ""} ${v.destination_name || ""}`.toLowerCase();
    return matchStatus && (!q || text.includes(q));
  });

  const tbody = document.querySelector("#owner-fleet-table tbody");
  tbody.innerHTML = filtered
    .map(
      (v) => `
      <tr data-plate="${escapeHtml(v.vehicle_number)}">
        <td>
          <div class="mono" style="font-weight:700;">${escapeHtml(v.vehicle_number)}</div>
          <div class="card-desc">${escapeHtml(v.model)} &bull; <span class="mono">${escapeHtml(v.axle_type)}</span></div>
        </td>
        <td>${healthBadge(v.health_status)}</td>
        <td>
          <div style="font-weight:500;">${escapeHtml(v.driver_name || "Unassigned")}</div>
          <div class="card-desc mono">${escapeHtml(v.driver_phone || "")}</div>
        </td>
        <td>
          <div class="mono" style="font-size:0.78rem;">${escapeHtml(v.active_job_code || "--")}</div>
          <div class="card-desc">${escapeHtml(v.origin_name || "")} &rarr; ${escapeHtml(v.destination_name || "")}</div>
        </td>
        <td class="mono">
          <div>${Number(v.engine_temp_c).toFixed(1)}&deg;C / ${Number(v.coolant_temp_c).toFixed(1)}&deg;C</div>
          <div class="card-desc">${Number(v.speed_kmh).toFixed(0)} km/h</div>
        </td>
        <td>${riskBarHtml(v.risk_score)}</td>
        <td>
          ${v.doc_warnings > 0 ? `<span class="badge badge-amber">${v.doc_warnings} Warn</span>` : `<span class="badge badge-emerald">All OK</span>`}
        </td>
      </tr>
    `
    )
    .join("");

  tbody.querySelectorAll("tr").forEach((tr) => {
    tr.addEventListener("click", () => {
      const plate = tr.getAttribute("data-plate");
      const veh = overview.vehicles.find((x) => x.vehicle_number === plate);
      if (veh) openVehicleInspector(veh);
    });
  });
}

function renderComplianceTable() {
  const comp = ownerUiState.latestCompliance;
  if (!comp) return;
  const q = ownerUiState.docSearch.toLowerCase();
  const st = ownerUiState.docStatus;

  const filtered = comp.documents.filter((d) => {
    const matchStatus = st === "all" || d.status === st;
    const text = `${d.vehicle_number} ${d.doc_type} ${d.document_number}`.toLowerCase();
    return matchStatus && (!q || text.includes(q));
  });

  document.querySelector("#owner-docs-table tbody").innerHTML = filtered
    .map(
      (d) => `
      <tr>
        <td class="mono" style="font-weight:700;">${escapeHtml(d.vehicle_number)}</td>
        <td class="mono">${escapeHtml(d.doc_type)}</td>
        <td class="mono" style="color:var(--text-secondary);">${escapeHtml(d.document_number)}</td>
        <td class="mono" style="color:var(--text-muted);">${escapeHtml(d.issued_date)}</td>
        <td class="mono">${escapeHtml(d.expiry_date)}</td>
        <td>${docBadge(d.status)}</td>
      </tr>
    `
    )
    .join("");
}

export function bindOwnerFilterControls(onRefresh) {
  document.getElementById("vehicle-search").addEventListener("input", (e) => {
    ownerUiState.vehicleSearch = e.target.value;
    renderVehiclesTable();
  });
  document.querySelectorAll("#vehicle-filter-pills .pill-filter").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#vehicle-filter-pills .pill-filter").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      ownerUiState.vehicleStatus = btn.getAttribute("data-val");
      renderVehiclesTable();
    });
  });

  document.getElementById("doc-search").addEventListener("input", (e) => {
    ownerUiState.docSearch = e.target.value;
    renderComplianceTable();
  });
  document.querySelectorAll("#doc-filter-pills .pill-filter").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#doc-filter-pills .pill-filter").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      ownerUiState.docStatus = btn.getAttribute("data-val");
      renderComplianceTable();
    });
  });

  ["owner-hist-truck", "owner-hist-status"].forEach((id) => {
    document.getElementById(id).addEventListener("change", onRefresh);
  });

  const closeDrawer = () => {
    document.getElementById("vehicle-drawer").classList.add("hidden");
    document.getElementById("drawer-backdrop").classList.add("hidden");
  };
  document.getElementById("drawer-close-btn").addEventListener("click", closeDrawer);
  document.getElementById("drawer-backdrop").addEventListener("click", closeDrawer);
}

export async function renderOwnerCommandCenter(onRefresh, onJumpToAlerts) {
  const histTruck = document.getElementById("owner-hist-truck").value;
  const histStatus = document.getElementById("owner-hist-status").value;

  const [overview, compliance, history] = await Promise.all([
    authFetch(`${OWNER_API_BASE}/api/owner/overview`),
    authFetch(`${OWNER_API_BASE}/api/owner/compliance`),
    authFetch(`${OWNER_API_BASE}/api/owner/history?vehicle_number=${encodeURIComponent(histTruck)}&job_status=${encodeURIComponent(histStatus)}`),
  ]);

  ownerUiState.latestOverview = overview;
  ownerUiState.latestCompliance = compliance;

  const k = overview.kpis;
  const navAlertBadge = document.getElementById("nav-alert-badge");
  if (k.escalated_alerts_count > 0) {
    navAlertBadge.textContent = k.escalated_alerts_count;
    navAlertBadge.classList.remove("hidden");
  } else {
    navAlertBadge.classList.add("hidden");
  }

  // 5 Compact KPI Cards
  document.getElementById("owner-kpis").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-top-row"><span>Active Fleet</span><span>&#9679;</span></div>
      <div class="kpi-num">${k.total_vehicles}</div>
      <div class="kpi-foot"><span class="trend-up">${k.green_healthy_count} healthy</span> &bull; ${k.amber_warning_count} warning</div>
    </div>
    <div class="kpi-card ${k.red_urgent_count > 0 ? "kpi-urgent-top" : ""}">
      <div class="kpi-top-row"><span>Red Status (Urgent)</span><span style="color:var(--rose);">!</span></div>
      <div class="kpi-num" style="color:${k.red_urgent_count > 0 ? "var(--rose)" : "var(--emerald)"}">${k.red_urgent_count}</div>
      <div class="kpi-foot">${k.red_urgent_count > 0 ? '<span class="trend-warn">Immediate service required</span>' : "Zero critical faults"}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-top-row"><span>Escalated Alerts</span><span>&#9888;</span></div>
      <div class="kpi-num">${k.escalated_alerts_count}</div>
      <div class="kpi-foot">Synced from ML Worker</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-top-row"><span>PUC &amp; RC Warnings</span><span>&#9745;</span></div>
      <div class="kpi-num" style="color:${k.doc_warnings_count > 0 ? "var(--amber)" : "var(--emerald)"}">${k.doc_warnings_count}</div>
      <div class="kpi-foot">Expired or &le;15d left</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-top-row"><span>Avg Fleet Risk</span><span>%</span></div>
      <div class="kpi-num">${k.avg_fleet_risk}<span style="font-size:0.95rem;color:var(--text-muted);">/100</span></div>
      <div class="kpi-foot">Predictive Risk Index</div>
    </div>
  `;

  // Maps (Overview + Fullscreen)
  const mapCallbacks = {
    onInspect: (v) => openVehicleInspector(v),
    onDispatch: () => onJumpToAlerts(),
  };
  renderLeafletFleetMap("owner-overview-map", "overview-map-card", overview.vehicles, mapCallbacks);
  renderLeafletFleetMap("owner-fullscreen-map", "fullscreen-map-card", overview.vehicles, mapCallbacks);

  // Alerts Feeds
  renderAlertsList(document.getElementById("owner-overview-alerts"), overview.escalated_alerts, onRefresh);
  renderAlertsList(document.getElementById("owner-alerts-full"), overview.escalated_alerts, onRefresh);

  // Tables
  renderVehiclesTable();
  renderComplianceTable();

  const truckSel = document.getElementById("owner-hist-truck");
  if (truckSel.options.length <= 1) {
    overview.vehicles.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v.vehicle_number;
      opt.textContent = v.vehicle_number;
      truckSel.appendChild(opt);
    });
  }

  document.querySelector("#owner-attendance-table tbody").innerHTML = overview.attendance_mirror
    .map(
      (a) => `
      <tr>
        <td><strong>${escapeHtml(a.driver_name || a.driver_code)}</strong></td>
        <td class="mono">${escapeHtml(a.vehicle_number || "--")}</td>
        <td class="mono">${escapeHtml(a.attendance_date)}</td>
        <td><span class="badge ${a.status === "absent" ? "badge-rose" : "badge-emerald"}">${escapeHtml(a.status)}</span></td>
        <td class="card-desc">${escapeHtml(a.notes || "")}</td>
      </tr>
    `
    )
    .join("");

  document.querySelector("#owner-driver-km-table tbody").innerHTML = history.driver_km_summary
    .map(
      (d) => `
      <tr>
        <td><strong>${escapeHtml(d.full_name)}</strong> <span class="mono card-desc">(${escapeHtml(d.driver_code)})</span></td>
        <td class="mono">${d.total_jobs}</td>
        <td class="mono">${Number(d.total_km_driven).toLocaleString("en-IN")} km</td>
        <td><span class="badge ${d.safety_score >= 85 ? "badge-emerald" : "badge-amber"}">${d.safety_score}</span></td>
      </tr>
    `
    )
    .join("");

  document.querySelector("#owner-jobs-table tbody").innerHTML = history.jobs
    .map(
      (j) => `
      <tr>
        <td><span class="mono" style="font-weight:600;">${escapeHtml(j.job_code)}</span><div class="card-desc">${escapeHtml(j.cargo_type)}</div></td>
        <td class="mono">${escapeHtml(j.vehicle_number)}</td>
        <td>${escapeHtml(j.driver_name || j.driver_code)}</td>
        <td>${escapeHtml(j.origin_name)} &rarr; ${escapeHtml(j.destination_name)}</td>
        <td class="mono">${Number(j.actual_distance_km).toFixed(1)}/${j.planned_distance_km}</td>
        <td><span class="badge ${j.status === "active" ? "badge-amber" : "badge-emerald"}">${escapeHtml(j.status)}</span></td>
      </tr>
    `
    )
    .join("");

  document.querySelector("#owner-maint-table tbody").innerHTML = history.maintenance_logs
    .map(
      (m) => `
      <tr>
        <td class="mono">${escapeHtml(m.service_date)}</td>
        <td class="mono" style="font-weight:600;">${escapeHtml(m.vehicle_number)}</td>
        <td>${escapeHtml(m.component)}</td>
        <td><span class="badge badge-amber">${escapeHtml(m.service_type)}</span></td>
        <td class="mono">&#8377;${Number(m.cost_inr).toLocaleString("en-IN")}</td>
        <td class="card-desc">${escapeHtml(m.notes)}</td>
      </tr>
    `
    )
    .join("");
}
