from __future__ import annotations

import shutil

from file_governance.services.scan_service import ScanService


def checkpoints(db, scan_id: str):
    with db.read() as conn:
        rows = conn.execute(
            """SELECT relative_path,directory_fingerprint,change_cursor,invalidated_reason
               FROM scan_checkpoints WHERE scan_id=?""", (scan_id,),
        ).fetchall()
    return {row["relative_path"]: dict(row) for row in rows}


def fixture(root):
    (root / "stable").mkdir(parents=True)
    (root / "stable" / "a.txt").write_text("stable", encoding="utf-8")
    (root / "changed" / "nested").mkdir(parents=True)
    (root / "changed" / "nested" / "b.txt").write_text("before", encoding="utf-8")


def test_unchanged_scan_reuses_verified_checkpoints(db, tmp_path):
    root = tmp_path / "fixture"
    fixture(root)
    scans = ScanService(db)
    root_info = scans.add_root(str(root))
    first = scans.start_scan(root_info["id"])
    second = scans.start_scan(root_info["id"])

    assert second["checkpoint"]["resume_from_scan_id"] == first["id"]
    assert second["checkpoint"]["reused_directories"] == 4
    assert second["checkpoint"]["invalidated_directories"] == 0
    assert second["file_count"] == first["file_count"]
    assert second["logical_bytes"] == first["logical_bytes"]
    points = checkpoints(db, second["id"])
    assert set(points) == {".", "stable", "changed", "changed/nested"}
    assert points["."]["change_cursor"] == first["id"]
    assert points["stable"]["change_cursor"] == first["id"]
    assert points["changed/nested"]["change_cursor"] == first["id"]


def test_nested_changes_invalidate_directory_and_all_ancestors(db, tmp_path):
    root = tmp_path / "fixture"
    fixture(root)
    scans = ScanService(db)
    root_info = scans.add_root(str(root))
    scans.start_scan(root_info["id"])
    baseline = scans.start_scan(root_info["id"])
    (root / "changed" / "nested" / "b.txt").write_text("after-and-larger", encoding="utf-8")
    changed = scans.start_scan(root_info["id"])
    points = checkpoints(db, changed["id"])

    for relative in (".", "changed", "changed/nested"):
        assert points[relative]["change_cursor"] is None
        assert points[relative]["invalidated_reason"] == "目录或其中内容已经变化"
    assert points["stable"]["change_cursor"] == baseline["id"]
    assert changed["logical_bytes"] > baseline["logical_bytes"]

    (root / "changed" / "nested" / "b.txt").unlink()
    deleted = scans.start_scan(root_info["id"])
    assert checkpoints(db, deleted["id"])["."]["change_cursor"] is None

    (root / "stable" / "a.txt").rename(root / "stable" / "renamed.txt")
    renamed = scans.start_scan(root_info["id"])
    renamed_points = checkpoints(db, renamed["id"])
    assert renamed_points["stable"]["change_cursor"] is None
    assert renamed_points["."]["change_cursor"] is None


def test_configuration_or_root_identity_change_forces_full_scan(db, tmp_path):
    root = tmp_path / "fixture"
    fixture(root)
    scans = ScanService(db)
    root_info = scans.add_root(str(root))
    scans.start_scan(root_info["id"])
    scans.add_exclusion(root_info["id"], "stable", "测试配置变化")
    changed_config = scans.start_scan(root_info["id"])
    assert changed_config["checkpoint"]["resume_from_scan_id"] is None
    assert changed_config["checkpoint"]["reused_directories"] == 0

    shutil.rmtree(root)
    root.mkdir()
    (root / "new.txt").write_text("new-root", encoding="utf-8")
    replaced = scans.start_scan(root_info["id"])
    assert replaced["checkpoint"]["resume_from_scan_id"] is None
    assert replaced["file_count"] == 1


def test_cancelled_scan_only_reuses_completed_directory_checkpoints(db, tmp_path, monkeypatch):
    root = tmp_path / "fixture"
    (root / "leaf").mkdir(parents=True)
    scans = ScanService(db)
    root_info = scans.add_root(str(root))
    original_close = scans._close_directory

    def cancel_after_leaf(scan_id, root_id, relative, depth, resume_from):
        original_close(scan_id, root_id, relative, depth, resume_from)
        if relative == "leaf":
            scans.cancel_scan(scan_id)

    monkeypatch.setattr(scans, "_close_directory", cancel_after_leaf)
    cancelled = scans.start_scan(root_info["id"])
    assert cancelled["status"] == "cancelled_safe"
    cancelled_points = checkpoints(db, cancelled["id"])
    assert set(cancelled_points) == {"leaf"}

    monkeypatch.setattr(scans, "_close_directory", original_close)
    resumed = scans.start_scan(root_info["id"])
    assert resumed["status"] == "completed"
    assert resumed["checkpoint"]["resume_from_scan_id"] == cancelled["id"]
    resumed_points = checkpoints(db, resumed["id"])
    assert resumed_points["leaf"]["change_cursor"] == cancelled["id"]
    assert resumed_points["leaf"]["invalidated_reason"] is None
    assert resumed_points["."]["change_cursor"] is None
    assert resumed_points["."]["invalidated_reason"] == "上次扫描没有这个目录的完整检查点"
