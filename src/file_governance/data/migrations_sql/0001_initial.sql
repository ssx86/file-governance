CREATE TABLE app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE scan_roots (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    normalized_path TEXT NOT NULL,
    logical_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    volume_identity TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    config_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    removed_at TEXT
);

CREATE TABLE quarantine_roots (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    logical_name TEXT NOT NULL,
    volume_identity TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    capabilities_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE exclusion_rules (
    id TEXT PRIMARY KEY,
    root_id TEXT REFERENCES scan_roots(id) ON DELETE CASCADE,
    expression TEXT NOT NULL,
    rule_type TEXT NOT NULL,
    priority INTEGER NOT NULL,
    reason TEXT NOT NULL,
    source TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE volume_snapshots (
    id TEXT PRIMARY KEY,
    mountpoint TEXT NOT NULL,
    volume_identity TEXT,
    filesystem TEXT,
    total_bytes INTEGER NOT NULL,
    used_bytes INTEGER NOT NULL,
    free_bytes INTEGER NOT NULL,
    captured_at TEXT NOT NULL,
    is_complete INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX idx_volume_snapshots_mount_time ON volume_snapshots(mountpoint, captured_at);

CREATE TABLE scan_runs (
    id TEXT PRIMARY KEY,
    root_id TEXT NOT NULL REFERENCES scan_roots(id),
    status TEXT NOT NULL,
    algorithm_version TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    file_count INTEGER NOT NULL DEFAULT 0,
    directory_count INTEGER NOT NULL DEFAULT 0,
    logical_bytes INTEGER NOT NULL DEFAULT 0,
    unique_bytes INTEGER,
    error_count INTEGER NOT NULL DEFAULT 0,
    coverage_ratio REAL NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    error_summary TEXT,
    checkpoint_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_scan_runs_root_time ON scan_runs(root_id, started_at DESC);

CREATE TABLE scan_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id TEXT NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    code TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_scan_errors_scan ON scan_errors(scan_id);

CREATE TABLE scan_checkpoints (
    id TEXT PRIMARY KEY,
    scan_id TEXT NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
    root_identity TEXT,
    volume_identity TEXT,
    relative_path TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    directory_fingerprint TEXT,
    change_cursor TEXT,
    status TEXT NOT NULL,
    completed_at TEXT,
    invalidated_reason TEXT
);
CREATE INDEX idx_scan_checkpoints_scan_path ON scan_checkpoints(scan_id, relative_path);

CREATE TABLE file_entries (
    scan_id TEXT NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
    root_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    parent_path TEXT NOT NULL,
    name TEXT NOT NULL,
    extension TEXT,
    kind TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    allocated_bytes INTEGER,
    mtime_ns INTEGER,
    ctime_ns INTEGER,
    file_identity TEXT,
    hardlink_count INTEGER,
    depth INTEGER NOT NULL,
    PRIMARY KEY(scan_id, relative_path)
);
CREATE INDEX idx_file_entries_parent ON file_entries(scan_id, parent_path);
CREATE INDEX idx_file_entries_size ON file_entries(scan_id, size_bytes DESC);
CREATE INDEX idx_file_entries_identity ON file_entries(scan_id, file_identity);
CREATE INDEX idx_file_entries_kind ON file_entries(scan_id, kind);

CREATE TABLE file_hashes (
    scan_id TEXT NOT NULL,
    root_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    expected_size_bytes INTEGER NOT NULL,
    expected_mtime_ns INTEGER NOT NULL,
    expected_identity TEXT,
    sha256 TEXT,
    status TEXT NOT NULL,
    error_message TEXT,
    hashed_at TEXT NOT NULL,
    PRIMARY KEY(scan_id, relative_path)
);
CREATE INDEX idx_file_hashes_value ON file_hashes(scan_id, sha256);

CREATE TABLE directory_stats (
    scan_id TEXT NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
    root_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    parent_path TEXT,
    direct_bytes INTEGER NOT NULL DEFAULT 0,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    direct_file_count INTEGER NOT NULL DEFAULT 0,
    file_count INTEGER NOT NULL DEFAULT 0,
    directory_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    coverage_ratio REAL NOT NULL DEFAULT 1,
    type_distribution_json TEXT NOT NULL DEFAULT '{}',
    depth INTEGER NOT NULL,
    PRIMARY KEY(scan_id, relative_path)
);
CREATE INDEX idx_directory_stats_parent ON directory_stats(scan_id, parent_path);
CREATE INDEX idx_directory_stats_size ON directory_stats(scan_id, total_bytes DESC);

CREATE TABLE folder_profiles (
    id TEXT PRIMARY KEY,
    root_id TEXT REFERENCES scan_roots(id),
    relative_path TEXT NOT NULL,
    purpose TEXT,
    origin TEXT,
    importance TEXT NOT NULL DEFAULT 'unknown',
    sensitivity TEXT NOT NULL DEFAULT 'unknown',
    retention_policy TEXT NOT NULL DEFAULT 'unspecified',
    allowed_actions_json TEXT NOT NULL DEFAULT '[]',
    forbidden_actions_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'unconfirmed',
    profile_version INTEGER NOT NULL DEFAULT 1,
    confirmed_rule_version INTEGER,
    updated_at TEXT NOT NULL,
    UNIQUE(root_id, relative_path)
);

CREATE TABLE classification_events (
    id TEXT PRIMARY KEY,
    profile_id TEXT REFERENCES folder_profiles(id) ON DELETE CASCADE,
    classification_json TEXT NOT NULL,
    source TEXT NOT NULL,
    agent_name TEXT,
    confidence REAL,
    explanation TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE questions (
    id TEXT PRIMARY KEY,
    root_id TEXT REFERENCES scan_roots(id),
    relative_path TEXT NOT NULL,
    batch_id TEXT,
    question TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '[]',
    context_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    source TEXT NOT NULL,
    profile_version INTEGER,
    rule_version INTEGER,
    created_at TEXT NOT NULL,
    resolved_at TEXT NOT NULL
);

CREATE TABLE answers (
    id TEXT PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    answer TEXT NOT NULL,
    note TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE rules (
    id TEXT PRIMARY KEY,
    logical_name TEXT NOT NULL,
    rule_type TEXT NOT NULL,
    condition_json TEXT NOT NULL,
    action_json TEXT NOT NULL,
    retention_policy TEXT,
    source TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    version INTEGER NOT NULL DEFAULT 1,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE recommendations (
    id TEXT PRIMARY KEY,
    root_id TEXT REFERENCES scan_roots(id),
    relative_path TEXT,
    recommendation_type TEXT NOT NULL,
    title TEXT NOT NULL,
    explanation TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    estimated_bytes INTEGER NOT NULL DEFAULT 0,
    risk TEXT NOT NULL,
    recoverability TEXT NOT NULL,
    source TEXT NOT NULL,
    confidence REAL,
    generated_at TEXT NOT NULL,
    expires_at TEXT,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX idx_recommendations_status ON recommendations(status, estimated_bytes DESC);

CREATE TABLE cleanup_plans (
    id TEXT PRIMARY KEY,
    scan_id TEXT REFERENCES scan_runs(id),
    config_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    algorithm_version TEXT NOT NULL,
    estimated_bytes INTEGER NOT NULL DEFAULT 0,
    risk TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    plan_hash TEXT NOT NULL UNIQUE,
    fidelity TEXT NOT NULL DEFAULT 'full_fidelity',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE cleanup_items (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES cleanup_plans(id) ON DELETE CASCADE,
    root_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    destination_root_id TEXT,
    destination_path TEXT,
    action TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    expected_identity TEXT,
    expected_mtime_ns INTEGER,
    expected_hash TEXT,
    evidence_json TEXT NOT NULL,
    keep_item_id TEXT,
    risk TEXT NOT NULL,
    recovery_type TEXT NOT NULL,
    UNIQUE(plan_id, id)
);
CREATE INDEX idx_cleanup_items_plan ON cleanup_items(plan_id);

CREATE TABLE authorization_requests (
    id TEXT PRIMARY KEY,
    request_type TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    plan_hash TEXT,
    rule_id TEXT,
    rule_version INTEGER,
    display_hash TEXT NOT NULL,
    requester TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE plan_grants (
    id TEXT PRIMARY KEY,
    request_id TEXT REFERENCES authorization_requests(id),
    plan_id TEXT NOT NULL REFERENCES cleanup_plans(id),
    plan_hash TEXT NOT NULL,
    actions_json TEXT NOT NULL,
    max_items INTEGER NOT NULL,
    max_bytes INTEGER NOT NULL,
    remaining_uses INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    approved_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE rule_grants (
    id TEXT PRIMARY KEY,
    request_id TEXT REFERENCES authorization_requests(id),
    rule_id TEXT NOT NULL REFERENCES rules(id),
    rule_version INTEGER NOT NULL,
    actions_json TEXT NOT NULL,
    source_root_id TEXT NOT NULL,
    target_root_id TEXT,
    per_job_item_limit INTEGER NOT NULL,
    per_job_byte_limit INTEGER NOT NULL,
    lifetime_item_limit INTEGER NOT NULL,
    lifetime_byte_limit INTEGER NOT NULL,
    remaining_uses INTEGER NOT NULL,
    status TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    approved_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE approval_challenges (
    id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES authorization_requests(id) ON DELETE CASCADE,
    request_version INTEGER NOT NULL,
    subject_hash TEXT NOT NULL,
    display_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    consumed_at TEXT
);

CREATE TABLE grant_ledger (
    id TEXT PRIMARY KEY,
    grant_type TEXT NOT NULL,
    grant_id TEXT NOT NULL,
    grant_version INTEGER NOT NULL,
    job_id TEXT NOT NULL,
    plan_item_id TEXT NOT NULL,
    reservation_id TEXT NOT NULL,
    reserved_bytes INTEGER NOT NULL,
    consumed_bytes INTEGER NOT NULL DEFAULT 0,
    released_bytes INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(grant_id, plan_item_id, reservation_id)
);

CREATE TABLE grant_events (
    id TEXT PRIMARY KEY,
    grant_type TEXT,
    grant_id TEXT,
    request_id TEXT,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    status TEXT NOT NULL,
    plan_id TEXT,
    grant_type TEXT,
    grant_id TEXT,
    progress REAL NOT NULL DEFAULT 0,
    processed_items INTEGER NOT NULL DEFAULT 0,
    total_items INTEGER NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    fencing_token INTEGER NOT NULL,
    lease_expires_at TEXT,
    result_json TEXT NOT NULL DEFAULT '{}',
    error_summary TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);
CREATE INDEX idx_jobs_status ON jobs(status, created_at DESC);

CREATE TABLE job_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    progress REAL,
    message TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE path_locks (
    lock_key TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    fencing_token INTEGER NOT NULL,
    acquired_at TEXT NOT NULL
);

CREATE TABLE file_actions (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    plan_item_id TEXT NOT NULL REFERENCES cleanup_items(id),
    action TEXT NOT NULL,
    state TEXT NOT NULL,
    state_version INTEGER NOT NULL DEFAULT 1,
    source_path TEXT NOT NULL,
    destination_path TEXT,
    temporary_path TEXT,
    source_identity TEXT,
    destination_identity TEXT,
    content_hash TEXT,
    fidelity TEXT NOT NULL DEFAULT 'full_fidelity',
    result TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(job_id, plan_item_id)
);
CREATE INDEX idx_file_actions_state ON file_actions(state);

CREATE TABLE recovery_records (
    id TEXT PRIMARY KEY,
    file_action_id TEXT NOT NULL REFERENCES file_actions(id),
    original_path TEXT NOT NULL,
    current_path TEXT NOT NULL,
    status TEXT NOT NULL,
    capability TEXT NOT NULL,
    conflict_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    recovered_at TEXT
);

CREATE TABLE audit_events (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    entry_point TEXT NOT NULL,
    object_type TEXT NOT NULL,
    object_id TEXT,
    action TEXT NOT NULL,
    result TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_audit_time ON audit_events(created_at DESC);

CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    backup_path TEXT
);
