-- Dedicated Owner Command Center Database: owner_fleet.db
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS owner_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login_id TEXT NOT NULL UNIQUE,      -- e.g. OWN-1001
    email TEXT NOT NULL UNIQUE,         -- e.g. owner@fleetai.com
    full_name TEXT NOT NULL,
    company_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'owner' CHECK (role = 'owner'),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS fleet_drivers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    driver_code TEXT NOT NULL UNIQUE,   -- e.g. DRV-2001
    full_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    license_number TEXT NOT NULL UNIQUE,
    license_expiry DATE NOT NULL,
    home_base TEXT NOT NULL,
    safety_score REAL NOT NULL DEFAULT 95.0,
    status TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS fleet_vehicles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_number TEXT NOT NULL UNIQUE,
    model TEXT NOT NULL,
    axle_type TEXT NOT NULL CHECK (axle_type IN ('2-axle', '3-axle', '4-axle', '5-axle', '6-axle')),
    year_of_mfg INTEGER NOT NULL,
    odometer_km REAL NOT NULL DEFAULT 0.0,
    assigned_driver_code TEXT REFERENCES fleet_drivers(driver_code) ON DELETE SET NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS vehicle_live_mirror (
    vehicle_number TEXT PRIMARY KEY REFERENCES fleet_vehicles(vehicle_number) ON DELETE CASCADE,
    driver_code TEXT,
    health_status TEXT NOT NULL DEFAULT 'green' CHECK (health_status IN ('green', 'amber', 'red')),
    risk_score REAL NOT NULL DEFAULT 10.0,
    predicted_component TEXT NOT NULL DEFAULT 'none',
    estimated_rul_hours REAL NOT NULL DEFAULT 480.0,
    recommendation TEXT NOT NULL DEFAULT 'Operating nominally.',
    engine_temp_c REAL NOT NULL DEFAULT 86.0,
    coolant_temp_c REAL NOT NULL DEFAULT 82.0,
    oil_pressure_psi REAL NOT NULL DEFAULT 45.0,
    battery_voltage REAL NOT NULL DEFAULT 24.4,
    speed_kmh REAL NOT NULL DEFAULT 0.0,
    lat REAL NOT NULL DEFAULT 22.0,
    lng REAL NOT NULL DEFAULT 78.0,
    route_deviation_km REAL NOT NULL DEFAULT 0.0,
    off_route INTEGER NOT NULL DEFAULT 0,
    camera_event TEXT NOT NULL DEFAULT 'none',
    active_job_code TEXT,
    origin_name TEXT,
    destination_name TEXT,
    waypoints_json TEXT,
    last_synced_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS compliance_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_number TEXT NOT NULL REFERENCES fleet_vehicles(vehicle_number) ON DELETE CASCADE,
    doc_type TEXT NOT NULL CHECK (doc_type IN ('PUC', 'RC', 'INSURANCE', 'FITNESS', 'PERMIT')),
    document_number TEXT NOT NULL,
    issued_date DATE NOT NULL,
    expiry_date DATE NOT NULL,
    status TEXT NOT NULL DEFAULT 'valid' CHECK (status IN ('valid', 'expiring_soon', 'expired')),
    UNIQUE(vehicle_number, doc_type)
);

CREATE TABLE IF NOT EXISTS job_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_code TEXT NOT NULL UNIQUE,
    vehicle_number TEXT NOT NULL REFERENCES fleet_vehicles(vehicle_number) ON DELETE CASCADE,
    driver_code TEXT NOT NULL REFERENCES fleet_drivers(driver_code) ON DELETE CASCADE,
    origin_name TEXT NOT NULL,
    destination_name TEXT NOT NULL,
    cargo_type TEXT NOT NULL,
    planned_distance_km REAL NOT NULL,
    actual_distance_km REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('scheduled', 'active', 'completed', 'delayed')),
    started_at TIMESTAMP NOT NULL,
    completed_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS maintenance_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_number TEXT NOT NULL REFERENCES fleet_vehicles(vehicle_number) ON DELETE CASCADE,
    service_date DATE NOT NULL,
    service_type TEXT NOT NULL CHECK (service_type IN ('preventive', 'predictive_repair', 'breakdown', 'inspection')),
    component TEXT NOT NULL,
    odometer_km REAL NOT NULL,
    cost_inr REAL NOT NULL,
    downtime_hours REAL NOT NULL DEFAULT 0.0,
    notes TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attendance_mirror (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    driver_code TEXT NOT NULL,
    vehicle_number TEXT,
    attendance_date DATE NOT NULL,
    check_in_at TIMESTAMP,
    check_out_at TIMESTAMP,
    status TEXT NOT NULL,
    shift_hours REAL NOT NULL DEFAULT 0.0,
    notes TEXT,
    synced_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(driver_code, attendance_date)
);

CREATE TABLE IF NOT EXISTS owner_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_alert_id INTEGER,
    vehicle_number TEXT NOT NULL,
    driver_code TEXT,
    alert_type TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'red_urgent')),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'escalated_to_owner' CHECK (status IN ('escalated_to_owner', 'dispatched', 'resolved')),
    escalated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_owner_alerts_status ON owner_alerts(status, escalated_at DESC);
CREATE INDEX IF NOT EXISTS idx_owner_jobs_veh ON job_history(vehicle_number, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_owner_docs_exp ON compliance_documents(expiry_date);
