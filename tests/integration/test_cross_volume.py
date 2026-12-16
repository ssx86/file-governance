from __future__ import annotations

import ctypes
import os
import shutil
import uuid
from pathlib import Path

import pytest

from file_governance.errors import AppError
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.execution_service import ExecutionService
from file_governance.services.job_service import JobService
from file_governance.services.grant_service import GrantService
from file_governance.services.recovery_service import RecoveryService
from file_governance.services.scan_service import ScanService

from test_execution import plan_with_grant
from test_windows_safe_io import open_source, prepared

pytestmark = pytest.mark.windows_only
if os.name == "nt":
    from file_governance.core.windows_safe_io import WindowsSafeIO


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_protocol_preserves_content_metadata_and_stage_evidence(db, tmp_path):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    original = source_path / "sub" / "a.bin"
    final = target_path / "ready" / "a.bin"
    before = os.stat(original)
    io = WindowsSafeIO()
    stages = []
    with open_source(io, root, item, checked) as source:
        source_identity = source.file.state.identity
        destination = io.open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            result = io.move_cross_volume(
                source, destination, "a.bin",
                record_stage=lambda stage, evidence: stages.append((stage, evidence)), checkpoint=lambda: None,
            )
        finally:
            for handle in reversed(destination):
                handle.close()
    assert [stage for stage, _ in stages] == [
        "copying", "copy_verified", "destination_committed", "source_removed"
    ]
    assert not original.exists()
    assert final.read_bytes() == b"safe-data" * 100
    assert result.identity != source_identity
    after = os.stat(final)
    assert after.st_mtime_ns == before.st_mtime_ns
    assert after.st_size == before.st_size
    assert len(stages[1][1]["verification_sha256"]) == 64
    temporary = target_path / "ready" / stages[0][1]["temporary_path"].split("\\")[-1]
    assert not temporary.exists()


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_protocol_rejects_alternate_stream_before_creating_copy(db, tmp_path):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    try:
        with open(f"{source_path / 'sub' / 'a.bin'}:details", "wb") as stream:
            stream.write(b"additional-data")
    except OSError:
        pytest.skip("当前临时文件系统不支持附加数据流")
    ScanService(db).start_scan(root["id"])
    cleanup = CleanupService(db)
    plan = cleanup.create(root["id"], [{
        "relative_path": "sub/a.bin", "action": "move", "destination_root_id": target["id"],
        "destination_path": "ready/a.bin",
    }], actor="agent", entry_point="mcp")
    report = cleanup.dry_run(plan["id"], actor="agent", entry_point="mcp")
    item, checked = plan["items"][0], report["items"][0]
    with open_source(WindowsSafeIO(), root, item, checked) as source:
        destination = WindowsSafeIO().open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            with pytest.raises(AppError, match="附加数据流") as failure:
                WindowsSafeIO().move_cross_volume(source, destination, "a.bin",
                                                  record_stage=lambda *_: None, checkpoint=lambda: None)
        finally:
            for handle in reversed(destination):
                handle.close()
    assert failure.value.code == "SAFE_IO_UNSUPPORTED"
    assert (source_path / "sub" / "a.bin").exists()
    assert not (target_path / "ready" / "a.bin").exists()
    assert list((target_path / "ready").iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_copy_failure_keeps_source_and_records_temporary_copy(db, tmp_path, monkeypatch):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    io = WindowsSafeIO()
    stages = []

    def fail_write(*_):
        return 0

    monkeypatch.setattr("file_governance.core.windows_safe_io.kernel32.WriteFile", fail_write)
    with open_source(io, root, item, checked) as source:
        destination = io.open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            with pytest.raises(AppError, match="原文件未改动") as failure:
                io.move_cross_volume(source, destination, "a.bin",
                                     record_stage=lambda stage, evidence: stages.append((stage, evidence)),
                                     checkpoint=lambda: None)
        finally:
            for handle in reversed(destination):
                handle.close()
    assert not failure.value.details.get("reconciliation_required")
    assert (source_path / "sub" / "a.bin").read_bytes() == b"safe-data" * 100
    assert not (target_path / "ready" / "a.bin").exists()
    assert stages[0][0] == "copying"
    assert os.path.lexists(stages[0][1]["temporary_path"])


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_source_delete_failure_keeps_two_complete_copies(db, tmp_path, monkeypatch):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    io = WindowsSafeIO()

    def fail_delete(_):
        raise AppError("PERMISSION_DENIED", "注入：源删除失败", details={"reconciliation_required": True})

    monkeypatch.setattr(io, "delete_permanently", fail_delete)
    with open_source(io, root, item, checked) as source:
        destination = io.open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            with pytest.raises(AppError) as failure:
                io.move_cross_volume(source, destination, "a.bin",
                                     record_stage=lambda *_: None, checkpoint=lambda: None)
        finally:
            for handle in reversed(destination):
                handle.close()
    assert failure.value.details["reconciliation_required"] is True
    assert (source_path / "sub" / "a.bin").read_bytes() == b"safe-data" * 100
    assert (target_path / "ready" / "a.bin").read_bytes() == b"safe-data" * 100


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_execution_cross_volume_route_commits_every_stage_and_recovery(db, tmp_path, monkeypatch):
    execution, _, plan, grant, _, _, source, target = plan_with_grant(db, tmp_path, count=1)
    monkeypatch.setattr(ExecutionService, "_same_volume", staticmethod(lambda *_: False))
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    result = execution.run(queued["id"])
    assert result["status"] == "completed"
    assert not (source / "file-0.txt").exists()
    assert (target / "file-0.txt").read_bytes() == b"content-0" * 20
    assert result["actions"][0]["verification_sha256"]
    assert result["actions"][0]["copy_verified_at"]
    assert result["actions"][0]["destination_committed_at"]
    assert result["actions"][0]["source_removed_at"]
    with db.read() as conn:
        history = conn.execute("SELECT state_history_json FROM file_actions WHERE job_id=?",
                               (queued["id"],)).fetchone()[0]
        for state in ("copying", "copy_verified", "destination_committed", "source_removed", "done"):
            assert state in history
    assert len(execution.list_recovery()) == 1


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_copy_cancellation_keeps_source_and_returns_grant(db, tmp_path, monkeypatch):
    execution, grants, plan, grant, _, _, source, target = plan_with_grant(db, tmp_path, count=1)
    monkeypatch.setattr(ExecutionService, "_same_volume", staticmethod(lambda *_: False))
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    original_checkpoint = execution._checkpoint
    cancelled = False

    def cancel_during_copy(job_id, *, allow_cancel=True):
        nonlocal cancelled
        with db.read() as conn:
            copying = conn.execute("SELECT 1 FROM file_actions WHERE job_id=? AND state='copying'",
                                   (job_id,)).fetchone()
        if copying and not cancelled:
            cancelled = True
            JobService(db).cancel(job_id)
        return original_checkpoint(job_id, allow_cancel=allow_cancel)

    monkeypatch.setattr(execution, "_checkpoint", cancel_during_copy)
    result = execution.run(queued["id"])
    assert result["status"] == "cancelled_safe"
    assert result["actions"][0]["state"] == "cancelled_safe"
    assert result["actions"][0]["temporary_path"]
    assert (source / "file-0.txt").read_bytes() == b"content-0" * 20
    assert not (target / "file-0.txt").exists()
    assert grants.get_grant(grant["id"])["remaining_uses"] == 1


@pytest.mark.skipif(os.name != "nt" or not os.environ.get("FILE_GOVERNANCE_REAL_CROSS_VOLUME_ROOT"),
                    reason="需要显式提供另一个 NTFS 磁盘的专用临时目录")
def test_real_cross_volume_move_and_independently_authorized_recovery(db, tmp_path):
    target_base = Path(os.environ["FILE_GOVERNANCE_REAL_CROSS_VOLUME_ROOT"])
    case_path = target_base / f"file-governance-real-{uuid.uuid4().hex}"
    case_path.mkdir(parents=True)
    source_path = tmp_path / "real-source"
    source_path.mkdir()
    payload = os.urandom(2 * 1024 * 1024 + 137)
    (source_path / "real.bin").write_bytes(payload)
    assert os.stat(source_path).st_dev != os.stat(case_path).st_dev, "测试源和目标必须真的位于不同磁盘"
    try:
        scans = ScanService(db)
        source_root = scans.add_root(str(source_path), "真实跨盘源")
        target_root = scans.add_root(str(case_path), "真实跨盘目标")
        scans.start_scan(source_root["id"])
        plan = CleanupService(db).create(source_root["id"], [{
            "relative_path": "real.bin", "action": "move", "destination_root_id": target_root["id"],
            "destination_path": "real.bin",
        }], actor="agent", entry_point="mcp")
        grants = GrantService(db)
        execution = ExecutionService(db)

        def approve(plan_id):
            request = grants.request(plan_id, requester="agent", entry_point="mcp")
            challenge = grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")
            return grants.approve(request["id"], challenge["challenge_id"], challenge["display_hash"],
                                  actor="local_ui_user", entry_point="local_ui")

        grant = approve(plan["id"])
        queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
        result = execution.run(queued["id"])
        assert result["status"] == "completed"
        assert not (source_path / "real.bin").exists()
        assert (case_path / "real.bin").read_bytes() == payload

        recovery = execution.list_recovery()[0]
        recovery_plan = RecoveryService(db).create_plan(recovery["id"], actor="local_ui_user", entry_point="local_ui")
        recovery_grant = approve(recovery_plan["id"])
        recovery_job = execution.start(recovery_plan["id"], recovery_grant["id"],
                                       actor="local_ui_user", entry_point="local_ui")
        recovered = execution.run(recovery_job["id"])
        assert recovered["status"] == "completed"
        assert (source_path / "real.bin").read_bytes() == payload
        assert not (case_path / "real.bin").exists()
        assert RecoveryService(db).get(recovery["id"])["status"] == "recovered"
    finally:
        shutil.rmtree(case_path, ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_file_flush_failure_keeps_source_and_unpublished_copy(db, tmp_path, monkeypatch):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    monkeypatch.setattr("file_governance.core.windows_safe_io.kernel32.FlushFileBuffers", lambda *_: 0)
    with open_source(WindowsSafeIO(), root, item, checked) as source:
        destination = WindowsSafeIO().open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            with pytest.raises(AppError) as failure:
                WindowsSafeIO().move_cross_volume(source, destination, "a.bin",
                                                  record_stage=lambda *_: None, checkpoint=lambda: None)
        finally:
            for handle in reversed(destination):
                handle.close()
    assert not failure.value.details.get("reconciliation_required")
    assert (source_path / "sub" / "a.bin").read_bytes() == b"safe-data" * 100
    assert not (target_path / "ready" / "a.bin").exists()


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_destination_directory_flush_failure_keeps_two_complete_copies(db, tmp_path, monkeypatch):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    original_flush = ctypes.windll.kernel32.FlushFileBuffers
    io = WindowsSafeIO()
    with open_source(io, root, item, checked) as source:
        destination = io.open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            def fail_destination_flush(handle):
                if handle.value == destination[-1].handle:
                    return 0
                return original_flush(handle)

            monkeypatch.setattr("file_governance.core.windows_safe_io.kernel32.FlushFileBuffers",
                                fail_destination_flush)
            with pytest.raises(AppError) as failure:
                io.move_cross_volume(source, destination, "a.bin",
                                     record_stage=lambda *_: None, checkpoint=lambda: None)
        finally:
            for handle in reversed(destination):
                handle.close()
    assert failure.value.details["reconciliation_required"] is True
    assert (source_path / "sub" / "a.bin").read_bytes() == b"safe-data" * 100
    assert (target_path / "ready" / "a.bin").read_bytes() == b"safe-data" * 100


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_source_directory_flush_failure_leaves_complete_target_for_reconciliation(
        db, tmp_path, monkeypatch):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    original_flush = ctypes.windll.kernel32.FlushFileBuffers
    io = WindowsSafeIO()
    with open_source(io, root, item, checked) as source:
        destination = io.open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            def fail_source_flush(handle):
                if handle.value == source.parent.handle:
                    return 0
                return original_flush(handle)

            monkeypatch.setattr("file_governance.core.windows_safe_io.kernel32.FlushFileBuffers", fail_source_flush)
            with pytest.raises(AppError) as failure:
                io.move_cross_volume(source, destination, "a.bin",
                                     record_stage=lambda *_: None, checkpoint=lambda: None)
        finally:
            for handle in reversed(destination):
                handle.close()
    assert failure.value.details["reconciliation_required"] is True
    assert not (source_path / "sub" / "a.bin").exists()
    assert (target_path / "ready" / "a.bin").read_bytes() == b"safe-data" * 100


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_publish_failure_never_deletes_source(db, tmp_path, monkeypatch):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    original_set = ctypes.windll.kernel32.SetFileInformationByHandle

    def fail_rename(handle, info_class, buffer, size):
        if info_class == 22:
            ctypes.set_last_error(5)
            return 0
        return original_set(handle, info_class, buffer, size)

    monkeypatch.setattr("file_governance.core.windows_safe_io.kernel32.SetFileInformationByHandle", fail_rename)
    with open_source(WindowsSafeIO(), root, item, checked) as source:
        destination = WindowsSafeIO().open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            with pytest.raises(AppError) as failure:
                WindowsSafeIO().move_cross_volume(source, destination, "a.bin",
                                                  record_stage=lambda *_: None, checkpoint=lambda: None)
        finally:
            for handle in reversed(destination):
                handle.close()
    assert failure.value.details["reconciliation_required"] is True
    assert (source_path / "sub" / "a.bin").read_bytes() == b"safe-data" * 100
    assert not (target_path / "ready" / "a.bin").exists()


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cross_volume_late_destination_conflict_never_overwrites(db, tmp_path):
    root, target, item, checked, source_path, target_path = prepared(db, tmp_path)
    stages = []

    def create_competing_file(stage, evidence):
        stages.append(stage)
        if stage == "copy_verified":
            (target_path / "ready" / "a.bin").write_bytes(b"other-program")

    with open_source(WindowsSafeIO(), root, item, checked) as source:
        destination = WindowsSafeIO().open_parent_chain(target, "ready", checked["destination_ancestors"])
        try:
            with pytest.raises(AppError, match="不会覆盖"):
                WindowsSafeIO().move_cross_volume(source, destination, "a.bin",
                                                  record_stage=create_competing_file, checkpoint=lambda: None)
        finally:
            for handle in reversed(destination):
                handle.close()
    assert (source_path / "sub" / "a.bin").read_bytes() == b"safe-data" * 100
    assert (target_path / "ready" / "a.bin").read_bytes() == b"other-program"
