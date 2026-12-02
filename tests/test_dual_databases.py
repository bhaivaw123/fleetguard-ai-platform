"""Tests verifying strict separation & persistence of owner_fleet.db and driver_ops.db."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from shared.auth import verify_password

ROOT = Path(__file__).resolve().parent.parent


def _load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / rel_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_independent_databases_and_credentials(tmp_path):
    owner_db_mod = _load_mod("owner_database", "owner-backend/database.py")
    driver_db_mod = _load_mod("driver_database", "driver-backend/database.py")

    owner_file = tmp_path / "owner_fleet.db"
    driver_file = tmp_path / "driver_ops.db"

    o_res = owner_db_mod.seed_owner_db(db_path=owner_file, reset=True)
    d_res = driver_db_mod.seed_driver_db(db_path=driver_file, reset=True)

    assert o_res["owner_login"] == "OWN-1001"
    assert d_res["primary_driver"] == "DRV-2001"

    with owner_db_mod.get_owner_conn(owner_file) as oconn:
        owner = oconn.execute("SELECT * FROM owner_users WHERE login_id = 'OWN-1001'").fetchone()
        tables = {r[0] for r in oconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert owner is not None
        assert verify_password("Owner@2026", owner["password_hash"])
        assert "obd_telemetry_logs" not in tables  # strictly separated!
        assert "compliance_documents" in tables

    with driver_db_mod.get_driver_conn(driver_file) as dconn:
        driver = dconn.execute("SELECT * FROM driver_users WHERE login_id = 'DRV-2001'").fetchone()
        tables = {r[0] for r in dconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert driver is not None
        assert verify_password("Driver@2026", driver["password_hash"])
        assert "owner_users" not in tables  # strictly separated!
        assert "obd_telemetry_logs" in tables
        assert "toll_calculations" in tables
