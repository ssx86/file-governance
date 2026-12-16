from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Iterable

from file_governance.core.paths import normalize_root
from file_governance.core.volumes import capture_volumes, list_volumes
from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import utc_now
from file_governance.services.scan_service import ScanService


class CollectionService:
    """自动发现磁盘、管理持久扫描任务，并保存元数据变化事件。"""

    def __init__(self, db: Database, scans: ScanService):
        self.db = db
        self.scans = scans
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    @staticmethod
    def volume_name(mountpoint: str) -> str:
        anchor = Path(mountpoint).anchor.rstrip("\\/")
        return f"{anchor} 整盘" if anchor else f"{mountpoint} 整盘"

    def discover(self) -> list[dict]:
        """登记所有可读磁盘，不要求用户添加位置或填写名称。"""
        volumes = [item for item in list_volumes() if item.get("total_bytes") is not None]
        registered = []
        for volume in volumes:
            mountpoint = str(volume["mountpoint"])
            try:
                root = self.scans.add_root(
                    mountpoint, self.volume_name(mountpoint),
                    actor="automatic_monitor", entry_point="local_service",
                )
            except OSError:
                continue
            now = utc_now()
            with self.db.write() as conn:
                existing = conn.execute(
                    "SELECT * FROM collection_state WHERE root_id=?", (root["id"],)
                ).fetchone()
                if existing:
                    limitations = json.loads(existing["limitations_json"])
                    notice = "软件关闭期间的变化会在下次完整检查中补齐。"
                    if notice not in limitations:
                        limitations.append(notice)
                    conn.execute(
                        """UPDATE collection_state SET gap_count=gap_count+1,limitations_json=?,updated_at=?
                           WHERE root_id=?""",
                        (json.dumps(limitations, ensure_ascii=False), now, root["id"]),
                    )
                else:
                    conn.execute(
                        """INSERT INTO collection_state
                           (root_id,baseline_status,observation_mode,observer_status,quality,limitations_json,updated_at)
                           VALUES(?,'not_started','periodic_scan','not_started','insufficient',?,?)""",
                        (root["id"], json.dumps(["首次完整检查尚未完成。"], ensure_ascii=False), now),
                    )
            registered.append(root)
        capture_volumes(self.db)
        return registered

    def ensure_state(self, root_id: str) -> None:
        with self.db.write() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO collection_state
                   (root_id,baseline_status,observation_mode,observer_status,quality,limitations_json,updated_at)
                   VALUES(?,'not_started','periodic_scan','not_started','insufficient','[]',?)""",
                (root_id, utc_now()),
            )

    def start(self, root_id: str | None = None) -> dict:
        """启动后台完整检查并立即返回持久任务编号。"""
        roots = ([self.scans.get_root(root_id)] if root_id else self.discover())
        if not roots:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到可以检查的磁盘。", exit_code=3)
        started = []
        for root in roots:
            if not root["enabled"]:
                continue
            self.ensure_state(root["id"])
            try:
                prepared = self.scans.prepare_scan(
                    root["id"], actor="agent" if root_id else "automatic_monitor",
                    entry_point="mcp" if root_id else "local_service",
                )
            except AppError as exc:
                if exc.code == ErrorCode.JOB_ACTIVE:
                    started.append({"root_id": root["id"], "status": "already_running", "message": exc.message})
                    continue
                raise
            thread = threading.Thread(
                target=self._run_scan,
                args=(prepared["scan_id"], prepared["job_id"], root["id"]),
                name=f"file-governance-scan-{root['id'][-8:]}", daemon=True,
            )
            with self._lock:
                self._threads[prepared["job_id"]] = thread
            thread.start()
            started.append({**prepared, "root_id": root["id"], "path": root["path"]})
        return {
            "jobs": started,
            "message": "检查已在后台进行，可以稍后使用任务编号查看进度。",
            "reads_file_content": False,
        }

    def _run_scan(self, scan_id: str, job_id: str, root_id: str) -> None:
        try:
            self.scans.run_prepared_scan(scan_id, job_id, root_id)
        finally:
            with self._lock:
                self._threads.pop(job_id, None)

    def list_states(self) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute(
                """SELECT r.id AS root_id,r.path,r.logical_name,r.enabled,
                          s.baseline_status,s.observation_mode,s.observer_status,s.last_event_at,
                          s.last_full_calibration_at,s.gap_count,s.quality,s.limitations_json,s.updated_at
                   FROM scan_roots AS r LEFT JOIN collection_state AS s ON s.root_id=r.id
                   WHERE r.removed_at IS NULL ORDER BY r.path"""
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["enabled"] = bool(item["enabled"])
            item["limitations"] = json.loads(item.pop("limitations_json") or "[]")
            item["observation_mode"] = item["observation_mode"] or "periodic_scan"
            item["quality"] = item["quality"] or "insufficient"
            result.append(item)
        return result

    def set_observer(self, root_id: str, *, active: bool, limitation: str | None = None) -> None:
        self.ensure_state(root_id)
        limitations = [] if active else [limitation or "当前平台不支持持续变化通知，将使用定期完整检查。"]
        with self.db.write() as conn:
            conn.execute(
                """UPDATE collection_state SET observation_mode=?,observer_status=?,quality=?,
                   limitations_json=?,updated_at=? WHERE root_id=?""",
                (
                    "filesystem_notifications_and_scans" if active else "periodic_scan",
                    "active" if active else "unavailable", "good" if active else "periodic_only",
                    json.dumps(limitations, ensure_ascii=False), utc_now(), root_id,
                ),
            )

    def record_events(self, root_id: str, events: Iterable[dict]) -> int:
        rows = []
        for event in events:
            relative = str(event.get("relative_path") or ".").replace("\\", "/").strip("/") or "."
            if len(relative) > 32000:
                continue
            event_type = str(event.get("event_type") or "modified")
            if event_type not in {"created", "modified", "deleted", "moved"}:
                event_type = "modified"
            rows.append((
                root_id, relative, event_type, int(bool(event.get("is_directory"))),
                event.get("size_bytes") if isinstance(event.get("size_bytes"), int) else None,
                str(event.get("source") or "filesystem_notification"),
                str(event.get("observed_at") or utc_now()),
                json.dumps(event.get("details") or {}, ensure_ascii=False),
            ))
        if not rows:
            return 0
        now = utc_now()
        with self.db.write() as conn:
            conn.executemany(
                """INSERT INTO change_events
                   (root_id,relative_path,event_type,is_directory,size_bytes,source,observed_at,details_json)
                   VALUES(?,?,?,?,?,?,?,?)""", rows,
            )
            conn.execute(
                """UPDATE collection_state SET last_event_at=?,updated_at=? WHERE root_id=?""",
                (now, now, root_id),
            )
        return len(rows)

    def record_gap(self, root_id: str, limitation: str) -> None:
        self.ensure_state(root_id)
        with self.db.write() as conn:
            row = conn.execute(
                "SELECT limitations_json FROM collection_state WHERE root_id=?", (root_id,)
            ).fetchone()
            limitations = json.loads(row[0]) if row else []
            if limitation not in limitations:
                limitations.append(limitation)
            conn.execute(
                """UPDATE collection_state SET gap_count=gap_count+1,quality='degraded',
                   limitations_json=?,updated_at=? WHERE root_id=?""",
                (json.dumps(limitations, ensure_ascii=False), utc_now(), root_id),
            )

    def recent_changes(self, root_id: str, relative_path: str | None = None, *, limit: int = 100) -> dict:
        limit = max(1, min(int(limit), 500))
        where = ["root_id=?"]
        params: list = [root_id]
        if relative_path and relative_path != ".":
            prefix = relative_path.rstrip("/")
            where.append("(relative_path=? OR relative_path LIKE ?)")
            params.extend([prefix, prefix + "/%"])
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT * FROM change_events WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
            summary = conn.execute(
                f"""SELECT event_type,COUNT(*) AS count FROM change_events
                    WHERE {' AND '.join(where)} GROUP BY event_type""", params,
            ).fetchall()
        return {
            "root_id": root_id,
            "relative_path": relative_path,
            "items": [{**dict(row), "is_directory": bool(row["is_directory"]),
                       "details": json.loads(row["details_json"])} for row in rows],
            "activity_by_type": {row["event_type"]: row["count"] for row in summary},
            "warning": "变化记录表示文件活动，不等同于净增长；空间变化以两次完整检查的比较为准。",
        }
