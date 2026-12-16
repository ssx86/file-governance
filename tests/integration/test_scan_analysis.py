from __future__ import annotations

from file_governance.services.analysis_service import AnalysisService
from file_governance.services.scan_service import ScanService


def make_files(root):
    root.mkdir()
    (root / "a.bin").write_bytes(b"a" * 100)
    (root / "same.bin").write_bytes(b"a" * 100)
    (root / "sub").mkdir()
    (root / "sub" / "b.txt").write_bytes(b"b" * 200)


def test_scan_statistics_pagination_duplicates_and_growth(db, tmp_path):
    root = tmp_path / "fixture"
    make_files(root)
    scans = ScanService(db)
    analysis = AnalysisService(db)

    root_info = scans.add_root(str(root), "测试目录")
    assert root_info["enabled"] is True
    scan = scans.start_scan(root_info["id"])

    assert scan["status"] == "completed"
    assert scan["file_count"] == 3
    assert scan["logical_bytes"] == 400
    assert scan["directory_count"] == 2
    assert scan["coverage_ratio"] == 1.0

    directories, page = analysis.directories(root_info["id"], limit=1)
    assert directories[0]["relative_path"] == "."
    assert directories[0]["total_bytes"] == 400
    assert page.next_cursor

    remaining, page2 = analysis.directories(root_info["id"], limit=1, cursor=page.next_cursor)
    assert remaining[0]["relative_path"] == "sub"
    assert remaining[0]["total_bytes"] == 200
    assert page2.next_cursor is None

    files, file_page = analysis.files(root_info["id"], limit=2)
    assert len(files) == 2
    assert file_page.next_cursor
    all_files, _ = analysis.files(root_info["id"], directory=".")
    assert len(all_files) == 3
    last_files, _ = analysis.files(root_info["id"], limit=2, cursor=file_page.next_cursor)
    assert len(last_files) == 1

    duplicates = analysis.duplicate_candidates(root_info["id"])
    assert len(duplicates) == 1
    assert duplicates[0]["status"] == "needs_hash"
    assert set(duplicates[0]["paths"]) == {"a.bin", "same.bin"}

    (root / "sub" / "new.txt").write_bytes(b"c" * 50)
    second = scans.start_scan(root_info["id"])
    growth = analysis.growth(root_info["id"], scan["id"], second["id"])
    assert growth["comparable"] is True
    sub_change = next(row for row in growth["changes"] if row["path"] == "sub")
    assert sub_change["byte_change"] == 50
    assert second["logical_bytes"] == 450


def test_empty_start_and_insufficient_history(db, tmp_path):
    analysis = AnalysisService(db)
    overview = analysis.overview()
    assert overview["data_quality"] == "not_configured"
    assert overview["roots"] == []

    current = {"total_bytes": 1000, "used_bytes": 500, "free_bytes": 500}
    trend = analysis.forecast("NO_SUCH_MOUNT", current)
    assert trend["status"] == "insufficient_history"
    assert trend["days_to_threshold"] is None


def test_remove_root_only_removes_configuration(db, tmp_path):
    root = tmp_path / "keep"
    make_files(root)
    scans = ScanService(db)
    info = scans.add_root(str(root))
    scans.start_scan(info["id"])
    scans.remove_root(info["id"])
    assert (root / "a.bin").read_bytes() == b"a" * 100
    assert scans.list_roots() == []
