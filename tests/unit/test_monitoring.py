from __future__ import annotations

import builtins
import time

from file_governance.app import create_context
from file_governance.services import monitoring_service
from file_governance.services.monitoring_service import MonitoringService


def _volume(path, total=1000, free=400):
    return {
        "mountpoint": str(path), "device": str(path), "filesystem": "NTFS",
        "total_bytes": total, "used_bytes": total - free, "free_bytes": free,
        "used_ratio": (total - free) / total, "error": None,
    }


def test_prepare_discovers_all_available_volumes_without_custom_names(tmp_path, monkeypatch):
    first = tmp_path / "first-disk"
    second = tmp_path / "second-disk"
    first.mkdir()
    second.mkdir()
    volumes = [_volume(first), _volume(second)]
    monkeypatch.setattr(monitoring_service, "list_volumes", lambda: volumes)
    monkeypatch.setattr(monitoring_service, "capture_volumes", lambda db: volumes)
    ctx = create_context(tmp_path / "data")

    monitor = MonitoringService(ctx)
    monitor.prepare()

    roots = ctx.scans.list_roots()
    assert {root["path"] for root in roots} == {str(first), str(second)}
    assert all(root["logical_name"] for root in roots)
    assert monitor.status()["automatic_volume_discovery"] is True
    assert monitor.status()["reads_file_content"] is False


def test_prepare_respects_disabled_existing_volume_and_scans_automatically(tmp_path, monkeypatch):
    source = tmp_path / "disk"
    source.mkdir()
    (source / "metadata-only.txt").write_text("content is not needed for a scan", encoding="utf-8")
    volumes = [_volume(source)]
    monkeypatch.setattr(monitoring_service, "list_volumes", lambda: volumes)
    monkeypatch.setattr(monitoring_service, "capture_volumes", lambda db: volumes)
    ctx = create_context(tmp_path / "data")
    monitor = MonitoringService(ctx, capacity_interval_seconds=3600, loop_interval_seconds=1)
    monitor.prepare()
    root = ctx.scans.list_roots()[0]
    ctx.scans.set_root_enabled(root["id"], False)
    monitor.prepare()
    assert len(ctx.scans.list_roots()) == 1
    assert ctx.scans.get_root(root["id"])["enabled"] is False

    ctx.scans.set_root_enabled(root["id"], True)
    monitor._scan_due_volumes()
    overview = ctx.analysis.overview()
    assert overview["roots"][0]["latest_scan"]["file_count"] == 1
    assert overview["roots"][0]["latest_scan"]["status"] == "completed"
    assert overview["roots"][0]["top_directories"] == []


def test_monitor_thread_starts_without_waiting_for_manual_folder_addition(tmp_path, monkeypatch):
    source = tmp_path / "disk"
    source.mkdir()
    (source / "one.bin").write_bytes(b"1" * 32)
    volumes = [_volume(source)]
    monkeypatch.setattr(monitoring_service, "list_volumes", lambda: volumes)
    monkeypatch.setattr(monitoring_service, "capture_volumes", lambda db: volumes)
    ctx = create_context(tmp_path / "data")
    monitor = MonitoringService(ctx, capacity_interval_seconds=3600, loop_interval_seconds=1)
    monitor.prepare()
    monitor.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            root = ctx.analysis.overview()["roots"][0]
            if root["latest_scan"]:
                break
            time.sleep(0.02)
        assert root["latest_scan"]["file_count"] == 1
        assert monitor.status()["last_scan_at"]
    finally:
        monitor.stop()


def test_filesystem_notifications_are_persistent_and_full_scan_repairs_gaps(tmp_path, monkeypatch):
    source = tmp_path / "disk"
    source.mkdir()
    (source / "before.txt").write_text("before", encoding="utf-8")
    data = tmp_path / "data"
    ctx = create_context(data)
    root = ctx.scans.add_root(str(source))
    ctx.scans.start_scan(root["id"])
    monitor = MonitoringService(ctx, scan_interval_seconds=3600, loop_interval_seconds=3600)
    monkeypatch.setattr(monitor, "prepare", lambda: None)
    monkeypatch.setattr(monitor, "_scan_due_volumes", lambda: None)
    monitor.start()
    try:
        assert monitor.status()["continuous_change_notifications"] is True
        (source / "after.txt").write_text("new content", encoding="utf-8")
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            events = ctx.collection.recent_changes(root["id"])
            if any(item["relative_path"] == "after.txt" for item in events["items"]):
                break
            time.sleep(0.05)
        assert any(item["relative_path"] == "after.txt" for item in events["items"])
        assert "不等同于净增长" in events["warning"]
        ctx.collection.record_gap(root["id"], "测试变化缺口")
    finally:
        monitor.stop()

    restarted = create_context(data)
    persisted = restarted.collection.recent_changes(root["id"])
    assert any(item["relative_path"] == "after.txt" for item in persisted["items"])
    assert restarted.collection.list_states()[0]["gap_count"] == 1
    restarted.scans.start_scan(root["id"])
    state = restarted.collection.list_states()[0]
    assert state["gap_count"] == 0
    assert state["last_full_calibration_at"]


def test_missing_notification_dependency_degrades_to_periodic_scans(tmp_path, monkeypatch):
    source = tmp_path / "disk"
    source.mkdir()
    ctx = create_context(tmp_path / "data")
    root = ctx.scans.add_root(str(source))
    monitor = MonitoringService(ctx)
    original_import = builtins.__import__

    def without_watchdog(name, *args, **kwargs):
        if name.startswith("watchdog"):
            raise ImportError("simulated missing optional component")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_watchdog)
    monitor._start_observers()
    state = ctx.collection.list_states()[0]
    assert state["root_id"] == root["id"]
    assert state["observer_status"] == "unavailable"
    assert state["observation_mode"] == "periodic_scan"
    assert "定期完整检查" in state["limitations"][0]
    assert monitor.status()["continuous_change_notifications"] is False
