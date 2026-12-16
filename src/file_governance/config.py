from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_path


APP_NAME = "File Governance"
ENV_DATA_DIR = "FILE_GOVERNANCE_DATA_DIR"


@dataclass(frozen=True)
class AppConfig:
    data_dir: Path
    database_path: Path
    backup_dir: Path
    export_dir: Path
    lock_dir: Path

    @classmethod
    def resolve(cls, data_dir: str | Path | None = None) -> "AppConfig":
        selected = data_dir or os.environ.get(ENV_DATA_DIR)
        base = Path(selected).expanduser() if selected else user_data_path(APP_NAME, APP_NAME)
        base = base.resolve()
        return cls(
            data_dir=base,
            database_path=base / "governance.db",
            backup_dir=base / "backups",
            export_dir=base / "exports",
            lock_dir=base / "locks",
        )

    def ensure_directories(self) -> None:
        for path in (self.data_dir, self.backup_dir, self.export_dir, self.lock_dir):
            path.mkdir(parents=True, exist_ok=True)
