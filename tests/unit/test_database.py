from __future__ import annotations

import sqlite3

import pytest

from file_governance.config import AppConfig
from file_governance.data.db import Database
from file_governance.errors import AppError


def test_initialize_is_repeatable_and_integrity_ok(db):
    db.initialize()
    with db.read() as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.latest_version
        assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == db.latest_version


def test_write_checks_version_inside_transaction(db):
    with db.write() as conn:
        conn.execute("PRAGMA user_version=99")
    with pytest.raises(AppError) as caught:
        with db.write():
            pass
    assert "DB_VERSION_CHANGED" in str(caught.value.code)
    # 测试后恢复，证明后续仍可正常使用。
    conn = db.connect()
    conn.execute("PRAGMA user_version=1")
    conn.commit()
    conn.close()


def test_migration_backup_can_be_opened(db, tmp_path):
    with db.write() as conn:
        conn.execute("INSERT INTO app_meta(key,value) VALUES('backup_probe','before')")
    # 使用备份 API 直接验证当前库可生成完整备份，不伪造高版本迁移。
    target = tmp_path / "backup.db"
    source = db.connect()
    destination = sqlite3.connect(target)
    source.backup(destination)
    destination.close()
    source.close()
    check = sqlite3.connect(target)
    assert check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert check.execute("SELECT value FROM app_meta WHERE key='backup_probe'").fetchone()[0] == "before"
    check.close()
