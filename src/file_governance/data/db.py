from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from filelock import FileLock

from file_governance.config import AppConfig
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now


class Database:
    """SQLite 数据层。所有写事务均经过迁移门控并在事务内核验版本。"""

    def __init__(self, config: AppConfig):
        self.config = config
        config.ensure_directories()
        self.migration_dir = Path(__file__).with_name("migrations_sql")
        self.migrations = sorted(self.migration_dir.glob("*.sql"))
        if not self.migrations:
            raise RuntimeError("缺少数据库迁移文件")
        self.latest_version = int(self.migrations[-1].name.split("_", 1)[0])
        self.gate = FileLock(str(config.lock_dir / "migration.gate"))

    def connect(self, *, readonly: bool = False) -> sqlite3.Connection:
        if readonly and self.config.database_path.exists():
            conn = sqlite3.connect(
                f"file:{self.config.database_path.as_posix()}?mode=ro", uri=True, timeout=30
            )
        else:
            conn = sqlite3.connect(self.config.database_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        if not readonly:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
        return conn

    def initialize(self) -> None:
        # filelock 的共享获取采用保守独占实现：牺牲少量写并发，确保备份与迁移排除写入。
        with self.gate:
            exists = self.config.database_path.exists()
            conn: sqlite3.Connection | None = self.connect()
            try:
                current = int(conn.execute("PRAGMA user_version").fetchone()[0])
                if current > self.latest_version:
                    raise AppError(
                        ErrorCode.DB_DOWNGRADE_UNSUPPORTED,
                        "数据库由更新版本创建，请升级应用后再使用。",
                        exit_code=4,
                    )
                migrated = False
                if current < self.latest_version:
                    backup = self._create_verified_backup(conn, current) if exists else None
                    pending = [migration for migration in self.migrations
                               if int(migration.name.split("_", 1)[0]) > current]
                    self._apply_migrations(conn, pending, backup)
                    current = self.latest_version
                    migrated = True
                if migrated:
                    # 提交后必须重新打开 live 校验；失败只保留现场，绝不用旧备份自动覆盖。
                    conn.close()
                    conn = None
                    self._verify_live()
                    conn = self.connect()
                conn.execute(
                    "INSERT OR REPLACE INTO app_meta(key,value) VALUES('application_instance',?)",
                    (self._instance_id(conn),),
                )
                conn.commit()
            finally:
                if conn is not None:
                    conn.close()

    def _instance_id(self, conn: sqlite3.Connection) -> str:
        row = conn.execute("SELECT value FROM app_meta WHERE key='application_instance'").fetchone()
        return row[0] if row else new_id("instance")

    def _create_verified_backup(self, conn: sqlite3.Connection, current: int) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target = self.config.backup_dir / f"governance-v{current}-{timestamp}-{new_id('bak')[-8:]}.db"
        try:
            self._write_backup(conn, target)
            self._verify_backup(target, current)
        except (OSError, sqlite3.Error) as exc:
            raise AppError(ErrorCode.INTERNAL_ERROR, "数据库备份失败，未开始升级；现有数据未改动。") from exc
        return target

    @staticmethod
    def _write_backup(conn: sqlite3.Connection, target: Path) -> None:
        dest = sqlite3.connect(target)
        try:
            conn.backup(dest)
            dest.commit()
        finally:
            dest.close()

    @staticmethod
    def _verify_backup(target: Path, current: int) -> None:
        check = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True)
        try:
            result = check.execute("PRAGMA integrity_check").fetchone()[0]
            version = int(check.execute("PRAGMA user_version").fetchone()[0])
            tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required_missing = current > 0 and not {"app_meta", "scan_roots", "schema_migrations"}.issubset(tables)
            if result != "ok" or version != current or required_missing:
                raise AppError(ErrorCode.INTERNAL_ERROR, "数据库备份校验失败，未开始升级；现有数据未改动。")
        finally:
            check.close()

    def _verify_live(self) -> None:
        check = sqlite3.connect(f"file:{self.config.database_path.as_posix()}?mode=ro", uri=True)
        try:
            result = check.execute("PRAGMA integrity_check").fetchone()[0]
            version = int(check.execute("PRAGMA user_version").fetchone()[0])
            tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if (result != "ok" or version != self.latest_version
                    or not {"app_meta", "scan_roots", "schema_migrations"}.issubset(tables)):
                raise AppError(ErrorCode.INTERNAL_ERROR,
                               "升级后的数据校验失败，已保留现场和备份；不会自动覆盖数据。")
        finally:
            check.close()

    def _apply_migrations(self, conn: sqlite3.Connection, paths: list[Path], backup: Path | None) -> None:
        if not paths:
            return
        try:
            live_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            expected = int(paths[0].name.split("_", 1)[0]) - 1
            if live_version != expected:
                raise AppError(ErrorCode.CONFLICT, "数据库版本在升级期间发生变化。")
            # 同一轮所有迁移共用一个事务；任何语句失败都回到本轮升级前的版本。
            statements = ["BEGIN IMMEDIATE;"]
            for path in paths:
                version = int(path.name.split("_", 1)[0])
                sql = path.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
                backup_value = "NULL" if backup is None else "'" + str(backup).replace("'", "''") + "'"
                statements.extend([
                    sql,
                    f"PRAGMA user_version={version};",
                    f"INSERT INTO schema_migrations(version,checksum,applied_at,backup_path) "
                    f"VALUES({version},'{checksum}','{utc_now()}',{backup_value});",
                ])
            conn.executescript("\n".join(statements))
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect(readonly=True)
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write(self, *, expected_version: int | None = None) -> Iterator[sqlite3.Connection]:
        with self.gate:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                version = int(conn.execute("PRAGMA user_version").fetchone()[0])
                expected = expected_version or self.latest_version
                if version != expected:
                    raise AppError(
                        ErrorCode.DB_VERSION_CHANGED,
                        "数据版本已经变化，请重新打开应用后再继续。",
                        details={"expected": expected, "actual": version},
                        exit_code=4,
                    )
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def next_fencing_token(self, conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT value FROM app_meta WHERE key='fencing_sequence'").fetchone()
        value = int(row[0]) + 1 if row else 1
        conn.execute(
            "INSERT OR REPLACE INTO app_meta(key,value) VALUES('fencing_sequence',?)", (str(value),)
        )
        return value

    def audit(self, conn: sqlite3.Connection, *, actor: str, entry_point: str,
              object_type: str, object_id: str | None, action: str, result: str,
              details: str = "{}") -> str:
        event_id = new_id("audit")
        conn.execute(
            """INSERT INTO audit_events
               (id,actor,entry_point,object_type,object_id,action,result,details_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (event_id, actor, entry_point, object_type, object_id, action, result, details, utc_now()),
        )
        return event_id
