from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from file_governance.services.execution_service import ExecutionService

from test_execution_concurrency import setup_plan

pytestmark = pytest.mark.windows_only

CRASH_POINTS = {
    "after_copying_record": "copying",
    "after_create": "copying",
    "after_verify": "copying",
    "after_copy_verified_record": "copy_verified",
    "before_destination_record": "copy_verified",
    "after_destination_record": "destination_committed",
    "before_source_removed_record": "destination_committed",
    "after_source_removed_record": "source_removed",
}

CHILD = r"""
import os,sys
from file_governance.app import create_context
from file_governance.core.windows_safe_io import WindowsSafeIO
from file_governance.services.execution_service import ExecutionService

point=sys.argv[2]
ctx=create_context(sys.argv[1])
ExecutionService._same_volume=staticmethod(lambda *_: False)

original_advance=ctx.execution._advance_item
def advance(job_id,item,stage,evidence):
    result=original_advance(job_id,item,stage,evidence)
    expected={
        'after_copying_record':'copying',
        'after_copy_verified_record':'copy_verified',
        'after_destination_record':'destination_committed',
        'after_source_removed_record':'source_removed',
    }
    if expected.get(point)==stage:
        os._exit(86)
    return result
ctx.execution._advance_item=advance

original_create=WindowsSafeIO._create_exclusive
def create(self,path):
    result=original_create(self,path)
    if point=='after_create':
        os._exit(86)
    return result
WindowsSafeIO._create_exclusive=create

original_verify=WindowsSafeIO._verify_copy
def verify(self,*args):
    result=original_verify(self,*args)
    if point=='after_verify':
        os._exit(86)
    return result
WindowsSafeIO._verify_copy=verify

original_commit=WindowsSafeIO._record_commit_stage
def commit(self,record_stage,stage,evidence):
    if point=='before_destination_record' and stage=='destination_committed':
        os._exit(86)
    if point=='before_source_removed_record' and stage=='source_removed':
        os._exit(86)
    return original_commit(record_stage,stage,evidence)
WindowsSafeIO._record_commit_stage=commit

print(ctx.execution.run(sys.argv[3]))
"""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@pytest.mark.skipif(os.name != "nt", reason="需要 Windows 真实进程和安全句柄")
@pytest.mark.parametrize("point,expected_state", list(CRASH_POINTS.items()))
def test_real_process_crash_at_every_cross_volume_commit_window_preserves_a_complete_copy(
        db, tmp_path, point, expected_state):
    plan, grant, source, target = setup_plan(db, tmp_path)
    payload_hash = sha256(source / "a.txt")
    execution = ExecutionService(db)
    queued = execution.start(plan["id"], grant["id"], actor="local_ui_user", entry_point="local_ui")
    process = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(db.config.data_dir), point, queued["id"]],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )
    stdout, stderr = process.communicate(timeout=60)
    assert process.returncode == 86, f"子进程未在指定窗口退出：{stdout}\n{stderr}"

    with db.write() as conn:
        conn.execute("UPDATE jobs SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?", (queued["id"],))
    execution.reconcile_interrupted()
    interrupted = execution.get(queued["id"])
    assert interrupted["status"] == "interrupted"
    action = interrupted["actions"][0]
    assert action["state"] == "needs_reconciliation"
    with db.read() as conn:
        history = json.loads(conn.execute("SELECT state_history_json FROM file_actions WHERE job_id=?",
                                          (queued["id"],)).fetchone()[0])
    assert history[-2]["state"] == expected_state

    source_file = source / "a.txt"
    final_file = target / "a.txt"
    complete_locations = [path for path in (source_file, final_file) if path.exists() and sha256(path) == payload_hash]
    assert complete_locations, json.dumps({"point": point, "action": action, "stderr": stderr}, ensure_ascii=False)
    if not source_file.exists():
        assert final_file.exists(), "源文件消失前，最终目标必须已经完整发布"
    if final_file.exists() and source_file.exists():
        assert sha256(final_file) == sha256(source_file), "双副本必须内容一致"

    before = {str(path): sha256(path) for path in complete_locations}
    replayed = execution.run(queued["id"])
    assert replayed["status"] == "interrupted"
    after = {str(path): sha256(path) for path in complete_locations}
    assert after == before, "对账后不得自动重放复制、发布或删除"
