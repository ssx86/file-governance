from __future__ import annotations

import os
from pathlib import Path

import pytest

from file_governance.errors import AppError
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.scan_service import ScanService

pytestmark = pytest.mark.windows_only
if os.name == "nt":
    from file_governance.core.windows_safe_io import WindowsSafeIO


def prepared(db, tmp_path, *, action="move"):
    root_path = tmp_path / "source"
    (root_path / "sub").mkdir(parents=True)
    (root_path / "sub" / "a.bin").write_bytes(b"safe-data" * 100)
    target_path = tmp_path / "target"
    (target_path / "ready").mkdir(parents=True)
    scans = ScanService(db)
    root = scans.add_root(str(root_path), "源")
    target = scans.add_root(str(target_path), "目标")
    scans.start_scan(root["id"])
    cleanup = CleanupService(db)
    item = {"relative_path": "sub/a.bin", "action": action}
    if action == "move":
        item.update(destination_root_id=target["id"], destination_path="ready/a.bin")
    plan = cleanup.create(root["id"], [item], actor="agent", entry_point="mcp")
    report = cleanup.dry_run(plan["id"], actor="agent", entry_point="mcp")
    assert report["status"] == "ready"
    return root, target, plan["items"][0], report["items"][0], root_path, target_path


def open_source(io, root, item, checked):
    return io.open_source(root, item, checked["source_ancestors"])


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_same_volume_rename_is_handle_bound_and_preserves_identity(db, tmp_path):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    io = WindowsSafeIO()
    io.probe(root)
    io.probe(target)
    with open_source(io, root, item, checked) as source:
        original_identity = source.file.state.identity
        destination = io.open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            with pytest.raises(PermissionError):
                os.rename(source_path / "sub" / "a.bin", source_path / "sub" / "other.bin")
            result = io.rename_same_volume(source, destination, "a.bin")
        finally:
            for handle in reversed(destination):
                handle.close()
    assert result.identity == original_identity
    assert not (source_path / "sub" / "a.bin").exists()
    assert (target_path / "ready" / "a.bin").read_bytes() == b"safe-data" * 100


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_permanent_delete_requires_bound_file_and_removes_only_it(db, tmp_path):
    root, _, item, checked, source_path, _ = prepared(db, tmp_path, action="delete_permanently")
    (source_path / "keep.txt").write_text("keep", encoding="utf-8")
    io = WindowsSafeIO()
    with open_source(io, root, item, checked) as source:
        io.delete_permanently(source)
    assert not (source_path / "sub" / "a.bin").exists()
    assert (source_path / "keep.txt").read_text(encoding="utf-8") == "keep"


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_replaced_source_parent_is_rejected_even_with_same_file_identity(db, tmp_path):
    root, _, item, checked, source_path, _ = prepared(db, tmp_path, action="delete_permanently")
    os.rename(source_path / "sub", source_path / "old-sub")
    (source_path / "sub").mkdir()
    os.rename(source_path / "old-sub" / "a.bin", source_path / "sub" / "a.bin")
    with pytest.raises(AppError, match="所在文件夹") as failure:
        with open_source(WindowsSafeIO(), root, item, checked):
            pass
    assert failure.value.code == "PATH_ESCAPE"
    assert (source_path / "sub" / "a.bin").read_bytes() == b"safe-data" * 100


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_replaced_destination_parent_is_rejected_and_never_overwrites(db, tmp_path):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    os.rename(target_path / "ready", target_path / "old-ready")
    (target_path / "ready").mkdir()
    (target_path / "ready" / "a.bin").write_bytes(b"do-not-overwrite")
    io = WindowsSafeIO()
    with pytest.raises(AppError):
        destination = io.open_parent_chain(target, "ready", checked["destination_ancestors"])
        for handle in reversed(destination):
            handle.close()
    with open_source(io, root, item, checked) as source:
        from file_governance.core.windows_safe_io import expected_ancestors
        destination = io.open_parent_chain(target, "ready", expected_ancestors(target_path, "ready/a.bin"))
        try:
            with pytest.raises(AppError, match="不会覆盖"):
                io.rename_same_volume(source, destination, "a.bin")
        finally:
            for handle in reversed(destination):
                handle.close()
    assert (target_path / "ready" / "a.bin").read_bytes() == b"do-not-overwrite"
    assert (source_path / "sub" / "a.bin").exists()


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_source_change_and_root_replacement_stop_before_delete(db, tmp_path):
    root, _, item, checked, source_path, _ = prepared(db, tmp_path, action="delete_permanently")
    (source_path / "sub" / "a.bin").write_bytes(b"changed")
    with pytest.raises(AppError, match="文件已变化"):
        with open_source(WindowsSafeIO(), root, item, checked):
            pass
    assert (source_path / "sub" / "a.bin").read_bytes() == b"changed"

    root2, _, item2, checked2, source_path2, _ = prepared(db, tmp_path / "second", action="delete_permanently")
    os.rename(source_path2, tmp_path / "second" / "old-root")
    source_path2.mkdir()
    (source_path2 / "sub").mkdir()
    os.rename(tmp_path / "second" / "old-root" / "sub" / "a.bin", source_path2 / "sub" / "a.bin")
    with pytest.raises(AppError, match="所选文件夹"):
        with open_source(WindowsSafeIO(), root2, item2, checked2):
            pass
    assert (source_path2 / "sub" / "a.bin").exists()


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_same_volume_rename_preserves_alternate_stream_when_available(db, tmp_path):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    try:
        with open(f"{source_path / 'sub' / 'a.bin'}:details", "wb") as stream:
            stream.write(b"additional-data")
    except OSError:
        pytest.skip("当前临时文件系统不支持附加数据流")
    io = WindowsSafeIO()
    with pytest.raises(AppError, match="文件已变化"):
        with open_source(io, root, item, checked):
            pass
    ScanService(db).start_scan(root["id"])
    cleanup = CleanupService(db)
    plan = cleanup.create(root["id"], [{
        "relative_path": "sub/a.bin", "action": "move", "destination_root_id": target["id"],
        "destination_path": "ready/a.bin",
    }], actor="agent", entry_point="mcp")
    report = cleanup.dry_run(plan["id"], actor="agent", entry_point="mcp")
    item, checked = plan["items"][0], report["items"][0]
    with open_source(io, root, item, checked) as source:
        destination = io.open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            io.rename_same_volume(source, destination, "a.bin")
        finally:
            for handle in reversed(destination):
                handle.close()
    with open(f"{target_path / 'ready' / 'a.bin'}:details", "rb") as stream:
        assert stream.read() == b"additional-data"
