ALTER TABLE file_actions ADD COLUMN copy_verified_at TEXT;
ALTER TABLE file_actions ADD COLUMN destination_committed_at TEXT;
ALTER TABLE file_actions ADD COLUMN source_removed_at TEXT;

CREATE INDEX idx_file_actions_reconciliation
ON file_actions(state, temporary_path)
WHERE state NOT IN ('done','failed_safe','cancelled_safe','not_started');
