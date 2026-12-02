"""Independent Driver Co-Pilot Backend Service (Port 8002, driver_ops.db)."""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import paho.mqtt.client as mqtt
from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from database import get_driver_conn, seed_driver_db  # noqa: E402
from shared.auth import (  # noqa: E402
    INTERNAL_SYNC_KEY,
    MQTT_HOST,
    MQTT_PORT,
    OWNER_SERVICE_URL,
    create_jwt,
    require_role,
    verify_internal_key,
    verify_password,
)
from shared.seed_catalog import CORRIDORS  # noqa: E402

logger = logging.getLogger("driver_backend")
require_driver = require_role("driver")


class LoginRequest(BaseModel):
    identifier: str  # email or DRV-2001
    password: str


class AttendanceActionRequest(BaseModel):
    action: str = "check_in"  # check_in | check_out
    notes: str = ""


class StartTripRequest(BaseModel):
    corridor_key: str


class TollCalculateRequest(BaseModel):
    corridor_id: int | None = None
    distance_km: float | None = None
    axle_type: str | None = None
    round_trip: bool = False
    fuel_price_inr: float = 94.5
    mileage_kmpl: float = 3.8


class SimulateFaultRequest(BaseModel):
    scenario: str  # overheat | rash_driving | route_deviation | normal


class InternalIngestRequest(BaseModel):
    telemetry: dict[str, Any]
    prediction: dict[str, Any]
    events: list[dict[str, Any]] = []
    escalation_window_sec: int = 25


class DriverConnectionManager:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, msg: dict) -> None:
        dead: list[WebSocket] = []
        raw = json.dumps(msg)
        for ws in list(self.clients):
            try:
                await ws.send_text(raw)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


ws_manager = DriverConnectionManager()
app = FastAPI(title="FleetGuard AI — Driver Co-Pilot Service", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    seed_driver_db(reset=False)


def _fetch_all(conn, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _fetch_one(conn, sql: str, params: tuple = ()) -> dict | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


async def _push_to_owner(event_type: str, payload: dict[str, Any]) -> None:
    """Best-effort asynchronous cross-backend sync to owner-backend."""
    if os.environ.get("DISABLE_CROSS_SYNC", "0") == "1":
        return
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            await client.post(
                f"{OWNER_SERVICE_URL}/api/internal/sync",
                headers={"X-Internal-Key": INTERNAL_SYNC_KEY},
                json={"event_type": event_type, "payload": payload},
            )
    except Exception as exc:
        logger.debug("Owner sync skipped/unavailable (%s): %s", event_type, exc)


def _publish_mqtt(topic: str, payload: dict[str, Any]) -> bool:
    """Publish one MQTT message to Mosquitto / Dev MQTT Broker."""
    try:
        cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="driver_backend_pub")
        cli.connect(MQTT_HOST, MQTT_PORT, keepalive=10)
        cli.loop_start()
        info = cli.publish(topic, json.dumps(payload), qos=1)
        info.wait_for_publish(timeout=2.0)
        cli.loop_stop()
        cli.disconnect()
        return True
    except Exception as exc:
        logger.warning("MQTT publish failed (%s): %s", topic, exc)
        return False


# ---------------------------------------------------------------------------
# Driver Authentication
# ---------------------------------------------------------------------------
@app.post("/api/driver/auth/login")
def driver_login(req: LoginRequest) -> dict:
    ident = req.identifier.strip()
    with get_driver_conn() as conn:
        user = _fetch_one(
            conn,
            "SELECT * FROM driver_users WHERE LOWER(email) = LOWER(?) OR UPPER(login_id) = UPPER(?)",
            (ident, ident),
        )
        if not user or not verify_password(req.password, user["password_hash"]):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid driver credentials")
        conn.execute(
            "INSERT INTO driver_sessions (driver_code, vehicle_number) VALUES (?, ?)",
            (user["login_id"], user["assigned_vehicle_number"]),
        )

    token = create_jwt(
        {
            "sub": user["login_id"],
            "email": user["email"],
            "name": user["full_name"],
            "vehicle_number": user["assigned_vehicle_number"],
            "role": "driver",
        }
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "login_id": user["login_id"],
            "email": user["email"],
            "full_name": user["full_name"],
            "phone": user["phone"],
            "assigned_vehicle_number": user["assigned_vehicle_number"],
            "vehicle_model": user["vehicle_model"],
            "axle_type": user["axle_type"],
            "role": "driver",
        },
    }


