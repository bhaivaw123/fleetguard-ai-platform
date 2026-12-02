"""Continuous Live Highway OBD-II + GPS + AI Camera MQTT Simulator."""

from __future__ import annotations

import json
import logging
import math
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import paho.mqtt.client as mqtt

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shared.auth import DRIVER_SERVICE_URL, INTERNAL_SYNC_KEY, MQTT_HOST, MQTT_PORT  # noqa: E402

logger = logging.getLogger("mqtt_simulator")


class HighwaySimulator:
    def __init__(self, mqtt_host: str = MQTT_HOST, mqtt_port: int = MQTT_PORT) -> None:
        self.mqtt_host = mqtt_host
        self.mqtt_port = mqtt_port
        self.tick = 0
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="fleet_highway_sim")
        self.http = httpx.Client(timeout=3.0)
        self.headers = {"X-Internal-Key": INTERNAL_SYNC_KEY}

    def run_tick(self) -> int:
        self.tick += 1
        res = self.http.get(f"{DRIVER_SERVICE_URL}/api/internal/fleet-vehicles", headers=self.headers)
        res.raise_for_status()
        vehicles = res.json().get("vehicles", [])
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

        for idx, item in enumerate(vehicles):
            vnum = item["vehicle_number"]
            trip = item.get("trip") or {}
            wps = json.loads(trip["waypoints_json"]) if trip.get("waypoints_json") else [[22.0, 78.0], [22.5, 78.5]]
            prog = ((self.tick * 0.03) + idx * 0.21) % 0.94
            seg = min(len(wps) - 2, int(prog * (len(wps) - 1)))
            local_t = prog * (len(wps) - 1) - seg
            ax, ay = wps[seg]
            bx, by = wps[seg + 1]
            lat = ax + (bx - ax) * local_t
            lng = ay + (by - ay) * local_t
            heading = (math.degrees(math.atan2(by - ay, bx - ax)) + 360.0) % 360.0

            # Keep DRV-2001 (MP-04-GA-4821) healthy by default for stage fault trigger demo!
            eng_t = 86.0 + random.uniform(-1.0, 1.8)
            cool_t = 82.5 + random.uniform(-1.0, 1.5)
            oil = 46.0 + random.uniform(-1.0, 1.2)
            volt = 24.4 + random.uniform(-0.1, 0.1)
            spd = 62.0 + random.uniform(-4.0, 5.0)
            dtc = None
            off_rt = 0
            dev_km = 0.1

            if vnum == "MH-12-PQ-7734":
                eng_t = 110.5 + random.uniform(-0.5, 1.5)
                cool_t = 107.0 + random.uniform(-0.4, 1.0)
                oil = 23.0
                dtc = "P0217"
            elif vnum == "GJ-05-CV-2190":
                eng_t = 98.2 + random.uniform(-0.8, 1.0)
                cool_t = 95.0 + random.uniform(-0.5, 1.0)
                lat += 0.032
                lng += 0.021
                off_rt = 1
                dev_km = 3.8

            frame = {
                "vehicle_number": vnum,
                "driver_code": item["driver_code"],
                "recorded_at": now_iso,
                "engine_temp_c": round(eng_t, 2),
                "coolant_temp_c": round(cool_t, 2),
                "rpm": int(1480 + spd * 11),
                "speed_kmh": round(spd, 1),
                "oil_pressure_psi": round(oil, 1),
                "battery_voltage": round(volt, 2),
                "fuel_level_pct": round(max(18.0, 76.0 - (self.tick % 40) * 0.4), 1),
                "engine_load_pct": round(64.0 + random.uniform(-4.0, 6.0), 1),
                "harsh_braking": 0,
                "harsh_accel": 0,
                "overspeeding": 0,
                "dtc_code": dtc,
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "heading_deg": round(heading, 1),
                "route_deviation_km": dev_km,
                "off_route": off_rt,
                "camera_event": "none",
                "camera_confidence": 0.0,
            }
            self.client.publish(f"fleet/{vnum}/telemetry", json.dumps(frame), qos=1)
        return len(vehicles)

    def serve_forever(self, interval: float = 4.0) -> None:
        self.client.connect(self.mqtt_host, self.mqtt_port, keepalive=30)
        self.client.loop_start()
        try:
            while True:
                try:
                    self.run_tick()
                except Exception as exc:
                    logger.debug("Simulator waiting for services: %s", exc)
                time.sleep(interval)
        finally:
            self.client.loop_stop()
            self.client.disconnect()
            self.http.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    HighwaySimulator().serve_forever()
