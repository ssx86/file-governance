from __future__ import annotations

import errno
import json
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from file_governance.config import AppConfig
from file_governance.data.db import Database
from file_governance.errors import AppError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def fixture_database(tmp_path: Path, version: int) -> Database:
    config = AppConfig.resolve(tmp_path / f"migration-{version}")
    config.ensure_directories()
    shutil.copy2(FIXTURES / f"schema-v{version}.db", config.database_path)
    return Database(config)


def scalar(database: Database, sql: str, params=()):
    with database.read() as conn:
        return conn.execute(sql, params).fetchone()[0]


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5])
def test_every_real_schema_fixture_upgrades_without_losing_sentinel(tmp_path, version):
    database = fixture_database(tmp_path, version)
    database.initialize()
    assert scalar(database, "PRAGMA integrity_check") == "ok"
    assert scalar(database, "PRAGMA user_version") == database.latest_version
    assert scalar(database, "SELECT value FROM app_meta WHERE key='fixture_sentinel'") == f"schema-v{version}"
    assert scalar(database, "SELECT COUNT(*) FROM schema_migrations") == database.latest_version
    backups = list(database.config.backup_dir.glob("*.db"))
    if version < database.latest_version:
        assert len(backups) == 1
        check = sqlite3.connect(f"file:{backups[0].as_posix()}?mode=ro", uri=True)
        try:
            assert check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert check.execute("PRAGMA user_version").fetchone()[0] == version
            assert check.execute("SELECT value FROM app_meta WHERE key='fixture_sentinel'").fetchone()[0] == f"schema-v{version}"
        finally:
            check.close()
    else:
        assert backups == []


