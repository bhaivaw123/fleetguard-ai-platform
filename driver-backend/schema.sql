-- Dedicated Driver Operations & Edge Telemetry Database: driver_ops.db
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS driver_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login_id TEXT NOT NULL UNIQUE,      -- e.g. DRV-2001
    email TEXT NOT NULL UNIQUE,         -- e.g. driver@fleetai.com
    full_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    license_number TEXT NOT NULL UNIQUE,
    license_expiry DATE NOT NULL,
    assigned_vehicle_number TEXT NOT NULL UNIQUE,
    vehicle_model TEXT NOT NULL,
    axle_type TEXT NOT NULL,
    safety_score REAL NOT NULL DEFAULT 95.0,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'driver' CHECK (role = 'driver'),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS driver_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    driver_code TEXT NOT NULL REFERENCES driver_users(login_id) ON DELETE CASCADE,
    vehicle_number TEXT NOT NULL,
    logged_in_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_active_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS driver_attendance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    driver_code TEXT NOT NULL REFERENCES driver_users(login_id) ON DELETE CASCADE,
    vehicle_number TEXT NOT NULL,
    attendance_date DATE NOT NULL,
    check_in_at TIMESTAMP,
    check_out_at TIMESTAMP,
    status TEXT NOT NULL CHECK (status IN ('present', 'on_trip', 'late', 'absent')),
    shift_hours REAL NOT NULL DEFAULT 0.0,
    notes TEXT,
    UNIQUE(driver_code, attendance_date)
);

CREATE TABLE IF NOT EXISTS driver_trips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_code TEXT NOT NULL UNIQUE,
    driver_code TEXT NOT NULL REFERENCES driver_users(login_id) ON DELETE CASCADE,
    vehicle_number TEXT NOT NULL,
    origin_name TEXT NOT NULL,
    origin_lat REAL NOT NULL,
    origin_lng REAL NOT NULL,
    destination_name TEXT NOT NULL,
    destination_lat REAL NOT NULL,
    destination_lng REAL NOT NULL,
    waypoints_json TEXT NOT NULL,
    planned_distance_km REAL NOT NULL,
    actual_distance_km REAL NOT NULL DEFAULT 0.0,
    cargo_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('scheduled', 'active', 'completed')),
    started_at TIMESTAMP NOT NULL,
    completed_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS driver_documents_cache (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_number TEXT NOT NULL,
    doc_type TEXT NOT NULL,
    document_number TEXT NOT NULL,
    expiry_date DATE NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('valid', 'expiring_soon', 'expired')),
    UNIQUE(vehicle_number, doc_type)
);

CREATE TABLE IF NOT EXISTS obd_telemetry_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_number TEXT NOT NULL,
    trip_id INTEGER REFERENCES driver_trips(id) ON DELETE SET NULL,
    recorded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    engine_temp_c REAL NOT NULL,
    coolant_temp_c REAL NOT NULL,
    rpm INTEGER NOT NULL,
    speed_kmh REAL NOT NULL,
    oil_pressure_psi REAL NOT NULL,
    battery_voltage REAL NOT NULL,
    fuel_level_pct REAL NOT NULL,
    engine_load_pct REAL NOT NULL,
    harsh_braking INTEGER NOT NULL DEFAULT 0,
    harsh_accel INTEGER NOT NULL DEFAULT 0,
    overspeeding INTEGER NOT NULL DEFAULT 0,
    dtc_code TEXT,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    heading_deg REAL NOT NULL DEFAULT 0.0,
    route_deviation_km REAL NOT NULL DEFAULT 0.0,
    off_route INTEGER NOT NULL DEFAULT 0,
    camera_event TEXT NOT NULL DEFAULT 'none',
    camera_confidence REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS ml_health_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_number TEXT NOT NULL,
    evaluated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    predicted_component TEXT NOT NULL,
    failure_probability REAL NOT NULL,
    risk_score REAL NOT NULL,
    estimated_rul_hours REAL NOT NULL,
    health_status TEXT NOT NULL CHECK (health_status IN ('green', 'amber', 'red')),
    recommendation TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS driver_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_number TEXT NOT NULL,
    driver_code TEXT NOT NULL,
    alert_type TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'red_urgent')),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'driver_notified' CHECK (status IN ('driver_notified', 'acknowledged', 'escalated_to_owner', 'resolved')),
    escalation_window_sec INTEGER NOT NULL DEFAULT 25,
    escalation_due_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    driver_ack_at TIMESTAMP,
    escalated_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS challans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    challan_number TEXT NOT NULL UNIQUE,
    vehicle_number TEXT NOT NULL,
    driver_code TEXT NOT NULL,
    issued_at TIMESTAMP NOT NULL,
    location TEXT NOT NULL,
    violation_type TEXT NOT NULL,
    amount_inr REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'unpaid' CHECK (status IN ('unpaid', 'paid', 'disputed')),
    due_date DATE NOT NULL
);

CREATE TABLE IF NOT EXISTS toll_corridors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    origin_city TEXT NOT NULL,
    destination_city TEXT NOT NULL,
    highway_name TEXT NOT NULL,
    distance_km REAL NOT NULL,
    toll_plaza_count INTEGER NOT NULL,
    plazas_json TEXT NOT NULL,
    rate_2_axle_inr REAL NOT NULL,
    rate_3_axle_inr REAL NOT NULL,
    rate_4_plus_axle_inr REAL NOT NULL,
    UNIQUE(origin_city, destination_city)
);

CREATE TABLE IF NOT EXISTS toll_calculations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    driver_code TEXT NOT NULL,
    vehicle_number TEXT NOT NULL,
    highway_name TEXT NOT NULL,
    axle_type TEXT NOT NULL,
    distance_km REAL NOT NULL,
    round_trip INTEGER NOT NULL DEFAULT 0,
    total_toll_inr REAL NOT NULL,
    estimated_fuel_cost_inr REAL NOT NULL,
    total_trip_cost_inr REAL NOT NULL,
    calculated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_obd_veh_time ON obd_telemetry_logs(vehicle_number, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_ml_snap_veh ON ml_health_snapshots(vehicle_number, evaluated_at DESC);
CREATE INDEX IF NOT EXISTS idx_drv_alerts_due ON driver_alerts(status, escalation_due_at);
CREATE INDEX IF NOT EXISTS idx_drv_alerts_veh ON driver_alerts(vehicle_number, created_at DESC);
