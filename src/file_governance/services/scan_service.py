from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path

from file_governance.core.paths import (
    config_hash,
    file_identity,
    is_excluded,
    is_reparse_point,
    normalize_root,
    parent_relative,
    path_depth,
    to_relative,
)
from file_governance.core.volumes import platform_name
from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now
from file_governance.version import ALGORITHM_VERSION


class ScanCancelled(Exception):
    pass


class ScanService:
    BATCH_SIZE = 5000

    def __init__(self, db: Database):
        self.db = db

    def list_roots(self, *, include_disabled: bool = True) -> list[dict]:
        query = "SELECT * FROM scan_roots WHERE removed_at IS NULL"
        if not include_disabled:
            query += " AND enabled=1"
        query += " ORDER BY logical_name, path"
        with self.db.read() as conn:
            rows = conn.execute(query).fetchall()
        return [self._root_dict(row) for row in rows]

    def add_root(self, path: str, logical_name: str | None = None, *, actor: str = "local_ui_user",
                 entry_point: str = "cli") -> dict:
        root = normalize_root(path)
        root_stat = root.stat()
        now = utc_now()
        root_id = new_id("root")
        with self.db.write() as conn:
            existing = conn.execute("SELECT * FROM scan_roots WHERE path=?", (str(root),)).fetchone()
            if existing:
                if not existing["enabled"] or existing["removed_at"]:
                    conn.execute(
                        """UPDATE scan_roots SET enabled=1,removed_at=NULL,updated_at=?,
                           root_identity=?,root_device_id=?,root_mtime_ns=? WHERE id=?""",
                        (now, file_identity(root_stat), str(root_stat.st_dev), root_stat.st_mtime_ns, existing["id"]),
                    )
                return self._root_dict(conn.execute("SELECT * FROM scan_roots WHERE id=?", (existing["id"],)).fetchone())
            conn.execute(
                """INSERT INTO scan_roots
                   (id,path,normalized_path,logical_name,platform,volume_identity,enabled,created_at,updated_at,
                    root_identity,root_device_id,root_mtime_ns)
                   VALUES(?,?,?,?,?,?,1,?,?,?,?,?)""",
                (root_id, str(root), str(root), logical_name or root.name or str(root),
                 platform_name(), str(root.anchor), now, now, file_identity(root_stat),
                 str(root_stat.st_dev), root_stat.st_mtime_ns),
            )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="scan_root",
                          object_id=root_id, action="add", result="success")
        return self.get_root(root_id)

    def get_root(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM scan_roots WHERE id=?", (root_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个扫描位置。", exit_code=3)
        return self._root_dict(row)

    def set_root_enabled(self, root_id: str, enabled: bool, *, actor: str = "local_ui_user",
                         entry_point: str = "cli") -> dict:
        self.get_root(root_id)
        with self.db.write() as conn:
            conn.execute("UPDATE scan_roots SET enabled=?,updated_at=? WHERE id=?",
                         (int(enabled), utc_now(), root_id))
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="scan_root",
                          object_id=root_id, action="enable" if enabled else "disable", result="success")
        return self.get_root(root_id)

    def remove_root(self, root_id: str, *, actor: str = "local_ui_user", entry_point: str = "cli") -> None:
        self.get_root(root_id)
        with self.db.write() as conn:
            conn.execute(
                "UPDATE scan_roots SET enabled=0,removed_at=?,updated_at=? WHERE id=?",
                (utc_now(), utc_now(), root_id),
            )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="scan_root",
                          object_id=root_id, action="remove_configuration", result="success")

    def add_exclusion(self, root_id: str, expression: str, reason: str, *, source: str = "user") -> dict:
        self.get_root(root_id)
        if not expression.strip():
            raise AppError(ErrorCode.INVALID_ARGUMENT, "排除规则不能为空。", exit_code=2)
        rule_id = new_id("exclude")
        with self.db.write() as conn:
            conn.execute(
                """INSERT INTO exclusion_rules
                   (id,root_id,expression,rule_type,priority,reason,source,enabled,created_at)
                   VALUES(?,?,?,?,?,?,?,1,?)""",
                (rule_id, root_id, expression, "glob" if any(c in expression for c in "*?") else "exact",
                 200, reason, source, utc_now()),
            )
        return {"id": rule_id, "root_id": root_id, "expression": expression, "reason": reason, "source": source}

    def list_exclusions(self, root_id: str) -> list[dict]:
        self.get_root(root_id)
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM exclusion_rules WHERE root_id=? AND enabled=1 ORDER BY priority DESC,created_at",
                (root_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def prepare_scan(self, root_id: str, *, actor: str = "local_ui_user", entry_point: str = "cli") -> dict:
        """登记一次扫描。图形界面可先返回任务编号，再在后台执行。"""
        root = self.get_root(root_id)
        if not root["enabled"]:
            raise AppError(ErrorCode.CONFLICT, "这个扫描位置已停用，请先启用。", exit_code=5)
        root_path = normalize_root(root["path"])
        root_stat = root_path.stat()
        with self.db.write() as conn:
            conn.execute(
                "UPDATE scan_roots SET root_identity=?,root_device_id=?,root_mtime_ns=? WHERE id=?",
                (file_identity(root_stat), str(root_stat.st_dev), root_stat.st_mtime_ns, root_id),
            )
        root = self.get_root(root_id)
        scan_id = new_id("scan")
        job_id = new_id("job")
        now = utc_now()
        exclusions = self.list_exclusions(root_id)
        cfg_hash = config_hash({
            "root": root["normalized_path"],
            "rules": [(r["expression"], r["priority"]) for r in exclusions],
            "algorithm": ALGORITHM_VERSION,
        })
        with self.db.write() as conn:
            active = conn.execute(
                "SELECT id FROM scan_runs WHERE root_id=? AND status IN ('queued','running')", (root_id,)
            ).fetchone()
            if active:
                raise AppError(ErrorCode.JOB_ACTIVE, "这个位置已有扫描正在进行。", exit_code=5)
            resume_from = self._resume_candidate(conn, root, cfg_hash)
            checkpoint = {
                "root_identity": root["root_identity"],
                "root_device_id": root["root_device_id"],
                "volume_identity": root["volume_identity"],
                "resume_from_scan_id": resume_from,
            }
            token = self.db.next_fencing_token(conn)
            conn.execute(
                """INSERT INTO scan_runs
                   (id,root_id,status,algorithm_version,config_hash,started_at,checkpoint_json)
                   VALUES(?,?,'queued',?,?,?,?)""",
                (scan_id, root_id, ALGORITHM_VERSION, cfg_hash, now, json.dumps(checkpoint)),
            )
            conn.execute(
                """INSERT INTO jobs
                   (id,job_type,status,fencing_token,created_at,result_json)
                   VALUES(?,'scan','queued',?,?,?)""",
                (job_id, token, now, json.dumps({"scan_id": scan_id})),
            )
            conn.execute(
                """INSERT INTO collection_state(root_id,baseline_status,quality,updated_at)
                   VALUES(?,'running','collecting',?)
                   ON CONFLICT(root_id) DO UPDATE SET baseline_status='running',quality='collecting',updated_at=excluded.updated_at""",
                (root_id, now),
            )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="scan",
                          object_id=scan_id, action="start", result="queued")
        return {"scan_id": scan_id, "job_id": job_id, "status": "queued"}

    @staticmethod
    def _resume_candidate(conn: sqlite3.Connection, root: dict, cfg_hash: str) -> str | None:
        rows = conn.execute(
            """SELECT * FROM scan_runs WHERE root_id=? AND config_hash=?
               AND status IN ('completed','completed_with_errors','cancelled_safe','failed')
               ORDER BY COALESCE(completed_at,started_at) DESC LIMIT 20""",
            (root["id"], cfg_hash),
        ).fetchall()
        for row in rows:
            try:
                checkpoint = json.loads(row["checkpoint_json"] or "{}")
            except json.JSONDecodeError:
                continue
            if (checkpoint.get("root_identity") != root["root_identity"]
                    or checkpoint.get("root_device_id") != root["root_device_id"]
                    or checkpoint.get("volume_identity") != root["volume_identity"]):
                continue
            reusable = conn.execute(
                """SELECT 1 FROM scan_checkpoints WHERE scan_id=? AND status='completed'
                   AND root_identity=? AND volume_identity=? AND directory_fingerprint IS NOT NULL LIMIT 1""",
                (row["id"], root["root_identity"], root["volume_identity"]),
            ).fetchone()
            if reusable:
                return row["id"]
        return None

    def start_scan(self, root_id: str, *, actor: str = "local_ui_user", entry_point: str = "cli") -> dict:
        prepared = self.prepare_scan(root_id, actor=actor, entry_point=entry_point)
        return self.run_prepared_scan(prepared["scan_id"], prepared["job_id"], root_id)

    def run_prepared_scan(self, scan_id: str, job_id: str, root_id: str) -> dict:
        root = self.get_root(root_id)
        path = normalize_root(root["path"])
        exclusions = self.list_exclusions(root_id)
        now = utc_now()
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT status FROM scan_runs WHERE id=? AND root_id=?", (scan_id, root_id)
            ).fetchone()
            if not row or row["status"] != "queued":
                raise AppError(ErrorCode.CONFLICT, "这次扫描已经开始或结束。", exit_code=5)
            conn.execute("UPDATE scan_runs SET status='running',started_at=? WHERE id=?", (now, scan_id))
            conn.execute("UPDATE jobs SET status='running',started_at=? WHERE id=?", (now, job_id))
        try:
            with self.db.read() as conn:
                checkpoint = json.loads(conn.execute(
                    "SELECT checkpoint_json FROM scan_runs WHERE id=?", (scan_id,)
                ).fetchone()[0])
            summary = self._walk(scan_id, job_id, root_id, path, exclusions,
                                 checkpoint.get("resume_from_scan_id"))
            status = "completed_with_errors" if summary["error_count"] else "completed"
            self._finish_scan(scan_id, job_id, status, summary)
        except ScanCancelled:
            summary = self._scan_summary(scan_id)
            self._finish_scan(scan_id, job_id, "cancelled_safe", summary)
        except Exception as exc:
            summary = self._scan_summary(scan_id)
            summary["error_summary"] = str(exc)
            self._finish_scan(scan_id, job_id, "failed", summary)
            raise
        return self.get_scan(scan_id)

    def _walk(self, scan_id: str, job_id: str, root_id: str, root: Path,
              exclusions: list[dict], resume_from: str | None) -> dict:
        rules = [(r["id"], r["expression"]) for r in exclusions]
        stack: list[tuple[Path, str, int, bool]] = [(root, ".", 0, False)]
        buffer: list[tuple] = []
        visited_entries = 0

        def flush() -> None:
            nonlocal buffer
            if not buffer:
                return
            with self.db.write() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO file_entries
                       (scan_id,root_id,relative_path,parent_path,name,extension,kind,size_bytes,
                        allocated_bytes,mtime_ns,ctime_ns,file_identity,hardlink_count,depth)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    buffer,
                )
            buffer = []

        while stack:
            path, relative, depth, visited = stack.pop()
            if visited_entries % 200 == 0 and self._cancel_requested(scan_id):
                flush()
                raise ScanCancelled()
            if visited:
                flush()
                self._close_directory(scan_id, root_id, relative, depth, resume_from)
                if self._cancel_requested(scan_id):
                    raise ScanCancelled()
                continue
            try:
                stat = path.stat(follow_symlinks=False)
                if stat.st_ino == 0 and os.name != "nt":
                    raise OSError("目录身份不可用")
            except OSError as exc:
                self._record_error(scan_id, root_id, relative, depth, "STAT_FAILED", str(exc))
                continue
            with self.db.write() as conn:
                conn.execute(
                    """INSERT OR REPLACE INTO directory_stats
                       (scan_id,root_id,relative_path,parent_path,depth) VALUES(?,?,?,?,?)""",
                    (scan_id, root_id, relative, parent_relative(relative), depth),
                )
            stack.append((path, relative, depth, True))
            try:
                iterator = os.scandir(path)
            except OSError as exc:
                self._record_error(scan_id, root_id, relative, depth, "PERMISSION_DENIED", str(exc))
                continue
            children = []
            with iterator:
                while True:
                    try:
                        entry = next(iterator, None)
                        if entry is None:
                            break
                    except OSError as exc:
                        self._record_error(scan_id, root_id, relative, depth, "READ_FAILED", str(exc))
                        break
                    child_relative = entry.name if relative == "." else f"{relative}/{entry.name}"
                    excluded = is_excluded(child_relative, rules)
                    if excluded:
                        self._record_error(scan_id, root_id, child_relative, depth + 1,
                                           "EXCLUDED", f"命中规则：{excluded[1]}")
                        continue
                    try:
                        is_link = entry.is_symlink()
                        is_dir = entry.is_dir(follow_symlinks=False)
                        entry_stat = entry.stat(follow_symlinks=False)
                        if os.name == "nt" and entry_stat.st_ino == 0:
                            entry_stat = Path(entry.path).stat(follow_symlinks=False)
                    except OSError as exc:
                        self._record_error(scan_id, root_id, child_relative, depth + 1,
                                           "STAT_FAILED", str(exc))
                        continue
                    if is_link or is_reparse_point(entry.path):
                        # 链接只作为对象记录，不读取目标、不进入目录，避免循环和越出扫描位置。
                        kind = "symlink" if is_link else "reparse_point"
                        buffer.append(self._file_tuple(scan_id, root_id, child_relative, relative,
                                                       entry.name, entry_stat, kind, depth + 1, entry.path))
                    elif is_dir:
                        children.append((Path(entry.path), child_relative, depth + 1, False))
                    else:
                        kind = "file" if entry.is_file(follow_symlinks=False) else "unsupported"
                        buffer.append(self._file_tuple(scan_id, root_id, child_relative, relative,
                                                       entry.name, entry_stat, kind, depth + 1, entry.path))
                    visited_entries += 1
                    if len(buffer) >= self.BATCH_SIZE:
                        flush()
                    if visited_entries % self.BATCH_SIZE == 0:
                        self._update_progress(job_id, scan_id, visited_entries)
            for child in reversed(children):
                stack.append(child)
        flush()
        return self._scan_summary(scan_id)

    def _file_tuple(self, scan_id: str, root_id: str, relative: str, parent: str, name: str,
                    stat: os.stat_result, kind: str, depth: int, source_path: str) -> tuple:
        allocated = self._allocated_bytes(source_path, stat) if kind == "file" else None
        return (
            scan_id, root_id, relative, parent, name, Path(name).suffix.lower() or None, kind,
            stat.st_size, allocated, stat.st_mtime_ns, stat.st_ctime_ns, file_identity(stat),
            getattr(stat, "st_nlink", 1), depth,
        )

    @staticmethod
    def _allocated_bytes(path: str, stat: os.stat_result) -> int | None:
        """返回实际分配空间；无法取得时保留为空，不把逻辑大小冒充实际占用。"""
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes
                high = wintypes.DWORD()
                low = ctypes.windll.kernel32.GetCompressedFileSizeW(
                    wintypes.LPCWSTR(path), ctypes.byref(high),
                )
                invalid = wintypes.DWORD(0xFFFFFFFF).value
                if low == invalid:
                    return None
                return int(low) | (int(high.value) << 32)
            except (OSError, AttributeError, ValueError):
                return None
        blocks = getattr(stat, "st_blocks", None)
        return int(blocks) * 512 if blocks is not None else None

    def _close_directory(self, scan_id: str, root_id: str, relative: str, depth: int,
                         resume_from: str | None) -> None:
        with self.db.write() as conn:
            direct = conn.execute(
                """SELECT COALESCE(SUM(size_bytes),0) AS bytes, COUNT(*) AS files
                   FROM file_entries WHERE scan_id=? AND parent_path=?""", (scan_id, relative)
            ).fetchone()
            child = conn.execute(
                """SELECT COALESCE(SUM(total_bytes),0) AS bytes, COALESCE(SUM(file_count),0) AS files,
                          COALESCE(SUM(directory_count),0) AS dirs, COUNT(*) AS direct_dirs,
                          COALESCE(SUM(error_count),0) AS errors
                   FROM directory_stats WHERE scan_id=? AND parent_path=?""", (scan_id, relative)
            ).fetchone()
            own = conn.execute(
                "SELECT error_count FROM directory_stats WHERE scan_id=? AND relative_path=?",
                (scan_id, relative),
            ).fetchone()
            type_rows = conn.execute(
                """SELECT COALESCE(extension,'（无扩展名）') AS extension,SUM(size_bytes) AS bytes,COUNT(*) AS files
                   FROM file_entries WHERE scan_id=? AND parent_path=? GROUP BY extension""",
                (scan_id, relative),
            ).fetchall()
            errors = int(own[0]) + int(child["errors"])
            coverage = 1.0 if errors == 0 else max(0.0, 1.0 - errors / max(1, int(direct[1]) + errors))
            conn.execute(
                """UPDATE directory_stats SET direct_bytes=?,total_bytes=?,direct_file_count=?,file_count=?,
                   directory_count=?,error_count=?,coverage_ratio=?,type_distribution_json=?
                   WHERE scan_id=? AND relative_path=?""",
                (
                    int(direct[0]), int(direct[0]) + int(child["bytes"]), int(direct[1]),
                    int(direct[1]) + int(child["files"]), int(child["dirs"]) + int(child["direct_dirs"]),
                    errors, coverage,
                    json.dumps({r["extension"]: {"bytes": r["bytes"], "files": r["files"]} for r in type_rows},
                               ensure_ascii=False), scan_id, relative,
                ),
            )
            fingerprint = self._directory_fingerprint(conn, scan_id, relative)
            scan = conn.execute("SELECT config_hash FROM scan_runs WHERE id=?", (scan_id,)).fetchone()
            root = conn.execute(
                "SELECT root_identity,volume_identity FROM scan_roots WHERE id=?", (root_id,)
            ).fetchone()
            previous = resume_from and conn.execute(
                """SELECT * FROM scan_checkpoints WHERE scan_id=? AND relative_path=?
                   AND config_hash=? AND root_identity=? AND volume_identity=? AND status='completed'""",
                (resume_from, relative, scan["config_hash"], root["root_identity"], root["volume_identity"]),
            ).fetchone()
            reused = bool(previous and previous["directory_fingerprint"] == fingerprint)
            invalidated = None
            if resume_from and not reused:
                invalidated = ("目录或其中内容已经变化" if previous else "上次扫描没有这个目录的完整检查点")
            conn.execute(
                """INSERT OR REPLACE INTO scan_checkpoints
                   (id,scan_id,root_identity,volume_identity,relative_path,config_hash,directory_fingerprint,
                    change_cursor,status,completed_at,invalidated_reason)
                   VALUES(?,?,?,?,?,?,?,?,'completed',?,?)""",
                (new_id("checkpoint"), scan_id, root["root_identity"], root["volume_identity"], relative,
                 scan["config_hash"], fingerprint, resume_from if reused else None, utc_now(), invalidated),
            )

    def _directory_fingerprint(self, conn: sqlite3.Connection, scan_id: str, relative: str) -> str:
        rows = conn.execute(
            """SELECT name,kind,size_bytes,mtime_ns,ctime_ns,file_identity,hardlink_count
               FROM file_entries WHERE scan_id=? AND parent_path=? ORDER BY name""", (scan_id, relative)
        ).fetchall()
        dirs = conn.execute(
            """SELECT d.relative_path,c.directory_fingerprint
               FROM directory_stats AS d LEFT JOIN scan_checkpoints AS c
               ON c.scan_id=d.scan_id AND c.relative_path=d.relative_path
               WHERE d.scan_id=? AND d.parent_path=? ORDER BY d.relative_path""",
            (scan_id, relative),
        ).fetchall()
        payload = json.dumps({"files": [dict(r) for r in rows],
                              "dirs": [{"path": r["relative_path"], "fingerprint": r["directory_fingerprint"]}
                                       for r in dirs]},
                             sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def _record_error(self, scan_id: str, root_id: str, relative: str, depth: int,
                      code: str, message: str) -> None:
        parent = parent_relative(relative) or "."
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO scan_errors(scan_id,path,code,message,created_at) VALUES(?,?,?,?,?)",
                (scan_id, relative, code, message, utc_now()),
            )
            if code != "EXCLUDED":
                conn.execute(
                    """INSERT OR IGNORE INTO directory_stats
                       (scan_id,root_id,relative_path,parent_path,depth) VALUES(?,?,?,?,?)""",
                    (scan_id, root_id, relative, parent_relative(relative), depth),
                )
                conn.execute(
                    """UPDATE directory_stats SET error_count=error_count+1
                       WHERE scan_id=? AND relative_path IN (?,?)""",
                    (scan_id, relative, parent),
                )

    def _update_progress(self, job_id: str, scan_id: str, processed: int) -> None:
        with self.db.write() as conn:
            conn.execute("UPDATE jobs SET processed_items=? WHERE id=?", (processed, job_id))
            conn.execute(
                "INSERT INTO job_events(job_id,event_type,progress,message,created_at) VALUES(?,?,?,?,?)",
                (job_id, "progress", None, f"已检查 {processed:,} 个项目", utc_now()),
            )

    def _cancel_requested(self, scan_id: str) -> bool:
        with self.db.read() as conn:
            row = conn.execute("SELECT cancel_requested FROM scan_runs WHERE id=?", (scan_id,)).fetchone()
        return bool(row and row[0])

    def cancel_scan(self, scan_id: str) -> dict:
        with self.db.write() as conn:
            row = conn.execute("SELECT id,status FROM scan_runs WHERE id=?", (scan_id,)).fetchone()
            if not row:
                raise AppError(ErrorCode.NOT_FOUND, "没有找到这次扫描。", exit_code=3)
            if row["status"] not in ("queued", "running"):
                raise AppError(ErrorCode.CONFLICT, "这次扫描已经结束。", exit_code=5)
            conn.execute("UPDATE scan_runs SET cancel_requested=1 WHERE id=?", (scan_id,))
            conn.execute("UPDATE jobs SET cancel_requested=1 WHERE result_json LIKE ?", (f'%{scan_id}%',))
        return self.get_scan(scan_id)

    def _scan_summary(self, scan_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM scan_runs WHERE id=?", (scan_id,)).fetchone()
            if not row:
                return {"error_count": 1}
            stats = conn.execute(
                """SELECT COUNT(*) AS files,COALESCE(SUM(size_bytes),0) AS bytes,
                          COUNT(DISTINCT CASE WHEN kind='file' THEN file_identity END) AS identities
                   FROM file_entries WHERE scan_id=?""", (scan_id,)
            ).fetchone()
            dirs = conn.execute(
                "SELECT COUNT(*) AS dirs FROM directory_stats WHERE scan_id=?",
                (scan_id,),
            ).fetchone()
            errors = conn.execute(
                "SELECT COUNT(*) FROM scan_errors WHERE scan_id=? AND code!='EXCLUDED'", (scan_id,)
            ).fetchone()[0]
            unique = conn.execute(
                """SELECT COALESCE(SUM(size_bytes),0) FROM (
                       SELECT COALESCE(file_identity,relative_path) AS identity,MAX(size_bytes) AS size_bytes
                       FROM file_entries WHERE scan_id=? AND kind='file' GROUP BY identity
                   )""", (scan_id,)
            ).fetchone()[0]
            return {
                "file_count": int(stats["files"]),
                "directory_count": max(0, int(dirs["dirs"])),
                "logical_bytes": int(stats["bytes"]),
                "unique_bytes": int(unique),
                "error_count": int(errors),
                "coverage_ratio": 0.0 if errors else 1.0,
            }

    def _finish_scan(self, scan_id: str, job_id: str, status: str, summary: dict) -> None:
        completed = status in ("completed", "completed_with_errors")
        with self.db.write() as conn:
            row = conn.execute("SELECT checkpoint_json FROM scan_runs WHERE id=?", (scan_id,)).fetchone()
            checkpoint = json.loads(row[0] or "{}")
            checkpoint["reused_directories"] = conn.execute(
                "SELECT COUNT(*) FROM scan_checkpoints WHERE scan_id=? AND change_cursor IS NOT NULL", (scan_id,)
            ).fetchone()[0]
            checkpoint["invalidated_directories"] = conn.execute(
                "SELECT COUNT(*) FROM scan_checkpoints WHERE scan_id=? AND invalidated_reason IS NOT NULL", (scan_id,)
            ).fetchone()[0]
            conn.execute("UPDATE scan_runs SET checkpoint_json=? WHERE id=?", (json.dumps(checkpoint), scan_id))
            conn.execute(
                """UPDATE scan_runs SET status=?,completed_at=?,file_count=?,directory_count=?,logical_bytes=?,
                   unique_bytes=?,error_count=?,coverage_ratio=?,error_summary=? WHERE id=?""",
                (
                    status, utc_now(), summary.get("file_count", 0), summary.get("directory_count", 0),
                    summary.get("logical_bytes", 0), summary.get("unique_bytes"), summary.get("error_count", 0),
                    summary.get("coverage_ratio", 0), summary.get("error_summary"), scan_id,
                ),
            )
            conn.execute(
                """UPDATE jobs SET status=?,progress=?,processed_items=?,total_items=?,completed_at=?,
                   error_summary=?,result_json=? WHERE id=?""",
                (
                    status, 1.0 if completed else 0.0, summary.get("file_count", 0), summary.get("file_count", 0),
                    utc_now(), summary.get("error_summary"), json.dumps({"scan_id": scan_id}), job_id,
                ),
            )
            conn.execute(
                "INSERT INTO job_events(job_id,event_type,progress,message,created_at) VALUES(?,?,?,?,?)",
                (job_id, "completed" if completed else status, 1.0 if completed else None,
                 "扫描完成" if completed else "扫描已停止", utc_now()),
            )
            if completed:
                conn.execute(
                    """UPDATE collection_state SET baseline_status=?,last_full_calibration_at=?,gap_count=0,
                       quality=CASE WHEN observer_status='active' THEN 'good' ELSE 'periodic_only' END,
                       limitations_json='[]',updated_at=? WHERE root_id=(SELECT root_id FROM scan_runs WHERE id=?)""",
                    (status, utc_now(), utc_now(), scan_id),
                )
            else:
                conn.execute(
                    """UPDATE collection_state SET baseline_status=?,quality='degraded',updated_at=?
                       WHERE root_id=(SELECT root_id FROM scan_runs WHERE id=?)""",
                    (status, utc_now(), scan_id),
                )

    def get_scan(self, scan_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM scan_runs WHERE id=?", (scan_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这次扫描。", exit_code=3)
        return self._scan_dict(row)

    def list_scans(self, root_id: str | None = None, limit: int = 50) -> list[dict]:
        query = "SELECT * FROM scan_runs"
        params: list = []
        if root_id:
            query += " WHERE root_id=?"
            params.append(root_id)
        query += " ORDER BY started_at DESC LIMIT ?"
        params.append(min(limit, 200))
        with self.db.read() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._scan_dict(row) for row in rows]

    def latest_complete_scan(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute(
                """SELECT * FROM scan_runs WHERE root_id=? AND status IN ('completed','completed_with_errors')
                   ORDER BY completed_at DESC LIMIT 1""", (root_id,)
            ).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "这个位置还没有完成的扫描。", exit_code=7)
        return self._scan_dict(row)

    @staticmethod
    def _root_dict(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"], "path": row["path"], "normalized_path": row["normalized_path"],
            "logical_name": row["logical_name"],
            "platform": row["platform"], "volume_identity": row["volume_identity"],
            "enabled": bool(row["enabled"]), "created_at": row["created_at"], "updated_at": row["updated_at"],
            "removed_at": row["removed_at"], "root_identity": row["root_identity"],
            "root_device_id": row["root_device_id"], "root_mtime_ns": row["root_mtime_ns"],
        }

    @staticmethod
    def _scan_dict(row: sqlite3.Row) -> dict:
        result = dict(row)
        result["cancel_requested"] = bool(result["cancel_requested"])
        try:
            result["checkpoint"] = json.loads(result.get("checkpoint_json") or "{}")
        except json.JSONDecodeError:
            result["checkpoint"] = {}
        return result
