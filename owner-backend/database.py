"""Owner Fleet Database connection, initialization, and seeding (owner_fleet.db)."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shared.auth import hash_password  # noqa: E402
from shared.seed_catalog import CORRIDORS, FLEET_ASSIGNMENTS  # noqa: E402

SERVICE_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = SERVICE_DIR / "schema.sql"
DEFAULT_OWNER_DB = SERVICE_DIR / "data" / "owner_fleet.db"


def get_owner_db_path() -> Path:
    env_p = os.environ.get("OWNER_DB_PATH")
    p = Path(env_p) if env_p else DEFAULT_OWNER_DB
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def connect_owner_db(db_path: Path | str | None = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else get_owner_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


@contextmanager
def get_owner_conn(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect_owner_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_owner_db(db_path: Path | str | None = None) -> Path:
    target = Path(db_path) if db_path else get_owner_db_path()
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_owner_conn(target) as conn:
        conn.executescript(sql)
    return target


def _day(offset: int) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def seed_owner_db(db_path: Path | str | None = None, reset: bool = False) -> dict:
    """Seed owner_fleet.db with Owner account OWN-1001, fleet master, docs, jobs & mirrors."""
    target = init_owner_db(db_path)
    now = datetime.now(timezone.utc)

    with get_owner_conn(target) as conn:
        count = conn.execute("SELECT COUNT(*) FROM owner_users").fetchone()[0]
        if count > 0 and not reset:
            return {"status": "already_seeded", "db": str(target)}

        if reset:
            for tbl in (
                "owner_alerts",
                "attendance_mirror",
                "maintenance_logs",
                "job_history",
                "compliance_documents",
                "vehicle_live_mirror",
                "fleet_vehicles",
                "fleet_drivers",
                "owner_users",
            ):
                conn.execute(f"DELETE FROM {tbl}")

        # 1. Owner Account (OWN-1001 / owner@fleetai.com / Owner@2026)
        conn.execute(
            """
            INSERT INTO owner_users (login_id, email, full_name, company_name, password_hash, role)
            VALUES (?, ?, ?, ?, ?, 'owner')
            """,
            (
                "OWN-1001",
                "owner@fleetai.com",
                "Arjun Mehta",
                "BharatLine Heavy Logistics Pvt. Ltd.",
                hash_password("Owner@2026"),
            ),
        )

        # 2. Drivers, Vehicles, Live Mirror & Active Jobs
        doc_offsets_by_idx = [
            [("PUC", -172, 8), ("RC", -900, 1400), ("INSURANCE", -250, 115), ("FITNESS", -300, 65), ("PERMIT", -420, 310)],
            [("PUC", -176, 4), ("RC", -1800, 12), ("INSURANCE", -340, 25), ("FITNESS", -355, 10), ("PERMIT", -600, 130)],
            [("PUC", -190, -10), ("RC", -1100, 1200), ("INSURANCE", -200, 165), ("FITNESS", -380, -15), ("PERMIT", -300, 430)],
            [("PUC", -40, 140), ("RC", -450, 2100), ("INSURANCE", -60, 305), ("FITNESS", -60, 305), ("PERMIT", -100, 630)],
        ]

        for idx, spec in enumerate(FLEET_ASSIGNMENTS):
            conn.execute(
                """
                INSERT INTO fleet_drivers (driver_code, full_name, phone, license_number, license_expiry, home_base, safety_score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    spec["driver_code"],
                    spec["full_name"],
                    spec["phone"],
                    spec["license_number"],
                    _day(spec["license_days"]),
                    spec["home_base"],
                    spec["safety_score"],
                ),
            )

            conn.execute(
                """
                INSERT INTO fleet_vehicles (vehicle_number, model, axle_type, year_of_mfg, odometer_km, assigned_driver_code)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    spec["vehicle_number"],
                    spec["model"],
                    spec["axle_type"],
                    spec["year"],
                    spec["odometer_km"],
                    spec["driver_code"],
                ),
            )

            corridor = CORRIDORS[spec["route"]]
            wps = corridor["waypoints"]
            mid = wps[2]

            h_stat = spec["initial_health"]
            eng_t, cool_t, oil, volt, r_score, comp, rul, rec = (86.4, 82.1, 46.5, 24.4, 14.0, "none", 460.0, "Powertrain & thermal parameters nominal.")
            if h_stat == "red":
                eng_t, cool_t, oil, volt, r_score, comp, rul, rec = (
                    111.2, 107.4, 24.0, 23.6, 91.5, "cooling_system", 3.5,
                    "CRITICAL: Coolant 107.4°C & Engine 111.2°C (DTC P0217). Immediate roadside inspection required."
                )
            elif h_stat == "amber":
                eng_t, cool_t, oil, volt, r_score, comp, rul, rec = (
                    98.4, 95.1, 38.0, 24.0, 59.0, "engine_thermal", 28.0,
                    "Thermal climb detected along NE-1. Schedule coolant flush at Vadodara hub."
                )

            conn.execute(
                """
                INSERT INTO vehicle_live_mirror
                (vehicle_number, driver_code, health_status, risk_score, predicted_component,
                 estimated_rul_hours, recommendation, engine_temp_c, coolant_temp_c, oil_pressure_psi,
                 battery_voltage, speed_kmh, lat, lng, route_deviation_km, off_route, camera_event,
                 active_job_code, origin_name, destination_name, waypoints_json, last_synced_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'none', ?, ?, ?, ?, ?)
                """,
                (
                    spec["vehicle_number"],
                    spec["driver_code"],
                    h_stat,
                    r_score,
                    comp,
                    rul,
                    rec,
                    eng_t,
                    cool_t,
                    oil,
                    volt,
                    61.5,
                    mid[0],
                    mid[1],
                    3.8 if idx == 2 else 0.1,
                    1 if idx == 2 else 0,
                    spec["job_code"],
                    corridor["origin"][0],
                    corridor["dest"][0],
                    json.dumps(wps),
                    _iso(now),
                ),
            )

            # Compliance Documents (PUC, RC, Insurance, Fitness, Permit)
            v_clean = spec["vehicle_number"].replace("-", "")
            for dtype, i_off, e_off in doc_offsets_by_idx[idx]:
                d_stat = "expired" if e_off < 0 else ("expiring_soon" if e_off <= 15 else "valid")
                conn.execute(
                    """
                    INSERT INTO compliance_documents (vehicle_number, doc_type, document_number, issued_date, expiry_date, status)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (spec["vehicle_number"], dtype, f"{dtype}-{v_clean}-26", _day(i_off), _day(e_off), d_stat),
                )

            # Active Job + Completed Historical Job
            conn.execute(
                """
                INSERT INTO job_history
                (job_code, vehicle_number, driver_code, origin_name, destination_name, cargo_type,
                 planned_distance_km, actual_distance_km, status, started_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    spec["job_code"],
                    spec["vehicle_number"],
                    spec["driver_code"],
                    corridor["origin"][0],
                    corridor["dest"][0],
                    spec["cargo"],
                    corridor["distance_km"],
                    round(corridor["distance_km"] * 0.52, 1),
                    _iso(now - timedelta(hours=3)),
                ),
            )
            conn.execute(
                """
                INSERT INTO job_history
                (job_code, vehicle_number, driver_code, origin_name, destination_name, cargo_type,
                 planned_distance_km, actual_distance_km, status, started_at, completed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?)
                """,
                (
                    f"JOB-2026-190{idx + 1}",
                    spec["vehicle_number"],
                    spec["driver_code"],
                    corridor["dest"][0],
                    corridor["origin"][0],
                    "Return Freight Load",
                    corridor["distance_km"],
                    corridor["distance_km"] + 2.4,
                    _iso(now - timedelta(days=2, hours=8)),
                    _iso(now - timedelta(days=2, hours=2)),
                ),
            )

            # Attendance Mirror
            conn.execute(
                """
                INSERT INTO attendance_mirror
                (driver_code, vehicle_number, attendance_date, check_in_at, status, shift_hours, notes)
                VALUES (?, ?, ?, ?, 'on_trip', 5.5, 'Active highway shift')
                """,
                (spec["driver_code"], spec["vehicle_number"], _day(0), _iso(now - timedelta(hours=5))),
            )

        # 3. Maintenance Logs (Truck History)
        maint_rows = [
            ("MP-04-GA-4821", _day(-22), "preventive", "Engine Oil & Coolant Flush", 112000.0, 11400.0, 3.5, "Routine 110k km highway service."),
            ("MH-12-PQ-7734", _day(-16), "predictive_repair", "Brake Pads & Caliper", 180200.0, 19200.0, 6.0, "Replaced pads flagged by harsh-braking wear model."),
            ("GJ-05-CV-2190", _day(-35), "breakdown", "Radiator Hose", 89400.0, 23800.0, 12.0, "Roadside hose failure prior to predictive alerts."),
            ("KA-01-FL-7745", _day(-9), "inspection", "Multi-Axle Alignment", 50100.0, 5200.0, 2.0, "All axles calibrated within OEM spec."),
        ]
        for row in maint_rows:
            conn.execute(
                """
                INSERT INTO maintenance_logs
                (vehicle_number, service_date, service_type, component, odometer_km, cost_inr, downtime_hours, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )

        # 4. Initial Escalated Owner Alert for MH-12-PQ-7734 (Red Status)
        conn.execute(
            """
            INSERT INTO owner_alerts
            (source_alert_id, vehicle_number, driver_code, alert_type, severity, title, message, status, escalated_at)
            VALUES (1, 'MH-12-PQ-7734', 'DRV-2002', 'coolant_temp', 'red_urgent',
                    'RED STATUS: Critical Coolant & Engine Overheat (111.2°C)',
                    'MH-12-PQ-7734 exceeded 107°C coolant threshold on Pune-Mumbai Expressway (DTC P0217). Immediate maintenance dispatch required.',
                    'escalated_to_owner', ?)
            """,
            (_iso(now - timedelta(minutes=6)),),
        )

    return {"status": "seeded", "owner_login": "OWN-1001", "vehicles": len(FLEET_ASSIGNMENTS), "db": str(target)}


if __name__ == "__main__":
    print(json.dumps(seed_owner_db(reset=True), indent=2))
