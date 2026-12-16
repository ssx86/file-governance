from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from file_governance.errors import AppError
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.execution_service import ExecutionService
from file_governance.services.grant_service import GrantService
from file_governance.services.scan_service import ScanService

pytestmark = pytest.mark.windows_only


def setup_plan(db, tmp_path, suffix=""):
    source = tmp_path / f"source{suffix}"
    source.mkdir()
    (source / "a.txt").write_bytes(b"one-copy" * 100)
    target = tmp_path / f"target{suffix}"
    target.mkdir()
    scans = ScanService(db)
    root = scans.add_root(str(source), "源")
    dest = scans.add_root(str(target), "目标")
    scans.start_scan(root["id"])
    plan = CleanupService(db).create(root["id"], [{
        "relative_path": "a.txt", "action": "move", "destination_root_id": dest["id"], "destination_path": "a.txt",
    }], actor="agent", entry_point="mcp")
    grants = GrantService(db)
    request = grants.request(plan["id"], requester="agent", entry_point="mcp")
    challenge = grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")
    grant = grants.approve(request["id"], challenge["challenge_id"], challenge["display_hash"],
                           actor="local_ui_user", entry_point="local_ui")
    return plan, grant, source, target


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 多进程锁")
def test_two_real_processes_cannot_consume_same_grant_or_move_same_file(db, tmp_path):
    plan, grant, source, target = setup_plan(db, tmp_path)
    code = """
import json,sys
from file_governance.app import create_context
from file_governance.errors import AppError
ctx=create_context(sys.argv[1])
try:
    job=ctx.execution.start(sys.argv[2],sys.argv[3],actor='cli_noninteractive',entry_point='cli')
    result=ctx.execution.run(job['id'])
    print(json.dumps({'ok':True,'status':result['status'],'job_id':job['id']}))
except AppError as exc:
    print(json.dumps({'ok':False,'code':str(exc.code)}))
"""
    processes = [subprocess.Popen(
        [sys.executable, "-c", code, str(db.config.data_dir), plan["id"], grant["id"]],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    ) for _ in range(2)]
    outcomes = []
    for process in processes:
        stdout, stderr = process.communicate(timeout=60)
        assert stdout, stderr
        outcomes.append(json.loads(stdout.strip().splitlines()[-1]))
    assert sum(1 for outcome in outcomes if outcome["ok"]) == 1
    assert sum(1 for outcome in outcomes if not outcome["ok"]) == 1
    assert not (source / "a.txt").exists()
    assert (target / "a.txt").read_bytes() == b"one-copy" * 100
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE plan_id=?", (plan["id"],)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM file_actions WHERE state='done'").fetchone()[0] == 1


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 路径锁")
def test_overlapping_path_lock_rejects_second_job_without_spending_grant(db, tmp_path):
    plan, grant, source, target = setup_plan(db, tmp_path)
    execution = ExecutionService(db)
    first = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    second_plan = CleanupService(db).create(plan["root_id"], [{
        "relative_path": "a.txt", "action": "move", "destination_root_id": plan["items"][0]["destination_root_id"],
        "destination_path": "other-name.txt",
    }], actor="agent", entry_point="mcp")
    grants = GrantService(db)
    request = grants.request(second_plan["id"], requester="agent", entry_point="mcp")
    challenge = grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")
    second_grant = grants.approve(request["id"], challenge["challenge_id"], challenge["display_hash"],
                                  actor="local_ui_user", entry_point="local_ui")
    with pytest.raises(AppError, match="另一个任务"):
        execution.start(second_plan["id"], second_grant["id"], actor="local_ui_user", entry_point="local_ui")
    assert grants.get_grant(second_grant["id"])["remaining_uses"] == 1
    assert execution.get(first["id"])["status"] == "queued"
    assert (source / "a.txt").exists()
    assert execution.run(first["id"])["status"] == "completed"


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows fencing")
def test_old_fencing_token_cannot_commit_or_touch_file(db, tmp_path, monkeypatch):
    plan, grant, source, target = setup_plan(db, tmp_path)
    execution = ExecutionService(db)
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    original = execution._run_locked

    def replace_token_before_old_worker(job_id):
        with db.write() as conn:
            token = db.next_fencing_token(conn)
            conn.execute("UPDATE jobs SET fencing_token=? WHERE id=?", (token, job_id))
        return original(job_id)

    monkeypatch.setattr(execution, "_run_locked", replace_token_before_old_worker)
    observed = execution.run(queued["id"])
    assert observed["status"] == "queued"
    assert observed["fencing_token"] != queued["fencing_token"]
    assert observed["actions"][0]["state"] == "validated"
    assert (source / "a.txt").exists()
    assert not (target / "a.txt").exists()


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 崩溃对账")
def test_interrupted_intent_is_never_blindly_replayed(db, tmp_path):
    plan, grant, source, target = setup_plan(db, tmp_path)
    execution = ExecutionService(db)
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    with db.write() as conn:
        action = conn.execute("SELECT id FROM file_actions WHERE job_id=?", (queued["id"],)).fetchone()
        conn.execute("UPDATE file_actions SET state='intent_committed' WHERE id=?", (action["id"],))
        conn.execute("UPDATE grant_ledger SET status='intent_committed' WHERE job_id=?", (queued["id"],))
        conn.execute("UPDATE jobs SET status='running',created_at='2000-01-01T00:00:00+00:00' WHERE id=?", (queued["id"],))
    execution.reconcile_interrupted()
    interrupted = execution.get(queued["id"])
    assert interrupted["status"] == "interrupted"
    assert interrupted["actions"][0]["state"] == "needs_reconciliation"
    assert (source / "a.txt").exists()
    assert not (target / "a.txt").exists()
