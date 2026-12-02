// Interactive Leaflet.js Fleet Map (CartoDB Dark Matter) + Floating Telemetry Card

import { escapeHtml } from "./api.js";

const mapRegistry = new Map();

function statusColorClass(status) {
  if (status === "red") return "red";
  if (status === "amber") return "amber";
  return "green";
}

function badgeClass(status) {
  if (status === "red") return "badge-rose";
  if (status === "amber") return "badge-amber";
  return "badge-emerald";
}

export function renderLeafletFleetMap(containerId, cardContainerId, vehicles, { onInspect, onDispatch }) {
  const el = document.getElementById(containerId);
  const cardEl = document.getElementById(cardContainerId);
  if (!el || typeof window.L === "undefined") {
    if (el) el.innerHTML = `<div style="padding:24px;color:var(--text-muted);">Map library unavailable.</div>`;
    return;
  }

  let entry = mapRegistry.get(containerId);
  if (!entry) {
    const map = window.L.map(containerId, { zoomControl: true, attributionControl: false }).setView([21.15, 77.2], 5);
    window.L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18,
    }).addTo(map);
    const layerGroup = window.L.layerGroup().addTo(map);
    entry = { map, layerGroup, selectedPlate: null };
    mapRegistry.set(containerId, entry);
  }

  const { map, layerGroup } = entry;
  layerGroup.clearLayers();

  const openFloatingCard = (v) => {
    entry.selectedPlate = v.vehicle_number;
    cardEl.classList.remove("hidden");
    const sLabel = v.health_status === "red" ? "RED URGENT" : v.health_status === "amber" ? "WARNING" : "HEALTHY";
    cardEl.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
        <div>
          <span class="badge ${badgeClass(v.health_status)}">${sLabel}</span>
          <div class="mono" style="font-weight:700;font-size:0.98rem;margin-top:5px;">${escapeHtml(v.vehicle_number)}</div>
          <div style="font-size:0.75rem;color:var(--text-secondary);">${escapeHtml(v.driver_name || "--")} &bull; ${escapeHtml(v.origin_name || "")} &rarr; ${escapeHtml(v.destination_name || "")}</div>
        </div>
        <button class="icon-btn ftc-close" title="Close">&times;</button>
      </div>
      <div class="ftc-grid">
        <div class="ftc-item"><span>Engine Temp</span><strong>${Number(v.engine_temp_c).toFixed(1)} &deg;C</strong></div>
        <div class="ftc-item"><span>Coolant Temp</span><strong>${Number(v.coolant_temp_c).toFixed(1)} &deg;C</strong></div>
        <div class="ftc-item"><span>Speed</span><strong>${Number(v.speed_kmh).toFixed(0)} km/h</strong></div>
        <div class="ftc-item"><span>ML Risk / RUL</span><strong>${Number(v.risk_score).toFixed(0)}/100 &bull; ${v.estimated_rul_hours}h</strong></div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <button class="btn btn-outline btn-sm ftc-inspect">Inspect</button>
        <button class="btn btn-primary btn-sm ftc-dispatch">Dispatch / Alert</button>
      </div>
    `;
    cardEl.querySelector(".ftc-close").onclick = () => {
      entry.selectedPlate = null;
      cardEl.classList.add("hidden");
    };
    cardEl.querySelector(".ftc-inspect").onclick = () => onInspect(v);
    cardEl.querySelector(".ftc-dispatch").onclick = () => onDispatch(v);
  };

  (vehicles || []).forEach((v) => {
    if (v.waypoints && v.waypoints.length >= 2) {
      const polyColor = v.health_status === "red" ? "#f43f5e" : v.health_status === "amber" ? "#f59e0b" : "#3b82f6";
      window.L.polyline(v.waypoints, {
        color: polyColor,
        weight: 2.5,
        opacity: 0.45,
        dashArray: "5 5",
      }).addTo(layerGroup);
    }

    const cls = statusColorClass(v.health_status);
    const icon = window.L.divIcon({
      className: "",
      iconSize: [18, 18],
      iconAnchor: [9, 9],
      html: `<div class="truck-pin ${cls}"><div class="truck-pin-ring"></div><div class="truck-pin-core"></div></div>`,
    });

    const marker = window.L.marker([Number(v.lat || 21.15), Number(v.lng || 77.2)], { icon }).addTo(layerGroup);
    marker.bindTooltip(`<span class="mono">${escapeHtml(v.vehicle_number)}</span>`, { direction: "top", offset: [0, -8] });
    marker.on("click", () => openFloatingCard(v));

    if (entry.selectedPlate === v.vehicle_number) {
      openFloatingCard(v);
    }
  });

  setTimeout(() => map.invalidateSize(), 60);
}

export function invalidateAllMaps() {
  mapRegistry.forEach(({ map }) => setTimeout(() => map.invalidateSize(), 60));
}
