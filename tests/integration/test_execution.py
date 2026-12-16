from __future__ import annotations

import csv
import io
import json
import os

import pytest

from file_governance.errors import AppError
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.execution_service import ExecutionService
from file_governance.services.grant_service import GrantService
from file_governance.services.job_service import JobService
from file_governance.services.scan_service import ScanService

pytestmark = pytest.mark.windows_only


def plan_with_grant(db, tmp_path, *, action="move", count=2):
    source_path = tmp_path / "source"
    source_path.mkdir()
    for index in range(count):
        (source_path / f"file-{index}.txt").write_bytes(f"content-{index}".encode() * 20)
    target_path = tmp_path / "target"
    target_path.mkdir()
    scans = ScanService(db)
    root = scans.add_root(str(source_path), "源文件")
    target = scans.add_root(str(target_path), "目标位置")
    scans.start_scan(root["id"])
    items = []
    for index in range(count):
        item = {"relative_path": f"file-{index}.txt", "action": action}
        if action == "move":
            item.update(destination_root_id=target["id"], destination_path=f"file-{index}.txt")
        items.append(item)
    cleanup = CleanupService(db)
    plan = cleanup.create(root["id"], items, actor="agent", entry_point="mcp")
    grants = GrantService(db)
    request = grants.request(plan["id"], requester="agent", entry_point="mcp")
    challenge = grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")
    grant = grants.approve(request["id"], challenge["challenge_id"], challenge["display_hash"],
                           actor="local_ui_user", entry_point="local_ui")
    return ExecutionService(db), grants, plan, grant, root, target, source_path, target_path


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_authorized_move_executes_once_and_creates_recovery_records(db, tmp_path):
    execution, grants, plan, grant, _, _, source, target = plan_with_grant(db, tmp_path)
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    assert grants.get_grant(grant["id"])["remaining_uses"] == 0
    result = execution.run(queued["id"])
    assert result["status"] == "completed"
    assert result["result"]["completed"] == 2
    assert all(action["state"] == "done" for action in result["actions"])
    assert not (source / "file-0.txt").exists()
    assert (target / "file-0.txt").read_bytes() == b"content-0" * 20
    assert len(execution.list_recovery()) == 2
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM path_locks").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM grant_ledger WHERE status='consumed'").fetchone()[0] == 2
    with pytest.raises(AppError):
        execution.start(plan["id"], grant["id"], actor="agent", entry_point="mcp")


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_execution_history_and_exports_include_item_results(db, tmp_path):
    execution, _, plan, grant, _, _, _, _ = plan_with_grant(db, tmp_path, count=1)
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    result = execution.run(queued["id"])

    history = execution.list()
    assert [job["id"] for job in history] == [queued["id"]]
    exported = json.loads(execution.export(queued["id"], "json")["content"])
    assert exported["schema_version"] == 1
    assert exported["request_id"] == grant["request_id"]
    assert exported["job"]["plan_id"] == plan["id"]
    assert exported["job"]["actions"][0]["state"] == "done"
    assert "access_token" not in json.dumps(exported)

    csv_file = execution.export(queued["id"], "csv")
    rows = list(csv.DictReader(io.StringIO(csv_file["content"].lstrip("\ufeff"))))
    assert len(rows) == 1
    assert rows[0]["job_id"] == queued["id"]
    assert rows[0]["request_id"] == grant["request_id"]
    assert rows[0]["source_path"].endswith("file-0.txt")
    assert rows[0]["state"] == "done"
    assert result["status"] == "completed"


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_permanent_delete_is_real_and_leaves_no_recovery_record(db, tmp_path):
    execution, grants, plan, grant, _, _, source, _ = plan_with_grant(db, tmp_path, action="delete_permanently", count=1)
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    result = execution.run(queued["id"])
    assert result["status"] == "completed"
    assert not (source / "file-0.txt").exists()
    assert execution.list_recovery() == []
    assert grants.get_grant(grant["id"])["remaining_uses"] == 0


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_source_change_after_job_creation_fails_safe_and_returns_grant(db, tmp_path):
    execution, grants, plan, grant, _, _, source, target = plan_with_grant(db, tmp_path, count=1)
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    (source / "file-0.txt").write_bytes(b"changed-after-check")
    result = execution.run(queued["id"])
    assert result["status"] == "failed"
    assert result["actions"][0]["state"] == "failed_safe"
    assert result["actions"][0]["error_code"] == "SOURCE_CHANGED"
    assert (source / "file-0.txt").read_bytes() == b"changed-after-check"
    assert not (target / "file-0.txt").exists()
    assert grants.get_grant(grant["id"])["remaining_uses"] == 1


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_pause_and_cancel_before_worker_stop_all_file_changes(db, tmp_path):
    execution, grants, plan, grant, _, _, source, target = plan_with_grant(db, tmp_path, count=1)
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    grants.set_state(grant["id"], "paused", actor="local_ui_user", entry_point="local_ui")
    paused = execution.run(queued["id"])
    assert paused["status"] == "failed"
    assert (source / "file-0.txt").exists()
    assert not (target / "file-0.txt").exists()
    assert grants.get_grant(grant["id"])["remaining_uses"] == 1

    plan2 = CleanupService(db).create(plan["root_id"], [{
        "relative_path": "file-0.txt", "action": "move", "destination_root_id": plan["items"][0]["destination_root_id"],
        "destination_path": "file-0.txt",
    }], actor="agent", entry_point="mcp")
    grants.set_state(grant["id"], "active", actor="local_ui_user", entry_point="local_ui")
    # 新计划需要自己的许可，旧许可不能跨计划使用。
    with pytest.raises(AppError):
        execution.start(plan2["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_destination_conflict_is_blocked_before_job_and_never_overwrites(db, tmp_path):
    execution, grants, plan, grant, _, _, source, target = plan_with_grant(db, tmp_path, count=1)
    (target / "file-0.txt").write_bytes(b"keep-target")
    with pytest.raises(AppError, match="检查未通过"):
        execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    assert (target / "file-0.txt").read_bytes() == b"keep-target"
    assert (source / "file-0.txt").exists()
    assert grants.get_grant(grant["id"])["remaining_uses"] == 1


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 安全句柄")
def test_cancelled_queued_job_is_safe_and_does_not_move(db, tmp_path):
    execution, _, plan, grant, _, _, source, target = plan_with_grant(db, tmp_path, count=1)
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    JobService(db).cancel(queued["id"])
    result = execution.run(queued["id"])
    assert result["status"] == "cancelled_safe"
    assert (source / "file-0.txt").exists()
    assert not (target / "file-0.txt").exists()
