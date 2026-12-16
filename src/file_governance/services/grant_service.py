from __future__ import annotations

import fnmatch
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

import jcs

from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now
from file_governance.services.cleanup_service import plan_digest

ACTION_LABELS = {"move": "移动到指定位置", "quarantine": "移入隔离区", "recycle": "移入可恢复回收区", "delete_permanently": "永久删除"}
CHALLENGE_TTL_MINUTES = 5


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expired(value: str) -> bool:
    return datetime.fromisoformat(value) <= _now()


def _display_hash(display: dict) -> str:
    return hashlib.sha256(jcs.canonicalize(display)).hexdigest()


def _rule_path_matches(path: str, pattern: str) -> bool:
    """“**/”同时包含当前位置和所有子目录，展示与执行共用同一判断。"""
    return fnmatch.fnmatch(path, pattern) or (
        pattern.startswith("**/") and fnmatch.fnmatch(path, pattern[3:])
    )


class GrantService:
    def __init__(self, db: Database):
        self.db = db

    def request(self, plan_id: str, *, requester: str, entry_point: str, reason: str = "") -> dict:
        if requester not in ("agent", "cli_noninteractive", "local_ui_user"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "这个主体不能申请操作许可。", exit_code=4)
        plan = self._plan(plan_id)
        if _expired(plan["expires_at"]):
            raise AppError(ErrorCode.CONFLICT, "这份计划已经过期，请重新生成。", exit_code=5)
        scope = self._scope(plan)
        display = self._display(plan, scope)
        request_id = new_id("authreq")
        now = _now()
        expires = min(datetime.fromisoformat(plan["expires_at"]), now + timedelta(hours=1))
        with self.db.write() as conn:
            conn.execute(
                """INSERT INTO authorization_requests
                   (id,request_type,scope_json,plan_hash,display_hash,requester,reason,status,version,created_at,expires_at)
                   VALUES(?,'plan',?,?,?,?,?,'pending',1,?,?)""",
                (request_id, json.dumps(scope, ensure_ascii=False), plan["plan_hash"], _display_hash(display),
                 requester, reason.strip()[:2000], now.isoformat(), expires.isoformat()),
            )
            self._event(conn, request_id=request_id, event_type="requested", actor=requester,
                        reason=reason.strip()[:2000] or "申请处理计划")
            self.db.audit(conn, actor=requester, entry_point=entry_point, object_type="authorization_request",
                          object_id=request_id, action="request", result="success",
                          details=json.dumps({"plan_id": plan_id, "plan_hash": plan["plan_hash"]}))
        return self.get_request(request_id)

    def request_rule(self, rule_id: str, *, source_root_id: str, target_root_id: str | None,
                     actions: list[str], per_job_item_limit: int, per_job_byte_limit: int,
                     lifetime_item_limit: int, lifetime_byte_limit: int, uses: int,
                     ttl_minutes: int, requester: str, entry_point: str, reason: str = "") -> dict:
        """申请可重复规则许可；只开放可再生缓存和明确临时文件。"""
        if requester not in ("agent", "cli_noninteractive", "local_ui_user"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "这个主体不能申请操作许可。", exit_code=4)
        rule = self._rule(rule_id)
        repeatable = {"cache", "temporary", "logs", "generated", "build_cache"}
        if not rule["enabled"] or rule["rule_type"] not in repeatable:
            raise AppError(ErrorCode.PERMISSION_DENIED, "只有明确的缓存、临时文件或生成文件规则可以申请重复许可。", exit_code=4)
        if rule["condition"].get("category") in ("personal", "document", "documents"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "个人文件需要逐次核对，不能使用重复许可。", exit_code=4)
        if not actions or set(actions) - {"move", "quarantine"}:
            raise AppError(ErrorCode.PERMISSION_DENIED, "重复许可只允许移动或隔离，永久删除必须逐次批准。", exit_code=4)
        if rule["condition"].get("root_id") != source_root_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "规则与所选来源位置不一致。", exit_code=2)
        declared = rule["action"].get("actions", [rule["action"].get("type")])
        if not set(actions).issubset(set(declared)):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "申请的处理方式超出了规则本身。", exit_code=2)
        limits = (per_job_item_limit, per_job_byte_limit, lifetime_item_limit, lifetime_byte_limit, uses)
        if any(not isinstance(value, int) or isinstance(value, bool) or value <= 0 for value in limits):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "许可数量、容量和次数都必须是大于零的整数。", exit_code=2)
        if per_job_item_limit > lifetime_item_limit or per_job_byte_limit > lifetime_byte_limit:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "单次上限不能大于累计上限。", exit_code=2)
        if per_job_item_limit > 1000 or uses > 100 or not 5 <= ttl_minutes <= 30 * 24 * 60:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "重复许可最多 100 次，有效期最长 30 天。", exit_code=2)
        now = _now()
        expires = now + timedelta(minutes=ttl_minutes)
        scope = {
            "rule_id": rule_id, "rule_version": rule["version"], "source_root_id": source_root_id,
            "target_root_id": target_root_id, "actions": sorted(set(actions)),
            "per_job_item_limit": per_job_item_limit, "per_job_byte_limit": per_job_byte_limit,
            "lifetime_item_limit": lifetime_item_limit, "lifetime_byte_limit": lifetime_byte_limit,
            "uses": uses, "approved_expires_at": expires.isoformat(),
        }
        subject_hash = self._rule_digest(rule)
        display = self._rule_display(rule, scope)
        request_id = new_id("authreq")
        with self.db.write() as conn:
            conn.execute(
                """INSERT INTO authorization_requests
                   (id,request_type,scope_json,plan_hash,rule_id,rule_version,display_hash,requester,reason,
                    status,version,created_at,expires_at) VALUES(?,'rule',?,NULL,?,?,?,?,?,'pending',1,?,?)""",
                (request_id, json.dumps(scope, ensure_ascii=False), rule_id, rule["version"],
                 _display_hash(display), requester, reason.strip()[:2000], now.isoformat(), expires.isoformat()),
            )
            self._event(conn, request_id=request_id, event_type="requested", actor=requester,
                        reason=reason.strip()[:2000] or "申请重复处理规则")
            self.db.audit(conn, actor=requester, entry_point=entry_point, object_type="authorization_request",
                          object_id=request_id, action="request_rule", result="success",
                          details=json.dumps({"rule_id": rule_id, "rule_version": rule["version"]}))
        return self.get_request(request_id)

    def list_requests(self, status: str | None = None, limit: int = 100) -> list[dict]:
        query = "SELECT id FROM authorization_requests"
        params: list[Any] = []
        if status:
            query += " WHERE status=?"
            params.append(status)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(min(max(limit, 1), 200))
        with self.db.read() as conn:
            ids = [row[0] for row in conn.execute(query, params).fetchall()]
        return [self.get_request(request_id) for request_id in ids]

    def get_request(self, request_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM authorization_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个许可申请。", exit_code=3)
        item = dict(row)
        item["scope"] = json.loads(item.pop("scope_json"))
        if item["request_type"] == "rule":
            rule = self._rule(item["rule_id"])
            display = self._rule_display(rule, item["scope"])
            item["subject_hash"] = self._rule_digest(rule)
            item["display_valid"] = (item["rule_version"] == rule["version"] and rule["enabled"]
                                     and item["subject_hash"] == self._rule_digest(rule)
                                     and item["display_hash"] == _display_hash(display))
        else:
            plan = self._plan(item["scope"]["plan_id"])
            display = self._display(plan, item["scope"])
            item["subject_hash"] = plan["plan_hash"]
            item["display_valid"] = (item["plan_hash"] == plan["plan_hash"]
                                     and item["display_hash"] == _display_hash(display))
        item["display"] = display
        item["effective_status"] = "expired" if item["status"] == "pending" and _expired(item["expires_at"]) else item["status"]
        return item

    def create_challenge(self, request_id: str, *, actor: str, entry_point: str) -> dict:
        self._require_local_user(actor, entry_point, request_id, "create_challenge")
        request = self.get_request(request_id)
        if request["effective_status"] != "pending" or not request["display_valid"]:
            raise AppError(ErrorCode.CHALLENGE_INVALID, "许可申请已变化或失效，请重新申请。", exit_code=4)
        challenge_id = new_id("approval")
        now = _now()
        expires = min(now + timedelta(minutes=CHALLENGE_TTL_MINUTES), datetime.fromisoformat(request["expires_at"]))
        with self.db.write() as conn:
            current = conn.execute("SELECT status,version,expires_at FROM authorization_requests WHERE id=?",
                                   (request_id,)).fetchone()
            if (not current or current["status"] != "pending" or current["version"] != request["version"]
                    or _expired(current["expires_at"])):
                raise AppError(ErrorCode.CHALLENGE_INVALID, "许可申请已变化，请刷新后重试。", exit_code=4)
            conn.execute("UPDATE approval_challenges SET consumed_at=? WHERE request_id=? AND consumed_at IS NULL",
                         (now.isoformat(), request_id))
            conn.execute(
                """INSERT INTO approval_challenges
                   (id,request_id,request_version,subject_hash,display_hash,created_at,expires_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (challenge_id, request_id, request["version"], request["subject_hash"], request["display_hash"],
                 now.isoformat(), expires.isoformat()),
            )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="authorization_request",
                          object_id=request_id, action="create_approval_challenge", result="success")
        return {"challenge_id": challenge_id, "request_id": request_id, "request_version": request["version"],
                "plan_hash": request["plan_hash"], "subject_hash": request["subject_hash"], "display_hash": request["display_hash"],
                "display": request["display"], "expires_at": expires.isoformat()}

    def approve(self, request_id: str, challenge_id: str, display_hash: str, *, actor: str, entry_point: str) -> dict:
        self._require_local_user(actor, entry_point, request_id, "approve")
        preview = self.get_request(request_id)
        if preview["effective_status"] != "pending" or not preview["display_valid"] or display_hash != preview["display_hash"]:
            self._denial(request_id, actor, "展示内容或申请状态已经变化")
            raise AppError(ErrorCode.CHALLENGE_INVALID, "展示内容已经变化，请重新核对后再批准。", exit_code=4)
        if preview["request_type"] == "rule":
            return self._approve_rule(preview, challenge_id, display_hash, actor=actor, entry_point=entry_point)
        grant_id = new_id("grant")
        now = _now().isoformat()
        with self.db.write() as conn:
            request = conn.execute("SELECT * FROM authorization_requests WHERE id=?", (request_id,)).fetchone()
            challenge = conn.execute(
                "SELECT * FROM approval_challenges WHERE id=? AND request_id=?", (challenge_id, request_id)
            ).fetchone()
            plan_row = conn.execute("SELECT plan_json,plan_hash,expires_at FROM cleanup_plans WHERE id=?",
                                    (preview["scope"]["plan_id"],)).fetchone()
            valid = bool(request and challenge and plan_row
                         and request["status"] == "pending" and request["version"] == preview["version"]
                         and request["plan_hash"] == plan_row["plan_hash"] == challenge["subject_hash"]
                         and challenge["request_version"] == request["version"]
                         and challenge["display_hash"] == request["display_hash"] == display_hash
                         and not challenge["consumed_at"] and not _expired(challenge["expires_at"])
                         and not _expired(request["expires_at"]) and not _expired(plan_row["expires_at"]))
            if valid:
                scope = json.loads(request["scope_json"])
                plan = json.loads(plan_row["plan_json"])
                valid = self._display_hash_for_plan(plan, scope) == display_hash
            if not valid:
                self._event(conn, request_id=request_id, event_type="approval_denied", actor=actor,
                            reason="确认无效、过期、已使用或内容变化")
                self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="authorization_request",
                              object_id=request_id, action="approve", result="denied")
                raise AppError(ErrorCode.CHALLENGE_INVALID, "确认已失效或内容不一致，未授予许可。", exit_code=4)
            consumed = conn.execute(
                "UPDATE approval_challenges SET consumed_at=? WHERE id=? AND consumed_at IS NULL",
                (now, challenge_id),
            )
            if consumed.rowcount != 1:
                raise AppError(ErrorCode.CHALLENGE_INVALID, "这次确认已经被使用。", exit_code=4)
            scope = json.loads(request["scope_json"])
            conn.execute(
                """INSERT INTO plan_grants
                   (id,request_id,plan_id,plan_hash,actions_json,max_items,max_bytes,remaining_uses,status,
                    approved_by,approved_at,expires_at,version)
                   VALUES(?,?,?,?,?,?,?,1,'active',?,?,?,1)""",
                (grant_id, request_id, scope["plan_id"], request["plan_hash"], json.dumps(scope["actions"]),
                 scope["max_items"], scope["max_bytes"], actor, now, plan_row["expires_at"]),
            )
            conn.execute("UPDATE authorization_requests SET status='approved',version=version+1 WHERE id=?", (request_id,))
            self._event(conn, grant_id=grant_id, request_id=request_id, event_type="approved", actor=actor,
                        reason="本机用户核对后批准")
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="plan_grant",
                          object_id=grant_id, action="approve", result="success",
                          details=json.dumps({"request_id": request_id, "plan_hash": request["plan_hash"]}))
        return self.get_grant(grant_id)

    def _approve_rule(self, preview: dict, challenge_id: str, display_hash: str, *,
                      actor: str, entry_point: str) -> dict:
        grant_id = new_id("rulegrant")
        now = _now().isoformat()
        with self.db.write() as conn:
            request = conn.execute("SELECT * FROM authorization_requests WHERE id=?", (preview["id"],)).fetchone()
            challenge = conn.execute("SELECT * FROM approval_challenges WHERE id=? AND request_id=?",
                                     (challenge_id, preview["id"])).fetchone()
            rule_row = conn.execute("SELECT * FROM rules WHERE id=?", (preview["rule_id"],)).fetchone()
            scope = json.loads(request["scope_json"]) if request else {}
            valid = bool(request and challenge and rule_row and rule_row["enabled"]
                         and request["status"] == "pending" and request["version"] == preview["version"]
                         and request["rule_version"] == rule_row["version"] == scope.get("rule_version")
                         and self._rule_digest(self._rule(rule_row)) == challenge["subject_hash"] == preview["subject_hash"]
                         and challenge["request_version"] == request["version"]
                         and challenge["display_hash"] == request["display_hash"] == display_hash
                         and self._rule_display(self._rule(rule_row), scope)
                         and _display_hash(self._rule_display(self._rule(rule_row), scope)) == display_hash
                         and not challenge["consumed_at"] and not _expired(challenge["expires_at"])
                         and not _expired(request["expires_at"]) and not _expired(scope["approved_expires_at"]))
            if not valid:
                self._event(conn, request_id=preview["id"], event_type="approval_denied", actor=actor,
                            reason="确认无效、过期、已使用或规则内容变化")
                self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="authorization_request",
                              object_id=preview["id"], action="approve_rule", result="denied")
                raise AppError(ErrorCode.CHALLENGE_INVALID, "确认已失效或规则不一致，未授予许可。", exit_code=4)
            consumed = conn.execute("UPDATE approval_challenges SET consumed_at=? WHERE id=? AND consumed_at IS NULL",
                                    (now, challenge_id))
            if consumed.rowcount != 1:
                raise AppError(ErrorCode.CHALLENGE_INVALID, "这次确认已经被使用。", exit_code=4)
            conn.execute(
                """INSERT INTO rule_grants
                   (id,request_id,rule_id,rule_version,actions_json,source_root_id,target_root_id,
                    per_job_item_limit,per_job_byte_limit,lifetime_item_limit,lifetime_byte_limit,remaining_uses,
                    status,approved_by,approved_at,expires_at,version)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?,?,1)""",
                (grant_id, preview["id"], scope["rule_id"], scope["rule_version"], json.dumps(scope["actions"]),
                 scope["source_root_id"], scope["target_root_id"], scope["per_job_item_limit"],
                 scope["per_job_byte_limit"], scope["lifetime_item_limit"], scope["lifetime_byte_limit"],
                 scope["uses"], actor, now, scope["approved_expires_at"]),
            )
            conn.execute("UPDATE authorization_requests SET status='approved',version=version+1 WHERE id=?", (preview["id"],))
            self._event(conn, grant_id=grant_id, request_id=preview["id"], event_type="approved", actor=actor,
                        reason="本机用户核对后批准重复规则许可")
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="rule_grant",
                          object_id=grant_id, action="approve", result="success")
        return self.get_rule_grant(grant_id)

    def list_grants(self, limit: int = 100) -> list[dict]:
        with self.db.read() as conn:
            plan_rows = conn.execute("SELECT id,approved_at FROM plan_grants").fetchall()
            rule_rows = conn.execute("SELECT id,approved_at FROM rule_grants").fetchall()
        rows = sorted([("plan", row["id"], row["approved_at"]) for row in plan_rows]
                      + [("rule", row["id"], row["approved_at"]) for row in rule_rows],
                      key=lambda row: row[2], reverse=True)[:min(max(limit, 1), 200)]
        return [self.get_rule_grant(row[1]) if row[0] == "rule" else self.get_grant(row[1]) for row in rows]

    def get_grant(self, grant_id: str) -> dict:
        if grant_id.startswith("rulegrant_"):
            return self.get_rule_grant(grant_id)
        with self.db.read() as conn:
            row = conn.execute(
                """SELECT g.*,r.logical_name,r.id AS root_id FROM plan_grants g
                   JOIN cleanup_plans p ON p.id=g.plan_id JOIN scan_runs s ON s.id=p.scan_id
                   JOIN scan_roots r ON r.id=s.root_id WHERE g.id=?""", (grant_id,)
            ).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个操作许可。", exit_code=3)
        item = dict(row)
        item["grant_type"] = "plan"
        item["actions"] = json.loads(item.pop("actions_json"))
        item["effective_status"] = "expired" if item["status"] == "active" and _expired(item["expires_at"]) else item["status"]
        return item

    def get_rule_grant(self, grant_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute(
                """SELECT g.*,r.logical_name,r.enabled AS rule_enabled,r.version AS current_rule_version
                   FROM rule_grants g JOIN rules r ON r.id=g.rule_id WHERE g.id=?""", (grant_id,)
            ).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个重复规则许可。", exit_code=3)
        item = dict(row)
        item["grant_type"] = "rule"
        item["actions"] = json.loads(item.pop("actions_json"))
        item["rule_enabled"] = bool(item["rule_enabled"])
        with self.db.read() as conn:
            usage = conn.execute(
                """SELECT COUNT(*) AS items,COALESCE(SUM(consumed_bytes),0) AS bytes
                   FROM grant_ledger WHERE grant_id=? AND grant_type='rule' AND status='consumed'""", (grant_id,)
            ).fetchone()
            reserved = conn.execute(
                """SELECT COUNT(*) AS items,COALESCE(SUM(reserved_bytes),0) AS bytes
                   FROM grant_ledger WHERE grant_id=? AND grant_type='rule'
                   AND status IN ('reserved','intent_committed')""", (grant_id,)
            ).fetchone()
        item["used_items"] = int(usage["items"])
        item["used_bytes"] = int(usage["bytes"])
        item["reserved_items"] = int(reserved["items"])
        item["reserved_bytes"] = int(reserved["bytes"])
        item["effective_status"] = ("expired" if item["status"] == "active" and _expired(item["expires_at"])
                                    else "rule_changed" if item["status"] == "active" and (
                                        not item["rule_enabled"] or item["current_rule_version"] != item["rule_version"])
                                    else item["status"])
        return item

    def set_state(self, grant_id: str, state: str, *, actor: str, entry_point: str) -> dict:
        self._require_local_user(actor, entry_point, grant_id, state)
        with self.db.read() as conn:
            is_rule = conn.execute("SELECT 1 FROM rule_grants WHERE id=?", (grant_id,)).fetchone()
        if is_rule:
            return self._set_rule_state(grant_id, state, actor=actor, entry_point=entry_point)
        if state not in ("paused", "active", "revoked"):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "不支持的许可状态。", exit_code=2)
        current = self.get_grant(grant_id)
        allowed = (current["status"] == "active" and state in ("paused", "revoked")) or (
            current["status"] == "paused" and state in ("active", "revoked"))
        if not allowed or current["effective_status"] == "expired":
            raise AppError(ErrorCode.CONFLICT, "这个许可当前不能执行该状态变化。", exit_code=5)
        with self.db.write() as conn:
            updated = conn.execute(
                "UPDATE plan_grants SET status=?,version=version+1 WHERE id=? AND status=? AND version=?",
                (state, grant_id, current["status"], current["version"]),
            )
            if updated.rowcount != 1:
                raise AppError(ErrorCode.CONFLICT, "许可状态刚刚发生变化，请刷新后重试。", exit_code=5)
            self._event(conn, grant_id=grant_id, request_id=current["request_id"], event_type=state,
                        actor=actor, reason="本机用户更改许可状态")
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="plan_grant",
                          object_id=grant_id, action=state, result="success")
        return self.get_grant(grant_id)

    def _set_rule_state(self, grant_id: str, state: str, *, actor: str, entry_point: str) -> dict:
        if state not in ("paused", "active", "revoked"):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "不支持的许可状态。", exit_code=2)
        current = self.get_rule_grant(grant_id)
        allowed = (current["status"] == "active" and state in ("paused", "revoked")) or (
            current["status"] == "paused" and state in ("active", "revoked"))
        if not allowed or (state == "active" and current["effective_status"] != current["status"]):
            raise AppError(ErrorCode.CONFLICT, "这个许可已过期或规则已变化，不能恢复使用。", exit_code=5)
        with self.db.write() as conn:
            updated = conn.execute(
                "UPDATE rule_grants SET status=?,version=version+1 WHERE id=? AND status=? AND version=?",
                (state, grant_id, current["status"], current["version"]),
            )
            if updated.rowcount != 1:
                raise AppError(ErrorCode.CONFLICT, "许可状态刚刚发生变化，请刷新后重试。", exit_code=5)
            self._event(conn, grant_id=grant_id, request_id=current["request_id"], event_type=state,
                        actor=actor, reason="本机用户更改重复规则许可状态")
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="rule_grant",
                          object_id=grant_id, action=state, result="success")
        return self.get_rule_grant(grant_id)

    def events(self, *, request_id: str | None = None, grant_id: str | None = None, limit: int = 200) -> list[dict]:
        clauses = []
        params: list[Any] = []
        if request_id:
            clauses.append("request_id=?")
            params.append(request_id)
        if grant_id:
            clauses.append("grant_id=?")
            params.append(grant_id)
        query = "SELECT * FROM grant_events"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(min(max(limit, 1), 200))
        with self.db.read() as conn:
            return [dict(row) for row in conn.execute(query, params).fetchall()]

    def validate(self, plan_id: str, grant_id: str, plan_hash: str) -> dict:
        plan = self._plan(plan_id)
        grant = self.get_grant(grant_id)
        reason = None
        code = ErrorCode.GRANT_REQUIRED
        if grant["plan_id"] != plan_id or grant["plan_hash"] != plan_hash or plan["plan_hash"] != plan_hash:
            reason = "许可与计划或计划摘要不匹配"
        elif grant["status"] != "active":
            reason = "许可已暂停或撤销" if grant["status"] in ("paused", "revoked") else "许可当前不可用"
            code = ErrorCode.GRANT_REVOKED
        elif _expired(grant["expires_at"]) or _expired(plan["expires_at"]):
            reason = "许可或计划已经过期"
            code = ErrorCode.GRANT_EXPIRED
        elif grant["remaining_uses"] < 1:
            reason = "一次性许可已经使用"
        elif grant["max_items"] != len(plan["items"]) or grant["max_bytes"] != plan["logical_selected_bytes"]:
            reason = "许可数量或字节上限与计划不一致"
        elif set(grant["actions"]) != {item["action"] for item in plan["items"]}:
            reason = "许可动作范围与计划不一致"
        if reason:
            with self.db.write() as conn:
                self._event(conn, grant_id=grant_id, request_id=grant["request_id"], event_type="use_denied",
                            actor="system_executor", reason=reason)
                if code == ErrorCode.GRANT_EXPIRED and grant["status"] == "active":
                    conn.execute("UPDATE plan_grants SET status='expired',version=version+1 WHERE id=?", (grant_id,))
            raise AppError(code, reason + "，未执行任何文件操作。", exit_code=4)
        return grant

    def rule_matches(self, grant_id: str, *, limit: int = 1000) -> dict:
        """列出当前完整扫描中符合已授权规则的文件，不读取文件正文。"""
        grant = self.get_rule_grant(grant_id)
        if grant["effective_status"] != "active" or grant["remaining_uses"] < 1:
            raise AppError(ErrorCode.GRANT_REQUIRED, "这条重复许可当前不可用，请先检查状态、规则和有效期。", exit_code=4)
        rule = self._rule(grant["rule_id"])
        pattern = rule["condition"].get("path_glob") or "*"
        scan = self._latest_rule_scan(grant["source_root_id"])
        matches = []
        truncated = False
        with self.db.read() as conn:
            rows = conn.execute(
                """SELECT relative_path,name,size_bytes FROM file_entries
                   WHERE scan_id=? AND root_id=? AND kind='file' ORDER BY relative_path""",
                (scan["id"], grant["source_root_id"]),
            )
            for row in rows:
                if not _rule_path_matches(row["relative_path"], pattern):
                    continue
                if len(matches) >= min(max(limit, 1), 1000):
                    truncated = True
                    break
                matches.append(dict(row))
        return {
            "grant_id": grant_id, "scan_id": scan["id"], "scan_completed_at": scan["completed_at"],
            "rule_name": rule["logical_name"], "rule_version": rule["version"],
            "files": matches, "truncated": truncated,
            "message": "只显示符合规则的普通文件；开始处理前还会逐项核对文件是否变化。",
        }

    def create_rule_plan(self, grant_id: str, relative_paths: list[str], action: str, *,
                         actor: str, entry_point: str) -> dict:
        if actor not in ("local_ui_user", "cli_noninteractive", "agent"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "这个主体不能按规则生成处理计划。", exit_code=4)
        grant = self.get_rule_grant(grant_id)
        if action not in grant["actions"]:
            raise AppError(ErrorCode.PERMISSION_DENIED, "处理方式超出了这条重复许可的范围。", exit_code=4)
        if not relative_paths or len(relative_paths) > grant["per_job_item_limit"]:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "选择的文件数量为空或超过了单次上限。", exit_code=2)
        matches = self.rule_matches(grant_id, limit=1000)
        allowed = {item["relative_path"] for item in matches["files"]}
        if len(set(relative_paths)) != len(relative_paths) or not set(relative_paths).issubset(allowed):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "选择中包含重复、未匹配或未显示的文件，请刷新后重试。", exit_code=2)
        rule = self._rule(grant["rule_id"])
        items = [{
            "relative_path": path, "action": action,
            "destination_root_id": grant["target_root_id"], "destination_path": path.rsplit("/", 1)[-1],
            "evidence": {"rule_id": rule["id"], "rule_version": rule["version"]},
        } for path in relative_paths]
        from file_governance.services.cleanup_service import CleanupService
        plan = CleanupService(self.db).create(
            grant["source_root_id"], items, actor=actor, entry_point=entry_point,
        )
        self.validate_rule(plan["id"], grant_id)
        return plan

    def _latest_rule_scan(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute(
                """SELECT id,completed_at FROM scan_runs
                   WHERE root_id=? AND status='completed' AND coverage_ratio=1
                   ORDER BY completed_at DESC LIMIT 1""", (root_id,),
            ).fetchone()
        if not row:
            raise AppError(ErrorCode.CONFLICT, "需要先完成一次完整且无错误的扫描。", exit_code=5)
        return dict(row)

    def validate_rule(self, plan_id: str, grant_id: str) -> dict:
        plan = self._plan(plan_id)
        grant = self.get_rule_grant(grant_id)
        reason = None
        code = ErrorCode.GRANT_REQUIRED
        if grant["status"] != "active":
            reason = "许可已暂停或撤销" if grant["status"] in ("paused", "revoked") else "许可当前不可用"
            code = ErrorCode.GRANT_REVOKED
        elif grant["effective_status"] == "expired" or _expired(plan["expires_at"]):
            reason = "许可或计划已经过期"
            code = ErrorCode.GRANT_EXPIRED
        elif grant["effective_status"] == "rule_changed":
            reason = "规则已经修改或停用，旧许可不能继续使用"
        elif grant["remaining_uses"] < 1:
            reason = "重复许可的使用次数已经用完"
        elif plan["root_id"] != grant["source_root_id"]:
            reason = "计划的来源位置超出了许可范围"
        elif len(plan["items"]) > grant["per_job_item_limit"] or plan["logical_selected_bytes"] > grant["per_job_byte_limit"]:
            reason = "计划超过了单次允许的数量或容量"
        elif (grant["used_items"] + grant["reserved_items"] + len(plan["items"]) > grant["lifetime_item_limit"]
              or grant["used_bytes"] + grant["reserved_bytes"] + plan["logical_selected_bytes"] > grant["lifetime_byte_limit"]):
            reason = "计划会超过许可的累计数量或容量"
        else:
            for item in plan["items"]:
                if (item["action"] not in grant["actions"] or item["action"] == "delete_permanently"
                        or item.get("destination_root_id") != grant["target_root_id"]
                        or item.get("evidence", {}).get("rule_id") != grant["rule_id"]
                        or item.get("evidence", {}).get("rule_version") != grant["rule_version"]):
                    reason = "计划中有文件的处理方式、目标或规则依据不匹配"
                    break
                pattern = self._rule(grant["rule_id"])["condition"].get("path_glob")
                if pattern and not _rule_path_matches(item["relative_path"], pattern):
                    reason = "计划中有文件不符合规则的路径范围"
                    break
        if reason:
            with self.db.write() as conn:
                self._event(conn, grant_id=grant_id, request_id=grant["request_id"], event_type="use_denied",
                            actor="system_executor", reason=reason)
                if code == ErrorCode.GRANT_EXPIRED and grant["status"] == "active":
                    conn.execute("UPDATE rule_grants SET status='expired',version=version+1 WHERE id=?", (grant_id,))
            raise AppError(code, reason + "，未执行任何文件操作。", exit_code=4)
        return grant

    def _scope(self, plan: dict) -> dict:
        return {
            "plan_id": plan["id"], "plan_hash": plan["plan_hash"], "root_id": plan["root_id"],
            "actions": sorted({item["action"] for item in plan["items"]}),
            "max_items": len(plan["items"]), "max_bytes": plan["logical_selected_bytes"],
            "items": [{key: item[key] for key in ("id", "relative_path", "action", "destination_root_id",
                                                   "destination_path", "size_bytes")} for item in plan["items"]],
        }

    def _display(self, plan: dict, scope: dict) -> dict:
        with self.db.read() as conn:
            root = conn.execute("SELECT logical_name FROM scan_roots WHERE id=?", (plan["root_id"],)).fetchone()
        lines = []
        for item in scope["items"]:
            line = f"{ACTION_LABELS[item['action']]}：{item['relative_path']}"
            if item["destination_path"]:
                line += f" → {item['destination_path']}"
            lines.append(line)
        permanent = "delete_permanently" in scope["actions"]
        return {
            "title": f"允许处理 {scope['max_items']} 个文件",
            "root_name": root[0] if root else "所选位置", "item_count": scope["max_items"],
            "total_bytes": scope["max_bytes"], "estimated_release_bytes": plan["estimated_bytes"],
            "files": lines, "permanent_delete": permanent,
            "consequence": ("永久删除后无法由本工具恢复。" if permanent else
                            "原位置不再保留这些文件；移动或隔离可在冲突检查后申请恢复。"),
            "plan_hash": plan["plan_hash"],
        }

    def _display_hash_for_plan(self, plan: dict, scope: dict) -> str:
        expected_scope = self._scope({**plan, "plan_hash": scope["plan_hash"]})
        if expected_scope != scope:
            return "scope-mismatch"
        with self.db.read() as conn:
            row = conn.execute("SELECT plan_hash FROM cleanup_plans WHERE id=?", (plan["id"],)).fetchone()
        if not row or row["plan_hash"] != scope["plan_hash"]:
            return "plan-mismatch"
        plan["plan_hash"] = row["plan_hash"]
        return _display_hash(self._display(plan, scope))

    @staticmethod
    def _rule_digest(rule: dict) -> str:
        return hashlib.sha256(jcs.canonicalize({
            "id": rule["id"], "version": rule["version"], "enabled": rule["enabled"],
            "condition": rule["condition"], "action": rule["action"],
        })).hexdigest()

    def _rule_display(self, rule: dict, scope: dict) -> dict:
        with self.db.read() as conn:
            source = conn.execute("SELECT logical_name FROM scan_roots WHERE id=?", (scope["source_root_id"],)).fetchone()
        return {
            "title": f"允许按“{rule['logical_name']}”重复处理文件",
            "root_name": source[0] if source else "所选位置",
            "rule_name": rule["logical_name"], "rule_version": rule["version"],
            "actions": [ACTION_LABELS[action] for action in scope["actions"]],
            "uses": scope["uses"], "per_job_item_limit": scope["per_job_item_limit"],
            "per_job_byte_limit": scope["per_job_byte_limit"],
            "lifetime_item_limit": scope["lifetime_item_limit"],
            "lifetime_byte_limit": scope["lifetime_byte_limit"],
            "expires_at": scope["approved_expires_at"], "permanent_delete": False,
            "consequence": "只适用于这条规则匹配的文件；每次仍需生成计划并通过安全检查。个人文件和永久删除不在范围内。",
            "rule_hash": self._rule_digest(rule),
        }

    def _rule(self, rule_id: Any) -> dict:
        if isinstance(rule_id, str):
            with self.db.read() as conn:
                row = conn.execute("SELECT * FROM rules WHERE id=?", (rule_id,)).fetchone()
        else:
            row = rule_id
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这条规则。", exit_code=3)
        item = dict(row)
        item["condition"] = json.loads(item.pop("condition_json"))
        item["action"] = json.loads(item.pop("action_json"))
        item["enabled"] = bool(item["enabled"])
        return item

    def _plan(self, plan_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT plan_json,plan_hash FROM cleanup_plans WHERE id=?", (plan_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这份处理计划。", exit_code=3)
        plan = json.loads(row["plan_json"])
        actual = plan_digest(row["plan_json"])
        if actual != row["plan_hash"]:
            raise AppError(ErrorCode.CONFLICT, "计划摘要与内容不一致，已停止操作。", exit_code=5)
        plan["plan_hash"] = actual
        return plan

    def _require_local_user(self, actor: str, entry_point: str, object_id: str, action: str) -> None:
        if actor == "local_ui_user" and entry_point == "local_ui":
            return
        with self.db.write() as conn:
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="authorization",
                          object_id=object_id, action=action, result="denied",
                          details=json.dumps({"reason": "只有本机页面用户可以批准或更改许可"}))
        raise AppError(ErrorCode.PERMISSION_DENIED, "只有本机页面可以批准或更改操作许可。", exit_code=4)

    def _denial(self, request_id: str, actor: str, reason: str) -> None:
        with self.db.write() as conn:
            self._event(conn, request_id=request_id, event_type="approval_denied", actor=actor, reason=reason)

    @staticmethod
    def _event(conn, *, event_type: str, actor: str, request_id: str | None = None,
               grant_id: str | None = None, reason: str = "") -> None:
        conn.execute(
            """INSERT INTO grant_events(id,grant_type,grant_id,request_id,event_type,actor,reason,created_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (new_id("gevent"), ("rule" if grant_id and grant_id.startswith("rulegrant_") else "plan") if grant_id else None,
             grant_id, request_id, event_type, actor, reason, utc_now()),
        )
