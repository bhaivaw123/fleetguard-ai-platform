"""Unified Stage Launcher: Orchestrates all 4 independent components simultaneously.

1. MQTT Broker (Dev MQTT 3.1.1 on :1883 unless external Mosquitto is running)
2. Owner Backend Service (:8000, owner_fleet.db)
3. Driver Backend Service (:8002, driver_ops.db)
4. MQTT + ML Predictive Worker & Live Highway Simulator
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent


def _port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Start FleetGuard AI Dual-Backend Stage Platform")
    parser.add_argument("--reset-db", action="store_true", help="Reset & re-seed both owner_fleet.db and driver_ops.db")
    parser.add_argument("--no-sim", action="store_true", help="Disable automatic background highway telemetry ticks")
    args = parser.parse_args()

    py = sys.executable
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT_DIR)
    if args.reset_db:
        subprocess.run([py, str(ROOT_DIR / "owner-backend" / "database.py")], env=env, check=True)
        subprocess.run([py, str(ROOT_DIR / "driver-backend" / "database.py")], env=env, check=True)

    procs: list[subprocess.Popen] = []

    try:
        # 1. Start MQTT Broker if Mosquitto isn't already bound on 1883
        if not _port_open("127.0.0.1", 1883):
            procs.append(subprocess.Popen([py, str(ROOT_DIR / "mqtt-ml-worker" / "dev_mqtt_broker.py")], env=env))
            time.sleep(0.5)

        # 2. Start Owner Backend (:8000) & Driver Backend (:8002)
        procs.append(subprocess.Popen([py, str(ROOT_DIR / "owner-backend" / "main.py")], env=env))
        procs.append(subprocess.Popen([py, str(ROOT_DIR / "driver-backend" / "main.py")], env=env))

        # Wait until both backends are listening
        for _ in range(30):
            if _port_open("127.0.0.1", 8000) and _port_open("127.0.0.1", 8002):
                break
            time.sleep(0.3)

        # 3. Start MQTT + ML Worker
        procs.append(subprocess.Popen([py, str(ROOT_DIR / "mqtt-ml-worker" / "worker.py")], env=env))
        time.sleep(1.5)

        # 4. Start Highway Simulator
        if not args.no_sim:
            procs.append(subprocess.Popen([py, str(ROOT_DIR / "mqtt-ml-worker" / "simulator.py")], env=env))

        print("\n=== FleetGuard AI Stage Platform LIVE ===")
        print("Unified Dashboard & Owner Backend : http://127.0.0.1:8000")
        print("Driver Co-Pilot Backend API       : http://127.0.0.1:8002")
        print("Owner Demo Login  : OWN-1001 / owner@fleetai.com  | Pass: Owner@2026")
        print("Driver Demo Login : DRV-2001 / driver@fleetai.com | Pass: Driver@2026")
        print("Press Ctrl+C to stop all services.\n")

        while all(p.poll() is None for p in procs):
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            try:
                p.send_signal(signal.SIGTERM)
            except Exception:
                pass
        for p in procs:
            try:
                p.wait(timeout=3)
            except Exception:
                p.kill()


if __name__ == "__main__":
    main()
