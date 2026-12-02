// Driver Co-Pilot Portal Renderer (Obsidian & Slate SaaS theme, backed by driver-backend :8002)

import { authFetch, escapeHtml } from "./api.js";
import { renderDriverTelemetryCharts, renderRouteNavCanvas } from "./charts.js";
import { DRIVER_API_BASE } from "./config.js";

function docBadge(s) {
  if (s === "expired") return `<span class="badge badge-rose">EXPIRED</span>`;
  if (s === "expiring_soon") return `<span class="badge badge-amber">EXPIRING SOON</span>`;
  return `<span class="badge badge-emerald">VALID</span>`;
}

export async function initDriverTollCorridors() {
  const sel = document.getElementById("toll-corridor");
  if (sel.options.length > 0) return;
  const { corridors } = await authFetch(`${DRIVER_API_BASE}/api/driver/tolls/corridors`);
  corridors.forEach((c) => {
    const opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = `${c.origin_city} -> ${c.destination_city} (${c.distance_km} km)`;
    sel.appendChild(opt);
  });
  const custom = document.createElement("option");
  custom.value = "custom";
  custom.textContent = "Other / Custom Distance (km)";
  sel.appendChild(custom);
}

export async function calculateAndSaveToll() {
  const corr = document.getElementById("toll-corridor").value;
  const axle = document.getElementById("toll-axle").value;
  const customKm = document.getElementById("toll-custom-km").value;
  const roundTrip = document.getElementById("toll-roundtrip").checked;

  const payload = { axle_type: axle, round_trip: roundTrip };
  if (corr && corr !== "custom") {
    payload.corridor_id = Number(corr);
  } else {
    payload.distance_km = Number(customKm || 240);
  }

  const res = await authFetch(`${DRIVER_API_BASE}/api/driver/tolls/calculate`, {
    method: "POST",
    body: JSON.stringify(payload),
  });

  const plazasHtml = res.plazas
    .map((p) => `<li>${escapeHtml(p.name)} (<span class="mono">km ${p.km}</span>): <strong class="mono">&#8377;${p.fee_inr}</strong></li>`)
    .join("");

  document.getElementById("driver-toll-result").innerHTML = `
    <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
      <span><strong>${escapeHtml(res.highway)}</strong> (<span class="mono">${res.distance_km} km</span>)</span>
      <span class="badge badge-emerald">Saved Toll: &#8377;${Number(res.total_toll_inr).toLocaleString("en-IN")}</span>
    </div>
    <ul style="margin:6px 0 8px 18px;padding:0;color:var(--text-secondary);">${plazasHtml}</ul>
    <div class="card-desc">
      Diesel (${res.estimated_fuel_liters} L): <strong class="mono">&#8377;${Number(res.estimated_fuel_cost_inr).toLocaleString("en-IN")}</strong>
      &bull; Total Trip Cost: <strong class="mono">&#8377;${Number(res.total_trip_cost_inr).toLocaleString("en-IN")}</strong>
    </div>
  `;
}

