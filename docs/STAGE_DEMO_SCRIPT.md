# Step 4: Stage Startup Guide & 2-Minute Auditorium Demo Script

## Option A — Single-Command Orchestrator (Recommended for Stage)
```powershell
.\.venv\Scripts\python.exe start_all.py --reset-db
```
Starts all 4 processes simultaneously:
1. MQTT 3.1.1 Broker (`127.0.0.1:1883`)
2. **Owner Backend** (`http://127.0.0.1:8000` -> `owner-backend/data/owner_fleet.db`) + Frontend UI
3. **Driver Backend** (`http://127.0.0.1:8002` -> `driver-backend/data/driver_ops.db`)
4. **MQTT + ML Predictive Worker & Live Highway Simulator**

## Option B — 4 Separate Terminal Windows (Microservice View)
- **Terminal 1 (MQTT Broker / Mosquitto):**
  `.\.venv\Scripts\python.exe mqtt-ml-worker\dev_mqtt_broker.py` *(or `docker compose up -d mosquitto`)*
- **Terminal 2 (Owner Backend — Port 8000):**
  `.\.venv\Scripts\python.exe owner-backend\main.py`
- **Terminal 3 (Driver Backend — Port 8002):**
  `.\.venv\Scripts\python.exe driver-backend\main.py`
- **Terminal 4 (ML Worker & Simulator):**
  `.\.venv\Scripts\python.exe mqtt-ml-worker\worker.py`
  `.\.venv\Scripts\python.exe mqtt-ml-worker\simulator.py`

---

## 2-Minute Live Stage Demo Script (Split-Screen Presentation)
**Prep:** Open **two browser tabs side-by-side** at `http://127.0.0.1:8000` (sessions are isolated per tab via `sessionStorage`).
- **Tab 1 (Left):** Click **Owner (OWN-1001)** quick-fill -> Sign In (`owner@fleetai.com` / `Owner@2026`).
- **Tab 2 (Right):** Click **Driver (DRV-2001)** quick-fill -> Sign In (`driver@fleetai.com` / `Driver@2026`).

1. **0:00–0:25 — Problem & Live Fleet Overview (Left Tab — Owner):**
   - Point to the KPI Ribbon (`Red Status`, `Escalated Alerts`, `PUC & RC Warnings`), the live India Highway Map, and `MH-12-PQ-7734` already flagged **RED URGENT** while `DRV-2001` (`MP-04-GA-4821` Bhopal -> Indore) is cruising **Healthy (Green)**.
2. **0:25–0:55 — Driver Co-Pilot & Real Persistence (Right Tab — Driver):**
   - Show live Engine Heat & Coolant Temp SVG curves, Route A-to-B Navigation, PUC/RC Expiry Dates, and click **Check In (On Trip)** or **Calculate & Save** in the NHAI Toll Calculator.
   - Point to the Left Tab: the Owner's **Live Driver Attendance** table updates automatically via cross-backend sync!
3. **0:55–1:30 — Live Fault Injection & Tiered Escalation (Right -> Left):**
   - On the Driver tab, click **Sim Studio** (top right) -> click **Trigger Route A-to-B Deviation (4.9 km)**.
   - Show the immediate **Co-Pilot Warning** on the Driver screen AND the immediate **Alert Escalated** toast + pulsing **Red/Amber Route Alert** popping up on the Owner Command Center!
   - Next, click **Trigger Engine Overheat (Red Status)** in Sim Studio -> watch `MP-04-GA-4821` turn **RED URGENT** (112.8°C Engine / 108.4°C Coolant, DTC `P0217`) across **both** screens simultaneously.
4. **1:30–2:00 — Owner Dispatch & Resolution (Left Tab — Owner):**
   - On the Owner Command Center, click **Resolve & Dispatch** on the escalated alert, then click **Restore Normal Telemetry** in Driver Sim Studio to show full closed-loop recovery.
