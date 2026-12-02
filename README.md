# FleetGuard AI — Dual-Backend Fleet Predictive Maintenance Platform

Production-grade, stage-ready dual-service architecture with strict separation between the **Owner Command Center** (`owner-backend` + `owner_fleet.db`) and **Driver Co-Pilot** (`driver-backend` + `driver_ops.db`), synchronized in real time via `mqtt-ml-worker` (MQTT + ML Predictive Engine + Cross-Service WebSockets).

## Architecture
- **`owner-backend/`** (`:8000`) &rarr; `owner_fleet.db` (Fleet Master, Compliance PUC/RC, Job & Maintenance History, Live Mirror, Escalated Alerts, JWT Role Guard `owner`) + serves `frontend/`
- **`driver-backend/`** (`:8002`) &rarr; `driver_ops.db` (Driver Sessions, Attendance, Route A-to-B Trips, OBD-II Telemetry Logs, Alerts, Challans, Toll Calculations, JWT Role Guard `driver`)
- **`mqtt-ml-worker/`** (`:1883`) &rarr; MQTT Broker + ML Trend/Risk Engine + Tiered Alert Escalation + Highway Simulator
- **`frontend/`** &rarr; Broadcast-quality dark control-room UI with Unified Login Gateway, Quick-Fill Stage Helper, Owner Command Center, Driver Co-Pilot Portal, and Sim Studio Drawer

## Demo Credentials
- **Owner:** `owner@fleetai.com` (or `OWN-1001`) / `Owner@2026`
- **Driver:** `driver@fleetai.com` (or `DRV-2001`) / `Driver@2026`

## Quick Start
```powershell
.\.venv\Scripts\python.exe start_all.py --reset-db
```
Open **http://127.0.0.1:8000** (supports side-by-side Owner & Driver tabs via per-tab `sessionStorage`).

See [STAGE_DEMO_SCRIPT.md](docs/STAGE_DEMO_SCRIPT.md) for the 4-terminal startup guide and 2-minute live stage script.

## Run Tests
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
