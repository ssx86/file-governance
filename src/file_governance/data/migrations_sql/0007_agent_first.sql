CREATE TABLE collection_state (
    root_id TEXT PRIMARY KEY REFERENCES scan_roots(id) ON DELETE CASCADE,
    baseline_status TEXT NOT NULL DEFAULT 'not_started',
    observation_mode TEXT NOT NULL DEFAULT 'periodic_scan',
    observer_status TEXT NOT NULL DEFAULT 'not_started',
    last_event_at TEXT,
    last_full_calibration_at TEXT,
    gap_count INTEGER NOT NULL DEFAULT 0,
    quality TEXT NOT NULL DEFAULT 'insufficient',
    limitations_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE change_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    root_id TEXT NOT NULL REFERENCES scan_roots(id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    event_type TEXT NOT NULL,
    is_directory INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER,
    source TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_change_events_root_time ON change_events(root_id, id DESC);
CREATE INDEX idx_change_events_path ON change_events(root_id, relative_path, id DESC);

CREATE TABLE tool_observations (
    id TEXT PRIMARY KEY,
    tool_name TEXT NOT NULL,
    status TEXT NOT NULL,
    version TEXT,
    cache_path TEXT,
    facts_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT,
    observed_at TEXT NOT NULL
);
CREATE INDEX idx_tool_observations_name_time ON tool_observations(tool_name, observed_at DESC);

CREATE TABLE analysis_notes (
    id TEXT PRIMARY KEY,
    root_id TEXT REFERENCES scan_roots(id) ON DELETE CASCADE,
    relative_path TEXT,
    note_type TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    confidence REAL,
    source TEXT NOT NULL,
    agent_name TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_analysis_notes_scope ON analysis_notes(root_id, relative_path, created_at DESC);
CREATE INDEX idx_analysis_notes_time ON analysis_notes(created_at DESC);
