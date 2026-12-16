from __future__ import annotations

import os
import subprocess

import pytest

from file_governance.errors import AppError
from file_governance.services.scan_service import ScanService


@pytest.mark.skipif(os.name != "nt", reason="Windows 目录联接专项验收")
def test_junction_and_loop_are_recorded_without_following_or_escaping(db, tmp_path):
    root_path = tmp_path / "scan-root"
    outside_path = tmp_path / "outside"
    root_path.mkdir()
    outside_path.mkdir()
    (outside_path / "must-not-be-scanned.txt").write_text("outside", encoding="utf-8")
    (root_path / "ordinary.txt").write_text("ordinary", encoding="utf-8")
    escape = root_path / "escape"
    loop = root_path / "loop"
    for link, target in ((escape, outside_path), (loop, root_path)):
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True, text=True, timeout=15,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    with pytest.raises(AppError) as failure:
        ScanService(db).add_root(str(escape), "链接位置")
    assert failure.value.code == "PATH_ESCAPE"

    root = ScanService(db).add_root(str(root_path), "真实位置")
    scanned = ScanService(db).start_scan(root["id"])
    assert scanned["status"] == "completed"
    with db.read() as conn:
        rows = conn.execute(
            "SELECT relative_path,kind FROM file_entries WHERE scan_id=?", (scanned["id"],),
        ).fetchall()
    entries = {row["relative_path"]: row["kind"] for row in rows}
    assert entries["ordinary.txt"] == "file"
    assert entries["escape"] in {"symlink", "reparse_point"}
    assert entries["loop"] in {"symlink", "reparse_point"}
    assert "escape/must-not-be-scanned.txt" not in entries
    assert "loop/ordinary.txt" not in entries
    assert not any("loop/loop" in path for path in entries)
    assert (outside_path / "must-not-be-scanned.txt").read_text(encoding="utf-8") == "outside"
