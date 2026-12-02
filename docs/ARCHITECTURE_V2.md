# Step 1: Dual-Backend Architecture & Database Schemas

## 1. Strict Service & Database Separation

```text
mini_project/
├── shared/
│   └── auth.py                  # PBKDF2 password hashing + HMAC-SHA256 JWT + shared env config
├── owner-backend/               # Service 1 (Port 8000) — Owner Command Center & Fleet Master
│   ├── schema.sql               # DDL for owner_fleet.db
│   ├── database.py              # Owner DB init, migrations & realistic seeding
│   └── main.py                  # FastAPI + Role Guard (Owner) + WebSocket /ws/owner + Sync Webhook
├── driver-backend/              # Service 2 (Port 8002) — Driver Co-Pilot & Edge Operations
│   ├── schema.sql               # DDL for driver_ops.db
│   ├── database.py              # Driver DB init, migrations & realistic seeding
│   └── main.py                  # FastAPI + Role Guard (Driver) + WebSocket /ws/driver + MQTT/Owner Sync
├── mqtt-ml-worker/              # Service 3 — MQTT Broker + ML Predictive Engine + Tiered Escalation
│   ├── dev_mqtt_broker.py       # Pure-Python MQTT 3.1.1 broker (Port 1883)
│   ├── ml_engine.py             # Trend-slope wear prediction, RUL, risk scoring, route deviation
│   ├── worker.py                # Subscribes fleet/# -> Driver DB + Escalation -> Owner Webhook
│   └── simulator.py             # Continuous multi-truck OBD-II + GPS + AI Camera MQTT streamer
├── frontend/                    # Executive Broadcast Dashboard (Unified Login + Owner + Driver Views)
├── mosquitto/                   # Production Mosquitto config & ACLs
├── tests/                       # Automated multi-service & database isolation tests
└── start_all.py                 # Orchestrates Broker + ML Worker + Driver Backend + Owner Backend
```

## 2. Cross-Backend Synchronization Flow

```mermaid
flowchart LR
    subgraph DriverSide["Driver Co-Pilot & Edge"]
        UI_D["Driver Co-Pilot UI\n(DRV-2001)"]
        DB_API["Driver Backend (:8002)\nJWT Guard: role=driver"]
        D_DB[("driver_ops.db\n• driver_users & sessions\n• attendance_logs\n• active_trips (A->B)\n• obd_telemetry_logs\n• safety_events & driver_alerts\n• challans & toll_calculations")]
    end

    subgraph Worker["MQTT + ML Worker"]
        MQTT["MQTT Broker (:1883)\nMosquitto / Dev Broker"]
        ML["ML Predictive & Escalation Worker\n• Trend Slope + Risk Score (0-100)\n• Rash Driving & Route Deviation\n• Tiered Timer (Driver -> Owner)"]
    end

    subgraph OwnerSide["Owner Command Center"]
        OB_API["Owner Backend (:8000)\nJWT Guard: role=owner"]
        O_DB[("owner_fleet.db\n• owner_users (OWN-1001)\n• fleet_vehicles & assignments\n• compliance_documents (PUC/RC)\n• job_history & maintenance_logs\n• vehicle_live_mirror\n• attendance_mirror\n• owner_alerts")]
        UI_O["Owner Command Center UI\n(OWN-1001)"]
    end

    UI_D <-->|"REST + WS"| DB_API
    DB_API <--> D_DB
    DB_API -->|"Publish fleet/{v}/telemetry"| MQTT
    DB_API -->|"Sync Attendance / Trip / Ack"| OB_API
    MQTT -->|"Subscribe fleet/#"| ML
    ML -->|"Persist Telemetry & Driver Alert"| DB_API
    ML -->|"Sync Live Snapshot + Escalated / Red Alerts"| OB_API
    OB_API <--> O_DB
    OB_API <-->|"REST + WS /ws/owner"| UI_O
```

## 3. Separated Database Schemas
- **`owner-backend/schema.sql` (`owner_fleet.db`)**:
  - `owner_users` (login IDs `OWN-1001` / `owner@fleetai.com` with PBKDF2 password hashes)
  - `fleet_drivers` (master driver roster synced with driver IDs, phone, license, safety score)
  - `fleet_vehicles` (master trucks `MP-04-GA-4821`, `MH-12-PQ-7734`, etc., axle class, odometer, driver assignment)
  - `compliance_documents` (PUC/Pollution, RC, Insurance, Fitness, National Permit with expiry tracking)
  - `job_history` (completed & active Route A-to-B freight jobs, planned vs actual KM)
  - `maintenance_logs` (parts replacement, preventive/breakdown costs in INR, downtime hours)
  - `vehicle_live_mirror` (synchronized live health status, risk score, engine/coolant temp, speed, lat/lng, route deviation from Driver/ML pipeline)
  - `attendance_mirror` (synchronized driver check-in/check-out records)
  - `owner_alerts` (escalated warnings & immediate Red Status urgent maintenance alerts)
- **`driver-backend/schema.sql` (`driver_ops.db`)**:
  - `driver_users` (login IDs `DRV-2001` / `driver@fleetai.com`, `DRV-2002`, `DRV-2003`, `DRV-2004` with PBKDF2 password hashes)
  - `driver_sessions` (active login audit trail)
  - `driver_attendance` (check-in, check-out, shift hours, status)
  - `driver_trips` (assigned Route A-to-B corridor, waypoints JSON, progress KM, off-route status)
  - `driver_documents_cache` (synced PUC/RC/Insurance/Fitness expiry dates for driver pre-trip inspection)
  - `obd_telemetry_logs` (high-frequency time-series OBD-II + GPS + AI Camera readings)
  - `ml_health_snapshots` (predicted component, failure probability, RUL hours, recommendation)
  - `driver_alerts` (actionable driver notifications + escalation timer + acknowledge timestamps)
  - `challans` (traffic violation records + payment status)
  - `toll_corridors` & `toll_calculations` (NHAI toll plaza rates + persisted driver trip cost calculations)
