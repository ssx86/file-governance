from __future__ import annotations

import queue
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from file_governance.core.paths import normalize_root
from file_governance.core.volumes import capture_volumes, list_volumes
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import utc_now

if TYPE_CHECKING:
    from file_governance.app import AppContext


class MonitoringService:
    """默认登记并顺序扫描本机磁盘；只读取元数据，不读取文件正文。"""

    def __init__(self, ctx: AppContext, *, scan_interval_seconds: int = 6 * 3600,
                 capacity_interval_seconds: int = 300, loop_interval_seconds: int = 30):
        self.ctx = ctx
        self.scan_interval = timedelta(seconds=scan_interval_seconds)
        self.capacity_interval_seconds = capacity_interval_seconds
        self.loop_interval_seconds = loop_interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_capacity_at: datetime | None = None
        self._last_scan_at: str | None = None
        self._last_error: str | None = None
        self._monitored_volumes: list[str] = []
        self._observer = None
        self._event_queue: queue.Queue = queue.Queue(maxsize=10000)
        self._event_thread: threading.Thread | None = None

    def prepare(self) -> None:
        """在页面打开前登记磁盘，让用户不必先创建位置或填写名称。"""
        volumes = [item for item in list_volumes() if item.get("total_bytes") is not None]
        self._monitored_volumes = [str(item["mountpoint"]) for item in volumes]
        for volume in volumes:
            mountpoint = str(volume["mountpoint"])
            try:
                normalized = normalize_root(mountpoint)
                with self.ctx.db.read() as conn:
                    existing = conn.execute(
                        "SELECT id FROM scan_roots WHERE normalized_path=?", (str(normalized),)
                    ).fetchone()
                if not existing:
                    self.ctx.scans.add_root(
                        mountpoint, self.volume_name(mountpoint),
                        actor="automatic_monitor", entry_point="local_ui",
                    )
                root = next(item for item in self.ctx.scans.list_roots()
                            if item["normalized_path"] == str(normalized))
                self.ctx.collection.ensure_state(root["id"])
            except OSError:
                # 无盘光驱、瞬时消失的可移动盘等不应阻止其他磁盘工作。
                continue
        capture_volumes(self.ctx.db)
        self._last_capacity_at = datetime.now(timezone.utc)

    @staticmethod
    def volume_name(mountpoint: str) -> str:
        anchor = Path(mountpoint).anchor.rstrip("\\/")
        return f"{anchor} 整盘" if anchor else f"{mountpoint} 整盘"

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._start_observers()
            self._thread = threading.Thread(
                target=self._run, name="file-governance-volume-monitor", daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._observer:
            self._observer.stop()
            self._observer.join(timeout=2)
            self._observer = None
        if self._event_thread:
            try:
                self._event_queue.put_nowait(None)
            except queue.Full:
                pass
            self._event_thread.join(timeout=2)
            self._event_thread = None

    def status(self) -> dict:
        with self.ctx.db.read() as conn:
            active = conn.execute(
                "SELECT COUNT(*) FROM scan_runs WHERE status IN ('queued','running')"
            ).fetchone()[0]
        return {
            "enabled": True,
            "automatic_volume_discovery": True,
            "automatic_metadata_scan": True,
            "reads_file_content": False,
            "monitored_volumes": list(self._monitored_volumes),
            "active_scans": active,
            "last_scan_at": self._last_scan_at,
            "last_error": self._last_error,
            "scan_interval_seconds": int(self.scan_interval.total_seconds()),
            "capacity_interval_seconds": self.capacity_interval_seconds,
            "continuous_change_notifications": bool(self._observer),
            "collection_states": self.ctx.collection.list_states(),
        }

    def _start_observers(self) -> None:
        """优先使用系统文件通知；不可用时明确降级为定期完整检查。"""
        roots = self.ctx.scans.list_roots(include_disabled=False)
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except ImportError:
            for root in roots:
                self.ctx.collection.set_observer(root["id"], active=False)
            return

        monitor = self

        class Handler(FileSystemEventHandler):
            def __init__(self, root_id: str, root_path: str):
                self.root_id = root_id
                self.root_path = Path(root_path)

            def on_any_event(self, event):
                if event.event_type not in {"created", "modified", "deleted", "moved"}:
                    return
                paths = [(event.src_path, event.event_type)]
                if event.event_type == "moved" and getattr(event, "dest_path", None):
                    paths.append((event.dest_path, "created"))
                for raw_path, event_type in paths:
                    try:
                        relative = Path(raw_path).resolve().relative_to(self.root_path.resolve())
                    except (OSError, ValueError):
                        continue
                    size = None
                    if event_type != "deleted" and not event.is_directory:
                        try:
                            size = Path(raw_path).stat().st_size
                        except OSError:
                            pass
                    monitor._enqueue_event(self.root_id, {
                        "relative_path": relative.as_posix() or ".",
                        "event_type": event_type,
                        "is_directory": event.is_directory,
                        "size_bytes": size,
                    })

        observer = None
        try:
            observer = Observer()
            for root in roots:
                observer.schedule(Handler(root["id"], root["path"]), root["path"], recursive=True)
                self.ctx.collection.set_observer(root["id"], active=True)
            observer.start()
            self._observer = observer
            self._event_thread = threading.Thread(
                target=self._drain_events, name="file-governance-change-events", daemon=True,
            )
            self._event_thread.start()
        except Exception as exc:
            if observer:
                observer.stop()
            for root in roots:
                self.ctx.collection.set_observer(root["id"], active=False, limitation=str(exc))

    def _enqueue_event(self, root_id: str, event: dict) -> None:
        try:
            self._event_queue.put_nowait((root_id, event))
        except queue.Full:
            self.ctx.collection.record_gap(
                root_id, "变化记录过多，部分活动可能遗漏；下次完整检查会补齐空间数据。",
            )

    def _drain_events(self) -> None:
        while not self._stop.is_set():
            try:
                item = self._event_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                return
            batch = [item]
            while len(batch) < 500:
                try:
                    following = self._event_queue.get_nowait()
                except queue.Empty:
                    break
                if following is None:
                    break
                batch.append(following)
            grouped: dict[str, list[dict]] = {}
            for root_id, event in batch:
                grouped.setdefault(root_id, []).append(event)
            for root_id, events in grouped.items():
                try:
                    self.ctx.collection.record_events(root_id, events)
                except Exception as exc:
                    self._last_error = str(exc)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                now = datetime.now(timezone.utc)
                if (self._last_capacity_at is None or
                        (now - self._last_capacity_at).total_seconds() >= self.capacity_interval_seconds):
                    self.prepare()
                self._scan_due_volumes()
            except Exception as exc:  # 监控线程不能把意外错误隐藏成“一切正常”。
                self._last_error = str(exc)
            self._stop.wait(self.loop_interval_seconds)

    def _scan_due_volumes(self) -> None:
        monitored = {str(Path(item).anchor) for item in self._monitored_volumes}
        for root in self.ctx.scans.list_roots(include_disabled=False):
            if str(Path(root["path"]).anchor) not in monitored:
                continue
            if not self._scan_due(root["id"]):
                continue
            if self._stop.is_set():
                return
            try:
                result = self.ctx.scans.start_scan(
                    root["id"], actor="automatic_monitor", entry_point="local_ui",
                )
                self._last_scan_at = result.get("completed_at") or utc_now()
                self._last_error = None
            except AppError as exc:
                if exc.code == ErrorCode.JOB_ACTIVE:
                    continue
                self._last_error = exc.message
            except OSError as exc:
                self._last_error = str(exc)

    def _scan_due(self, root_id: str) -> bool:
        with self.ctx.db.read() as conn:
            active = conn.execute(
                "SELECT 1 FROM scan_runs WHERE root_id=? AND status IN ('queued','running')", (root_id,)
            ).fetchone()
            if active:
                return False
            latest = conn.execute(
                """SELECT completed_at FROM scan_runs WHERE root_id=?
                   AND status IN ('completed','completed_with_errors')
                   ORDER BY completed_at DESC LIMIT 1""", (root_id,),
            ).fetchone()
        if not latest or not latest["completed_at"]:
            return True
        completed = datetime.fromisoformat(str(latest["completed_at"]).replace("Z", "+00:00"))
        if completed.tzinfo is None:
            completed = completed.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - completed >= self.scan_interval
