from __future__ import annotations

import csv
import io
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout

from file_governance.core.volumes import list_volumes
from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.grant_service import GrantService

ACTIVE_JOBS = ("queued", "running", "cancelling")
FINISHED_ACTIONS = ("done", "failed_safe", "cancelled_safe", "not_started")


class ExecutionService:
    def __init__(self, db: Database):
        self.db = db
        self.cleanup = CleanupService(db)
        self.grants = GrantService(db)
        self._worker = threading.local()

    def capabilities(self, root: dict | None = None) -> dict:
        result = {
            "same_volume_move": False, "permanent_delete": False, "cross_volume_move": False,
            "quarantine": False, "recovery": False, "recycle": False,
            "recycle_mode": "unavailable", "automatic_recycle_recovery": False,
            "message": "此位置暂不支持安全操作。" if root else "正在确认此电脑的安全操作能力。",
        }
        if os.name != "nt":
            result["message"] = "当前系统只开放扫描、分析和计划；真实文件操作尚未通过安全验证。"
            return result
        try:
            if root:
                self._require_ntfs(root)
                from file_governance.core.windows_safe_io import WindowsSafeIO
                WindowsSafeIO().probe(root)
                result["message"] = "此位置已通过同盘安全移动和永久删除的基础检查。"
            else:
                result["message"] = "Windows 同盘移动和永久删除可用；每个位置仍会在执行前单独检查。"
            result.update(same_volume_move=True, cross_volume_move=True, permanent_delete=True,
                          quarantine=True, recovery=True, recycle=True, recycle_mode="quarantine_fallback")
        except AppError as exc:
            result["message"] = exc.message
        return result

    def start(self, plan_id: str, grant_id: str, *, actor: str, entry_point: str) -> dict:
        if actor not in ("local_ui_user", "agent", "cli_noninteractive"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "这个主体不能请求执行。", exit_code=4)
        self.reconcile_interrupted()
        plan = self.cleanup.get(plan_id)
        with self.db.read() as conn:
            grant_type = "rule" if conn.execute("SELECT 1 FROM rule_grants WHERE id=?", (grant_id,)).fetchone() else "plan"
        grant = (self.grants.validate_rule(plan_id, grant_id) if grant_type == "rule"
                 else self.grants.validate(plan_id, grant_id, plan["plan_hash"]))
        roots = self._plan_roots(plan)
        for root in roots.values():
            self._require_ntfs(root)
        from file_governance.core.windows_safe_io import WindowsSafeIO
        io = WindowsSafeIO()
        for root in roots.values():
            io.probe(root)
        for item in plan["items"]:
            destination = roots.get(item["destination_root_id"])
            if item["action"] in ("quarantine", "recycle") and destination:
                with self.db.read() as conn:
                    linked = conn.execute("SELECT 1 FROM scan_roots WHERE path=? AND enabled=1 AND removed_at IS NULL",
                                          (destination["path"],)).fetchone()
                if not linked:
                    raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                                   "隔离位置尚未建立恢复记录，未开始操作。", exit_code=5)
            if destination and not self._same_volume(roots[plan["root_id"]], destination):
                # 跨盘在逐项执行时先做完整保真检查；不满足条件的文件在复制前拒绝。
                continue
        report = self.cleanup.dry_run(plan_id, actor=actor, entry_point=entry_point)
        if report["status"] != "ready":
            raise AppError(ErrorCode.CONFLICT, "执行前检查未通过，没有改动文件。",
                           details={"dry_run": report}, exit_code=5)
        job_id = new_id("job")
        now = utc_now()
        with self.db.write() as conn:
            if grant_type == "rule":
                current = conn.execute(
                    """SELECT g.* FROM rule_grants g JOIN rules r ON r.id=g.rule_id
                       WHERE g.id=? AND g.rule_version=r.version AND r.enabled=1""", (grant_id,)
                ).fetchone()
                usage = conn.execute(
                    """SELECT
                       COALESCE(SUM(CASE WHEN status='consumed' THEN 1 ELSE 0 END),0) AS used_items,
                       COALESCE(SUM(CASE WHEN status='consumed' THEN consumed_bytes ELSE 0 END),0) AS used_bytes,
                       COALESCE(SUM(CASE WHEN status IN ('reserved','intent_committed') THEN 1 ELSE 0 END),0) AS reserved_items,
                       COALESCE(SUM(CASE WHEN status IN ('reserved','intent_committed') THEN reserved_bytes ELSE 0 END),0) AS reserved_bytes
                       FROM grant_ledger WHERE grant_id=? AND grant_type='rule'""", (grant_id,)
                ).fetchone()
                lifetime_exceeded = bool(current and (
                    usage["used_items"] + usage["reserved_items"] + len(plan["items"]) > current["lifetime_item_limit"]
                    or usage["used_bytes"] + usage["reserved_bytes"] + plan["logical_selected_bytes"] > current["lifetime_byte_limit"]))
                invalid = (not current or current["status"] != "active" or current["remaining_uses"] < 1
                           or current["version"] != grant["version"] or lifetime_exceeded)
            else:
                current = conn.execute("SELECT * FROM plan_grants WHERE id=?", (grant_id,)).fetchone()
                invalid = (not current or current["status"] != "active" or current["remaining_uses"] != 1
                           or current["version"] != grant["version"] or current["plan_hash"] != plan["plan_hash"])
            if invalid:
                raise AppError(ErrorCode.GRANT_REQUIRED, "许可状态、次数或累计额度已经变化，未开始执行。", exit_code=4)
            active = conn.execute(
                "SELECT id FROM jobs WHERE plan_id=? AND status IN ('queued','running','cancelling')", (plan_id,)
            ).fetchone()
            if active:
                raise AppError(ErrorCode.JOB_ACTIVE, "这份计划已有任务在进行。", exit_code=5)
            token = self.db.next_fencing_token(conn)
            new_version = current["version"] + 1
            table = "rule_grants" if grant_type == "rule" else "plan_grants"
            updated = conn.execute(
                f"""UPDATE {table} SET remaining_uses=remaining_uses-1,version=? WHERE id=? AND version=?
                    AND status='active' AND remaining_uses>0""",
                (new_version, grant_id, current["version"]),
            )
            if updated.rowcount != 1:
                raise AppError(ErrorCode.GRANT_REQUIRED, "许可刚刚被使用或更改，未开始执行。", exit_code=4)
            conn.execute(
                """INSERT INTO jobs(id,job_type,status,plan_id,grant_type,grant_id,total_items,fencing_token,
                   grant_version,result_json,created_at) VALUES(?,'cleanup','queued',?,?,?,?,?,?,'{}',?)""",
                (job_id, plan_id, grant_type, grant_id, len(plan["items"]), token, new_version, now),
            )
            lock_keys = self._lock_keys(plan, roots)
            existing = conn.execute("SELECT lock_key,job_id FROM path_locks").fetchall()
            for key in lock_keys:
                conflict = next((row for row in existing if self._paths_overlap(key, row["lock_key"])), None)
                if conflict:
                    raise AppError(ErrorCode.JOB_ACTIVE, "另一个任务正在处理相关位置，请稍后再试。",
                                   details={"active_job_id": conflict["job_id"]}, exit_code=5)
            for key in lock_keys:
                conn.execute("INSERT INTO path_locks(lock_key,job_id,fencing_token,acquired_at) VALUES(?,?,?,?)",
                             (key, job_id, token, now))
            for item in plan["items"]:
                action_id = new_id("action")
                source_path = str(Path(roots[plan["root_id"]]["path"]).joinpath(*item["relative_path"].split("/")))
                destination_path = None
                if item["destination_root_id"]:
                    destination_path = str(Path(roots[item["destination_root_id"]]["path"]).joinpath(
                        *item["destination_path"].split("/")))
                conn.execute(
                    """INSERT INTO file_actions(id,job_id,plan_item_id,action,state,source_path,destination_path,
                       source_identity,fidelity,created_at,updated_at,state_history_json)
                       VALUES(?,?,?,?,'validated',?,?,?,'full_fidelity',?,?,?)""",
                    (action_id, job_id, item["id"], item["action"], source_path, destination_path,
                     item["expected_identity"], now, now, json.dumps([{"state": "validated", "at": now}])),
                )
                conn.execute(
                    """INSERT INTO grant_ledger(id,grant_type,grant_id,grant_version,job_id,plan_item_id,
                       reservation_id,reserved_bytes,status,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,'reserved',?,?)""",
                    (new_id("ledger"), grant_type, grant_id, new_version, job_id, item["id"], job_id,
                     item["size_bytes"], now, now),
                )
            self._event(conn, grant_id=grant_id, request_id=grant["request_id"], event_type="reserved",
                        actor=actor, reason=f"为任务 {job_id} 预留一次性许可")
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="cleanup_job", object_id=job_id,
                          action="start", result="queued", details=json.dumps({"plan_id": plan_id, "grant_id": grant_id}))
            self._job_event(conn, job_id, "queued", "任务已登记，等待安全检查")
        return self.get(job_id)

    def run(self, job_id: str) -> dict:
        lock = FileLock(str(self.db.config.lock_dir / f"execution-{job_id}.lock"))
        try:
            lock.acquire(timeout=0)
        except Timeout as exc:
            raise AppError(ErrorCode.JOB_ACTIVE, "这个任务已由另一个进程接手。", exit_code=5) from exc
        try:
            self._worker.token = self.get(job_id)["fencing_token"]
            return self._run_locked(job_id)
        except AppError as exc:
            return self._abort(job_id, exc.message)
        except Exception:
            return self._abort(job_id, "任务遇到未预期问题，已停止后续操作并保留核对记录。")
        finally:
            lock.release()
            self._worker.token = None

    def _abort(self, job_id: str, message: str) -> dict:
        now = utc_now()
        with self.db.write() as conn:
            job = conn.execute("SELECT status,fencing_token FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not job or job["status"] not in ACTIVE_JOBS or job["fencing_token"] != self._worker.token:
                return self.get(job_id)
            actions = conn.execute("SELECT id,state FROM file_actions WHERE job_id=?", (job_id,)).fetchall()
            for action in actions:
                if action["state"] == "validated":
                    self._update_action(conn, action["id"], "not_started", message)
                elif action["state"] not in FINISHED_ACTIONS:
                    self._update_action(conn, action["id"], "needs_reconciliation", message)
                    conn.execute("UPDATE grant_ledger SET status='reconciled',updated_at=? WHERE job_id=? AND plan_item_id=("
                                 "SELECT plan_item_id FROM file_actions WHERE id=?)", (now, job_id, action["id"]))
            conn.execute("UPDATE grant_ledger SET status='released',released_bytes=reserved_bytes,updated_at=? "
                         "WHERE job_id=? AND status='reserved'", (now, job_id))
            self._job_event(conn, job_id, "stopped", message)
        return self._finish(job_id, forced_message=message)

    def _run_locked(self, job_id: str) -> dict:
        job = self.get(job_id)
        plan = self.cleanup.get(job["plan_id"])
        roots = self._plan_roots(plan)
        latest = plan["latest_dry_run"]
        if not latest or latest["status"] != "ready" or latest["plan_hash"] != plan["plan_hash"]:
            return self._finish_without_changes(job_id, "执行前的检查记录已经失效，请重新检查。")
        checks = {item["plan_item_id"]: item for item in latest["items"]}
        from file_governance.core.windows_safe_io import WindowsSafeIO
        io = WindowsSafeIO()
        with self.db.write() as conn:
            self._assert_fence(conn, job_id)
            conn.execute("UPDATE jobs SET status='running',started_at=? WHERE id=? AND status='queued'",
                         (utc_now(), job_id))
            self._job_event(conn, job_id, "running", "开始逐项处理；每项前后都会再次核对")
        stop_after_item = False
        for item in plan["items"]:
            system_call_started = False
            try:
                self._checkpoint(job_id)
                self._begin_item(job_id, item)
                source = io.open_source(roots[plan["root_id"]], item, checks[item["id"]]["source_ancestors"])
                try:
                    if item["action"] == "delete_permanently":
                        self._checkpoint(job_id, allow_cancel=False)
                        system_call_started = True
                        io.delete_permanently(source)
                        destination_identity = None
                    else:
                        destination_root = roots[item["destination_root_id"]]
                        destination_parent = io.open_parent_chain(
                            destination_root, "/".join(item["destination_path"].split("/")[:-1]),
                            checks[item["id"]]["destination_ancestors"],
                        )
                        try:
                            if self._same_volume(roots[plan["root_id"]], destination_root):
                                self._checkpoint(job_id, allow_cancel=False)
                                system_call_started = True
                                destination_identity = io.rename_same_volume(
                                    source, destination_parent, item["destination_path"].split("/")[-1]
                                ).identity
                            else:
                                destination_identity = io.move_cross_volume(
                                    source, destination_parent, item["destination_path"].split("/")[-1],
                                    record_stage=lambda stage, evidence: self._advance_item(
                                        job_id, item, stage, evidence
                                    ),
                                    checkpoint=lambda: self._checkpoint(job_id),
                                ).identity
                        finally:
                            for handle in reversed(destination_parent):
                                handle.close()
                finally:
                    source.close()
                self._complete_item(job_id, item, destination_identity)
            except AppError as exc:
                if exc.code in (ErrorCode.GRANT_REVOKED, ErrorCode.GRANT_EXPIRED,
                                ErrorCode.GRANT_REQUIRED, ErrorCode.JOB_ACTIVE):
                    stop_after_item = True
                if exc.code == ErrorCode.CONFLICT and self.get(job_id)["cancel_requested"]:
                    stop_after_item = True
                reconciliation = system_call_started or bool(exc.details.get("reconciliation_required"))
                self._fail_item(job_id, item, exc, reconciliation=reconciliation)
                if reconciliation:
                    stop_after_item = True
                if stop_after_item:
                    break
            except Exception as exc:
                self._fail_item(job_id, item, AppError(ErrorCode.INTERNAL_ERROR,
                                                       "遇到未预期问题，需要核对后再继续。"), reconciliation=True)
                stop_after_item = True
                break
        return self._finish(job_id)

    def get(self, job_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise AppError(ErrorCode.NOT_FOUND, "没有找到这个任务。", exit_code=3)
            actions = conn.execute(
                """SELECT id,plan_item_id,action,state,source_path,destination_path,source_identity,
                   destination_identity,temporary_path,content_hash AS verification_sha256,copy_verified_at,destination_committed_at,
                   source_removed_at,result,error_code,error_message,created_at,updated_at
                   FROM file_actions WHERE job_id=? ORDER BY created_at,id""", (job_id,)
            ).fetchall()
        item = dict(row)
        item["result"] = json.loads(item.pop("result_json"))
        item["cancel_requested"] = bool(item["cancel_requested"])
        item["actions"] = [dict(action) for action in actions]
        return item

    def list(self, limit: int = 100) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT id FROM jobs WHERE job_type='cleanup' ORDER BY created_at DESC,id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self.get(row["id"]) for row in rows]

    def export(self, job_id: str, output_format: str = "json") -> dict[str, str]:
        job = self.get(job_id)
        if job["job_type"] != "cleanup":
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个文件处理任务。", exit_code=3)
        with self.db.read() as conn:
            table = "rule_grants" if job.get("grant_type") == "rule" else "plan_grants"
            grant = conn.execute(f"SELECT request_id FROM {table} WHERE id=?", (job.get("grant_id"),)).fetchone()
        exported_at = utc_now()
        request_id = grant["request_id"] if grant else None
        envelope = {
            "schema_version": 1,
            "exported_at": exported_at,
            "job": job,
            "request_id": request_id,
        }
        if output_format == "json":
            return {
                "file_name": f"file-operation-{job_id}.json",
                "media_type": "application/json;charset=utf-8",
                "content": json.dumps(envelope, ensure_ascii=False, indent=2),
            }
        if output_format != "csv":
            raise AppError(ErrorCode.VALIDATION_ERROR, "记录只能导出为 JSON 或 CSV。")
        output = io.StringIO(newline="")
        fields = [
            "schema_version", "exported_at", "job_id", "plan_id", "grant_id", "request_id",
            "job_status", "action_id", "plan_item_id", "action", "state", "source_path",
            "destination_path", "result", "error_code", "error_message", "created_at", "updated_at",
        ]
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        for action in job["actions"]:
            writer.writerow({
                "schema_version": 1,
                "exported_at": exported_at,
                "job_id": job_id,
                "plan_id": job.get("plan_id"),
                "grant_id": job.get("grant_id"),
                "request_id": request_id,
                "job_status": job["status"],
                **{field: action.get(field) for field in fields[7:]},
            })
        return {
            "file_name": f"file-operation-{job_id}.csv",
            "media_type": "text/csv;charset=utf-8",
            "content": "﻿" + output.getvalue(),
        }

    def list_recovery(self) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute(
                """SELECT r.*,a.job_id,a.action,a.destination_identity,a.error_code FROM recovery_records r
                   JOIN file_actions a ON a.id=r.file_action_id ORDER BY r.created_at DESC"""
            ).fetchall()
        return [dict(row) for row in rows]

    def reconcile_interrupted(self) -> None:
        gate = FileLock(str(self.db.config.lock_dir / "execution-reconcile.gate"))
        with gate:
            with self.db.read() as conn:
                candidates = conn.execute(
                    "SELECT id,status,created_at FROM jobs WHERE job_type='cleanup' AND status IN ('queued','running','cancelling')"
                ).fetchall()
            now_utc = datetime.now(timezone.utc)
            for candidate in candidates:
                if (candidate["status"] == "queued"
                        and now_utc - datetime.fromisoformat(candidate["created_at"]) < timedelta(minutes=5)):
                    continue
                job_id = candidate["id"]
                lock = FileLock(str(self.db.config.lock_dir / f"execution-{job_id}.lock"))
                try:
                    lock.acquire(timeout=0)
                except Timeout:
                    continue
                try:
                    now = utc_now()
                    with self.db.write() as conn:
                        current = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
                        if not current or current["status"] not in ACTIVE_JOBS:
                            continue
                        actions = conn.execute("SELECT id,state FROM file_actions WHERE job_id=?", (job_id,)).fetchall()
                        for action in actions:
                            if action["state"] in ("validated",):
                                state = "not_started"
                            elif action["state"] in FINISHED_ACTIONS:
                                continue
                            else:
                                state = "needs_reconciliation"
                            self._update_action(conn, action["id"], state,
                                                "上次任务中断，需要核对实际文件后再继续。" if state == "needs_reconciliation" else None)
                        conn.execute("UPDATE grant_ledger SET status='released',released_bytes=reserved_bytes,updated_at=? "
                                     "WHERE job_id=? AND status='reserved'", (now, job_id))
                        conn.execute("UPDATE grant_ledger SET status='reconciled',updated_at=? "
                                     "WHERE job_id=? AND status='intent_committed'", (now, job_id))
                        conn.execute("DELETE FROM path_locks WHERE job_id=?", (job_id,))
                        new_token = self.db.next_fencing_token(conn)
                        conn.execute("""UPDATE jobs SET status='interrupted',fencing_token=?,completed_at=?,error_summary=?,
                                        result_json=? WHERE id=?""",
                                     (new_token, now, "任务曾中断，已停止后续操作；请核对每项实际状态。",
                                      json.dumps({"status": "interrupted", "needs_user_review": True}), job_id))
                        self._job_event(conn, job_id, "interrupted", "任务中断，已保留现场并停止自动续做")
                finally:
                    lock.release()

    def _finish_without_changes(self, job_id: str, message: str) -> dict:
        with self.db.write() as conn:
            current = conn.execute("SELECT fencing_token FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not current or current["fencing_token"] != self._worker.token:
                return self.get(job_id)
            conn.execute("UPDATE file_actions SET state='not_started',updated_at=? WHERE job_id=? AND state='validated'",
                         (utc_now(), job_id))
            conn.execute("UPDATE grant_ledger SET status='released',released_bytes=reserved_bytes,updated_at=? "
                         "WHERE job_id=? AND status='reserved'", (utc_now(), job_id))
        return self._finish(job_id, forced_message=message)

    def _begin_item(self, job_id: str, item: dict) -> None:
        now = utc_now()
        with self.db.write() as conn:
            self._assert_fence(conn, job_id)
            row = conn.execute("SELECT id,state_history_json FROM file_actions WHERE job_id=? AND plan_item_id=?",
                               (job_id, item["id"])).fetchone()
            if not row or conn.execute("SELECT 1 FROM file_actions WHERE id=? AND state='validated'", (row["id"],)).fetchone() is None:
                raise AppError(ErrorCode.CONFLICT, "这个文件已有处理记录，不会重复操作。", exit_code=5)
            history = json.loads(row["state_history_json"]) + [{"state": "intent_committed", "at": now}]
            conn.execute("""UPDATE file_actions SET state='intent_committed',state_version=state_version+1,
                            state_history_json=?,updated_at=? WHERE id=? AND state='validated'""",
                         (json.dumps(history), now, row["id"]))
            conn.execute("UPDATE grant_ledger SET status='intent_committed',updated_at=? "
                         "WHERE job_id=? AND plan_item_id=? AND status='reserved'", (now, job_id, item["id"]))

    def _advance_item(self, job_id: str, item: dict, stage: str, evidence: dict[str, object]) -> None:
        transitions = {
            "copying": ("intent_committed", "temporary_path"),
            "copy_verified": ("copying", "copy_verified_at"),
            "destination_committed": ("copy_verified", "destination_committed_at"),
            "source_removed": ("destination_committed", "source_removed_at"),
        }
        if stage not in transitions:
            raise AppError(ErrorCode.INTERNAL_ERROR, "任务阶段无法识别，已停止后续操作。", exit_code=5)
        expected, timestamp_column = transitions[stage]
        now = utc_now()
        with self.db.write() as conn:
            self._assert_fence(conn, job_id, allow_cancel=stage == "copying")
            action = conn.execute("SELECT * FROM file_actions WHERE job_id=? AND plan_item_id=? AND state=?",
                                  (job_id, item["id"], expected)).fetchone()
            if not action:
                raise AppError(ErrorCode.CONFLICT, "文件处理阶段已经变化，需要核对后再继续。", exit_code=5)
            history = json.loads(action["state_history_json"]) + [{"state": stage, "at": now}]
            assignments = ["state=?", "state_version=state_version+1", "state_history_json=?",
                           f"{timestamp_column}=?", "updated_at=?"]
            values: list[object] = [stage, json.dumps(history), now, now]
            if "temporary_path" in evidence:
                assignments.append("temporary_path=?")
                values.append(str(evidence["temporary_path"]))
            if "verification_sha256" in evidence:
                assignments.append("content_hash=?")
                values.append(str(evidence["verification_sha256"]))
            if "destination_identity" in evidence:
                assignments.append("destination_identity=?")
                values.append(str(evidence["destination_identity"]))
            values.append(action["id"])
            conn.execute(f"UPDATE file_actions SET {','.join(assignments)} WHERE id=? AND state=?", (*values, expected))
            stage_messages = {
                "copying": "正在复制并保留原文件",
                "copy_verified": "临时副本的内容、权限和属性已核对",
                "destination_committed": "目标文件已完整保存，原文件仍保留",
                "source_removed": "目标已确认完整，原位置已清理",
            }
            self._job_event(conn, job_id, stage, f"{item['relative_path']}：{stage_messages[stage]}")

    def _complete_item(self, job_id: str, item: dict, destination_identity: str | None) -> None:
        now = utc_now()
        with self.db.write() as conn:
            self._assert_fence(conn, job_id, allow_cancel=False)
            action = conn.execute("SELECT * FROM file_actions WHERE job_id=? AND plan_item_id=? "
                                  "AND state IN ('intent_committed','source_removed')",
                                  (job_id, item["id"])).fetchone()
            if not action:
                raise AppError(ErrorCode.CONFLICT, "文件处理结果无法安全登记，需要核对。", exit_code=5)
            history = json.loads(action["state_history_json"]) + [{"state": "done", "at": now}]
            conn.execute("""UPDATE file_actions SET state='done',state_version=state_version+1,destination_identity=?,
                            result='success',updated_at=?,state_history_json=? WHERE id=?""",
                         (destination_identity, now, json.dumps(history), action["id"]))
            conn.execute("""UPDATE grant_ledger SET status='consumed',consumed_bytes=reserved_bytes,updated_at=?
                            WHERE job_id=? AND plan_item_id=? AND status='intent_committed'""",
                         (now, job_id, item["id"]))
            if item["action"] in ("move", "quarantine", "recycle"):
                root = self._root_for_plan_item(item)
                destination_root = self._root(item["destination_root_id"], item["action"])
                current_root_id = destination_root["id"]
                if item["action"] in ("quarantine", "recycle"):
                    linked = conn.execute("SELECT id FROM scan_roots WHERE path=? AND enabled=1 AND removed_at IS NULL",
                                          (destination_root["path"],)).fetchone()
                    if not linked:
                        raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED, "隔离位置缺少恢复所需的扫描记录，需要核对。", exit_code=5)
                    current_root_id = linked["id"]
                conn.execute(
                    """INSERT INTO recovery_records(id,file_action_id,original_path,current_path,status,capability,
                       conflict_json,created_at,original_root_id,current_root_id,original_relative_path,current_relative_path)
                       VALUES(?,?,?,?,'available','move_back','{}',?,?,?,?,?)""",
                    (new_id("recovery"), action["id"], action["source_path"], action["destination_path"], now,
                     root["id"], current_root_id, item["relative_path"], item["destination_path"]),
                )
                recovery_id = item.get("evidence", {}).get("recovery_record_id")
                if recovery_id:
                    conn.execute("UPDATE recovery_records SET status='recovered',recovered_at=? WHERE id=? AND status='available'",
                                 (now, recovery_id))
            self._job_event(conn, job_id, "item_completed", f"已处理：{item['relative_path']}")
            self._update_progress(conn, job_id)

    def _fail_item(self, job_id: str, item: dict, exc: AppError, *, reconciliation: bool) -> None:
        now = utc_now()
        with self.db.write() as conn:
            current_job = conn.execute("SELECT fencing_token,cancel_requested,grant_id FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not current_job or current_job["fencing_token"] != self._worker.token:
                return
            action = conn.execute("SELECT * FROM file_actions WHERE job_id=? AND plan_item_id=?",
                                  (job_id, item["id"])).fetchone()
            if action and action["state"] not in FINISHED_ACTIONS:
                state = ("needs_reconciliation" if reconciliation else
                         "cancelled_safe" if current_job["cancel_requested"] else "failed_safe")
                history = json.loads(action["state_history_json"]) + [{"state": state, "at": now}]
                conn.execute("""UPDATE file_actions SET state=?,state_version=state_version+1,error_code=?,error_message=?,
                                result=?,state_history_json=?,updated_at=? WHERE id=?""",
                             (state, str(exc.code), exc.message,
                              "needs_reconciliation" if reconciliation else state,
                              json.dumps(history), now, action["id"]))
            conn.execute("""UPDATE grant_ledger SET status=?,released_bytes=?,updated_at=?
                            WHERE job_id=? AND plan_item_id=? AND status IN ('reserved','intent_committed')""",
                         ("reconciled" if reconciliation else "released", 0 if reconciliation else item["size_bytes"],
                          now, job_id, item["id"]))
            self._event(conn, grant_id=current_job["grant_id"], request_id=None, event_type="execution_item_failed",
                        actor="system_executor", reason=f"{item['relative_path']}：{exc.message}")
            self._job_event(conn, job_id, "item_failed" if not reconciliation else "needs_reconciliation",
                            f"{item['relative_path']}：{exc.message}")
            self._update_progress(conn, job_id)

    def _checkpoint(self, job_id: str, *, allow_cancel: bool = True) -> None:
        with self.db.write() as conn:
            self._assert_fence(conn, job_id, allow_cancel=allow_cancel)

    def _assert_fence(self, conn, job_id: str, *, allow_cancel: bool = True) -> None:
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not job or job["status"] not in ACTIVE_JOBS or job["fencing_token"] != self._worker.token:
            raise AppError(ErrorCode.JOB_ACTIVE, "任务已不再有效，停止后续操作。", exit_code=5)
        locks = conn.execute("SELECT COUNT(*) FROM path_locks WHERE job_id=? AND fencing_token=?",
                             (job_id, job["fencing_token"])).fetchone()[0]
        if locks < 1:
            raise AppError(ErrorCode.JOB_ACTIVE, "任务的位置锁已经失效，停止后续操作。", exit_code=5)
        if allow_cancel and job["cancel_requested"]:
            raise AppError(ErrorCode.CONFLICT, "已请求停止，后续文件不会处理。", exit_code=5)
        table = "rule_grants" if job["grant_type"] == "rule" else "plan_grants"
        grant = conn.execute(f"SELECT * FROM {table} WHERE id=?", (job["grant_id"],)).fetchone()
        if not grant or grant["version"] != job["grant_version"]:
            raise AppError(ErrorCode.GRANT_REVOKED, "许可已暂停、撤销或变化，后续文件不会处理。", exit_code=4)
        if grant["status"] != "active":
            raise AppError(ErrorCode.GRANT_REVOKED, "许可已暂停或撤销，后续文件不会处理。", exit_code=4)
        if job["grant_type"] == "rule":
            rule = conn.execute("SELECT version,enabled FROM rules WHERE id=?", (grant["rule_id"],)).fetchone()
            if not rule or not rule["enabled"] or rule["version"] != grant["rule_version"]:
                raise AppError(ErrorCode.GRANT_REVOKED, "规则已经修改或停用，后续文件不会处理。", exit_code=4)

    def _finish(self, job_id: str, forced_message: str | None = None) -> dict:
        now = utc_now()
        with self.db.write() as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not job:
                raise AppError(ErrorCode.NOT_FOUND, "没有找到这个任务。", exit_code=3)
            if job["status"] not in ACTIVE_JOBS or job["fencing_token"] != self._worker.token:
                return self.get(job_id)
            conn.execute("""UPDATE file_actions SET state='not_started',updated_at=? WHERE job_id=? AND state='validated'""",
                         (now, job_id))
            conn.execute("""UPDATE grant_ledger SET status='released',released_bytes=reserved_bytes,updated_at=?
                            WHERE job_id=? AND status='reserved'""", (now, job_id))
            rows = conn.execute("SELECT state,COUNT(*) AS count FROM file_actions WHERE job_id=? GROUP BY state",
                                (job_id,)).fetchall()
            counts = {row["state"]: row["count"] for row in rows}
            done = counts.get("done", 0)
            reconciliation = counts.get("needs_reconciliation", 0)
            total = job["total_items"]
            if reconciliation:
                status = "needs_reconciliation"
                message = "有些文件需要核对，已停止后续操作。请查看每项记录，不会自动重试。"
            elif done == total:
                status, message = "completed", "全部文件已按许可处理完成。"
            elif done:
                status, message = "partial_success", f"已处理 {done} 个文件，其余未处理；请查看每项原因。"
            elif job["cancel_requested"]:
                status, message = "cancelled_safe", "任务已停止，没有文件被处理。"
            else:
                status = "failed"
                message = "没有文件被处理。请查看原因；许可已返还，可在解决问题后重试。"
            if forced_message:
                message = forced_message
            changed_or_uncertain = done + reconciliation
            if not changed_or_uncertain:
                table = "rule_grants" if job["grant_type"] == "rule" else "plan_grants"
                conn.execute(f"UPDATE {table} SET remaining_uses=remaining_uses+1,version=version+1 WHERE id=?",
                             (job["grant_id"],))
                self._event(conn, grant_id=job["grant_id"], request_id=None, event_type="released",
                            actor="system_executor", reason="没有文件发生变化，一次性许可已返还")
            else:
                self._event(conn, grant_id=job["grant_id"], request_id=None, event_type="consumed",
                            actor="system_executor", reason=f"任务实际处理 {done} 个文件，{reconciliation} 个需要核对")
            result = {"status": status, "message": message, "total": total, "completed": done,
                      "needs_reconciliation": reconciliation, "counts": counts, "files_changed": done > 0}
            conn.execute("DELETE FROM path_locks WHERE job_id=? AND fencing_token=?", (job_id, job["fencing_token"]))
            conn.execute("""UPDATE jobs SET status=?,progress=1,processed_items=?,completed_at=?,result_json=?,
                            error_summary=? WHERE id=? AND fencing_token=?""",
                         (status, total, now, json.dumps(result, ensure_ascii=False),
                          None if status == "completed" else message, job_id, job["fencing_token"]))
            plan_status = "completed" if status == "completed" else "partial" if done else status
            conn.execute("UPDATE cleanup_plans SET status=? WHERE id=?", (plan_status, job["plan_id"]))
            self.db.audit(conn, actor="system_executor", entry_point="local_service", object_type="cleanup_job",
                          object_id=job_id, action="finish", result=status, details=json.dumps(result, ensure_ascii=False))
            self._job_event(conn, job_id, status, message)
        return self.get(job_id)

    def _update_progress(self, conn, job_id: str) -> None:
        row = conn.execute("""SELECT COUNT(*) AS total,SUM(CASE WHEN state IN ('done','failed_safe',
                              'needs_reconciliation','not_started','cancelled_safe') THEN 1 ELSE 0 END) AS processed,
                              SUM(CASE WHEN state='done' THEN 1 ELSE 0 END) AS done
                              FROM file_actions WHERE job_id=?""", (job_id,)).fetchone()
        total = row["total"] or 1
        processed = row["processed"] or 0
        conn.execute("UPDATE jobs SET progress=?,processed_items=? WHERE id=?", (processed / total, processed, job_id))

    def _plan_roots(self, plan: dict) -> dict[str, dict]:
        roots = {plan["root_id"]: self._root(plan["root_id"], "plan")}
        for item in plan["items"]:
            if item["destination_root_id"]:
                roots[item["destination_root_id"]] = self._root(item["destination_root_id"], item["action"])
        return roots

    def _root_for_plan_item(self, item: dict) -> dict:
        return self._root(item["root_id"], "plan")

    def _root(self, root_id: str, action: str) -> dict:
        table = "quarantine_roots" if action in ("quarantine", "recycle") else "scan_roots"
        with self.db.read() as conn:
            row = conn.execute(f"SELECT * FROM {table} WHERE id=? AND enabled=1", (root_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到可用的文件位置。", exit_code=3)
        return dict(row)

    @staticmethod
    def _same_volume(source: dict, destination: dict) -> bool:
        try:
            return os.stat(source["path"]).st_dev == os.stat(destination["path"]).st_dev
        except OSError:
            return False

    @staticmethod
    def _require_ntfs(root: dict) -> None:
        if os.name != "nt":
            raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED, "此位置暂不支持安全操作，文件没有被改动。", exit_code=5)
        path = os.path.normcase(os.path.abspath(root["path"]))
        candidates = []
        for volume in list_volumes():
            mount = os.path.normcase(os.path.abspath(volume["mountpoint"]))
            try:
                inside = os.path.commonpath([path, mount]) == mount
            except ValueError:
                inside = False
            if inside:
                candidates.append((len(mount), volume))
        if not candidates or max(candidates, key=lambda item: item[0])[1]["filesystem"].lower() != "ntfs":
            raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                           "这个位置所在的磁盘尚未通过安全操作验证，文件没有被改动。", exit_code=5)

    @staticmethod
    def _lock_keys(plan: dict, roots: dict[str, dict]) -> list[str]:
        keys = set()
        for item in plan["items"]:
            source = os.path.normcase(str(Path(roots[plan["root_id"]]["path"]).joinpath(
                *item["relative_path"].split("/"))))
            keys.add(source)
            if item["destination_root_id"]:
                destination = os.path.normcase(str(Path(roots[item["destination_root_id"]]["path"]).joinpath(
                    *item["destination_path"].split("/"))))
                keys.add(destination)
        return sorted(keys)

    @staticmethod
    def _paths_overlap(first: str, second: str) -> bool:
        return first == second or first.startswith(second.rstrip("\\/") + os.sep) or second.startswith(
            first.rstrip("\\/") + os.sep)

    def _update_action(self, conn, action_id: str, state: str, error: str | None) -> None:
        row = conn.execute("SELECT state_history_json FROM file_actions WHERE id=?", (action_id,)).fetchone()
        history = json.loads(row[0]) + [{"state": state, "at": utc_now()}]
        conn.execute("""UPDATE file_actions SET state=?,state_version=state_version+1,state_history_json=?,
                        error_message=COALESCE(?,error_message),updated_at=? WHERE id=?""",
                     (state, json.dumps(history), error, utc_now(), action_id))

    @staticmethod
    def _job_event(conn, job_id: str, event_type: str, message: str) -> None:
        conn.execute("INSERT INTO job_events(job_id,event_type,message,created_at) VALUES(?,?,?,?)",
                     (job_id, event_type, message, utc_now()))

    @staticmethod
    def _event(conn, *, event_type: str, actor: str, grant_id: str | None, request_id: str | None, reason: str) -> None:
        grant_type = ("rule" if grant_id and grant_id.startswith("rulegrant_") else "plan") if grant_id else None
        conn.execute("""INSERT INTO grant_events(id,grant_type,grant_id,request_id,event_type,actor,reason,created_at)
                        VALUES(?,?,?,?,?,?,?,?)""",
                     (new_id("gevent"), grant_type, grant_id, request_id, event_type, actor, reason, utc_now()))