def test_two_real_processes_migrate_only_once_and_keep_all_committed_writes(tmp_path):
    database = fixture_database(tmp_path, 1)
    code = """
import json,sys
from file_governance.config import AppConfig
from file_governance.data.db import Database
db=Database(AppConfig.resolve(sys.argv[1]))
db.initialize()
with db.write() as conn:
    conn.execute('INSERT INTO app_meta(key,value) VALUES(?,?)',(sys.argv[2],sys.argv[2]))
print(json.dumps({'version':db.latest_version}))
"""
    processes = [subprocess.Popen(
        [sys.executable, "-c", code, str(database.config.data_dir), f"process-{index}"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    ) for index in range(2)]
    outcomes = []
    for process in processes:
        stdout, stderr = process.communicate(timeout=60)
        assert process.returncode == 0, stderr
        outcomes.append(json.loads(stdout.strip().splitlines()[-1]))
    assert outcomes == [{"version": database.latest_version}] * 2
    assert scalar(database, "PRAGMA integrity_check") == "ok"
    assert scalar(database, "SELECT COUNT(*) FROM schema_migrations") == database.latest_version
    assert scalar(database, "SELECT COUNT(*) FROM app_meta WHERE key LIKE 'process-%'") == 2
    assert scalar(database, "SELECT value FROM app_meta WHERE key='fixture_sentinel'") == "schema-v1"


def test_product_write_waits_for_migration_gate(tmp_path):
    database = fixture_database(tmp_path, 5)
    database.initialize()
    code = """
import sys
from file_governance.config import AppConfig
from file_governance.data.db import Database
db=Database(AppConfig.resolve(sys.argv[1]))
with db.write() as conn:
    conn.execute("INSERT INTO app_meta(key,value) VALUES('waiting_write','committed')")
"""
    database.gate.acquire()
    process = subprocess.Popen([sys.executable, "-c", code, str(database.config.data_dir)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        time.sleep(0.4)
        assert process.poll() is None, "写入不应绕过迁移门控提前完成"
    finally:
        database.gate.release()
    stdout, stderr = process.communicate(timeout=30)
    assert process.returncode == 0, f"{stdout}\n{stderr}"
    assert scalar(database, "SELECT value FROM app_meta WHERE key='waiting_write'") == "committed"


def test_failed_migration_allows_later_old_version_write_and_never_restores_old_backup(tmp_path, monkeypatch):
    database = fixture_database(tmp_path, 1)
    original_migrations = database.migrations
    original_latest = database.latest_version
    broken = tmp_path / f"{original_latest + 1:04d}_broken.sql"
    broken.write_text("ALTER TABLE table_that_does_not_exist ADD COLUMN broken TEXT;", encoding="utf-8")
    monkeypatch.setattr(database, "migrations", [*original_migrations, broken])
    monkeypatch.setattr(database, "latest_version", original_latest + 1)
    with pytest.raises(sqlite3.OperationalError):
        database.initialize()
    assert scalar(database, "PRAGMA user_version") == 1
    code = """
import sys
from file_governance.config import AppConfig
from file_governance.data.db import Database
db=Database(AppConfig.resolve(sys.argv[1]))
with db.write(expected_version=1) as conn:
    conn.execute('INSERT INTO app_meta(key,value) VALUES(?,?)',(sys.argv[2],'newer-than-backup'))
"""
    processes = [subprocess.Popen([sys.executable, "-c", code, str(database.config.data_dir), f"after-failed-{index}"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
                 for index in range(2)]
    for process in processes:
        stdout, stderr = process.communicate(timeout=30)
        assert process.returncode == 0, f"{stdout}\n{stderr}"
    monkeypatch.setattr(database, "migrations", original_migrations)
    monkeypatch.setattr(database, "latest_version", original_latest)
    database.initialize()
    assert scalar(database, "SELECT COUNT(*) FROM app_meta WHERE key LIKE 'after-failed-%'") == 2
    assert scalar(database, "SELECT value FROM app_meta WHERE key='after-failed-0'") == "newer-than-backup"
    assert scalar(database, "SELECT value FROM app_meta WHERE key='fixture_sentinel'") == "schema-v1"


def test_corrupt_backup_stops_before_any_migration(tmp_path, monkeypatch):
    database = fixture_database(tmp_path, 1)

    def write_corrupt(conn, target):
        target.write_bytes(b"not-a-sqlite-database")

    monkeypatch.setattr(Database, "_write_backup", staticmethod(write_corrupt))
    with pytest.raises(AppError, match="备份"):
        database.initialize()
    assert scalar(database, "PRAGMA user_version") == 1
    assert scalar(database, "SELECT COUNT(*) FROM schema_migrations") == 1
    assert scalar(database, "SELECT value FROM app_meta WHERE key='fixture_sentinel'") == "schema-v1"


def test_disk_full_during_backup_stops_before_any_migration(tmp_path, monkeypatch):
    database = fixture_database(tmp_path, 1)

    def disk_full(conn, target):
        raise OSError(errno.ENOSPC, "注入：备份磁盘空间不足")

    monkeypatch.setattr(Database, "_write_backup", staticmethod(disk_full))
    with pytest.raises(AppError, match="备份失败"):
        database.initialize()
    assert scalar(database, "PRAGMA user_version") == 1
    assert scalar(database, "SELECT COUNT(*) FROM schema_migrations") == 1


def test_post_commit_verification_failure_preserves_live_and_later_writes(tmp_path, monkeypatch):
    database = fixture_database(tmp_path, 1)
    original_verify = database._verify_live
    calls = 0

    def fail_once():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise AppError("INTERNAL_ERROR", "注入：提交后校验失败")
        original_verify()

    monkeypatch.setattr(database, "_verify_live", fail_once)
    with pytest.raises(AppError, match="提交后校验失败"):
        database.initialize()
    assert scalar(database, "PRAGMA user_version") == database.latest_version
    with database.write() as conn:
        conn.execute("INSERT INTO app_meta(key,value) VALUES('after_verification_failure','must-survive')")
    database.initialize()
    assert scalar(database, "SELECT value FROM app_meta WHERE key='after_verification_failure'") == "must-survive"
    assert scalar(database, "SELECT value FROM app_meta WHERE key='fixture_sentinel'") == "schema-v1"


def test_downgrade_and_old_process_write_are_rejected_without_changing_data(tmp_path):
    database = fixture_database(tmp_path, 5)
    database.initialize()
    with pytest.raises(AppError) as old_write:
        with database.write(expected_version=1) as conn:
            conn.execute("INSERT INTO app_meta(key,value) VALUES('old_process','forbidden')")
    assert old_write.value.code == "DB_VERSION_CHANGED"
    assert scalar(database, "SELECT COUNT(*) FROM app_meta WHERE key='old_process'") == 0

    conn = database.connect()
    conn.execute(f"PRAGMA user_version={database.latest_version + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(AppError) as downgrade:
        database.initialize()
    assert downgrade.value.code == "DB_DOWNGRADE_UNSUPPORTED"
    assert scalar(database, "PRAGMA user_version") == database.latest_version + 1
    assert scalar(database, "SELECT value FROM app_meta WHERE key='fixture_sentinel'") == "schema-v5"


def test_old_process_write_waits_during_migration_then_cannot_write_new_schema(tmp_path, monkeypatch):
    database = fixture_database(tmp_path, 1)
    original_apply = database._apply_migrations
    child = None
    code = """
import json,sys
from file_governance.config import AppConfig
from file_governance.data.db import Database
from file_governance.errors import AppError
db=Database(AppConfig.resolve(sys.argv[1]))
try:
    with db.write(expected_version=1) as conn:
        conn.execute("INSERT INTO app_meta(key,value) VALUES('too_old','forbidden')")
    print(json.dumps({'written':True}))
except AppError as exc:
    print(json.dumps({'written':False,'code':str(exc.code)}))
"""

    def apply_with_waiting_old_process(conn, paths, backup):
        nonlocal child
        child = subprocess.Popen([sys.executable, "-c", code, str(database.config.data_dir)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        time.sleep(0.3)
        assert child.poll() is None, "旧进程在迁移持锁期间不应完成写入"
        return original_apply(conn, paths, backup)

    monkeypatch.setattr(database, "_apply_migrations", apply_with_waiting_old_process)
    database.initialize()
    assert child is not None
    stdout, stderr = child.communicate(timeout=30)
    assert child.returncode == 0, stderr
    assert json.loads(stdout.strip().splitlines()[-1]) == {"written": False, "code": "DB_VERSION_CHANGED"}
    assert scalar(database, "SELECT COUNT(*) FROM app_meta WHERE key='too_old'") == 0
    assert scalar(database, "SELECT value FROM app_meta WHERE key='fixture_sentinel'") == "schema-v1"
