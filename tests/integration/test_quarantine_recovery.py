from __future__ import annotations

import os

import pytest

from file_governance.errors import AppError
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.execution_service import ExecutionService
from file_governance.services.grant_service import GrantService
from file_governance.services.quarantine_service import QuarantineService
from file_governance.services.recovery_service import RecoveryService
from file_governance.services.scan_service import ScanService

pytestmark = pytest.mark.windows_only


def approve_plan(db, plan):
    grants = GrantService(db)
    request = grants.request(plan["id"], requester="local_ui_user", entry_point="local_ui")
    challenge = grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")
    return grants.approve(request["id"], challenge["challenge_id"], challenge["display_hash"],
                          actor="local_ui_user", entry_point="local_ui")


def moved_file(db, tmp_path):
    source_path = tmp_path / "source"
    source_path.mkdir()
    (source_path / "document.txt").write_bytes(b"important-document" * 10)
    target_path = tmp_path / "target"
    target_path.mkdir()
    scans = ScanService(db)
    root = scans.add_root(str(source_path), "原位置")
    target = scans.add_root(str(target_path), "整理位置")
    scans.start_scan(root["id"])
    plan = CleanupService(db).create(root["id"], [{
        "relative_path": "document.txt", "action": "move", "destination_root_id": target["id"],
        "destination_path": "document.txt",
    }], actor="local_ui_user", entry_point="local_ui")
    grant = approve_plan(db, plan)
    execution = ExecutionService(db)
    job = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    assert execution.run(job["id"])["status"] == "completed"
    record = RecoveryService(db).list()[0]
    return root, target, source_path, target_path, record, grant


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_recovery_is_new_plan_with_new_grant_and_restores_original(db, tmp_path):
    root, target, source_path, target_path, record, old_grant = moved_file(db, tmp_path)
    recovery = RecoveryService(db)
    plan = recovery.create_plan(record["id"], actor="local_ui_user", entry_point="local_ui")
    assert plan["id"] != record["job_id"]
    assert plan["root_id"] == target["id"]
    assert plan["items"][0]["destination_root_id"] == root["id"]
    assert plan["items"][0]["evidence"]["recovery_record_id"] == record["id"]
    with pytest.raises(AppError):
        ExecutionService(db).start(plan["id"], old_grant["id"], actor="local_ui_user", entry_point="local_ui")
    grant = approve_plan(db, plan)
    execution = ExecutionService(db)
    job = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    result = execution.run(job["id"])
    assert result["status"] == "completed"
    assert (source_path / "document.txt").read_bytes() == b"important-document" * 10
    assert not (target_path / "document.txt").exists()
    history = recovery.list(include_history=True)
    assert next(item for item in history if item["id"] == record["id"])["status"] == "recovered"


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_recovery_conflict_does_not_overwrite_new_original_file(db, tmp_path):
    _, _, source_path, target_path, record, _ = moved_file(db, tmp_path)
    (source_path / "document.txt").write_bytes(b"new-file-must-stay")
    plan = RecoveryService(db).create_plan(record["id"], actor="local_ui_user", entry_point="local_ui")
    grant = approve_plan(db, plan)
    with pytest.raises(AppError, match="检查未通过"):
        ExecutionService(db).start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    assert (source_path / "document.txt").read_bytes() == b"new-file-must-stay"
    assert (target_path / "document.txt").read_bytes() == b"important-document" * 10


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
@pytest.mark.parametrize("action", ["quarantine", "recycle"])
def test_quarantine_can_be_tested_executed_and_recovered(db, tmp_path, action):
    source_path = tmp_path / "source"
    source_path.mkdir()
    (source_path / "cache.tmp").write_bytes(b"cache" * 50)
    quarantine_path = tmp_path / "quarantine"
    quarantine_path.mkdir()
    scans = ScanService(db)
    root = scans.add_root(str(source_path), "缓存来源")
    scans.start_scan(root["id"])
    quarantine = QuarantineService(db)
    qroot = quarantine.add(str(quarantine_path), "安全隔离区", actor="local_ui_user", entry_point="local_ui")
    tested = quarantine.test(qroot["id"])
    assert tested["safe_same_volume_quarantine"] is True
    assert tested["automatic_recovery_supported"] is True

    plan = CleanupService(db).create(root["id"], [{
        "relative_path": "cache.tmp", "action": action, "destination_root_id": qroot["id"],
        "destination_path": "cache.tmp",
    }], actor="local_ui_user", entry_point="local_ui")
    assert plan["estimated_bytes"] == 0
    grant = approve_plan(db, plan)
    execution = ExecutionService(db)
    job = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    assert execution.run(job["id"])["status"] == "completed"
    assert not (source_path / "cache.tmp").exists()
    assert (quarantine_path / "cache.tmp").read_bytes() == b"cache" * 50

    record = RecoveryService(db).list()[0]
    assert record["action"] == action
    recovery_plan = RecoveryService(db).create_plan(record["id"], actor="local_ui_user", entry_point="local_ui")
    recovery_grant = approve_plan(db, recovery_plan)
    recovery_job = execution.start(recovery_plan["id"], recovery_grant["id"],
                                   actor="local_ui_user", entry_point="local_ui")
    assert execution.run(recovery_job["id"])["status"] == "completed"
    assert (source_path / "cache.tmp").read_bytes() == b"cache" * 50
    assert not (quarantine_path / "cache.tmp").exists()
