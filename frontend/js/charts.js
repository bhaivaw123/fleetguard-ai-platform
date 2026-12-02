// Clean Obsidian & Slate SVG Telemetry & Route A-to-B Charts

import { escapeHtml } from "./api.js";

export function renderDriverTelemetryCharts(container, history) {
  if (!history || history.length === 0) {
    container.innerHTML = `<p class="card-desc">No telemetry frames stored yet.</p>`;
    return;
  }
  const eng = history.map((r) => Number(r.engine_temp_c));
  const cool = history.map((r) => Number(r.coolant_temp_c));
  const oil = history.map((r) => Number(r.oil_pressure_psi));

  const w = 540, h = 180;
  const pad = { l: 42, r: 16, t: 18, b: 24 };
  const minY = 60, maxY = 125;

  const toPts = (arr) =>
    arr
      .map((val, idx) => {
        const x = pad.l + (idx / Math.max(1, arr.length - 1)) * (w - pad.l - pad.r);
        const clamped = Math.max(minY, Math.min(maxY, val));
        const y = pad.t + ((maxY - clamped) / (maxY - minY)) * (h - pad.t - pad.b);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

  const critY = pad.t + ((maxY - 105) / (maxY - minY)) * (h - pad.t - pad.b);

  container.innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;background:#09090b;border-radius:8px;border:1px solid #27272a;">
      <line x1="${pad.l}" y1="${critY.toFixed(1)}" x2="${w - pad.r}" y2="${critY.toFixed(1)}"
            stroke="#f43f5e" stroke-dasharray="4 4" stroke-width="1.2" />
      <text x="${w - pad.r - 4}" y="${(critY - 4).toFixed(1)}" text-anchor="end" fill="#fb7185" font-family="JetBrains Mono, monospace" font-size="9.5">
        CRITICAL 105°C
      </text>
      <text x="8" y="${pad.t + 6}" fill="#71717a" font-family="JetBrains Mono, monospace" font-size="9.5">125°</text>
      <text x="8" y="${h - pad.b}" fill="#71717a" font-family="JetBrains Mono, monospace" font-size="9.5">60°</text>
      <polyline fill="none" stroke="#f59e0b" stroke-width="2.2" points="${toPts(eng)}" />
      <polyline fill="none" stroke="#3b82f6" stroke-width="2.2" points="${toPts(cool)}" />
    </svg>
    <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-top:10px;font-size:0.8rem;">
      <span><strong style="color:#f59e0b;">&#9679; Engine:</strong> <span class="mono">${eng[eng.length - 1].toFixed(1)}°C</span></span>
      <span><strong style="color:#3b82f6;">&#9679; Coolant:</strong> <span class="mono">${cool[cool.length - 1].toFixed(1)}°C</span></span>
      <span><strong style="color:#a1a1aa;">&#9679; Oil:</strong> <span class="mono">${oil[oil.length - 1].toFixed(1)} PSI</span></span>
      <span class="mono" style="color:var(--text-muted);">${history.length} frames</span>
    </div>
  `;
}

export function renderRouteNavCanvas(container, trip, latestTel) {
  if (!trip) {
    container.innerHTML = `<p class="card-desc">No active trip assigned.</p>`;
    return;
  }

  let wps = [];
  try {
    wps = JSON.parse(trip.waypoints_json || "[]");
  } catch {
    wps = [];
  }

  const w = 640, h = 220, pad = 32;
  const lats = wps.map((p) => p[0]);
  const lngs = wps.map((p) => p[1]);
  if (latestTel) {
    lats.push(latestTel.lat);
    lngs.push(latestTel.lng);
  }
  const minLat = Math.min(...lats) - 0.12, maxLat = Math.max(...lats) + 0.12;
  const minLng = Math.min(...lngs) - 0.12, maxLng = Math.max(...lngs) + 0.12;

  const proj = (lat, lng) => [
    (pad + ((lng - minLng) / Math.max(0.01, maxLng - minLng)) * (w - pad * 2)).toFixed(1),
    (h - pad - ((lat - minLat) / Math.max(0.01, maxLat - minLat)) * (h - pad * 2)).toFixed(1),
  ];

  const poly = wps.map((p) => proj(p[0], p[1]).join(",")).join(" ");
  const startPt = wps.length ? proj(wps[0][0], wps[0][1]) : [pad, h / 2];
  const endPt = wps.length ? proj(wps[wps.length - 1][0], wps[wps.length - 1][1]) : [w - pad, h / 2];
  const truckPt = latestTel ? proj(latestTel.lat, latestTel.lng) : startPt;
  const offRoute = latestTel && Number(latestTel.off_route) === 1;
  const devKm = latestTel ? Number(latestTel.route_deviation_km || 0).toFixed(2) : "0.00";

  container.innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;background:#09090b;border-radius:9px;border:1px solid ${offRoute ? "#f43f5e" : "#27272a"};">
      <polyline fill="none" stroke="#27272a" stroke-width="8" stroke-linecap="round" points="${poly}" />
      <polyline fill="none" stroke="#3b82f6" stroke-width="2.4" stroke-dasharray="5 4" points="${poly}" />
      <circle cx="${startPt[0]}" cy="${startPt[1]}" r="5.5" fill="#10b981" />
      <text x="${startPt[0]}" y="${Number(startPt[1]) - 10}" text-anchor="middle" fill="#6ee7b7" font-size="10">A: Origin</text>
      <circle cx="${endPt[0]}" cy="${endPt[1]}" r="5.5" fill="#3b82f6" />
      <text x="${endPt[0]}" y="${Number(endPt[1]) - 10}" text-anchor="middle" fill="#93c5fd" font-size="10">B: Dest</text>
      <circle cx="${truckPt[0]}" cy="${truckPt[1]}" r="8" fill="${offRoute ? "#f43f5e" : "#f59e0b"}" stroke="#ffffff" stroke-width="2" />
    </svg>
    <div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-top:12px;font-size:0.82rem;">
      <span><strong>${escapeHtml(trip.origin_name)}</strong> &rarr; <strong>${escapeHtml(trip.destination_name)}</strong></span>
      <span>Corridor Deviation: <strong class="mono" style="color:${offRoute ? "#fb7185" : "#34d399"};">${devKm} km</strong></span>
      <span class="mono">${Number(trip.actual_distance_km).toFixed(1)} / ${trip.planned_distance_km} km</span>
    </div>
  `;
}
