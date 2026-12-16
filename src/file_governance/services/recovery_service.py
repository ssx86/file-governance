from __future__ import annotations

from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.scan_service import ScanService


class RecoveryService:
    def __init__(self, db: Database):
        self.db = db
        self.cleanup = CleanupService(db)

    def list(self, include_history: bool = False) -> list[dict]:
        query = """SELECT r.*,a.job_id,a.action,a.destination_identity,a.error_code FROM recovery_records r
                   JOIN file_actions a ON a.id=r.file_action_id"""
        if not include_history:
            query += " WHERE r.status='available'"
        query += " ORDER BY r.created_at DESC"
        with self.db.read() as conn:
            return [dict(row) for row in conn.execute(query).fetchall()]

    def get(self, recovery_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute(
                """SELECT r.*,a.job_id,a.action,a.destination_identity FROM recovery_records r
                   JOIN file_actions a ON a.id=r.file_action_id WHERE r.id=?""", (recovery_id,)
            ).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这条恢复记录。", exit_code=3)
        return dict(row)

    def create_plan(self, recovery_id: str, *, actor: str, entry_point: str) -> dict:
        record = self.get(recovery_id)
        if record["status"] != "available" or record["capability"] != "move_back":
            raise AppError(ErrorCode.CONFLICT, "这条记录当前不能自动恢复。", exit_code=5)
        if not record["current_root_id"] or not record["original_root_id"]:
            raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED, "恢复所需的位置记录不完整，请按原位置手动核对。", exit_code=5)
        current_root = self._enabled_root(record["current_root_id"], False)
        self._enabled_root(record["original_root_id"], False)
        # 恢复不沿用旧扫描或旧许可：先重新读取当前文件，再生成独立计划。
        ScanService(self.db).start_scan(current_root["id"], actor=actor, entry_point=entry_point)
        return self.cleanup.create(current_root["id"], [{
            "relative_path": record["current_relative_path"],
            "action": "move",
            "destination_root_id": record["original_root_id"],
            "destination_path": record["original_relative_path"],
            "evidence": {"recovery_record_id": recovery_id, "original_job_id": record["job_id"]},
        }], actor=actor, entry_point=entry_point)

    def _enabled_root(self, root_id: str, quarantine: bool) -> dict:
        table = "quarantine_roots" if quarantine else "scan_roots"
        with self.db.read() as conn:
            row = conn.execute(f"SELECT * FROM {table} WHERE id=? AND enabled=1", (root_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.CONFLICT, "恢复所需的位置已不可用，请先重新添加或启用。", exit_code=5)
        result = dict(row)
        if "removed_at" in result and result["removed_at"]:
            raise AppError(ErrorCode.CONFLICT, "恢复所需的位置已移除，请先重新添加。", exit_code=5)
        return result
