from __future__ import annotations

import os

from file_governance.services.duplicate_service import DuplicateService
from file_governance.services.scan_service import ScanService


def test_hash_confirm_duplicates_and_hardlinks(db, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.bin").write_bytes(b"same-content")
    (root / "b.bin").write_bytes(b"same-content")
    (root / "c.bin").write_bytes(b"other-bytes!")
    (root / "empty-a").write_bytes(b"")
    (root / "empty-b").write_bytes(b"")
    os.link(root / "a.bin", root / "a-hardlink.bin")

    scans = ScanService(db)
    info = scans.add_root(str(root))
    scans.start_scan(info["id"])
    service = DuplicateService(db)
    result = service.hash_candidates(info["id"])
    assert result["status"] in ("completed", "partial_success")

    groups = service.groups(info["id"])
    assert len(groups["duplicate_groups"]) == 1
    copies = groups["duplicate_groups"][0]["copies"]
    assert len(copies) == 2
    hardlink_paths = set().union(*(set(c["hardlink_paths"]) for c in copies))
    assert "a-hardlink.bin" in hardlink_paths
    assert groups["hardlink_groups"]
    # 空文件默认不读取哈希，避免无收益的全量读取。
    assert all("empty-a" not in c["path"] for c in copies)


def test_duplicate_hash_honours_cancellation_checkpoint_without_changing_files(db, tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.bin").write_bytes(b"same-content")
    (root / "b.bin").write_bytes(b"same-content")
    before = {path.name: path.read_bytes() for path in root.iterdir()}

    scans = ScanService(db)
    info = scans.add_root(str(root))
    scans.start_scan(info["id"])
    service = DuplicateService(db)
    original_checkpoint = service._cancel_requested

    def cancel_after_first_file(job_id):
        if original_checkpoint(job_id):
            return True
        with db.read() as conn:
            processed = conn.execute("SELECT processed_items FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
        if processed:
            service.cancel(job_id)
            return True
        return False

    monkeypatch.setattr(service, "_cancel_requested", cancel_after_first_file)
    result = service.hash_candidates(info["id"])

    assert result["status"] == "cancelled_safe"
    assert result["processed_items"] == 1
    assert result["result"]["processed"] == 1
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before
