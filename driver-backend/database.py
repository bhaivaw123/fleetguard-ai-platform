"""Driver Operations Database connection, initialization, and seeding (driver_ops.db)."""

from __future__ import annotations

import json
import math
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
DEFAULT_DRIVER_DB = SERVICE_DIR / "data" / "driver_ops.db"


def get_driver_db_path() -> Path:
    env_p = os.environ.get("DRIVER_DB_PATH")
    p = Path(env_p) if env_p else DEFAULT_DRIVER_DB
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def connect_driver_db(db_path: Path | str | None = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path else get_driver_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


@contextmanager
def get_driver_conn(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect_driver_db(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_driver_db(db_path: Path | str | None = None) -> Path:
    target = Path(db_path) if db_path else get_driver_db_path()
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_driver_conn(target) as conn:
        conn.executescript(sql)
    return target


def _day(offset: int) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def seed_driver_db(db_path: Path | str | None = None, reset: bool = False) -> dict:
    """Seed driver_ops.db with DRV-2001 (driver@fleetai.com / Driver@2026) and active telemetry."""
    target = init_driver_db(db_path)
    now = datetime.now(timezone.utc)

    with get_driver_conn(target) as conn:
        count = conn.execute("SELECT COUNT(*) FROM driver_users").fetchone()[0]
        if count > 0 and not reset:
            return {"status": "already_seeded", "db": str(target)}

        if reset:
            for tbl in (
                "toll_calculations",
                "toll_corridors",
                "challans",
                "driver_alerts",
                "ml_health_snapshots",
                "obd_telemetry_logs",
                "driver_documents_cache",
                "driver_trips",
                "driver_attendance",
                "driver_sessions",
                "driver_users",
            ):
                conn.execute(f"DELETE FROM {tbl}")

        # 1. Toll Corridors
        for _key, route in CORRIDORS.items():
            o_city = route["origin"][0].split(" (")[0]
            d_city = route["dest"][0].split(" (")[0]
            r2 = sum(p["rate_2"] for p in route["plazas"])
            r3 = sum(p["rate_3"] for p in route["plazas"])
            r4 = sum(p["rate_4_plus"] for p in route["plazas"])
            conn.execute(
                """
                INSERT INTO toll_corridors
                (origin_city, destination_city, highway_name, distance_km, toll_plaza_count,
                 plazas_json, rate_2_axle_inr, rate_3_axle_inr, rate_4_plus_axle_inr)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    o_city,
                    d_city,
                    route["highway"],
                    route["distance_km"],
                    len(route["plazas"]),
                    json.dumps(route["plazas"]),
                    r2,
                    r3,
                    r4,
                ),
            )

        doc_offsets_by_idx = [
            [("PUC", 8), ("RC", 1400), ("INSURANCE", 115), ("FITNESS", 65), ("PERMIT", 310)],
            [("PUC", 4), ("RC", 12), ("INSURANCE", 25), ("FITNESS", 10), ("PERMIT", 130)],
            [("PUC", -10), ("RC", 1200), ("INSURANCE", 165), ("FITNESS", -15), ("PERMIT", 430)],
            [("PUC", 140), ("RC", 2100), ("INSURANCE", 305), ("FITNESS", 305), ("PERMIT", 630)],
        ]

        pw_hash = hash_password("Driver@2026")
        for idx, spec in enumerate(FLEET_ASSIGNMENTS):
            conn.execute(
                """
                INSERT INTO driver_users
                (login_id, email, full_name, phone, license_number, license_expiry,
                 assigned_vehicle_number, vehicle_model, axle_type, safety_score, password_hash, role)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'driver')
                """,
                (
                    spec["driver_code"],
                    spec["email"],
                    spec["full_name"],
                    spec["phone"],
                    spec["license_number"],
                    _day(spec["license_days"]),
                    spec["vehicle_number"],
                    spec["model"],
                    spec["axle_type"],
                    spec["safety_score"],
                    pw_hash,
                ),
            )

            corridor = CORRIDORS[spec["route"]]
            wps = corridor["waypoints"]
            trip_cur = conn.execute(
                """
                INSERT INTO driver_trips
                (job_code, driver_code, vehicle_number, origin_name, origin_lat, origin_lng,
                 destination_name, destination_lat, destination_lng, waypoints_json,
                 planned_distance_km, actual_distance_km, cargo_type, status, started_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    spec["job_code"],
                    spec["driver_code"],
                    spec["vehicle_number"],
                    corridor["origin"][0],
                    corridor["origin"][1],
                    corridor["origin"][2],
                    corridor["dest"][0],
                    corridor["dest"][1],
                    corridor["dest"][2],
                    json.dumps(wps),
                    corridor["distance_km"],
                    round(corridor["distance_km"] * 0.52, 1),
                    spec["cargo"],
                    _iso(now - timedelta(hours=3)),
                ),
            )
            trip_id = trip_cur.lastrowid

            # Attendance logs (Today + Yesterday)
            conn.execute(
                """
                INSERT INTO driver_attendance
                (driver_code, vehicle_number, attendance_date, check_in_at, status, shift_hours, notes)
                VALUES (?, ?, ?, ?, 'on_trip', 5.5, 'Active highway shift')
                """,
                (spec["driver_code"], spec["vehicle_number"], _day(0), _iso(now - timedelta(hours=5))),
            )
            conn.execute(
                """
                INSERT INTO driver_attendance
                (driver_code, vehicle_number, attendance_date, check_in_at, check_out_at, status, shift_hours, notes)
                VALUES (?, ?, ?, ?, ?, 'present', 9.2, 'Completed freight delivery')
                """,
                (
                    spec["driver_code"],
                    spec["vehicle_number"],
                    _day(-1),
                    _iso(now - timedelta(days=1, hours=10)),
                    _iso(now - timedelta(days=1, hours=1)),
                ),
            )

            # Document cache
            v_clean = spec["vehicle_number"].replace("-", "")
            for dtype, e_off in doc_offsets_by_idx[idx]:
                d_stat = "expired" if e_off < 0 else ("expiring_soon" if e_off <= 15 else "valid")
                conn.execute(
                    """
                    INSERT INTO driver_documents_cache (vehicle_number, doc_type, document_number, expiry_date, status)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (spec["vehicle_number"], dtype, f"{dtype}-{v_clean}-26", _day(e_off), d_stat),
                )

            # 24 Historical OBD-II Telemetry Readings
            for step in range(24):
                ts = now - timedelta(minutes=(23 - step) * 5)
                frac = step / 23.0
                wp_idx = min(len(wps) - 2, int(frac * (len(wps) - 1)))
                local_t = (frac * (len(wps) - 1)) - wp_idx
                lat = wps[wp_idx][0] + (wps[wp_idx + 1][0] - wps[wp_idx][0]) * local_t
                lng = wps[wp_idx][1] + (wps[wp_idx + 1][1] - wps[wp_idx][1]) * local_t

                eng_t = 86.0 + 1.8 * math.sin(step * 0.4)
                cool_t = 82.0 + 1.5 * math.sin(step * 0.35)
                oil = 46.5
                volt = 24.4
                spd = 61.5 + 3.5 * math.cos(step * 0.4)
                dtc = None
                dev_km = 0.1
                off_rt = 0

                if spec["initial_health"] == "red":
                    eng_t = 91.0 + step * 0.88
                    cool_t = 87.0 + step * 0.89
                    oil = 40.0 - step * 0.68
                    if step >= 20:
                        dtc = "P0217"
                elif spec["initial_health"] == "amber":
                    eng_t = 88.0 + step * 0.45
                    cool_t = 84.5 + step * 0.46
                    if step >= 19:
                        lat += 0.032
                        lng += 0.022
                        dev_km = 3.8
                        off_rt = 1

                conn.execute(
                    """
                    INSERT INTO obd_telemetry_logs
                    (vehicle_number, trip_id, recorded_at, engine_temp_c, coolant_temp_c, rpm, speed_kmh,
                     oil_pressure_psi, battery_voltage, fuel_level_pct, engine_load_pct,
                     harsh_braking, harsh_accel, overspeeding, dtc_code,
                     lat, lng, heading_deg, route_deviation_km, off_route, camera_event, camera_confidence)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?, ?, 112.0, ?, ?, 'none', 0.0)
                    """,
                    (
                        spec["vehicle_number"],
                        trip_id,
                        _iso(ts),
                        round(eng_t, 2),
                        round(cool_t, 2),
                        1580,
                        round(spd, 1),
                        round(oil, 1),
                        volt,
                        round(79.0 - step * 0.4, 1),
                        65.0,
                        dtc,
                        round(lat, 6),
                        round(lng, 6),
                        dev_km,
                        off_rt,
                    ),
                )

            # ML Health Snapshot
            if spec["initial_health"] == "red":
                snap = ("cooling_system", 0.90, 91.5, 3.5, "red", "CRITICAL: Coolant 107.4°C & Engine 111.2°C (DTC P0217). Pull over safely.")
            elif spec["initial_health"] == "amber":
                snap = ("engine_thermal", 0.58, 59.0, 28.0, "amber", "Thermal climb detected along NE-1. Schedule coolant check.")
            else:
                snap = ("none", 0.08, 14.0, 460.0, "green", "Powertrain & thermal parameters nominal.")
            conn.execute(
                """
                INSERT INTO ml_health_snapshots
                (vehicle_number, evaluated_at, predicted_component, failure_probability, risk_score, estimated_rul_hours, health_status, recommendation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (spec["vehicle_number"], _iso(now), *snap),
            )

        # Challans
        challan_rows = [
            ("CH-MP-2026-44102", "MP-04-GA-4821", "DRV-2001", _iso(now - timedelta(days=4)), "Dewas Bypass NH-46", "Heavy Axle Lane Violation", 2000.0, "unpaid", _day(10)),
            ("CH-MH-2026-88412", "MH-12-PQ-7734", "DRV-2002", _iso(now - timedelta(days=7)), "Lonavala Ghat Expressway", "Overspeeding (>80 km/h)", 4000.0, "unpaid", _day(5)),
            ("CH-GJ-2026-77219", "GJ-05-CV-2190", "DRV-2003", _iso(now - timedelta(days=3)), "Anand Expressway Exit", "Route Deviation / No-Entry", 5000.0, "disputed", _day(12)),
        ]
        for ch in challan_rows:
            conn.execute(
                """
                INSERT INTO challans
                (challan_number, vehicle_number, driver_code, issued_at, location, violation_type, amount_inr, status, due_date)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ch,
            )

        # Driver alert for MH-12-PQ-7734
        conn.execute(
            """
            INSERT INTO driver_alerts
            (vehicle_number, driver_code, alert_type, severity, title, message, status, escalation_window_sec, escalated_at)
            VALUES ('MH-12-PQ-7734', 'DRV-2002', 'coolant_temp', 'red_urgent',
                    'RED STATUS: Critical Coolant & Engine Overheat (111.2°C)',
                    'Coolant reached 107.4°C (DTC P0217). Pull over safely and await maintenance dispatch.',
                    'escalated_to_owner', 25, ?)
            """,
            (_iso(now - timedelta(minutes=6)),),
        )

    return {"status": "seeded", "primary_driver": "DRV-2001", "drivers": len(FLEET_ASSIGNMENTS), "db": str(target)}


if __name__ == "__main__":
    print(json.dumps(seed_driver_db(reset=True), indent=2))