@app.get("/api/driver/health")
def driver_health() -> dict:
    return {"service": "driver-backend", "status": "ok", "ws_clients": len(ws_manager.clients)}


@app.websocket("/ws/driver")
async def driver_websocket(ws: WebSocket) -> None:
    await ws_manager.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)


# ---------------------------------------------------------------------------
# Authenticated Driver Co-Pilot Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/driver/me")
def driver_me(user: dict = Depends(require_driver)) -> dict:
    driver_code = user["sub"]
    with get_driver_conn() as conn:
        profile = _fetch_one(conn, "SELECT * FROM driver_users WHERE login_id = ?", (driver_code,))
        if not profile:
            raise HTTPException(status_code=404, detail="Driver profile not found")
        profile.pop("password_hash", None)
        vnum = profile["assigned_vehicle_number"]

        telemetry_history = _fetch_all(
            conn,
            "SELECT * FROM obd_telemetry_logs WHERE vehicle_number = ? ORDER BY id DESC LIMIT 30",
            (vnum,),
        )
        telemetry_history.reverse()

        prediction = _fetch_one(
            conn,
            "SELECT * FROM ml_health_snapshots WHERE vehicle_number = ? ORDER BY id DESC LIMIT 1",
            (vnum,),
        )
        active_trip = _fetch_one(
            conn,
            "SELECT * FROM driver_trips WHERE driver_code = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
            (driver_code,),
        )
        documents = _fetch_all(
            conn,
            "SELECT * FROM driver_documents_cache WHERE vehicle_number = ? ORDER BY expiry_date ASC",
            (vnum,),
        )
        alerts = _fetch_all(
            conn,
            """
            SELECT * FROM driver_alerts
            WHERE vehicle_number = ? AND status != 'resolved'
            ORDER BY CASE severity WHEN 'red_urgent' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, created_at DESC
            """,
            (vnum,),
        )
        attendance = _fetch_all(
            conn,
            "SELECT * FROM driver_attendance WHERE driver_code = ? ORDER BY attendance_date DESC LIMIT 10",
            (driver_code,),
        )
        challans = _fetch_all(
            conn,
            "SELECT * FROM challans WHERE vehicle_number = ? ORDER BY issued_at DESC",
            (vnum,),
        )
        toll_history = _fetch_all(
            conn,
            "SELECT * FROM toll_calculations WHERE driver_code = ? ORDER BY calculated_at DESC LIMIT 5",
            (driver_code,),
        )

    return {
        "profile": profile,
        "latest_telemetry": telemetry_history[-1] if telemetry_history else None,
        "telemetry_history": telemetry_history,
        "prediction": prediction,
        "active_trip": active_trip,
        "available_corridors": list(CORRIDORS.keys()),
        "documents": documents,
        "alerts": alerts,
        "attendance": attendance,
        "challans": challans,
        "toll_history": toll_history,
    }


