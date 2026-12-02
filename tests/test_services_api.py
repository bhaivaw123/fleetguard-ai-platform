"""End-to-end API tests for Owner Backend (:8000) & Driver Backend (:8002) JWT guards & persistence."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from shared.auth import INTERNAL_SYNC_KEY

ROOT = Path(__file__).resolve().parent.parent


def _load_service(folder: str, mod_prefix: str):
    svc_path = str(ROOT / folder)
    # Isolate database module name per service
    for key in list(sys.modules.keys()):
        if key == "database" or key.startswith("database."):
            sys.modules.pop(key)
    sys.path.insert(0, svc_path)
    try:
        db_spec = importlib.util.spec_from_file_location("database", str(ROOT / folder / "database.py"))
        db_mod = importlib.util.module_from_spec(db_spec)
        sys.modules["database"] = db_mod
        db_spec.loader.exec_module(db_mod)

        mod_name = f"{mod_prefix}_main"
        app_spec = importlib.util.spec_from_file_location(mod_name, str(ROOT / folder / "main.py"))
        app_mod = importlib.util.module_from_spec(app_spec)
        sys.modules[mod_name] = app_mod
        app_spec.loader.exec_module(app_mod)
        return app_mod.app
    finally:
        if svc_path in sys.path:
            sys.path.remove(svc_path)


def test_owner_and_driver_jwt_guards_and_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("OWNER_DB_PATH", str(tmp_path / "owner_fleet.db"))
    monkeypatch.setenv("DRIVER_DB_PATH", str(tmp_path / "driver_ops.db"))
    monkeypatch.setenv("DISABLE_CROSS_SYNC", "1")

    owner_app = _load_service("owner-backend", "owner")
    driver_app = _load_service("driver-backend", "driver")

    with TestClient(owner_app) as oc, TestClient(driver_app) as dc:
        # 1. Unauthenticated requests blocked
        assert oc.get("/api/owner/overview").status_code == 401
        assert dc.get("/api/driver/me").status_code == 401

        # 2. Owner Login (OWN-1001)
        o_login = oc.post("/api/owner/auth/login", json={"identifier": "OWN-1001", "password": "Owner@2026"})
        assert o_login.status_code == 200
        owner_token = o_login.json()["access_token"]

        # 3. Driver Login (driver@fleetai.com)
        d_login = dc.post("/api/driver/auth/login", json={"identifier": "driver@fleetai.com", "password": "Driver@2026"})
        assert d_login.status_code == 200
        driver_token = d_login.json()["access_token"]

        # 4. Strict Role Guard: Driver JWT rejected by Owner & vice-versa
        assert oc.get("/api/owner/overview", headers={"Authorization": f"Bearer {driver_token}"}).status_code == 403
        assert dc.get("/api/driver/me", headers={"Authorization": f"Bearer {owner_token}"}).status_code == 403

        # 5. Driver Persistence (Attendance + Toll Calculation)
        att_res = dc.post(
            "/api/driver/attendance",
            headers={"Authorization": f"Bearer {driver_token}"},
            json={"action": "check_in", "notes": "Stage Demo Check-In"},
        )
        assert att_res.status_code == 200
        assert att_res.json()["attendance"][0]["notes"] == "Stage Demo Check-In"

        corridors = dc.get("/api/driver/tolls/corridors", headers={"Authorization": f"Bearer {driver_token}"}).json()["corridors"]
        toll_res = dc.post(
            "/api/driver/tolls/calculate",
            headers={"Authorization": f"Bearer {driver_token}"},
            json={"corridor_id": corridors[0]["id"], "round_trip": True},
        )
        assert toll_res.status_code == 200
        assert len(toll_res.json()["toll_history"]) == 1

        # 6. Cross-service Internal Sync -> Owner Command Center reflects alert
        sync_res = oc.post(
            "/api/internal/sync",
            headers={"X-Internal-Key": INTERNAL_SYNC_KEY},
            json={
                "event_type": "alert_escalated",
                "payload": {
                    "source_alert_id": 99,
                    "vehicle_number": "MP-04-GA-4821",
                    "driver_code": "DRV-2001",
                    "alert_type": "engine_heat",
                    "severity": "red_urgent",
                    "title": "RED STATUS: Stage Overheat Test",
                    "message": "Engine hit 112.8°C",
                },
            },
        )
        assert sync_res.status_code == 200

        ov = oc.get("/api/owner/overview", headers={"Authorization": f"Bearer {owner_token}"}).json()
        assert any(a["title"] == "RED STATUS: Stage Overheat Test" for a in ov["escalated_alerts"])
