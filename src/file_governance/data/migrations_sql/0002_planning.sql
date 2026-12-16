CREATE TABLE planning_runs (
    id TEXT PRIMARY KEY,
    root_id TEXT NOT NULL REFERENCES scan_roots(id),
    scan_id TEXT NOT NULL REFERENCES scan_runs(id),
    status TEXT NOT NULL,
    project_config_read INTEGER NOT NULL DEFAULT 0,
    analysis_version TEXT NOT NULL,
    registry_version TEXT NOT NULL,
    coverage_ratio REAL NOT NULL,
    report_json TEXT NOT NULL,
    report_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_planning_runs_root_time ON planning_runs(root_id, created_at DESC);
CREATE INDEX idx_planning_runs_scan ON planning_runs(scan_id);