@app.post("/api/driver/attendance")
async def driver_attendance_action(req: AttendanceActionRequest, user: dict = Depends(require_driver)) -> dict:
    driver_code = user["sub"]
    vnum = user["vehicle_number"]
    today = date.today().isoformat()
    now_iso = _iso(datetime.now(timezone.utc))

    with get_driver_conn() as conn:
        existing = _fetch_one(
            conn,
            "SELECT * FROM driver_attendance WHERE driver_code = ? AND attendance_date = ?",
            (driver_code, today),
        )
        if existing:
            if req.action == "check_out":
                conn.execute(
                    """
                    UPDATE driver_attendance
                    SET check_out_at = ?, status = 'present', shift_hours = 9.0,
                        notes = COALESCE(NULLIF(?, ''), notes)
                    WHERE id = ?
                    """,
                    (now_iso, req.notes, existing["id"]),
                )
            else:
                conn.execute(
                    """
                    UPDATE driver_attendance
                    SET status = 'on_trip', check_out_at = NULL,
                        notes = COALESCE(NULLIF(?, ''), 'Checked in on active highway trip')
                    WHERE id = ?
                    """,
                    (req.notes, existing["id"]),
                )
        else:
            conn.execute(
                """
                INSERT INTO driver_attendance (driver_code, vehicle_number, attendance_date, check_in_at, status, shift_hours, notes)
                VALUES (?, ?, ?, ?, 'on_trip', 0.5, ?)
                """,
                (driver_code, vnum, today, now_iso, req.notes or "Checked in via Driver Co-Pilot"),
            )

        updated = _fetch_one(
            conn,
            "SELECT * FROM driver_attendance WHERE driver_code = ? AND attendance_date = ?",
            (driver_code, today),
        )
        logs = _fetch_all(
            conn,
            "SELECT * FROM driver_attendance WHERE driver_code = ? ORDER BY attendance_date DESC LIMIT 10",
            (driver_code,),
        )

    await _push_to_owner("attendance_update", updated)
    await ws_manager.broadcast({"type": "attendance_updated", "data": updated})
    return {"attendance": logs}


@app.post("/api/driver/trip/start")
async def driver_start_trip(req: StartTripRequest, user: dict = Depends(require_driver)) -> dict:
    if req.corridor_key not in CORRIDORS:
        raise HTTPException(status_code=400, detail="Unknown corridor_key")
    c = CORRIDORS[req.corridor_key]
    driver_code = user["sub"]
    vnum = user["vehicle_number"]
    now_iso = _iso(datetime.now(timezone.utc))
    job_code = f"JOB-{datetime.now(timezone.utc).strftime('%H%M%S')}"

    with get_driver_conn() as conn:
        conn.execute(
            "UPDATE driver_trips SET status = 'completed', completed_at = ? WHERE driver_code = ? AND status = 'active'",
            (now_iso, driver_code),
        )
        cur = conn.execute(
            """
            INSERT INTO driver_trips
            (job_code, driver_code, vehicle_number, origin_name, origin_lat, origin_lng,
             destination_name, destination_lat, destination_lng, waypoints_json,
             planned_distance_km, actual_distance_km, cargo_type, status, started_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'Scheduled Freight Dispatch', 'active', ?)
            """,
            (
                job_code,
                driver_code,
                vnum,
                c["origin"][0],
                c["origin"][1],
                c["origin"][2],
                c["dest"][0],
                c["dest"][1],
                c["dest"][2],
                json.dumps(c["waypoints"]),
                c["distance_km"],
                now_iso,
            ),
        )
        trip = _fetch_one(conn, "SELECT * FROM driver_trips WHERE id = ?", (cur.lastrowid,))

    await _push_to_owner("trip_update", trip)
    return {"active_trip": trip}


@app.post("/api/driver/alerts/{alert_id}/acknowledge")
async def acknowledge_driver_alert(alert_id: int, user: dict = Depends(require_driver)) -> dict:
    now_iso = _iso(datetime.now(timezone.utc))
    with get_driver_conn() as conn:
        alert = _fetch_one(
            conn,
            "SELECT * FROM driver_alerts WHERE id = ? AND driver_code = ?",
            (alert_id, user["sub"]),
        )
        if not alert:
            raise HTTPException(status_code=404, detail="Alert not found for this driver")
        conn.execute(
            "UPDATE driver_alerts SET status = 'acknowledged', driver_ack_at = ? WHERE id = ?",
            (now_iso, alert_id),
        )
        updated = _fetch_one(conn, "SELECT * FROM driver_alerts WHERE id = ?", (alert_id,))
    await ws_manager.broadcast({"type": "driver_alert_acknowledged", "data": updated})
    return {"alert": updated}


