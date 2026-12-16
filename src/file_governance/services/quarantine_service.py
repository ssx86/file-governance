from __future__ import annotations

import json
import os
from pathlib import Path

from file_governance.core.paths import file_identity, normalize_root
from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now


class QuarantineService:
    def __init__(self, db: Database):
        self.db = db

    def list(self, include_disabled: bool = True) -> list[dict]:
        query = "SELECT * FROM quarantine_roots"
        if not include_disabled:
            query += " WHERE enabled=1"
        query += " ORDER BY logical_name,path"
        with self.db.read() as conn:
            return [self._dict(row) for row in conn.execute(query).fetchall()]

    def add(self, path: str, logical_name: str | None = None, *, actor: str, entry_point: str) -> dict:
        root = normalize_root(path)
        info = root.stat()
        existing = self.get_by_path(str(root))
        now = utc_now()
        from file_governance.services.scan_service import ScanService
        linked = ScanService(self.db).add_root(str(root), logical_name or root.name or "隔离区",
                                               actor=actor, entry_point=entry_point)
        if existing:
            capabilities = {**existing["capabilities"], "scan_root_id": linked["id"]}
            with self.db.write() as conn:
                conn.execute("""UPDATE quarantine_roots SET enabled=1,logical_name=?,root_identity=?,root_device_id=?,
                                root_mtime_ns=?,capabilities_json=? WHERE id=?""",
                             (logical_name or existing["logical_name"], file_identity(info), str(info.st_dev),
                              info.st_mtime_ns, json.dumps(capabilities), existing["id"]))
            return self.get(existing["id"])
        root_id = new_id("qroot")
        with self.db.write() as conn:
            conn.execute(
                """INSERT INTO quarantine_roots(id,path,logical_name,volume_identity,enabled,capabilities_json,
                   created_at,root_identity,root_device_id,root_mtime_ns) VALUES(?,?,?,?,1,?,?,?,?,?)""",
                (root_id, str(root), logical_name or root.name or "隔离区", str(root.anchor),
                 json.dumps({"scan_root_id": linked["id"]}), now,
                 file_identity(info), str(info.st_dev), info.st_mtime_ns),
            )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="quarantine_root", object_id=root_id,
                          action="add", result="success")
        return self.get(root_id)

    def get(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM quarantine_roots WHERE id=?", (root_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个隔离位置。", exit_code=3)
        return self._dict(row)

    def get_by_path(self, path: str) -> dict | None:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM quarantine_roots WHERE path=?", (path,)).fetchone()
        return self._dict(row) if row else None

    def set_enabled(self, root_id: str, enabled: bool, *, actor: str, entry_point: str) -> dict:
        self.get(root_id)
        with self.db.write() as conn:
            conn.execute("UPDATE quarantine_roots SET enabled=? WHERE id=?", (int(enabled), root_id))
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="quarantine_root", object_id=root_id,
                          action="enable" if enabled else "disable", result="success")
        return self.get(root_id)

    def test(self, root_id: str) -> dict:
        root = self.get(root_id)
        if not root["enabled"]:
            raise AppError(ErrorCode.CONFLICT, "这个隔离位置已停用。", exit_code=5)
        from file_governance.services.execution_service import ExecutionService
        capability = ExecutionService(self.db).capabilities(root)
        supported = capability["same_volume_move"]
        capabilities = {
            **root["capabilities"],
            "safe_same_volume_quarantine": supported,
            "automatic_recovery_supported": supported,
            "manual_recovery_only": False,
            "last_tested_at": utc_now(),
            "message": capability["message"],
        }
        with self.db.write() as conn:
            conn.execute("UPDATE quarantine_roots SET capabilities_json=? WHERE id=?",
                         (json.dumps(capabilities, ensure_ascii=False), root_id))
        return {"root_id": root_id, **capabilities}

    @staticmethod
    def _dict(row) -> dict:
        item = dict(row)
        item["enabled"] = bool(item["enabled"])
        item["capabilities"] = json.loads(item.pop("capabilities_json"))
        return item
