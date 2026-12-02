"""Independent Owner Command Center Backend Service (Port 8000, owner_fleet.db)."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from database import get_owner_conn, seed_owner_db  # noqa: E402
from shared.auth import create_jwt, require_role, verify_internal_key, verify_password  # noqa: E402

logger = logging.getLogger("owner_backend")
FRONTEND_DIR = ROOT_DIR / "frontend"
require_owner = require_role("owner")


class LoginRequest(BaseModel):
    identifier: str  # email or OWN-1001
    password: str


class SyncEventRequest(BaseModel):
    event_type: str  # telemetry_snapshot | alert_escalated | alert_resolved | attendance_update | trip_update
    payload: dict[str, Any]


class OwnerConnectionManager:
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


ws_manager = OwnerConnectionManager()

app = FastAPI(title="FleetGuard AI — Owner Command Center Service", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    seed_owner_db(reset=False)


def _fetch_all(conn, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _fetch_one(conn, sql: str, params: tuple = ()) -> dict | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


# ---------------------------------------------------------------------------
# Owner Authentication
# ---------------------------------------------------------------------------
@app.post("/api/owner/auth/login")
def owner_login(req: LoginRequest) -> dict:
    ident = req.identifier.strip()
    with get_owner_conn() as conn:
        user = _fetch_one(
            conn,
            "SELECT * FROM owner_users WHERE LOWER(email) = LOWER(?) OR UPPER(login_id) = UPPER(?)",
            (ident, ident),
        )
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid owner credentials")

    token = create_jwt(
        {
            "sub": user["login_id"],
            "email": user["email"],
            "name": user["full_name"],
            "company": user["company_name"],
            "role": "owner",
        }
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "login_id": user["login_id"],
            "email": user["email"],
            "full_name": user["full_name"],
            "company_name": user["company_name"],
            "role": "owner",
        },
    }


@app.get("/api/owner/health")
def owner_health() -> dict:
    return {"service": "owner-backend", "status": "ok", "ws_clients": len(ws_manager.clients)}


# ---------------------------------------------------------------------------
# WebSocket Live Stream for Owner Command Center
# ---------------------------------------------------------------------------
@app.websocket("/ws/owner")
async def owner_websocket(ws: WebSocket) -> None:
    await ws_manager.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)


# ---------------------------------------------------------------------------
# Authenticated Owner Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/owner/overview")
def owner_overview(_user: dict = Depends(require_owner)) -> dict:
    with get_owner_conn() as conn:
        vehicles = _fetch_all(
            conn,
            """
            SELECT fv.*,
                   fd.full_name AS driver_name, fd.phone AS driver_phone,
                   fd.safety_score AS driver_safety_score, fd.license_expiry,
                   vm.health_status, vm.risk_score, vm.predicted_component, vm.estimated_rul_hours,
                   vm.recommendation, vm.engine_temp_c, vm.coolant_temp_c, vm.oil_pressure_psi,
                   vm.battery_voltage, vm.speed_kmh, vm.lat, vm.lng, vm.route_deviation_km,
                   vm.off_route, vm.camera_event, vm.active_job_code, vm.origin_name,
                   vm.destination_name, vm.waypoints_json, vm.last_synced_at
            FROM fleet_vehicles fv
            LEFT JOIN fleet_drivers fd ON fd.driver_code = fv.assigned_driver_code
            LEFT JOIN vehicle_live_mirror vm ON vm.vehicle_number = fv.vehicle_number
            ORDER BY CASE vm.health_status WHEN 'red' THEN 0 WHEN 'amber' THEN 1 ELSE 2 END, fv.id
            """,
        )

        for v in vehicles:
            docs = _fetch_all(
                conn,
                "SELECT * FROM compliance_documents WHERE vehicle_number = ? ORDER BY expiry_date ASC",
                (v["vehicle_number"],),
            )
            v["documents"] = docs
            v["doc_warnings"] = sum(1 for d in docs if d["status"] in ("expired", "expiring_soon"))
            v["waypoints"] = json.loads(v["waypoints_json"]) if v.get("waypoints_json") else []

        escalated_alerts = _fetch_all(
            conn,
            """
            SELECT oa.*, fd.full_name AS driver_name, fd.phone AS driver_phone
            FROM owner_alerts oa
            LEFT JOIN fleet_drivers fd ON fd.driver_code = oa.driver_code
            WHERE oa.status != 'resolved'
            ORDER BY CASE oa.severity WHEN 'red_urgent' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, oa.escalated_at DESC
            """,
        )

        doc_warns = _fetch_one(
            conn,
            "SELECT COUNT(*) AS cnt FROM compliance_documents WHERE status IN ('expired', 'expiring_soon')",
        )
        attendance_today = _fetch_all(
            conn,
            """
            SELECT am.*, fd.full_name AS driver_name, fd.phone AS driver_phone
            FROM attendance_mirror am
            LEFT JOIN fleet_drivers fd ON fd.driver_code = am.driver_code
            ORDER BY am.synced_at DESC LIMIT 20
            """,
        )

    kpis = {
        "total_vehicles": len(vehicles),
        "red_urgent_count": sum(1 for v in vehicles if v["health_status"] == "red"),
        "amber_warning_count": sum(1 for v in vehicles if v["health_status"] == "amber"),
        "green_healthy_count": sum(1 for v in vehicles if v["health_status"] == "green"),
        "escalated_alerts_count": len(escalated_alerts),
        "doc_warnings_count": doc_warns["cnt"] if doc_warns else 0,
        "avg_fleet_risk": round(
            sum(float(v.get("risk_score") or 0) for v in vehicles) / max(1, len(vehicles)), 1
        ),
    }
    return {
        "kpis": kpis,
        "vehicles": vehicles,
        "escalated_alerts": escalated_alerts,
        "attendance_mirror": attendance_today,
    }


@app.get("/api/owner/compliance")
def owner_compliance(
    status_filter: str | None = None,
    vehicle_number: str | None = None,
    _user: dict = Depends(require_owner),
) -> dict:
    sql = """
        SELECT cd.*, fv.model, fd.full_name AS driver_name, fd.phone AS driver_phone
        FROM compliance_documents cd
        JOIN fleet_vehicles fv ON fv.vehicle_number = cd.vehicle_number
        LEFT JOIN fleet_drivers fd ON fd.driver_code = fv.assigned_driver_code
        WHERE 1=1
    """
    params: list[Any] = []
    if status_filter and status_filter != "all":
        sql += " AND cd.status = ?"
        params.append(status_filter)
    if vehicle_number and vehicle_number != "all":
        sql += " AND cd.vehicle_number = ?"
        params.append(vehicle_number)
    sql += " ORDER BY cd.expiry_date ASC"
    with get_owner_conn() as conn:
        docs = _fetch_all(conn, sql, tuple(params))
    return {"documents": docs}


@app.get("/api/owner/history")
def owner_history(
    vehicle_number: str | None = None,
    job_status: str | None = None,
    _user: dict = Depends(require_owner),
) -> dict:
    job_sql = """
        SELECT jh.*, fd.full_name AS driver_name, fd.phone AS driver_phone
        FROM job_history jh
        LEFT JOIN fleet_drivers fd ON fd.driver_code = jh.driver_code
        WHERE 1=1
    """
    j_params: list[Any] = []
    if vehicle_number and vehicle_number != "all":
        job_sql += " AND jh.vehicle_number = ?"
        j_params.append(vehicle_number)
    if job_status and job_status != "all":
        job_sql += " AND jh.status = ?"
        j_params.append(job_status)
    job_sql += " ORDER BY jh.started_at DESC"

    maint_sql = "SELECT * FROM maintenance_logs WHERE 1=1"
    m_params: list[Any] = []
    if vehicle_number and vehicle_number != "all":
        maint_sql += " AND vehicle_number = ?"
        m_params.append(vehicle_number)
    maint_sql += " ORDER BY service_date DESC"

    drv_sql = """
        SELECT fd.driver_code, fd.full_name, fd.phone, fd.safety_score,
               COUNT(jh.id) AS total_jobs,
               ROUND(COALESCE(SUM(jh.actual_distance_km), 0), 1) AS total_km_driven
        FROM fleet_drivers fd
        LEFT JOIN job_history jh ON jh.driver_code = fd.driver_code
        GROUP BY fd.driver_code
        ORDER BY total_km_driven DESC
    """
    with get_owner_conn() as conn:
        jobs = _fetch_all(conn, job_sql, tuple(j_params))
        maint = _fetch_all(conn, maint_sql, tuple(m_params))
        driver_km = _fetch_all(conn, drv_sql)
    return {"jobs": jobs, "maintenance_logs": maint, "driver_km_summary": driver_km}


@app.post("/api/owner/alerts/{alert_id}/resolve")
async def resolve_owner_alert(alert_id: int, _user: dict = Depends(require_owner)) -> dict:
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with get_owner_conn() as conn:
        existing = _fetch_one(conn, "SELECT * FROM owner_alerts WHERE id = ?", (alert_id,))
        if not existing:
            raise HTTPException(status_code=404, detail="Owner alert not found")
        conn.execute(
            "UPDATE owner_alerts SET status = 'resolved', resolved_at = ? WHERE id = ?",
            (now_iso, alert_id),
        )
        updated = _fetch_one(conn, "SELECT * FROM owner_alerts WHERE id = ?", (alert_id,))
    await ws_manager.broadcast({"type": "owner_alert_resolved", "data": updated})
    return {"alert": updated}


@app.post("/api/owner/reset-demo")
async def owner_reset_demo(_user: dict = Depends(require_owner)) -> dict:
    res = seed_owner_db(reset=True)
    await ws_manager.broadcast({"type": "fleet_reset", "data": res})
    return res


# ---------------------------------------------------------------------------
# Internal Cross-Backend Synchronization Endpoint (from Driver Backend / ML Worker)
# ---------------------------------------------------------------------------
@app.post("/api/internal/sync")
async def receive_cross_service_sync(
    req: SyncEventRequest,
    _: None = Depends(verify_internal_key),
) -> dict:
    p = req.payload
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    with get_owner_conn() as conn:
        if req.event_type == "telemetry_snapshot":
            vnum = p["vehicle_number"]
            conn.execute(
                """
                UPDATE vehicle_live_mirror
                SET health_status = ?, risk_score = ?, predicted_component = ?,
                    estimated_rul_hours = ?, recommendation = ?, engine_temp_c = ?,
                    coolant_temp_c = ?, oil_pressure_psi = ?, battery_voltage = ?,
                    speed_kmh = ?, lat = ?, lng = ?, route_deviation_km = ?,
                    off_route = ?, camera_event = ?, last_synced_at = ?
                WHERE vehicle_number = ?
                """,
                (
                    p.get("health_status", "green"),
                    p.get("risk_score", 10.0),
                    p.get("predicted_component", "none"),
                    p.get("estimated_rul_hours", 480.0),
                    p.get("recommendation", "Nominal"),
                    p.get("engine_temp_c", 86.0),
                    p.get("coolant_temp_c", 82.0),
                    p.get("oil_pressure_psi", 45.0),
                    p.get("battery_voltage", 24.4),
                    p.get("speed_kmh", 60.0),
                    p.get("lat", 22.0),
                    p.get("lng", 78.0),
                    p.get("route_deviation_km", 0.0),
                    int(p.get("off_route", 0)),
                    p.get("camera_event", "none"),
                    now_iso,
                    vnum,
                ),
            )
            km_step = round(float(p.get("speed_kmh", 0.0)) * (3.0 / 3600.0), 3)
            conn.execute(
                "UPDATE fleet_vehicles SET odometer_km = odometer_km + ? WHERE vehicle_number = ?",
                (km_step, vnum),
            )
            conn.execute(
                "UPDATE job_history SET actual_distance_km = actual_distance_km + ? WHERE vehicle_number = ? AND status = 'active'",
                (km_step, vnum),
            )
            if p.get("driver_safety_score") is not None and p.get("driver_code"):
                conn.execute(
                    "UPDATE fleet_drivers SET safety_score = ? WHERE driver_code = ?",
                    (p["driver_safety_score"], p["driver_code"]),
                )

        elif req.event_type == "alert_escalated":
            existing = _fetch_one(
                conn,
                """
                SELECT * FROM owner_alerts
                WHERE vehicle_number = ? AND alert_type = ? AND status != 'resolved'
                ORDER BY id DESC LIMIT 1
                """,
                (p["vehicle_number"], p["alert_type"]),
            )
            if existing:
                conn.execute(
                    """
                    UPDATE owner_alerts
                    SET severity = ?, title = ?, message = ?, escalated_at = ?
                    WHERE id = ?
                    """,
                    (p["severity"], p["title"], p["message"], now_iso, existing["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO owner_alerts
                    (source_alert_id, vehicle_number, driver_code, alert_type, severity, title, message, status, escalated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'escalated_to_owner', ?)
                    """,
                    (
                        p.get("source_alert_id"),
                        p["vehicle_number"],
                        p.get("driver_code"),
                        p["alert_type"],
                        p["severity"],
                        p["title"],
                        p["message"],
                        now_iso,
                    ),
                )

        elif req.event_type == "attendance_update":
            conn.execute(
                """
                INSERT INTO attendance_mirror (driver_code, vehicle_number, attendance_date, check_in_at, check_out_at, status, shift_hours, notes, synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(driver_code, attendance_date) DO UPDATE SET
                    check_out_at = excluded.check_out_at,
                    status = excluded.status,
                    shift_hours = excluded.shift_hours,
                    notes = excluded.notes,
                    synced_at = excluded.synced_at
                """,
                (
                    p["driver_code"],
                    p["vehicle_number"],
                    p["attendance_date"],
                    p.get("check_in_at"),
                    p.get("check_out_at"),
                    p["status"],
                    p.get("shift_hours", 0.0),
                    p.get("notes", ""),
                    now_iso,
                ),
            )

        elif req.event_type == "trip_update":
            conn.execute(
                """
                UPDATE vehicle_live_mirror
                SET active_job_code = ?, origin_name = ?, destination_name = ?, waypoints_json = ?, last_synced_at = ?
                WHERE vehicle_number = ?
                """,
                (
                    p.get("job_code"),
                    p.get("origin_name"),
                    p.get("destination_name"),
                    p.get("waypoints_json"),
                    now_iso,
                    p["vehicle_number"],
                ),
            )

    await ws_manager.broadcast({"type": req.event_type, "data": p, "synced_at": now_iso})
    return {"status": "synced", "event_type": req.event_type}


# ---------------------------------------------------------------------------
# Serve Unified Executive Frontend
# ---------------------------------------------------------------------------
if FRONTEND_DIR.exists():
    app.mount("/css", StaticFiles(directory=str(FRONTEND_DIR / "css")), name="css")
    app.mount("/js", StaticFiles(directory=str(FRONTEND_DIR / "js")), name="js")


@app.get("/")
def serve_frontend():
    return FileResponse(str(FRONTEND_DIR / "index.html"))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
