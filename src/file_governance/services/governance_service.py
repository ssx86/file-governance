from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import jcs

from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now


ALLOWED_SOURCES = {"tool", "agent", "user", "user_conversation", "imported"}
ROOT_REFERENCE_KEYS = {"root_id", "source_root_id", "target_root_id", "destination_root_id", "quarantine_root_id"}
ABSOLUTE_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/)")


def _root_references(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ROOT_REFERENCE_KEYS and isinstance(child, str) and child:
                found.add(child)
            else:
                found.update(_root_references(child))
    elif isinstance(value, list):
        for child in value:
            found.update(_root_references(child))
    return found


def _replace_root_references(value: Any, replacements: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {
            key: replacements.get(child, child) if key in ROOT_REFERENCE_KEYS and isinstance(child, str)
            else _replace_root_references(child, replacements)
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [_replace_root_references(child, replacements) for child in value]
    return value


def _assert_no_absolute_paths(value: Any) -> None:
    if isinstance(value, dict):
        for child in value.values():
            _assert_no_absolute_paths(child)
    elif isinstance(value, list):
        for child in value:
            _assert_no_absolute_paths(child)
    elif isinstance(value, str) and ABSOLUTE_PATH.match(value.strip()):
        raise AppError(
            ErrorCode.INVALID_ARGUMENT,
            "规则包中仍有本机绝对路径。请先改用相对路径和逻辑位置，再导出或导入。",
            exit_code=2,
        )


class GovernanceService:
    def __init__(self, db: Database):
        self.db = db

    def list_profiles(self, root_id: str | None = None) -> list[dict]:
        where = []
        params: list[Any] = []
        if root_id:
            where.append("root_id=?")
            params.append(root_id)
        query = "SELECT * FROM folder_profiles"
        if where:
            query += " WHERE " + " AND ".join(where)
        query += " ORDER BY updated_at DESC LIMIT 500"
        with self.db.read() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._profile(row) for row in rows]

    def upsert_profile(self, root_id: str, relative_path: str, values: dict, *, source: str,
                       confidence: float | None = None, explanation: str | None = None,
                       actor: str, entry_point: str) -> dict:
        self._validate_source(source, actor, entry_point)
        if source == "agent" and confidence is None:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "智能助手分类需要说明置信度。", exit_code=2)
        if confidence is not None and not 0 <= confidence <= 1:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "置信度必须在 0 到 1 之间。", exit_code=2)
        allowed_fields = {
            "purpose", "origin", "importance", "sensitivity", "retention_policy",
            "allowed_actions", "forbidden_actions",
        }
        clean = {key: value for key, value in values.items() if key in allowed_fields}
        now = utc_now()
        with self.db.write() as conn:
            root = conn.execute("SELECT id FROM scan_roots WHERE id=?", (root_id,)).fetchone()
            if not root:
                raise AppError(ErrorCode.NOT_FOUND, "没有找到扫描位置。", exit_code=3)
            row = conn.execute(
                "SELECT * FROM folder_profiles WHERE root_id=? AND relative_path=?", (root_id, relative_path)
            ).fetchone()
            if row:
                profile_id = row["id"]
                version = row["profile_version"] + 1
                status = "confirmed" if source in ("user", "user_conversation") else "unconfirmed"
                conn.execute(
                    """UPDATE folder_profiles SET purpose=?,origin=?,importance=?,sensitivity=?,retention_policy=?,
                       allowed_actions_json=?,forbidden_actions_json=?,status=?,profile_version=?,updated_at=? WHERE id=?""",
                    (
                        clean.get("purpose", row["purpose"]), clean.get("origin", row["origin"]),
                        clean.get("importance", row["importance"]), clean.get("sensitivity", row["sensitivity"]),
                        clean.get("retention_policy", row["retention_policy"]),
                        json.dumps(clean.get("allowed_actions", json.loads(row["allowed_actions_json"]))),
                        json.dumps(clean.get("forbidden_actions", json.loads(row["forbidden_actions_json"]))),
                        status, version, now, profile_id,
                    ),
                )
            else:
                profile_id = new_id("profile")
                version = 1
                conn.execute(
                    """INSERT INTO folder_profiles
                       (id,root_id,relative_path,purpose,origin,importance,sensitivity,retention_policy,
                        allowed_actions_json,forbidden_actions_json,status,profile_version,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        profile_id, root_id, relative_path, clean.get("purpose"), clean.get("origin"),
                        clean.get("importance", "unknown"), clean.get("sensitivity", "unknown"),
                        clean.get("retention_policy", "unspecified"),
                        json.dumps(clean.get("allowed_actions", [])), json.dumps(clean.get("forbidden_actions", [])),
                        "confirmed" if source in ("user", "user_conversation") else "unconfirmed", version, now,
                    ),
                )
            event_id = new_id("class")
            conn.execute(
                """INSERT INTO classification_events
                   (id,profile_id,classification_json,source,agent_name,confidence,explanation,created_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (
                    event_id, profile_id, json.dumps(clean, ensure_ascii=False), source,
                    actor if source == "agent" else None, confidence, explanation, now,
                ),
            )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="folder_profile",
                          object_id=profile_id, action="classify", result="success",
                          details=json.dumps({"source": source}))
        return next(item for item in self.list_profiles(root_id) if item["id"] == profile_id)

    def create_question(self, root_id: str, relative_path: str, question: str, *, options: list[str] | None = None,
                        context: dict | None = None, batch_id: str | None = None, source: str = "agent",
                        actor: str = "agent", entry_point: str = "mcp") -> dict:
        if source not in ("agent", "tool"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "问题只能由工具或智能助手创建。", exit_code=4)
        with self.db.write() as conn:
            duplicate = conn.execute(
                """SELECT id FROM questions WHERE root_id=? AND relative_path=? AND question=? AND status='pending'""",
                (root_id, relative_path, question),
            ).fetchone()
            if duplicate:
                return self.get_question(duplicate[0])
            profile = conn.execute(
                "SELECT profile_version,status,confirmed_rule_version FROM folder_profiles WHERE root_id=? AND relative_path=?",
                (root_id, relative_path),
            ).fetchone()
            if profile and profile["status"] == "confirmed" and not (context or {}).get("reopen_reason"):
                raise AppError(ErrorCode.CONFLICT, "这个文件夹已经确认，无需重复提问。", exit_code=5)
            question_id = new_id("question")
            conn.execute(
                """INSERT INTO questions
                   (id,root_id,relative_path,batch_id,question,options_json,context_json,status,source,
                    profile_version,created_at,resolved_at)
                   VALUES(?,?,?,?,?,?,?,'pending',?,?,?,'')""",
                (
                    question_id, root_id, relative_path, batch_id, question,
                    json.dumps(options or [], ensure_ascii=False), json.dumps(context or {}, ensure_ascii=False),
                    source, profile["profile_version"] if profile else None, utc_now(),
                ),
            )
        return self.get_question(question_id)

    def list_questions(self, status: str = "pending", root_id: str | None = None) -> list[dict]:
        where = ["status=?"]
        params: list[Any] = [status]
        if root_id:
            where.append("root_id=?")
            params.append(root_id)
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT * FROM questions WHERE {' AND '.join(where)} ORDER BY created_at LIMIT 200", params
            ).fetchall()
        return [self._question(row) for row in rows]

    def get_question(self, question_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个问题。", exit_code=3)
        return self._question(row)

    def answer_question(self, question_id: str, answer: str, note: str | None, *, actor: str,
                        entry_point: str = "api") -> dict:
        if actor != "local_ui_user" and entry_point not in ("mcp", "cli"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "请在本机页面或当前会话中回答。", exit_code=4)
        question = self.get_question(question_id)
        if question["status"] != "pending":
            raise AppError(ErrorCode.CONFLICT, "这个问题已经回答或关闭。", exit_code=5)
        answer_id = new_id("answer")
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO answers(id,question_id,answer,note,created_by,created_at) VALUES(?,?,?,?,?,?)",
                (answer_id, question_id, answer, note, actor, utc_now()),
            )
            conn.execute("UPDATE questions SET status='answered',resolved_at=? WHERE id=?",
                         (utc_now(), question_id))
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="question",
                          object_id=question_id, action="answer", result="success")
        return self.get_question(question_id)

    def reopen_question(self, question_id: str, reason: str, *, actor: str) -> dict:
        if actor != "local_ui_user":
            raise AppError(ErrorCode.PERMISSION_DENIED, "只有本机用户可以重新打开问题。", exit_code=4)
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
            if not row:
                raise AppError(ErrorCode.NOT_FOUND, "没有找到这个问题。", exit_code=3)
            conn.execute(
                "UPDATE questions SET status='pending',context_json=?,resolved_at='' WHERE id=?",
                (json.dumps({"reopen_reason": reason}, ensure_ascii=False), question_id),
            )
        return self.get_question(question_id)

    def set_rule(self, logical_name: str, rule_type: str, condition: dict, action: dict, *,
                 source: str, actor: str, entry_point: str, rule_id: str | None = None,
                 retention_policy: str | None = None, priority: int = 100) -> dict:
        self._validate_source(source, actor, entry_point)
        now = utc_now()
        with self.db.write() as conn:
            if rule_id:
                row = conn.execute("SELECT version FROM rules WHERE id=?", (rule_id,)).fetchone()
                if not row:
                    raise AppError(ErrorCode.NOT_FOUND, "没有找到这条规则。", exit_code=3)
                version = row["version"] + 1
                conn.execute(
                    """UPDATE rules SET logical_name=?,rule_type=?,condition_json=?,action_json=?,retention_policy=?,
                       source=?,priority=?,version=?,updated_at=? WHERE id=?""",
                    (logical_name, rule_type, json.dumps(condition), json.dumps(action), retention_policy,
                     source, priority, version, now, rule_id),
                )
            else:
                rule_id = new_id("rule")
                version = 1
                conn.execute(
                    """INSERT INTO rules
                       (id,logical_name,rule_type,condition_json,action_json,retention_policy,source,
                        priority,version,enabled,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,1,?,?)""",
                    (rule_id, logical_name, rule_type, json.dumps(condition), json.dumps(action),
                     retention_policy, source, priority, version, now, now),
                )
        return self.get_rule(rule_id)

    def get_rule(self, rule_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM rules WHERE id=?", (rule_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这条规则。", exit_code=3)
        return self._rule(row)

    def list_rules(self) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM rules ORDER BY priority,logical_name,version DESC").fetchall()
        return [self._rule(row) for row in rows]

    def export_rules(self, target: str | Path) -> dict:
        target = Path(target).expanduser().resolve()
        profiles = copy.deepcopy(self.list_profiles())
        rules = copy.deepcopy(self.list_rules())
        references = _root_references(profiles) | _root_references(rules)
        with self.db.read() as conn:
            scan_rows = conn.execute("SELECT id,logical_name FROM scan_roots WHERE removed_at IS NULL").fetchall()
            quarantine_rows = conn.execute("SELECT id,logical_name FROM quarantine_roots").fetchall()
        locations = {
            **{row["id"]: {"logical_name": row["logical_name"], "root_kind": "scan"} for row in scan_rows},
            **{row["id"]: {"logical_name": row["logical_name"], "root_kind": "quarantine"} for row in quarantine_rows},
        }
        unknown = references - set(locations)
        if unknown:
            raise AppError(ErrorCode.CONFLICT, "规则引用了已经移除的位置，请先重新绑定后再导出。", exit_code=5)
        ordered = sorted(references, key=lambda item: (locations[item]["logical_name"], locations[item]["root_kind"], item))
        local_to_portable = {reference: f"location_{index}" for index, reference in enumerate(ordered, 1)}
        path_mappings = {
            local_to_portable[reference]: locations[reference]
            for reference in ordered
        }
        payload = {
            "format_version": "1.0",
            "exported_at": utc_now(),
            "profiles": _replace_root_references(profiles, local_to_portable),
            "rules": _replace_root_references(rules, local_to_portable),
            "path_mappings": path_mappings,
        }
        for profile in payload["profiles"]:
            profile.pop("id", None)
            profile["status"] = "unconfirmed"
        for rule in payload["rules"]:
            rule.pop("id", None)
        _assert_no_absolute_paths(payload)
        canonical = jcs.canonicalize(payload)
        package = {
            "payload": payload,
            "sha256": hashlib.sha256(canonical).hexdigest(),
            "canonicalization": "RFC8785-JCS",
        }
        raw = json.dumps(package, ensure_ascii=False, indent=2).encode("utf-8")
        if len(raw) > 10 * 1024 * 1024:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "规则包超过 10 MiB 限制。", exit_code=2)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        return {"path": str(target), "bytes": len(raw), "sha256": package["sha256"],
                "locations": len(path_mappings), "contains_absolute_paths": False}

    def import_rules(self, source: str | Path, *, actor: str, entry_point: str,
                     path_mappings: dict[str, str] | None = None) -> dict:
        source = Path(source).expanduser().resolve()
        if source.stat().st_size > 10 * 1024 * 1024:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "规则包超过 10 MiB 限制。", exit_code=2)
        package = json.loads(source.read_text(encoding="utf-8"))
        payload = package["payload"]
        if payload.get("format_version") != "1.0":
            raise AppError(ErrorCode.INVALID_ARGUMENT, "不支持这个规则包版本。", exit_code=2)
        expected = hashlib.sha256(jcs.canonicalize(payload)).hexdigest()
        if expected != package.get("sha256"):
            raise AppError(ErrorCode.CONFLICT, "规则包内容或摘要不一致，未导入。", exit_code=5)
        if path_mappings is not None and not isinstance(path_mappings, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "位置映射必须是一个 JSON 对象。", exit_code=2)
        supplied = path_mappings or {}
        if any(not isinstance(key, str) or not isinstance(value, str) or not value for key, value in supplied.items()):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "位置映射的本机位置 ID 无效。", exit_code=2)
        _assert_no_absolute_paths(payload)
        rules = copy.deepcopy(payload.get("rules", []))[:10000]
        profiles = copy.deepcopy(payload.get("profiles", []))[:10000]
        references = _root_references(rules) | _root_references(profiles)
        unknown_mappings = set(supplied) - references
        if unknown_mappings:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "位置映射包含规则包不需要的位置，请检查后重试。", exit_code=2)
        portable = payload.get("path_mappings", {})
        if not isinstance(portable, dict):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "规则包的逻辑位置信息无效。", exit_code=2)
        with self.db.read() as conn:
            scan_ids = {row[0] for row in conn.execute("SELECT id FROM scan_roots WHERE removed_at IS NULL AND enabled=1")}
            quarantine_ids = {row[0] for row in conn.execute("SELECT id FROM quarantine_roots WHERE enabled=1")}
        local_ids = scan_ids | quarantine_ids
        required = [
            reference for reference in sorted(references)
            if (reference in portable or reference not in local_ids) and reference not in supplied
        ]
        if required:
            return {
                "imported": False, "rules": 0, "profiles": 0, "requires_path_mapping": True,
                "requires_new_authorization": True,
                "required_mappings": [{
                    "reference": reference,
                    "logical_name": portable.get(reference, {}).get("logical_name", "旧电脑位置"),
                    "root_kind": portable.get(reference, {}).get("root_kind", "scan"),
                } for reference in required],
                "message": "请先为每个逻辑位置选择本机位置；当前只预览，尚未导入任何内容。",
            }
        replacements = {reference: supplied.get(reference, reference) for reference in references}
        for reference, local_id in replacements.items():
            metadata = portable.get(reference, {})
            kind = metadata.get("root_kind")
            valid = (local_id in scan_ids if kind == "scan" else
                     local_id in quarantine_ids if kind == "quarantine" else local_id in local_ids)
            if not valid:
                raise AppError(ErrorCode.INVALID_ARGUMENT,
                               f"位置“{metadata.get('logical_name', reference)}”的本机映射无效或类型不符。", exit_code=2)
        rules = _replace_root_references(rules, replacements)
        profiles = _replace_root_references(profiles, replacements)
        if any(profile.get("root_id") not in scan_ids for profile in profiles):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "目录档案必须映射到已启用的本机扫描位置。", exit_code=2)
        imported_rules = 0
        imported_profiles = 0
        for rule in rules:
            self.set_rule(
                rule["logical_name"], rule["rule_type"], rule["condition"], rule["action"],
                source="imported", actor=actor, entry_point=entry_point,
                retention_policy=rule.get("retention_policy"), priority=rule.get("priority", 100),
            )
            imported_rules += 1
        for profile in profiles:
            self.upsert_profile(
                profile["root_id"], profile["relative_path"],
                {
                    "purpose": profile.get("purpose"), "origin": profile.get("origin"),
                    "importance": profile.get("importance"), "sensitivity": profile.get("sensitivity"),
                    "retention_policy": profile.get("retention_policy"),
                    "allowed_actions": profile.get("allowed_actions", []),
                    "forbidden_actions": profile.get("forbidden_actions", []),
                },
                source="imported", actor=actor, entry_point=entry_point,
            )
            imported_profiles += 1
        return {"imported": True, "rules": imported_rules, "profiles": imported_profiles,
                "mapped_locations": len(supplied), "requires_path_mapping": False,
                "requires_new_authorization": True}

    def create_agent_recommendation(self, root_id: str | None, relative_path: str | None, title: str,
                                    explanation: str, evidence: dict, estimated_bytes: int, risk: str,
                                    recoverability: str, confidence: float, *, actor: str,
                                    entry_point: str) -> dict:
        if actor == "local_ui_user":
            raise AppError(ErrorCode.PERMISSION_DENIED, "不能把用户操作伪装成智能助手建议。", exit_code=4)
        if not 0 <= confidence <= 1:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "置信度必须在 0 到 1 之间。", exit_code=2)
        recommendation_id = new_id("rec")
        with self.db.write() as conn:
            conn.execute(
                """INSERT INTO recommendations
                   (id,root_id,relative_path,recommendation_type,title,explanation,evidence_json,
                    estimated_bytes,risk,recoverability,source,confidence,generated_at,status)
                   VALUES(?,?,?,?,?,?,?,?,?,?, 'agent',?,?,'active')""",
                (
                    recommendation_id, root_id, relative_path, "agent_advice", title, explanation,
                    json.dumps(evidence, ensure_ascii=False), estimated_bytes, risk, recoverability,
                    confidence, utc_now(),
                ),
            )
        return self._get_recommendation(recommendation_id)

    def dismiss_recommendation(self, recommendation_id: str, *, actor: str, entry_point: str) -> None:
        with self.db.write() as conn:
            result = conn.execute("UPDATE recommendations SET status='dismissed' WHERE id=?", (recommendation_id,))
            if result.rowcount == 0:
                raise AppError(ErrorCode.NOT_FOUND, "没有找到这条建议。", exit_code=3)
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="recommendation",
                          object_id=recommendation_id, action="dismiss", result="success")

    def _get_recommendation(self, recommendation_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM recommendations WHERE id=?", (recommendation_id,)).fetchone()
        item = dict(row)
        item["evidence"] = json.loads(item.pop("evidence_json"))
        return item

    @staticmethod
    def _validate_source(source: str, actor: str, entry_point: str) -> None:
        if source not in ALLOWED_SOURCES:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "未知的分类来源。", exit_code=2)
        if source == "user" and actor != "local_ui_user":
            raise AppError(ErrorCode.PERMISSION_DENIED, "用户确认只能在本机图形界面中完成。", exit_code=4)
        if source == "user_conversation" and entry_point not in ("mcp", "cli"):
            raise AppError(ErrorCode.PERMISSION_DENIED, "会话确认只能来自会话接口。", exit_code=4)
        if source == "agent" and actor == "local_ui_user":
            raise AppError(ErrorCode.PERMISSION_DENIED, "不能把用户操作伪装成智能助手建议。", exit_code=4)

    @staticmethod
    def _profile(row) -> dict:
        item = dict(row)
        item["allowed_actions"] = json.loads(item.pop("allowed_actions_json"))
        item["forbidden_actions"] = json.loads(item.pop("forbidden_actions_json"))
        return item

    @staticmethod
    def _question(row) -> dict:
        item = dict(row)
        item["options"] = json.loads(item.pop("options_json"))
        item["context"] = json.loads(item.pop("context_json"))
        return item

    @staticmethod
    def _rule(row) -> dict:
        item = dict(row)
        item["condition"] = json.loads(item.pop("condition_json"))
        item["action"] = json.loads(item.pop("action_json"))
        item["enabled"] = bool(item["enabled"])
        return item