@app.post("/api/driver/challans/{challan_id}/pay")
def pay_driver_challan(challan_id: int, user: dict = Depends(require_driver)) -> dict:
    with get_driver_conn() as conn:
        ch = _fetch_one(
            conn,
            "SELECT * FROM challans WHERE id = ? AND driver_code = ?",
            (challan_id, user["sub"]),
        )
        if not ch:
            raise HTTPException(status_code=404, detail="Challan not found")
        conn.execute("UPDATE challans SET status = 'paid' WHERE id = ?", (challan_id,))
        updated = _fetch_one(conn, "SELECT * FROM challans WHERE id = ?", (challan_id,))
    return {"challan": updated}


@app.get("/api/driver/tolls/corridors")
def get_driver_toll_corridors(_user: dict = Depends(require_driver)) -> dict:
    with get_driver_conn() as conn:
        corridors = _fetch_all(conn, "SELECT * FROM toll_corridors ORDER BY origin_city")
    for c in corridors:
        c["plazas"] = json.loads(c["plazas_json"])
    return {"corridors": corridors}


@app.post("/api/driver/tolls/calculate")
def calculate_driver_toll(req: TollCalculateRequest, user: dict = Depends(require_driver)) -> dict:
    driver_code = user["sub"]
    vnum = user["vehicle_number"]

    with get_driver_conn() as conn:
        drv = _fetch_one(conn, "SELECT axle_type FROM driver_users WHERE login_id = ?", (driver_code,))
        axle = req.axle_type or (drv["axle_type"] if drv else "4-axle")
        corridor = _fetch_one(conn, "SELECT * FROM toll_corridors WHERE id = ?", (req.corridor_id,)) if req.corridor_id else None

        axle_col = {"2-axle": "rate_2_axle_inr", "3-axle": "rate_3_axle_inr"}.get(axle, "rate_4_plus_axle_inr")
        plaza_key = {"2-axle": "rate_2", "3-axle": "rate_3"}.get(axle, "rate_4_plus")

        if corridor:
            plazas = json.loads(corridor["plazas_json"])
            one_way = float(corridor[axle_col])
            dist = float(corridor["distance_km"])
            highway = corridor["highway_name"]
            plaza_breakdown = [{"name": p["name"], "km": p["km"], "fee_inr": p[plaza_key]} for p in plazas]
        else:
            dist = float(req.distance_km or 220.0)
            rate_km = {"2-axle": 2.4, "3-axle": 4.9, "4-axle": 7.6, "5-axle": 8.2, "6-axle": 9.0}.get(axle, 7.6)
            one_way = round(dist * rate_km, 0)
            highway = "Estimated NHAI Highway Corridor"
            plaza_breakdown = [{"name": "Estimated Highway Toll Aggregate", "km": dist, "fee_inr": one_way}]

        mult = 1.75 if req.round_trip else 1.0
        total_toll = round(one_way * mult, 2)
        total_dist = dist * (2.0 if req.round_trip else 1.0)
        fuel_liters = round(total_dist / max(1.0, req.mileage_kmpl), 1)
        fuel_cost = round(fuel_liters * req.fuel_price_inr, 2)
        total_cost = round(total_toll + fuel_cost, 2)

        conn.execute(
            """
            INSERT INTO toll_calculations
            (driver_code, vehicle_number, highway_name, axle_type, distance_km, round_trip,
             total_toll_inr, estimated_fuel_cost_inr, total_trip_cost_inr)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (driver_code, vnum, highway, axle, total_dist, 1 if req.round_trip else 0, total_toll, fuel_cost, total_cost),
        )
        history = _fetch_all(
            conn,
            "SELECT * FROM toll_calculations WHERE driver_code = ? ORDER BY calculated_at DESC LIMIT 5",
            (driver_code,),
        )

    return {
        "highway": highway,
        "axle_type": axle,
        "round_trip": req.round_trip,
        "distance_km": total_dist,
        "plazas": plaza_breakdown,
        "total_toll_inr": total_toll,
        "estimated_fuel_liters": fuel_liters,
        "estimated_fuel_cost_inr": fuel_cost,
        "total_trip_cost_inr": total_cost,
        "toll_history": history,
    }


@app.post("/api/driver/simulate-fault")
async def driver_simulate_fault(req: SimulateFaultRequest, user: dict = Depends(require_driver)) -> dict:
    """Live Stage Sim Studio action: builds a real OBD-II/GPS/Camera frame & publishes via MQTT."""
    vnum = user["vehicle_number"]
    with get_driver_conn() as conn:
        trip = _fetch_one(
            conn,
            "SELECT * FROM driver_trips WHERE vehicle_number = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
            (vnum,),
        )
        last = _fetch_one(
            conn,
            "SELECT * FROM obd_telemetry_logs WHERE vehicle_number = ? ORDER BY id DESC LIMIT 1",
            (vnum,),
        )

    wps = json.loads(trip["waypoints_json"]) if trip and trip.get("waypoints_json") else [[23.0977, 77.5150], [22.6013, 75.6951]]
    lat = float(last["lat"]) if last else wps[0][0]
    lng = float(last["lng"]) if last else wps[0][1]

    # Reset lat/lng onto corridor center when restoring normal
    if req.scenario == "normal" and len(wps) >= 3:
        lat, lng = wps[2][0], wps[2][1]

    frame = {
        "vehicle_number": vnum,
        "driver_code": user["sub"],
        "recorded_at": _iso(datetime.now(timezone.utc)),
        "engine_temp_c": 86.2,
        "coolant_temp_c": 82.4,
        "rpm": 1560,
        "speed_kmh": 62.0,
        "oil_pressure_psi": 46.0,
        "battery_voltage": 24.4,
        "fuel_level_pct": 71.0,
        "engine_load_pct": 63.0,
        "harsh_braking": 0,
        "harsh_accel": 0,
        "overspeeding": 0,
        "dtc_code": None,
        "lat": lat,
        "lng": lng,
        "heading_deg": 112.0,
        "route_deviation_km": 0.1,
        "off_route": 0,
        "camera_event": "none",
        "camera_confidence": 0.0,
    }

    if req.scenario == "overheat":
        frame.update(
            {
                "engine_temp_c": 112.8,
                "coolant_temp_c": 108.4,
                "oil_pressure_psi": 22.0,
                "engine_load_pct": 91.0,
                "dtc_code": "P0217",
            }
        )
    elif req.scenario == "rash_driving":
        frame.update(
            {
                "speed_kmh": 96.5,
                "rpm": 2420,
                "harsh_braking": 1,
                "overspeeding": 1,
                "camera_event": "drowsiness",
                "camera_confidence": 0.91,
            }
        )
    elif req.scenario == "route_deviation":
        frame.update(
            {
                "lat": round(wps[min(2, len(wps) - 1)][0] + 0.042, 6),
                "lng": round(wps[min(2, len(wps) - 1)][1] + 0.031, 6),
                "route_deviation_km": 4.9,
                "off_route": 1,
            }
        )

    published = _publish_mqtt(f"fleet/{vnum}/telemetry", frame)
    return {"status": "mqtt_published" if published else "mqtt_unavailable", "frame": frame}


# ---------------------------------------------------------------------------
# Internal Endpoints for MQTT + ML Worker
# ---------------------------------------------------------------------------
@app.get("/api/internal/vehicle-context/{vehicle_number}")
def internal_vehicle_context(vehicle_number: str, _: None = Depends(verify_internal_key)) -> dict:
    with get_driver_conn() as conn:
        drv = _fetch_one(conn, "SELECT * FROM driver_users WHERE assigned_vehicle_number = ?", (vehicle_number,))
        if not drv:
            raise HTTPException(status_code=404, detail="Unknown vehicle")
        trip = _fetch_one(
            conn,
            "SELECT * FROM driver_trips WHERE vehicle_number = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
            (vehicle_number,),
        )
        recent = _fetch_all(
            conn,
            "SELECT * FROM obd_telemetry_logs WHERE vehicle_number = ? ORDER BY id DESC LIMIT 20",
            (vehicle_number,),
        )
        recent.reverse()
    return {
        "driver_code": drv["login_id"],
        "safety_score": drv["safety_score"],
        "trip": trip,
        "recent_readings": recent,
    }


@app.post("/api/internal/ingest")
async def internal_ingest(req: InternalIngestRequest, _: None = Depends(verify_internal_key)) -> dict:
    t = req.telemetry
    p = req.prediction
    vnum = t["vehicle_number"]
    now_iso = t.get("recorded_at") or _iso(datetime.now(timezone.utc))
    now_dt = datetime.now(timezone.utc)

    created_or_escalated: list[dict] = []
    driver_code = t.get("driver_code")

    with get_driver_conn() as conn:
        drv = _fetch_one(conn, "SELECT * FROM driver_users WHERE assigned_vehicle_number = ?", (vnum,))
        if not drv:
            raise HTTPException(status_code=404, detail=f"Unknown vehicle: {vnum}")
        driver_code = drv["login_id"]
        trip = _fetch_one(
            conn,
            "SELECT * FROM driver_trips WHERE vehicle_number = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
            (vnum,),
        )
        tid = trip["id"] if trip else None

        conn.execute(
            """
            INSERT INTO obd_telemetry_logs
            (vehicle_number, trip_id, recorded_at, engine_temp_c, coolant_temp_c, rpm, speed_kmh,
             oil_pressure_psi, battery_voltage, fuel_level_pct, engine_load_pct,
             harsh_braking, harsh_accel, overspeeding, dtc_code,
             lat, lng, heading_deg, route_deviation_km, off_route, camera_event, camera_confidence)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                vnum,
                tid,
                now_iso,
                t["engine_temp_c"],
                t["coolant_temp_c"],
                t["rpm"],
                t["speed_kmh"],
                t["oil_pressure_psi"],
                t["battery_voltage"],
                t["fuel_level_pct"],
                t["engine_load_pct"],
                int(t.get("harsh_braking", 0)),
                int(t.get("harsh_accel", 0)),
                int(t.get("overspeeding", 0)),
                t.get("dtc_code"),
                t["lat"],
                t["lng"],
                t.get("heading_deg", 0.0),
                t.get("route_deviation_km", 0.0),
                int(t.get("off_route", 0)),
                t.get("camera_event", "none"),
                t.get("camera_confidence", 0.0),
            ),
        )

        conn.execute(
            """
            INSERT INTO ml_health_snapshots
            (vehicle_number, evaluated_at, predicted_component, failure_probability, risk_score,
             estimated_rul_hours, health_status, recommendation)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                vnum,
                now_iso,
                p["predicted_component"],
                p["failure_probability"],
                p["risk_score"],
                p["estimated_rul_hours"],
                p["health_status"],
                p["recommendation"],
            ),
        )

        km_step = round(float(t["speed_kmh"]) * (3.0 / 3600.0), 3)
        if tid:
            conn.execute("UPDATE driver_trips SET actual_distance_km = actual_distance_km + ? WHERE id = ?", (km_step, tid))

        if int(t.get("harsh_braking", 0)) or int(t.get("overspeeding", 0)) or t.get("camera_event", "none") != "none":
            conn.execute(
                "UPDATE driver_users SET safety_score = MAX(40.0, ROUND(safety_score - 0.5, 1)) WHERE login_id = ?",
                (driver_code,),
            )

        # Tiered driver alerts
        for ev in req.events:
            existing = _fetch_one(
                conn,
                """
                SELECT * FROM driver_alerts
                WHERE vehicle_number = ? AND alert_type = ? AND status IN ('driver_notified', 'escalated_to_owner')
                ORDER BY id DESC LIMIT 1
                """,
                (vnum, ev["alert_type"]),
            )
            if existing:
                if ev["severity"] == "red_urgent" and existing["severity"] != "red_urgent":
                    conn.execute(
                        """
                        UPDATE driver_alerts
                        SET severity = 'red_urgent', title = ?, message = ?, status = 'escalated_to_owner', escalated_at = ?
                        WHERE id = ?
                        """,
                        (ev["title"], ev["message"], now_iso, existing["id"]),
                    )
                    created_or_escalated.append(_fetch_one(conn, "SELECT * FROM driver_alerts WHERE id = ?", (existing["id"],)))
                continue

            is_immediate = ev["severity"] == "red_urgent" or bool(ev.get("immediate_owner"))
            a_status = "escalated_to_owner" if is_immediate else "driver_notified"
            due_at = now_iso if is_immediate else _iso(now_dt + timedelta(seconds=req.escalation_window_sec))
            esc_at = now_iso if is_immediate else None

            cur = conn.execute(
                """
                INSERT INTO driver_alerts
                (vehicle_number, driver_code, alert_type, severity, title, message,
                 status, escalation_window_sec, escalation_due_at, created_at, escalated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vnum,
                    driver_code,
                    ev["alert_type"],
                    ev["severity"],
                    ev["title"],
                    ev["message"],
                    a_status,
                    req.escalation_window_sec,
                    due_at,
                    now_iso,
                    esc_at,
                ),
            )
            created_or_escalated.append(_fetch_one(conn, "SELECT * FROM driver_alerts WHERE id = ?", (cur.lastrowid,)))

        # If health returned to green, auto-resolve thermal alerts
        if p["health_status"] == "green":
            conn.execute(
                "UPDATE driver_alerts SET status = 'resolved' WHERE vehicle_number = ? AND alert_type IN ('coolant_temp', 'engine_heat', 'predictive_wear') AND status != 'resolved'",
                (vnum,),
            )

        updated_drv = _fetch_one(conn, "SELECT safety_score FROM driver_users WHERE login_id = ?", (driver_code,))

    await ws_manager.broadcast(
        {
            "type": "driver_telemetry_update",
            "data": {
                "vehicle_number": vnum,
                "driver_code": driver_code,
                "telemetry": t,
                "prediction": p,
                "alerts": created_or_escalated,
            },
        }
    )

    return {
        "driver_code": driver_code,
        "driver_safety_score": updated_drv["safety_score"] if updated_drv else 95.0,
        "alerts": created_or_escalated,
    }


