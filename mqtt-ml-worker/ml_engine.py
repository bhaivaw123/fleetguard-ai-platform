"""ML Predictive Maintenance, Risk Scoring, Safety & Route Deviation Engine."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass

import numpy as np


@dataclass
class PredictionResult:
    predicted_component: str
    failure_probability: float
    risk_score: float
    estimated_rul_hours: float
    health_status: str  # green | amber | red
    recommendation: str


def _linear_slope(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    x = np.arange(len(values), dtype=float)
    y = np.asarray(values, dtype=float)
    slope, _ = np.polyfit(x, y, 1)
    return float(slope)


def evaluate_vehicle_health(readings: list[dict]) -> PredictionResult:
    if not readings:
        return PredictionResult("none", 0.05, 10.0, 500.0, "green", "Awaiting telemetry frames.")

    latest = readings[-1]
    eng_temps = [float(r["engine_temp_c"]) for r in readings]
    cool_temps = [float(r["coolant_temp_c"]) for r in readings]
    oils = [float(r["oil_pressure_psi"]) for r in readings]
    volts = [float(r["battery_voltage"]) for r in readings]
    harsh_count = sum(int(r.get("harsh_braking", 0)) + int(r.get("harsh_accel", 0)) for r in readings[-10:])
    overspeed_count = sum(int(r.get("overspeeding", 0)) for r in readings[-10:])

    eng_now, cool_now, oil_now, volt_now = eng_temps[-1], cool_temps[-1], oils[-1], volts[-1]
    dtc = latest.get("dtc_code")

    eng_slope = _linear_slope(eng_temps[-10:])
    cool_slope = _linear_slope(cool_temps[-10:])
    oil_slope = _linear_slope(oils[-10:])

    cooling_score = (72.0 if cool_now >= 105.0 else 38.0 if cool_now >= 96.0 else 16.0 if cool_now >= 91.0 else 0.0)
    if cool_slope > 0.35:
        cooling_score += min(28.0, cool_slope * 30.0)

    engine_score = (74.0 if eng_now >= 108.0 else 40.0 if eng_now >= 100.0 else 15.0 if eng_now >= 94.0 else 0.0)
    if eng_slope > 0.35:
        engine_score += min(26.0, eng_slope * 28.0)
    if dtc in ("P0217", "P0118"):
        engine_score += 20.0

    elec_oil_score = (66.0 if oil_now <= 20.0 else 34.0 if oil_now <= 27.0 else 0.0)
    if oil_slope < -0.4:
        elec_oil_score += min(20.0, abs(oil_slope) * 18.0)
    if volt_now <= 21.5:
        elec_oil_score += 30.0
    elif volt_now <= 23.0:
        elec_oil_score += 14.0
    if dtc == "P0524":
        elec_oil_score += 20.0

    braking_score = min(82.0, harsh_count * 14.0 + overspeed_count * 9.0)

    scores = {
        "cooling_system": min(100.0, cooling_score),
        "engine_thermal": min(100.0, engine_score),
        "electrical_battery": min(100.0, elec_oil_score),
        "braking_wear": min(100.0, braking_score),
    }
    top_comp = max(scores, key=scores.get)
    top_val = scores[top_comp]
    off_route_pen = 16.0 if int(latest.get("off_route", 0)) else 0.0
    risk_score = round(min(99.5, max(8.0, top_val + off_route_pen * 0.65)), 1)
    fail_prob = round(min(0.98, max(0.04, risk_score / 102.0)), 2)

    if risk_score >= 78.0 or eng_now >= 108.0 or cool_now >= 105.0 or oil_now <= 20.0 or volt_now <= 21.5:
        status = "red"
        rul = round(max(1.5, (100.0 - risk_score) * 0.45), 1)
    elif risk_score >= 45.0 or eng_now >= 100.0 or cool_now >= 96.0:
        status = "amber"
        rul = round(max(12.0, (100.0 - risk_score) * 1.1), 1)
    else:
        status = "green"
        top_comp = "none" if top_val < 20.0 else top_comp
        rul = round(max(180.0, 520.0 - risk_score * 3.5), 1)

    recs = {
        "cooling_system": (
            f"URGENT: Coolant {cool_now:.1f}°C (trend {cool_slope:+.2f}/tick). Pull over safely and inspect radiator & coolant line."
            if status == "red"
            else f"Coolant rising ({cool_now:.1f}°C). Schedule preventive cooling flush."
        ),
        "engine_thermal": (
            f"URGENT: Engine thermal spike {eng_now:.1f}°C (DTC {dtc or 'Thermal'}). Stop engine to prevent head-gasket damage."
            if status == "red"
            else f"Elevated engine heat ({eng_now:.1f}°C). Schedule inspection at destination hub."
        ),
        "electrical_battery": (
            f"URGENT: Oil pressure {oil_now:.1f} PSI / Battery {volt_now:.1f}V critical. Dispatch roadside service."
            if status == "red"
            else f"Oil/alternator degradation ({oil_now:.1f} PSI, {volt_now:.1f}V). Inspect belt & oil pump."
        ),
        "braking_wear": f"Frequent harsh braking/overspeeding ({harsh_count} events). Brake wear elevated; slow down.",
        "none": "Powertrain, cooling, and electrical sensors operating nominally.",
    }
    return PredictionResult(top_comp, fail_prob, risk_score, rul, status, recs[top_comp])


def _point_to_segment_km(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    cos_lat = math.cos(math.radians(px))
    kx = 111.32 * cos_lat
    ky = 110.57
    apx, apy = (py - ay) * kx, (px - ax) * ky
    abx, aby = (by - ay) * kx, (bx - ax) * ky
    ab_len_sq = abx * abx + aby * aby
    if ab_len_sq <= 1e-9:
        return math.hypot(apx, apy)
    t = max(0.0, min(1.0, (apx * abx + apy * aby) / ab_len_sq))
    return math.hypot(apx - t * abx, apy - t * aby)


def compute_route_deviation_km(lat: float, lng: float, waypoints_json: str | list) -> float:
    try:
        wps = json.loads(waypoints_json) if isinstance(waypoints_json, str) else waypoints_json
    except Exception:
        return 0.0
    if not wps or len(wps) < 2:
        return 0.0
    best = float("inf")
    for i in range(len(wps) - 1):
        d = _point_to_segment_km(lat, lng, float(wps[i][0]), float(wps[i][1]), float(wps[i + 1][0]), float(wps[i + 1][1]))
        if d < best:
            best = d
    return round(best, 2)


def evaluate_safety_and_route(reading: dict, trip: dict | None, pred: PredictionResult) -> tuple[list[dict], float, int]:
    events: list[dict] = []
    speed = float(reading.get("speed_kmh", 0.0))
    hb = int(reading.get("harsh_braking", 0))
    ha = int(reading.get("harsh_accel", 0))
    ovs = 1 if (int(reading.get("overspeeding", 0)) or speed > 85.0) else 0
    cam_ev = str(reading.get("camera_event", "none"))
    cam_cf = float(reading.get("camera_confidence", 0.0))

    dev_km = float(reading.get("route_deviation_km", 0.0))
    if trip and trip.get("waypoints_json"):
        dev_km = max(dev_km, compute_route_deviation_km(float(reading["lat"]), float(reading["lng"]), trip["waypoints_json"]))
    off_route = 1 if (int(reading.get("off_route", 0)) or dev_km > 2.0) else 0

    if off_route:
        events.append(
            {
                "alert_type": "route_deviation",
                "severity": "warning",
                "title": f"Route A-to-B Deviation ({dev_km:.1f} km Off Corridor)",
                "message": f"Vehicle deviated {dev_km:.1f} km from planned corridor {trip['origin_name'] if trip else 'A'} -> {trip['destination_name'] if trip else 'B'}. Return to route immediately.",
                "immediate_owner": dev_km >= 4.0,
            }
        )

    if ovs or hb or ha:
        reasons = []
        if ovs:
            reasons.append(f"Overspeeding ({speed:.0f} km/h)")
        if hb:
            reasons.append("Harsh Braking")
        if ha:
            reasons.append("Sudden Acceleration")
        events.append(
            {
                "alert_type": "rash_driving",
                "severity": "warning",
                "title": "Rash Driving: " + ", ".join(reasons),
                "message": f"Safety warning ({', '.join(reasons)}). Reduce speed to avoid escalation to Fleet Owner.",
                "immediate_owner": False,
            }
        )

    if cam_ev != "none" and cam_cf >= 0.6:
        sev = "red_urgent" if cam_ev == "drowsiness" and cam_conf_high(cam_cf) else "warning"
        events.append(
            {
                "alert_type": "camera_safety",
                "severity": sev,
                "title": f"AI Camera Safety: {cam_ev.replace('_', ' ').title()}",
                "message": f"In-cab AI camera detected {cam_ev} ({int(cam_cf * 100)}% confidence).",
                "immediate_owner": sev == "red_urgent",
            }
        )

    if pred.health_status == "red":
        events.append(
            {
                "alert_type": "coolant_temp" if pred.predicted_component == "cooling_system" else "engine_heat",
                "severity": "red_urgent",
                "title": f"RED STATUS: Urgent Maintenance Required ({pred.predicted_component.replace('_', ' ').title()})",
                "message": f"Engine {reading['engine_temp_c']:.1f}°C | Coolant {reading['coolant_temp_c']:.1f}°C. {pred.recommendation}",
                "immediate_owner": True,
            }
        )
    elif pred.health_status == "amber" and pred.predicted_component != "none":
        events.append(
            {
                "alert_type": "predictive_wear",
                "severity": "warning",
                "title": f"Predictive Wear Alert: {pred.predicted_component.replace('_', ' ').title()}",
                "message": pred.recommendation,
                "immediate_owner": False,
            }
        )

    return events, round(dev_km, 2), off_route


def cam_conf_high(conf: float) -> bool:
    return conf >= 0.85


def prediction_to_dict(pred: PredictionResult) -> dict:
    return asdict(pred)
