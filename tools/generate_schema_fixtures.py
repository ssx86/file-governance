"""重新生成每个历史结构版本的真实 SQLite 测试夹具。"""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "src" / "file_governance" / "data" / "migrations_sql"
OUTPUT = ROOT / "tests" / "fixtures"


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    migrations = sorted(MIGRATIONS.glob("*.sql"))
    for fixture_version in range(1, len(migrations) + 1):
        target = OUTPUT / f"schema-v{fixture_version}.db"
        target.unlink(missing_ok=True)
        conn = sqlite3.connect(target)
        try:
            for migration in migrations:
                version = int(migration.name.split("_", 1)[0])
                if version > fixture_version:
                    break
                sql = migration.read_text(encoding="utf-8")
                conn.executescript(sql)
                conn.execute(f"PRAGMA user_version={version}")
                conn.execute(
                    "INSERT INTO schema_migrations(version,checksum,applied_at,backup_path) VALUES(?,?,?,NULL)",
                    (version, hashlib.sha256(sql.encode("utf-8")).hexdigest(),
                     datetime.now(timezone.utc).isoformat()),
                )
            conn.execute("INSERT INTO app_meta(key,value) VALUES('fixture_sentinel',?)",
                         (f"schema-v{fixture_version}",))
            conn.commit()
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            conn.close()
        print(target)


if __name__ == "__main__":
    main()
