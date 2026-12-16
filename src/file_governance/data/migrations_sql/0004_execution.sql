ALTER TABLE jobs ADD COLUMN grant_version INTEGER;
ALTER TABLE file_actions ADD COLUMN state_history_json TEXT NOT NULL DEFAULT '[]';

ALTER TABLE recovery_records ADD COLUMN original_root_id TEXT;
ALTER TABLE recovery_records ADD COLUMN current_root_id TEXT;
ALTER TABLE recovery_records ADD COLUMN original_relative_path TEXT;
ALTER TABLE recovery_records ADD COLUMN current_relative_path TEXT;

CREATE UNIQUE INDEX idx_grant_ledger_unreleased_item
ON grant_ledger(grant_id, plan_item_id)
WHERE status IN ('reserved','intent_committed','consumed','reconciled');
CREATE INDEX idx_file_actions_job_state ON file_actions(job_id, state);
CREATE INDEX idx_recovery_records_status ON recovery_records(status, created_at DESC);
