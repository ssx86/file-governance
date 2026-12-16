ALTER TABLE scan_roots ADD COLUMN root_identity TEXT;
ALTER TABLE scan_roots ADD COLUMN root_device_id TEXT;
ALTER TABLE scan_roots ADD COLUMN root_mtime_ns INTEGER;
ALTER TABLE quarantine_roots ADD COLUMN root_identity TEXT;
ALTER TABLE quarantine_roots ADD COLUMN root_device_id TEXT;
ALTER TABLE quarantine_roots ADD COLUMN root_mtime_ns INTEGER;

CREATE TABLE plan_dry_runs (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES cleanup_plans(id) ON DELETE CASCADE,
    plan_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    results_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_plan_dry_runs_plan_time ON plan_dry_runs(plan_id, created_at DESC);

CREATE INDEX idx_authorization_requests_status ON authorization_requests(status, created_at DESC);
CREATE INDEX idx_plan_grants_plan ON plan_grants(plan_id, status);
CREATE INDEX idx_grant_events_request ON grant_events(request_id, created_at);
