from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from file_governance.errors import AppError
from file_governance.services.cleanup_service import CleanupService, plan_digest
from file_governance.services.scan_service import ScanService


def prepared_root(db, tmp_path, *, links=False):
    root = tmp_path / "source"
    root.mkdir()
    (root / "a.bin").write_bytes(b"a" * 100)
    (root / "b.txt").write_bytes(b"b" * 40)
    (root / "folder").mkdir()
    (root / "folder" / "c.txt").write_bytes(b"c" * 20)
    if links:
        os.link(root / "a.bin", root / "a-link.bin")
    scans = ScanService(db)
    source = scans.add_root(str(root), "待整理文件")
    scans.start_scan(source["id"])
    target_path = tmp_path / "target"
    target_path.mkdir()
    target = scans.add_root(str(target_path), "接收位置")
    return scans, CleanupService(db), source, target, root, target_path


def move_item(target, relative="a.bin", destination="moved/a.bin"):
    return {
        "relative_path": relative,
        "action": "move",
        "destination_root_id": target["id"],
        "destination_path": destination,
    }


def test_move_and_permanent_delete_report_realistic_space(db, tmp_path):
    _, cleanup, source, target, root, _ = prepared_root(db, tmp_path)
    (target_path := tmp_path / "target" / "moved").mkdir()
    move = cleanup.create(source["id"], [move_item(target)], actor="agent", entry_point="mcp")
    assert move["estimated_bytes"] == 0
    assert "同盘移动" in move["space_explanation"]
    assert target_path.is_dir()
    assert (root / "a.bin").read_bytes() == b"a" * 100

    delete = cleanup.create(source["id"], [{"relative_path": "b.txt", "action": "delete_permanently"}],
                            actor="agent", entry_point="mcp")
    assert delete["estimated_bytes"] == 40
    assert delete["risk"] == "high"


def test_hardlinks_release_only_after_all_names_are_selected(db, tmp_path):
    _, cleanup, source, _, root, _ = prepared_root(db, tmp_path, links=True)
    one = cleanup.create(source["id"], [{"relative_path": "a.bin", "action": "delete_permanently"}],
                         actor="agent", entry_point="mcp")
    both = cleanup.create(source["id"], [
        {"relative_path": "a.bin", "action": "delete_permanently"},
        {"relative_path": "a-link.bin", "action": "delete_permanently"},
    ], actor="agent", entry_point="mcp")
    assert one["estimated_bytes"] == 0
    assert both["estimated_bytes"] == 100
    assert (root / "a-link.bin").stat().st_nlink == 2


def test_dry_run_does_not_change_files_and_reports_ready(db, tmp_path):
    _, cleanup, source, target, root, target_root = prepared_root(db, tmp_path)
    (target_root / "moved").mkdir()
    plan = cleanup.create(source["id"], [move_item(target)], actor="agent", entry_point="mcp")
    report = cleanup.dry_run(plan["id"], actor="local_ui_user", entry_point="local_ui")
    assert report["status"] == "ready"
    assert report["files_changed"] is False
    assert (root / "a.bin").read_bytes() == b"a" * 100
    assert not (target_root / "moved" / "a.bin").exists()
    assert cleanup.get(plan["id"])["latest_dry_run"]["id"] == report["id"]


@pytest.mark.parametrize("change,expected", [
    ("source", "SOURCE_CHANGED"),
    ("conflict", "DESTINATION_CONFLICT"),
    ("missing", "DESTINATION_MISSING"),
])
def test_dry_run_blocks_changed_sources_and_destinations(db, tmp_path, change, expected):
    _, cleanup, source, target, root, target_root = prepared_root(db, tmp_path)
    if change != "missing":
        (target_root / "moved").mkdir()
    plan = cleanup.create(source["id"], [move_item(target)], actor="agent", entry_point="mcp")
    if change == "source":
        (root / "a.bin").write_bytes(b"changed")
    elif change == "conflict":
        (target_root / "moved" / "a.bin").write_bytes(b"keep me")
    report = cleanup.dry_run(plan["id"], actor="agent", entry_point="mcp")
    assert report["status"] == "blocked"
    assert report["items"][0]["code"] == expected
    if change == "conflict":
        assert (target_root / "moved" / "a.bin").read_bytes() == b"keep me"


def test_dry_run_blocks_insufficient_space_without_touching_source(db, tmp_path, monkeypatch):
    _, cleanup, source, target, root, _ = prepared_root(db, tmp_path)
    (tmp_path / "target" / "moved").mkdir()
    plan = cleanup.create(source["id"], [move_item(target)], actor="agent", entry_point="mcp")
    monkeypatch.setattr("file_governance.services.cleanup_service.shutil.disk_usage",
                        lambda _: SimpleNamespace(free=1))
    report = cleanup.dry_run(plan["id"], actor="agent", entry_point="mcp")
    assert report["items"][0]["code"] == "INSUFFICIENT_SPACE"
    assert (root / "a.bin").exists()


@pytest.mark.parametrize("path", ["../outside", "/absolute", "folder\\file", "C:/file", "a//b", "."])
def test_plan_rejects_unsafe_relative_paths(path):
    from file_governance.services.cleanup_service import normalize_relative
    with pytest.raises(AppError):
        normalize_relative(path)


def test_plan_requires_a_complete_scan_and_rejects_duplicate_destinations(db, tmp_path):
    scans, cleanup, source, target, _, target_root = prepared_root(db, tmp_path)
    with pytest.raises(AppError, match="完整"):
        cleanup.create(target["id"], [{"relative_path": "none", "action": "delete_permanently"}],
                       actor="agent", entry_point="mcp")
    (target_root / "moved").mkdir()
    with pytest.raises(AppError, match="同一个目标"):
        cleanup.create(source["id"], [move_item(target, "a.bin", "moved/same"),
                                     move_item(target, "b.txt", "moved/same")],
                       actor="agent", entry_point="mcp")


def test_expired_plan_cannot_be_checked(db, tmp_path):
    _, cleanup, source, _, _, _ = prepared_root(db, tmp_path)
    plan = cleanup.create(source["id"], [{"relative_path": "a.bin", "action": "delete_permanently"}],
                          actor="agent", entry_point="mcp")
    plan["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    raw = json.dumps({key: value for key, value in plan.items() if key not in ("plan_hash", "latest_dry_run")},
                     ensure_ascii=False, separators=(",", ":"))
    with db.write() as conn:
        conn.execute("UPDATE cleanup_plans SET plan_json=?,plan_hash=?,expires_at=? WHERE id=?",
                     (raw, plan_digest(raw), plan["expires_at"], plan["id"]))
    with pytest.raises(AppError, match="过期"):
        cleanup.dry_run(plan["id"], actor="agent", entry_point="mcp")