export async function renderDriverCoPilot(onRefresh) {
  const data = await authFetch(`${DRIVER_API_BASE}/api/driver/me`);
  const p = data.profile;
  const tel = data.latest_telemetry || {};
  const pred = data.prediction || { health_status: "green", risk_score: 12, estimated_rul_hours: 460, recommendation: "Nominal" };

  const corrSel = document.getElementById("driver-corridor-select");
  if (corrSel.options.length === 0) {
    data.available_corridors.forEach((key) => {
      const opt = document.createElement("option");
      opt.value = key;
      opt.textContent = key;
      corrSel.appendChild(opt);
    });
  }

  const bannerEl = document.getElementById("driver-urgent-banner");
  if (!data.alerts.length) {
    bannerEl.innerHTML = "";
  } else {
    bannerEl.innerHTML = data.alerts
      .map((a) => {
        const isRed = a.severity === "red_urgent";
        return `
          <div class="${isRed ? "urgent-banner" : "alert-row-card sev-warning"}" style="margin-bottom:10px;">
            <div>
              <h4>${isRed ? "RED URGENT MAINTENANCE: " : "CO-PILOT ALERT: "}${escapeHtml(a.title)}</h4>
              <p>${escapeHtml(a.message)} (<span class="mono">${escapeHtml(a.status)}</span>)</p>
            </div>
            ${
              a.status === "driver_notified"
                ? `<button class="btn btn-primary btn-sm ack-drv-alert" data-id="${a.id}">Acknowledge Warning</button>`
                : `<span class="badge ${isRed ? "badge-rose" : "badge-amber"}">${escapeHtml(a.status)}</span>`
            }
          </div>
        `;
      })
      .join("");

    bannerEl.querySelectorAll(".ack-drv-alert").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await authFetch(`${DRIVER_API_BASE}/api/driver/alerts/${btn.getAttribute("data-id")}/acknowledge`, { method: "POST" });
        onRefresh();
      });
    });
  }

  const hStatus = pred.health_status || "green";
  document.getElementById("driver-kpis").innerHTML = `
    <div class="kpi-card ${hStatus === "red" ? "kpi-urgent-top" : ""}">
      <div class="kpi-top-row"><span>Vehicle Health</span><span class="mono">${escapeHtml(p.assigned_vehicle_number)}</span></div>
      <div class="kpi-num" style="text-transform:uppercase;color:${
        hStatus === "red" ? "var(--rose)" : hStatus === "amber" ? "var(--amber)" : "var(--emerald)"
      }">${escapeHtml(hStatus)}</div>
      <div class="kpi-foot">Risk <span class="mono">${Number(pred.risk_score).toFixed(0)}/100</span> &bull; <span class="mono">${pred.estimated_rul_hours}h</span> RUL</div>
    </div>
    <div class="kpi-card ${Number(tel.engine_temp_c) >= 108 ? "kpi-urgent-top" : ""}">
      <div class="kpi-top-row"><span>Engine Heat</span><span>&deg;C</span></div>
      <div class="kpi-num">${tel.engine_temp_c !== undefined ? Number(tel.engine_temp_c).toFixed(1) : "--"}&deg;C</div>
      <div class="kpi-foot">RPM <span class="mono">${tel.rpm ?? "--"}</span> &bull; Load <span class="mono">${tel.engine_load_pct ?? "--"}%</span></div>
    </div>
    <div class="kpi-card ${Number(tel.coolant_temp_c) >= 105 ? "kpi-urgent-top" : ""}">
      <div class="kpi-top-row"><span>Coolant Temp</span><span>&deg;C</span></div>
      <div class="kpi-num">${tel.coolant_temp_c !== undefined ? Number(tel.coolant_temp_c).toFixed(1) : "--"}&deg;C</div>
      <div class="kpi-foot">Oil <span class="mono">${tel.oil_pressure_psi ?? "--"} PSI</span> &bull; <span class="mono">${tel.battery_voltage ?? "--"}V</span></div>
    </div>
    <div class="kpi-card">
      <div class="kpi-top-row"><span>Speed</span><span>km/h</span></div>
      <div class="kpi-num">${tel.speed_kmh !== undefined ? Number(tel.speed_kmh).toFixed(0) : "--"}</div>
      <div class="kpi-foot">Fuel <span class="mono">${tel.fuel_level_pct ?? "--"}%</span></div>
    </div>
    <div class="kpi-card">
      <div class="kpi-top-row"><span>Safety Score</span><span>/100</span></div>
      <div class="kpi-num" style="color:var(--emerald);">${p.safety_score}</div>
      <div class="kpi-foot">${escapeHtml(p.full_name)}</div>
    </div>
  `;

  const isOff = tel && Number(tel.off_route) === 1;
  const routeBadge = document.getElementById("driver-route-badge");
  routeBadge.className = `badge ${isOff ? "badge-rose" : "badge-emerald"}`;
  routeBadge.textContent = isOff ? `OFF ROUTE (${Number(tel.route_deviation_km).toFixed(1)} km)` : "ON ROUTE";
  document.getElementById("driver-route-sub").textContent = data.active_trip
    ? `${data.active_trip.job_code} — ${data.active_trip.cargo_type}`
    : "No active trip";
  renderRouteNavCanvas(document.getElementById("driver-nav-canvas"), data.active_trip, tel);

  document.getElementById("driver-ml-rec").textContent = pred.recommendation;
  renderDriverTelemetryCharts(document.getElementById("driver-charts"), data.telemetry_history);

  document.querySelector("#driver-attendance-table tbody").innerHTML = data.attendance
    .map(
      (a) => `
      <tr>
        <td class="mono">${escapeHtml(a.attendance_date)}</td>
        <td><span class="badge ${a.status === "absent" ? "badge-rose" : "badge-emerald"}">${escapeHtml(a.status)}</span></td>
        <td class="mono card-desc">${escapeHtml((a.check_in_at || "--").replace("T", " ").slice(0, 16))}</td>
        <td class="mono">${a.shift_hours}h</td>
        <td class="card-desc">${escapeHtml(a.notes || "")}</td>
      </tr>
    `
    )
    .join("");

  document.querySelector("#driver-docs-table tbody").innerHTML = data.documents
    .map(
      (d) => `
      <tr>
        <td class="mono" style="font-weight:700;">${escapeHtml(d.doc_type)}</td>
        <td class="mono card-desc">${escapeHtml(d.document_number)}</td>
        <td class="mono">${escapeHtml(d.expiry_date)}</td>
        <td>${docBadge(d.status)}</td>
      </tr>
    `
    )
    .join("");

  const chBody = document.querySelector("#driver-challans-table tbody");
  if (!data.challans.length) {
    chBody.innerHTML = `<tr><td colspan="5" class="card-desc">Zero challans on record.</td></tr>`;
  } else {
    chBody.innerHTML = data.challans
      .map(
        (c) => `
        <tr>
          <td class="mono" style="font-weight:600;">${escapeHtml(c.challan_number)}</td>
          <td>${escapeHtml(c.violation_type)}<div class="card-desc">${escapeHtml(c.location)}</div></td>
          <td class="mono">&#8377;${Number(c.amount_inr).toLocaleString("en-IN")}</td>
          <td><span class="badge ${c.status === "paid" ? "badge-emerald" : c.status === "unpaid" ? "badge-rose" : "badge-amber"}">${escapeHtml(c.status)}</span></td>
          <td>
            ${
              c.status !== "paid"
                ? `<button class="btn btn-primary btn-sm pay-drv-challan" data-id="${c.id}">Pay Now</button>`
                : `<span class="card-desc">Cleared</span>`
            }
          </td>
        </tr>
      `
      )
      .join("");

    chBody.querySelectorAll(".pay-drv-challan").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await authFetch(`${DRIVER_API_BASE}/api/driver/challans/${btn.getAttribute("data-id")}/pay`, { method: "POST" });
        onRefresh();
      });
    });
  }
}
