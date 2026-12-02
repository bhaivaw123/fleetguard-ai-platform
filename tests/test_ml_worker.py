"""Tests verifying ML predictive maintenance, route deviation, and MQTT broker wire protocol."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

ROOT = Path(__file__).resolve().parent.parent


def _load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / rel_path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_ml_predictive_and_route_deviation():
    ml = _load_mod("ml_engine", "mqtt-ml-worker/ml_engine.py")

    readings = [
        {
            "engine_temp_c": 93.0 + i * 1.6,
            "coolant_temp_c": 90.0 + i * 1.5,
            "oil_pressure_psi": 42.0 - i * 1.8,
            "battery_voltage": 24.1,
            "dtc_code": "P0217" if i > 8 else None,
            "off_route": 0,
        }
        for i in range(12)
    ]
    pred = ml.evaluate_vehicle_health(readings)
    assert pred.health_status == "red"
    assert pred.risk_score >= 78.0

    wps = json.dumps([[23.0977, 77.5150], [22.6013, 75.6951]])
    events, dev_km, off_route = ml.evaluate_safety_and_route(
        {
            "engine_temp_c": 111.0,
            "coolant_temp_c": 107.0,
            "speed_kmh": 92.0,
            "harsh_braking": 1,
            "lat": 23.45,
            "lng": 77.80,
            "camera_event": "drowsiness",
            "camera_confidence": 0.91,
        },
        {"origin_name": "Bhopal", "destination_name": "Indore", "waypoints_json": wps},
        pred,
    )
    assert off_route == 1
    assert dev_km > 2.0
    alert_types = {e["alert_type"] for e in events}
    assert "route_deviation" in alert_types
    assert "rash_driving" in alert_types
    assert "camera_safety" in alert_types


def test_dev_mqtt_broker_pub_sub():
    broker_mod = _load_mod("dev_mqtt_broker", "mqtt-ml-worker/dev_mqtt_broker.py")
    port = 18841
    broker = broker_mod.DevMQTTBroker("127.0.0.1", port)
    stop_ev = threading.Event()
    loop = asyncio.new_event_loop()

    def run_b():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(broker.start())
        while not stop_ev.is_set():
            loop.run_until_complete(asyncio.sleep(0.05))
        loop.run_until_complete(broker.stop())
        loop.close()

    t = threading.Thread(target=run_b, daemon=True)
    t.start()
    time.sleep(0.25)

    received = []
    sub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="test_sub")
    sub.on_connect = lambda c, u, f, rc, p=None: c.subscribe("fleet/+/telemetry", qos=1)
    sub.on_message = lambda c, u, m: received.append(json.loads(m.payload.decode("utf-8")))
    sub.connect("127.0.0.1", port)
    sub.loop_start()
    time.sleep(0.25)

    pub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="test_pub")
    pub.connect("127.0.0.1", port)
    pub.loop_start()
    pub.publish("fleet/MP-04-GA-4821/telemetry", json.dumps({"vehicle_number": "MP-04-GA-4821", "engine_temp_c": 112.0}), qos=1)

    deadline = time.time() + 4.0
    while not received and time.time() < deadline:
        time.sleep(0.05)

    pub.loop_stop()
    pub.disconnect()
    sub.loop_stop()
    sub.disconnect()
    stop_ev.set()
    t.join(timeout=2.0)

    assert len(received) == 1
    assert received[0]["vehicle_number"] == "MP-04-GA-4821"
