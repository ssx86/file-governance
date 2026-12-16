from __future__ import annotations

import hashlib
import json
from pathlib import Path

from file_governance.core.paths import file_identity
from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now
from file_governance.services.analysis_service import AnalysisService


class DuplicateService:
    def __init__(self, db: Database):
        self.db = db
        self.analysis = AnalysisService(db)

    def hash_candidates(self, root_id: str, *, actor: str = "local_ui_user",
                        entry_point: str = "cli") -> dict:
        scan = self.analysis._resolve_scan(root_id, None)
        root = self._root(root_id)
        candidates = self.analysis.duplicate_candidates(root_id, scan["id"], limit=200)
        paths = sorted({path for group in candidates for path in group["paths"]})
        job_id = new_id("job")
        with self.db.write() as conn:
            token = self.db.next_fencing_token(conn)
            conn.execute(
                """INSERT INTO jobs
                   (id,job_type,status,total_items,fencing_token,created_at,started_at,result_json)
                   VALUES(?,'duplicate_hash','running',?,?,?,?,?)""",
                (job_id, len(paths), token, utc_now(), utc_now(), json.dumps({"root_id": root_id, "scan_id": scan["id"]})),
            )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="duplicate_hash",
                          object_id=job_id, action="read_file_content_for_hash", result="running")
        completed = 0
        unstable = 0
        failed = 0
        for path in paths:
            if self._cancel_requested(job_id):
                self._finish(job_id, "cancelled_safe", completed, unstable, failed)
                return self.get_job_result(job_id)
            absolute = Path(root["path"]) / Path(path)
            outcome = self._hash_one(scan["id"], root_id, absolute, path)
            completed += 1
            unstable += int(outcome == "HASH_UNSTABLE")
            failed += int(outcome == "HASH_FAILED")
            with self.db.write() as conn:
                conn.execute("UPDATE jobs SET processed_items=?,progress=? WHERE id=?",
                             (completed, completed / max(1, len(paths)), job_id))
                conn.execute(
                    "INSERT INTO job_events(job_id,event_type,progress,message,created_at) VALUES(?,?,?,?,?)",
                    (job_id, "progress", completed / max(1, len(paths)), f"已核对 {completed}/{len(paths)} 个候选文件", utc_now()),
                )
        self._finish(job_id, "completed" if not failed else "partial_success", completed, unstable, failed)
        return self.get_job_result(job_id)

    def _hash_one(self, scan_id: str, root_id: str, absolute: Path, relative: str) -> str:
        with self.db.read() as conn:
            expected = conn.execute(
                "SELECT * FROM file_entries WHERE scan_id=? AND relative_path=?", (scan_id, relative)
            ).fetchone()
        if not expected:
            return "HASH_FAILED"
        status = "completed"
        digest = None
        error = None
        try:
            before = absolute.stat(follow_symlinks=False)
            if (before.st_size != expected["size_bytes"] or before.st_mtime_ns != expected["mtime_ns"]
                    or file_identity(before) != expected["file_identity"]):
                status = "HASH_UNSTABLE"
            else:
                hasher = hashlib.sha256()
                with absolute.open("rb") as handle:
                    while chunk := handle.read(1024 * 1024):
                        hasher.update(chunk)
                after = absolute.stat(follow_symlinks=False)
                if (after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns
                        or file_identity(after) != file_identity(before)):
                    status = "HASH_UNSTABLE"
                else:
                    digest = hasher.hexdigest()
        except OSError as exc:
            status = "HASH_FAILED"
            error = str(exc)
        with self.db.write() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO file_hashes
                   (scan_id,root_id,relative_path,expected_size_bytes,expected_mtime_ns,expected_identity,
                    sha256,status,error_message,hashed_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    scan_id, root_id, relative, expected["size_bytes"], expected["mtime_ns"],
                    expected["file_identity"], digest, status, error, utc_now(),
                ),
            )
        return status

    def groups(self, root_id: str, scan_id: str | None = None) -> list[dict]:
        scan = self.analysis._resolve_scan(root_id, scan_id)
        with self.db.read() as conn:
            rows = conn.execute(
                """SELECT h.sha256,h.relative_path,h.expected_size_bytes,f.file_identity,f.hardlink_count
                   FROM file_hashes h JOIN file_entries f
                     ON f.scan_id=h.scan_id AND f.relative_path=h.relative_path
                   WHERE h.scan_id=? AND h.root_id=? AND h.status='completed' AND h.sha256 IS NOT NULL
                   ORDER BY h.sha256,h.relative_path""", (scan["id"], root_id)
            ).fetchall()
        grouped: dict[str, list] = {}
        for row in rows:
            grouped.setdefault(row["sha256"], []).append(row)
        result = []
        hardlinks = []
        for sha256, items in grouped.items():
            by_identity: dict[str, list] = {}
            for item in items:
                by_identity.setdefault(item["file_identity"], []).append(item)
            if len(items) > len(by_identity):
                hardlinks.append({"sha256": sha256, "paths": [i["relative_path"] for i in items],
                                  "message": "这些路径指向同一个文件数据，不是普通重复副本"})
            if len(by_identity) < 2:
                continue
            copies = []
            for identity, identity_items in by_identity.items():
                representative = identity_items[0]
                copies.append({
                    "file_identity": identity,
                    "path": representative["relative_path"],
                    "hardlink_paths": [i["relative_path"] for i in identity_items],
                    "size_bytes": representative["expected_size_bytes"],
                })
            result.append({
                "sha256": sha256, "copies": copies,
                "potential_bytes": sum(c["size_bytes"] for c in copies[1:]),
                "requires_keep_selection": True,
            })
        return {"duplicate_groups": result, "hardlink_groups": hardlinks,
                "scan_id": scan["id"], "algorithm": "sha256_stable_pre_post_v1"}

    def _root(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM scan_roots WHERE id=?", (root_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到扫描位置。", exit_code=3)
        return dict(row)

    def _cancel_requested(self, job_id: str) -> bool:
        with self.db.read() as conn:
            row = conn.execute("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()
        return bool(row and row[0])

    def cancel(self, job_id: str) -> None:
        with self.db.write() as conn:
            conn.execute("UPDATE jobs SET cancel_requested=1 WHERE id=? AND job_type='duplicate_hash'", (job_id,))

    def _finish(self, job_id: str, status: str, completed: int, unstable: int, failed: int) -> None:
        with self.db.write() as conn:
            conn.execute(
                """UPDATE jobs SET status=?,progress=1,completed_at=?,result_json=? WHERE id=?""",
                (status, utc_now(), json.dumps({"processed": completed, "unstable": unstable, "failed": failed}), job_id),
            )

    def get_job_result(self, job_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个核对任务。", exit_code=3)
        result = dict(row)
        result["result"] = json.loads(result.pop("result_json"))
        return result
