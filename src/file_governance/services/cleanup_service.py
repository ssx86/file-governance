from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jcs

from file_governance.core.paths import file_identity
from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now

ALGORITHM_VERSION = "cleanup-plan-1.0"
ACTIONS = {"move", "quarantine", "recycle", "delete_permanently"}
MAX_PLAN_ITEMS = 1000


def normalize_relative(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "文件位置无效。", exit_code=2)
    if "\\" in value or "\0" in value or value.startswith("/") or ":" in value:
        raise AppError(ErrorCode.PATH_ESCAPE, "文件位置必须是对应文件夹内的相对路径。", exit_code=4)
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise AppError(ErrorCode.PATH_ESCAPE, "文件位置包含不安全的跳转。", exit_code=4)
    return unicodedata.normalize("NFC", value)


def plan_digest(plan_json: str) -> str:
    return hashlib.sha256(jcs.canonicalize(json.loads(plan_json))).hexdigest()


class CleanupService:
    def __init__(self, db: Database):
        self.db = db

    def create(self, root_id: str, items: list[dict[str, Any]], *, actor: str,
               entry_point: str, ttl_minutes: int = 60) -> dict:
        if not items or len(items) > MAX_PLAN_ITEMS:
            raise AppError(ErrorCode.INVALID_ARGUMENT, f"每份计划需要包含 1 到 {MAX_PLAN_ITEMS} 个文件。", exit_code=2)
        if ttl_minutes < 5 or ttl_minutes > 24 * 60:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "计划有效期需要在 5 分钟到 24 小时之间。", exit_code=2)
        root = self._root(root_id)
        scan = self._latest_complete_scan(root_id)
        created_at = datetime.now(timezone.utc)
        expires_at = created_at + timedelta(minutes=ttl_minutes)
        plan_id = new_id("plan")
        normalized_items: list[dict[str, Any]] = []
        seen_sources: set[str] = set()
        seen_destinations: set[tuple[str, str]] = set()
        identity_actions: dict[str, tuple[str, str | None]] = {}

        for index, item in enumerate(items):
            relative = normalize_relative(item.get("relative_path", ""))
            action = item.get("action")
            if action not in ACTIONS:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "计划包含不支持的处理方式。", exit_code=2)
            if relative in seen_sources:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "同一个文件不能在计划中重复出现。", exit_code=2)
            seen_sources.add(relative)
            entry = self._scan_entry(scan["id"], root_id, relative)
            if entry["kind"] != "file" or not entry["file_identity"] or entry["mtime_ns"] is None:
                raise AppError(ErrorCode.SAFE_IO_UNSUPPORTED,
                               f"无法确认 {relative} 的文件身份，未把它加入处理计划。", exit_code=5)
            destination_root_id = item.get("destination_root_id")
            destination_path = item.get("destination_path")
            destination_root = None
            if action in ("move", "quarantine", "recycle"):
                if not destination_root_id or not destination_path:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "移动或隔离时必须明确选择目标位置。", exit_code=2)
                destination_path = normalize_relative(destination_path)
                destination_root = self._destination_root(destination_root_id, action)
                destination_key = (destination_root_id, destination_path)
                if destination_key in seen_destinations:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "多个文件不能写入同一个目标位置。", exit_code=2)
                seen_destinations.add(destination_key)
                if destination_root_id == root_id and destination_path == relative:
                    raise AppError(ErrorCode.INVALID_ARGUMENT, "目标位置不能与原位置相同。", exit_code=2)
            else:
                destination_root_id = None
                destination_path = None
            identity_key = entry["file_identity"]
            target_volume = destination_root["volume_identity"] if destination_root else None
            action_key = (action, target_volume)
            if identity_key in identity_actions and identity_actions[identity_key] != action_key:
                raise AppError(ErrorCode.INVALID_ARGUMENT,
                               "同一份数据的多个名称不能以不同方式混合处理，请分成两份计划。", exit_code=2)
            identity_actions[identity_key] = action_key
            evidence = item.get("evidence") or {}
            if not isinstance(evidence, dict) or len(json.dumps(evidence, ensure_ascii=False)) > 10000:
                raise AppError(ErrorCode.INVALID_ARGUMENT, "计划依据的格式或大小不符合要求。", exit_code=2)
            normalized_items.append({
                "id": f"{plan_id}_item_{index + 1:04d}", "root_id": root_id, "relative_path": relative,
                "action": action, "destination_root_id": destination_root_id,
                "destination_path": destination_path, "size_bytes": entry["size_bytes"],
                "expected_identity": entry["file_identity"], "expected_mtime_ns": str(entry["mtime_ns"]),
                "expected_hash": entry.get("expected_hash"), "expected_hardlink_count": entry["hardlink_count"],
                "evidence": evidence, "keep_item_id": item.get("keep_item_id"),
                "risk": "high" if action == "delete_permanently" else "medium",
                "recovery_type": "none" if action == "delete_permanently" else "move_back",
            })

        estimated_bytes, estimate_complete = self._estimate_release(root, normalized_items)
        logical_bytes = sum(item["size_bytes"] for item in normalized_items)
        plan = {
            "format_version": "1.0", "id": plan_id, "algorithm_version": ALGORITHM_VERSION,
            "scan_id": scan["id"], "root_id": root_id, "root_identity": root["root_identity"],
            "status": "active", "created_at": created_at.isoformat(), "expires_at": expires_at.isoformat(),
            "risk": "high" if any(item["action"] == "delete_permanently" for item in normalized_items) else "medium",
            "fidelity": "full_fidelity", "items": normalized_items,
            "logical_selected_bytes": logical_bytes, "estimated_bytes": estimated_bytes,
            "estimate_complete": estimate_complete,
            "space_explanation": self._space_explanation(normalized_items, root),
        }
        plan_json = json.dumps(plan, ensure_ascii=False, separators=(",", ":"))
        digest = plan_digest(plan_json)
        with self.db.write() as conn:
            conn.execute(
                """INSERT INTO cleanup_plans
                   (id,scan_id,config_hash,status,algorithm_version,estimated_bytes,risk,plan_json,plan_hash,
                    fidelity,created_at,expires_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (plan_id, scan["id"], hashlib.sha256(plan_json.encode()).hexdigest(), "active", ALGORITHM_VERSION,
                 estimated_bytes, plan["risk"], plan_json, digest, "full_fidelity",
                 plan["created_at"], plan["expires_at"]),
            )
            for item in normalized_items:
                conn.execute(
                    """INSERT INTO cleanup_items
                       (id,plan_id,root_id,relative_path,destination_root_id,destination_path,action,size_bytes,
                        expected_identity,expected_mtime_ns,expected_hash,evidence_json,keep_item_id,risk,recovery_type)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (item["id"], plan_id, root_id, item["relative_path"], item["destination_root_id"],
                     item["destination_path"], item["action"], item["size_bytes"], item["expected_identity"],
                     item["expected_mtime_ns"], item["expected_hash"], json.dumps(item["evidence"], ensure_ascii=False),
                     item["keep_item_id"], item["risk"], item["recovery_type"]),
                )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="cleanup_plan",
                          object_id=plan_id, action="create", result="success",
                          details=json.dumps({"item_count": len(normalized_items), "plan_hash": digest}))
        return self.get(plan_id)

    def list(self, root_id: str | None = None, limit: int = 100) -> list[dict]:
        query = "SELECT id FROM cleanup_plans"
        params: list[Any] = []
        if root_id:
            query += " WHERE scan_id IN (SELECT id FROM scan_runs WHERE root_id=?)"
            params.append(root_id)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(min(max(limit, 1), 200))
        with self.db.read() as conn:
            ids = [row[0] for row in conn.execute(query, params).fetchall()]
        return [self.get(plan_id) for plan_id in ids]

    def get(self, plan_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM cleanup_plans WHERE id=?", (plan_id,)).fetchone()
            if not row:
                raise AppError(ErrorCode.NOT_FOUND, "没有找到这份处理计划。", exit_code=3)
            latest = conn.execute(
                "SELECT results_json FROM plan_dry_runs WHERE plan_id=? ORDER BY created_at DESC LIMIT 1", (plan_id,)
            ).fetchone()
        plan = json.loads(row["plan_json"])
        plan["plan_hash"] = row["plan_hash"]
        plan["latest_dry_run"] = json.loads(latest[0]) if latest else None
        return plan

    def dry_run(self, plan_id: str, *, actor: str, entry_point: str) -> dict:
        plan = self.get(plan_id)
        if datetime.fromisoformat(plan["expires_at"]) <= datetime.now(timezone.utc):
            raise AppError(ErrorCode.CONFLICT, "这份计划已经过期，请重新生成。", exit_code=5)
        if plan_digest(json.dumps({key: value for key, value in plan.items()
                                   if key not in ("plan_hash", "latest_dry_run")},
                                  ensure_ascii=False, separators=(",", ":"))) != plan["plan_hash"]:
            raise AppError(ErrorCode.CONFLICT, "计划内容已经变化，不能继续。", exit_code=5)
        root = self._root(plan["root_id"])
        required_by_target: dict[str, int] = defaultdict(int)
        for item in plan["items"]:
            if item["destination_root_id"]:
                required_by_target[item["destination_root_id"]] += item["size_bytes"]
        results = []
        for item in plan["items"]:
            result = self._check_item(root, item, required_by_target)
            results.append(result)
        counts = Counter(item["code"] for item in results)
        report = {
            "id": new_id("check"), "plan_id": plan_id, "plan_hash": plan["plan_hash"],
            "status": "ready" if all(item["code"] == "READY" for item in results) else "blocked",
            "created_at": utc_now(), "files_changed": False, "items": results,
            "summary": {"total": len(results), "ready": counts["READY"], "blocked": len(results) - counts["READY"],
                        "result_counts": dict(counts)},
            "message": ("预演完成，所有项目都通过了当前检查；执行前还会再次核对。" if all(item["code"] == "READY" for item in results)
                        else "预演完成。部分项目没有通过检查，不会改动这些文件。"),
        }
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO plan_dry_runs(id,plan_id,plan_hash,status,results_json,created_at) VALUES(?,?,?,?,?,?)",
                (report["id"], plan_id, plan["plan_hash"], report["status"],
                 json.dumps(report, ensure_ascii=False), report["created_at"]),
            )
            self.db.audit(conn, actor=actor, entry_point=entry_point, object_type="cleanup_plan",
                          object_id=plan_id, action="dry_run", result=report["status"],
                          details=json.dumps({"check_id": report["id"], "files_changed": False}))
        return report

    def _check_item(self, root: dict, item: dict, required_by_target: dict[str, int]) -> dict:
        base = {"plan_item_id": item["id"], "relative_path": item["relative_path"],
                "destination_path": item["destination_path"], "size_bytes": item["size_bytes"]}
        problem = self._check_root(root)
        if problem:
            return {**base, "code": problem[0], "message": problem[1]}
        source = Path(root["path"]).joinpath(*item["relative_path"].split("/"))
        problem = self._check_ancestors(Path(root["path"]), source.parent)
        if problem:
            return {**base, "code": problem[0], "message": problem[1]}
        try:
            current = os.lstat(source)
        except FileNotFoundError:
            return {**base, "code": "SOURCE_MISSING", "message": "文件已不在原位置，未继续处理。"}
        except PermissionError:
            return {**base, "code": "PERMISSION_DENIED", "message": "当前没有读取这个文件的权限。"}
        except OSError as exc:
            return {**base, "code": "CHECK_FAILED", "message": f"无法检查文件：{exc.strerror or '系统错误'}"}
        if not stat.S_ISREG(current.st_mode) or stat.S_ISLNK(current.st_mode):
            return {**base, "code": "SAFE_IO_UNSUPPORTED", "message": "这里只支持普通文件，链接和特殊文件不会被处理。"}
        if (file_identity(current) != item["expected_identity"] or current.st_size != item["size_bytes"]
                or current.st_mtime_ns != int(item["expected_mtime_ns"])
                or (item["expected_hardlink_count"] is not None and current.st_nlink != item["expected_hardlink_count"])):
            return {**base, "code": "SOURCE_CHANGED", "message": "文件已变化，未继续处理；请重新扫描并生成计划。"}
        if not os.access(source, os.R_OK) or not os.access(source.parent, os.W_OK):
            return {**base, "code": "PERMISSION_DENIED", "message": "当前权限不足以处理这个文件。"}
        if item["action"] == "delete_permanently":
            try:
                from file_governance.core.windows_safe_io import expected_ancestors
                ancestors = expected_ancestors(Path(root["path"]), item["relative_path"])
            except AppError as exc:
                return {**base, "code": str(exc.code), "message": exc.message}
            return {**base, "code": "READY", "source_ancestors": ancestors,
                    "message": "文件身份和当前状态一致；永久删除仍需单独的一次性许可。"}
        try:
            destination_root = self._destination_root(item["destination_root_id"], item["action"])
        except AppError as exc:
            return {**base, "code": str(exc.code), "message": exc.message}
        problem = self._check_root(destination_root)
        if problem:
            return {**base, "code": problem[0], "message": problem[1]}
        destination = Path(destination_root["path"]).joinpath(*item["destination_path"].split("/"))
        problem = self._check_ancestors(Path(destination_root["path"]), destination.parent, missing_code="DESTINATION_MISSING")
        if problem:
            return {**base, "code": problem[0], "message": problem[1]}
        if os.path.lexists(destination):
            return {**base, "code": "DESTINATION_CONFLICT", "message": "目标位置已有内容，不会覆盖。"}
        if not os.access(destination.parent, os.W_OK):
            return {**base, "code": "PERMISSION_DENIED", "message": "当前没有写入目标文件夹的权限。"}
        try:
            free = shutil.disk_usage(destination_root["path"]).free
        except OSError:
            return {**base, "code": "CHECK_FAILED", "message": "无法读取目标磁盘的剩余空间。"}
        if free < required_by_target[item["destination_root_id"]]:
            return {**base, "code": "INSUFFICIENT_SPACE", "message": "目标磁盘空间不足，文件不会被移动。"}
        try:
            from file_governance.core.windows_safe_io import expected_ancestors
            source_ancestors = expected_ancestors(Path(root["path"]), item["relative_path"])
            destination_ancestors = expected_ancestors(Path(destination_root["path"]), item["destination_path"])
        except AppError as exc:
            return {**base, "code": str(exc.code), "message": exc.message}
        return {**base, "code": "READY", "source_ancestors": source_ancestors,
                "destination_ancestors": destination_ancestors,
                "message": "原文件、目标位置、路径边界和当前空间均通过检查。"}

    @staticmethod
    def _check_root(root: dict) -> tuple[str, str] | None:
        try:
            current = os.lstat(root["path"])
        except OSError:
            return "ROOT_CHANGED", "原文件夹当前无法访问，未继续处理。"
        if not stat.S_ISDIR(current.st_mode) or stat.S_ISLNK(current.st_mode):
            return "ROOT_CHANGED", "原文件夹已经变化或是链接，未继续处理。"
        if not root["root_identity"] or file_identity(current) != root["root_identity"]:
            return "ROOT_CHANGED", "无法确认原文件夹身份；请重新扫描后再生成计划。"
        return None

    @staticmethod
    def _check_ancestors(root: Path, parent: Path, *, missing_code: str = "CHECK_FAILED") -> tuple[str, str] | None:
        try:
            relative = parent.relative_to(root)
        except ValueError:
            return "PATH_ESCAPE", "文件位置超出了允许的文件夹，未继续处理。"
        current = root
        root_device = os.lstat(root).st_dev
        for part in relative.parts:
            current = current / part
            try:
                info = os.lstat(current)
            except FileNotFoundError:
                return missing_code if parent == current else "CHECK_FAILED", "上级文件夹不存在，未继续处理。"
            except OSError:
                return "CHECK_FAILED", "无法检查上级文件夹，未继续处理。"
            if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or info.st_dev != root_device:
                return "PATH_ESCAPE", "文件位置中包含链接或挂载变化，未继续处理。"
        return None

    def _estimate_release(self, root: dict, items: list[dict]) -> tuple[int, bool]:
        groups: dict[str, list[dict]] = defaultdict(list)
        for item in items:
            groups[item["expected_identity"]].append(item)
        total = 0
        complete = True
        for group in groups.values():
            first = group[0]
            link_count = first["expected_hardlink_count"]
            if not link_count:
                complete = False
                continue
            removes_last_source_link = len(group) >= link_count
            cross_volume = (first["destination_root_id"] is not None
                            and self._destination_root(first["destination_root_id"], first["action"])["volume_identity"]
                            != root["volume_identity"])
            if removes_last_source_link and (first["action"] == "delete_permanently" or cross_volume):
                total += first["size_bytes"]
        return total, complete

    def _space_explanation(self, items: list[dict], root: dict) -> str:
        if any(item["action"] == "delete_permanently" for item in items):
            return "永久删除的预计释放按文件身份和硬链接数量去重；删除一个名称不一定会释放整份数据。"
        if any(self._destination_root(item["destination_root_id"], item["action"])["volume_identity"]
               != root["volume_identity"] for item in items):
            return "跨盘操作分别计算源盘释放和目标盘消耗；目标完整发布后才会允许删除源文件。"
        return "同盘移动或隔离只改变位置，预计实际释放为 0，不把换位置当作清理。"

    def _root(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM scan_roots WHERE id=? AND removed_at IS NULL", (root_id,)).fetchone()
        if not row or not row["enabled"]:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到可用的扫描位置。", exit_code=3)
        return dict(row)

    def _destination_root(self, root_id: str, action: str) -> dict:
        table = "quarantine_roots" if action in ("quarantine", "recycle") else "scan_roots"
        with self.db.read() as conn:
            row = conn.execute(f"SELECT * FROM {table} WHERE id=? AND enabled=1", (root_id,)).fetchone()
        if not row:
            label = "隔离或回收位置" if action in ("quarantine", "recycle") else "目标位置"
            raise AppError(ErrorCode.NOT_FOUND, f"没有找到可用的{label}。", exit_code=3)
        result = dict(row)
        if "removed_at" in result and result["removed_at"]:
            raise AppError(ErrorCode.NOT_FOUND, "这个目标位置已经停用。", exit_code=3)
        return result

    def _latest_complete_scan(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute(
                """SELECT * FROM scan_runs WHERE root_id=? AND status='completed' AND coverage_ratio=1
                   ORDER BY completed_at DESC LIMIT 1""", (root_id,)
            ).fetchone()
        if not row:
            raise AppError(ErrorCode.CONFLICT, "需要一次完整且无错误的扫描，才能生成处理计划。", exit_code=5)
        return dict(row)

    def _scan_entry(self, scan_id: str, root_id: str, relative: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute(
                """SELECT e.*,h.sha256 AS expected_hash FROM file_entries e
                   LEFT JOIN file_hashes h ON h.scan_id=e.scan_id AND h.root_id=e.root_id
                     AND h.relative_path=e.relative_path AND h.status='completed'
                   WHERE e.scan_id=? AND e.root_id=? AND e.relative_path=?""",
                (scan_id, root_id, relative),
            ).fetchone()
        if not row:
            raise AppError(ErrorCode.INVALID_ARGUMENT,
                           f"{relative} 不在这次完整扫描中，不能凭名称加入计划。", exit_code=2)
        return dict(row)
