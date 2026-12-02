"""MQTT + ML Ingestion & Cross-Backend Escalation Worker.

Subscribes to `fleet/+/telemetry` on MQTT, pulls vehicle context from driver-backend,
runs ML predictive maintenance + safety/route rules, persists telemetry/alerts to
driver-backend, sweeps time-windowed escalations, and syncs snapshots & escalated
alerts to owner-backend in real time.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

import httpx
import paho.mqtt.client as mqtt

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ml_engine import evaluate_safety_and_route, evaluate_vehicle_health, prediction_to_dict  # noqa: E402
from shared.auth import DRIVER_SERVICE_URL, INTERNAL_SYNC_KEY, MQTT_HOST, MQTT_PORT, OWNER_SERVICE_URL  # noqa: E402

logger = logging.getLogger("mqtt_ml_worker")
ESCALATION_WINDOW_SEC = int(os.environ.get("ALERT_ESCALATION_WINDOW_SEC", "20"))


class FleetMLWorker:
    def __init__(
        self,
        mqtt_host: str = MQTT_HOST,
        mqtt_port: int = MQTT_PORT,
        driver_url: str = DRIVER_SERVICE_URL,
        owner_url: str = OWNER_SERVICE_URL,
    ) -> None:
        self.mqtt_host = mqtt_host
        self.mqtt_port = mqtt_port
        self.driver_url = driver_url.rstrip("/")
        self.owner_url = owner_url.rstrip("/")
        self.headers = {"X-Internal-Key": INTERNAL_SYNC_KEY}
        self.http = httpx.Client(timeout=4.0)
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="fleet_ml_worker")
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.connected = False
        self._stop = threading.Event()
        self._sweep_thread: threading.Thread | None = None

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        self.connected = True
        client.subscribe("fleet/+/telemetry", qos=1)
        logger.info("ML Worker subscribed to fleet/+/telemetry at %s:%s", self.mqtt_host, self.mqtt_port)

    def process_frame(self, frame: dict) -> dict:
        vnum = frame["vehicle_number"]
        ctx_res = self.http.get(f"{self.driver_url}/api/internal/vehicle-context/{vnum}", headers=self.headers)
        ctx_res.raise_for_status()
        ctx = ctx_res.json()

        window = ctx.get("recent_readings", []) + [frame]
        pred = evaluate_vehicle_health(window)
        events, dev_km, off_route = evaluate_safety_and_route(frame, ctx.get("trip"), pred)

        enriched_frame = {
            **frame,
            "route_deviation_km": dev_km,
            "off_route": off_route,
            "overspeeding": 1 if (int(frame.get("overspeeding", 0)) or float(frame.get("speed_kmh", 0)) > 85.0) else 0,
        }
        pred_dict = prediction_to_dict(pred)

        ingest_res = self.http.post(
            f"{self.driver_url}/api/internal/ingest",
            headers=self.headers,
            json={
                "telemetry": enriched_frame,
                "prediction": pred_dict,
                "events": events,
                "escalation_window_sec": ESCALATION_WINDOW_SEC,
            },
        )
        ingest_res.raise_for_status()
        ing_data = ingest_res.json()

        # Sync live telemetry snapshot to Owner Backend
        snapshot_payload = {
            "vehicle_number": vnum,
            "driver_code": ing_data.get("driver_code"),
            "driver_safety_score": ing_data.get("driver_safety_score"),
            "health_status": pred.health_status,
            "risk_score": pred.risk_score,
            "predicted_component": pred.predicted_component,
            "estimated_rul_hours": pred.estimated_rul_hours,
            "recommendation": pred.recommendation,
            "engine_temp_c": enriched_frame["engine_temp_c"],
            "coolant_temp_c": enriched_frame["coolant_temp_c"],
            "oil_pressure_psi": enriched_frame["oil_pressure_psi"],
            "battery_voltage": enriched_frame["battery_voltage"],
            "speed_kmh": enriched_frame["speed_kmh"],
            "lat": enriched_frame["lat"],
            "lng": enriched_frame["lng"],
            "route_deviation_km": dev_km,
            "off_route": off_route,
            "camera_event": enriched_frame.get("camera_event", "none"),
        }
        self.http.post(
            f"{self.owner_url}/api/internal/sync",
            headers=self.headers,
            json={"event_type": "telemetry_snapshot", "payload": snapshot_payload},
        )

        # Immediately forward any Red / immediate alerts to Owner Backend
        for alert in ing_data.get("alerts", []):
            if alert["status"] == "escalated_to_owner":
                self.http.post(
                    f"{self.owner_url}/api/internal/sync",
                    headers=self.headers,
                    json={
                        "event_type": "alert_escalated",
                        "payload": {
                            "source_alert_id": alert["id"],
                            "vehicle_number": alert["vehicle_number"],
                            "driver_code": alert["driver_code"],
                            "alert_type": alert["alert_type"],
                            "severity": alert["severity"],
                            "title": alert["title"],
                            "message": alert["message"],
                        },
                    },
                )

        return {"vehicle_number": vnum, "prediction": pred_dict, "alerts": ing_data.get("alerts", [])}

    def _on_message(self, client, userdata, msg) -> None:
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
            self.process_frame(payload)
        except Exception as exc:
            logger.warning("Failed to process MQTT frame on %s: %s", msg.topic, exc)

    def _sweep_loop(self) -> None:
        while not self._stop.is_set():
            try:
                res = self.http.post(f"{self.driver_url}/api/internal/sweep-escalations", headers=self.headers)
                if res.status_code == 200:
                    for alert in res.json().get("escalated", []):
                        self.http.post(
                            f"{self.owner_url}/api/internal/sync",
                            headers=self.headers,
                            json={
                                "event_type": "alert_escalated",
                                "payload": {
                                    "source_alert_id": alert["id"],
                                    "vehicle_number": alert["vehicle_number"],
                                    "driver_code": alert["driver_code"],
                                    "alert_type": alert["alert_type"],
                                    "severity": alert["severity"],
                                    "title": alert["title"],
                                    "message": alert["message"],
                                },
                            },
                        )
            except Exception as exc:
                logger.debug("Sweep escalation tick skipped: %s", exc)
            self._stop.wait(2.5)

    def start(self) -> None:
        self.client.connect(self.mqtt_host, self.mqtt_port, keepalive=30)
        self.client.loop_start()
        self._sweep_thread = threading.Thread(target=self._sweep_loop, daemon=True)
        self._sweep_thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.client.loop_stop()
        try:
            self.client.disconnect()
        except Exception:
            pass
        self.http.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    worker = FleetMLWorker()
    worker.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        worker.stop()