@app.post("/api/internal/sweep-escalations")
def internal_sweep_escalations(_: None = Depends(verify_internal_key)) -> dict:
    """Escalate unacknowledged driver alerts past their escalation window."""
    now_iso = _iso(datetime.now(timezone.utc))
    with get_driver_conn() as conn:
        due = _fetch_all(
            conn,
            """
            SELECT * FROM driver_alerts
            WHERE status = 'driver_notified'
              AND escalation_due_at IS NOT NULL
              AND escalation_due_at <= ?
            """,
            (now_iso,),
        )
        for row in due:
            conn.execute(
                "UPDATE driver_alerts SET status = 'escalated_to_owner', escalated_at = ? WHERE id = ?",
                (now_iso, row["id"]),
            )
            row["status"] = "escalated_to_owner"
            row["escalated_at"] = now_iso
    return {"escalated": due}


@app.get("/api/internal/fleet-vehicles")
def internal_fleet_vehicles(_: None = Depends(verify_internal_key)) -> dict:
    with get_driver_conn() as conn:
        drivers = _fetch_all(conn, "SELECT login_id AS driver_code, assigned_vehicle_number AS vehicle_number FROM driver_users")
        trips = _fetch_all(conn, "SELECT * FROM driver_trips WHERE status = 'active'")
    trips_by_v = {t["vehicle_number"]: t for t in trips}
    return {"vehicles": [{"vehicle_number": d["vehicle_number"], "driver_code": d["driver_code"], "trip": trips_by_v.get(d["vehicle_number"])} for d in drivers]}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8002)
