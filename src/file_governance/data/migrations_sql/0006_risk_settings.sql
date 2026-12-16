CREATE TABLE risk_settings (
    mountpoint TEXT PRIMARY KEY,
    thresholds_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
