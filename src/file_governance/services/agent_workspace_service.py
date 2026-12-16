from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now


NOTE_TYPES = {"fact", "hypothesis", "user_explanation", "conclusion", "validation"}
PROJECT_MARKERS = {
    "package.json", "pnpm-workspace.yaml", "yarn.lock", "package-lock.json",
    "pyproject.toml", "requirements.txt", "uv.lock", "poetry.lock", "Pipfile",
    "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts",
    "settings.gradle", "composer.json", "Gemfile", "*.sln", "*.csproj",
}
CACHE_COMPONENTS = {
    "node_modules", ".pnpm-store", ".yarn", ".npm", ".cache", ".uv", ".venv", "venv",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "target", "build",
    "dist", ".gradle", ".m2", ".cargo", ".docker", "buildkit",
}


def _is_descendant(path: str, ancestor: str) -> bool:
    return ancestor == "." or path.startswith(ancestor.rstrip("/") + "/")


class AgentWorkspaceService:
    """为会话提供经过统计和去重的证据，不替用户作执行批准。"""

    def __init__(self, ctx):
        self.ctx = ctx
        self.db = ctx.db

    def workspace_brief(self) -> dict:
        roots = self.ctx.scans.list_roots(include_disabled=False)
        if not roots:
            self.ctx.collection.discover()
            roots = self.ctx.scans.list_roots(include_disabled=False)
        overview = self.ctx.analysis.overview()
        states = {item["root_id"]: item for item in self.ctx.collection.list_states()}
        growth = []
        for root in roots:
            result = self.growth_drivers(root["id"], limit=8)
            if result.get("status") == "ok":
                growth.append({
                    "root_id": root["id"], "path": root["path"],
                    "before_scan_id": result["before_scan_id"], "after_scan_id": result["after_scan_id"],
                    "net_change_bytes": result["net_change_bytes"],
                    "top_drivers": result["items"][:5],
                    "comparable": result["comparable"],
                })
        with self.db.read() as conn:
            pending_grants = conn.execute(
                "SELECT COUNT(*) FROM authorization_requests WHERE status='pending'"
            ).fetchone()[0]
            recent_actions = [dict(row) for row in conn.execute(
                """SELECT id,job_id,action,state,result,source_path,destination_path,error_message,updated_at
                   FROM file_actions ORDER BY updated_at DESC LIMIT 20"""
            ).fetchall()]
            event_count = conn.execute("SELECT COUNT(*) FROM change_events").fetchone()[0]
        notes = self.list_notes(limit=12)
        return {
            "generated_at": utc_now(),
            "purpose": "找出磁盘持续变满的主要原因，并形成一次性处理和长期治理方案。",
            "volumes": overview["volumes"],
            "collection": {
                "automatic_volume_discovery": True,
                "reads_file_content": False,
                "states": [states.get(root["id"], {"root_id": root["id"], "quality": "insufficient"}) for root in roots],
                "recorded_change_events": event_count,
            },
            "latest_scans": [{
                "root_id": root["id"], "path": root["path"],
                "latest_scan": root["latest_scan"], "active_scan": root["active_scan"],
            } for root in overview["roots"]],
            "growth": growth,
            "tools": self.ctx.tools.list(),
            "pending_questions": self.ctx.governance.list_questions("pending"),
            "saved_analysis": notes,
            "active_recommendations": self.ctx.analysis.list_recommendations(status="active")[:10],
            "pending_authorization_requests": pending_grants,
            "recent_action_results": recent_actions,
            "data_quality": self._overall_quality(list(states.values())),
            "next_steps": self._next_steps(roots, growth, notes),
            "safety": {
                "agent_can_read_metadata_and_save_analysis": True,
                "agent_can_approve_file_operations": False,
                "file_operations_require_fixed_plan_dry_run_and_local_grant": True,
            },
        }

    def growth_drivers(self, root_id: str | None = None, *, limit: int = 30) -> dict:
        if root_id is None:
            return {"roots": [self.growth_drivers(root["id"], limit=limit)
                              for root in self.ctx.scans.list_roots(include_disabled=False)]}
        self.ctx.scans.get_root(root_id)
        try:
            raw = self.ctx.analysis.growth(root_id)
        except AppError as exc:
            if exc.code == ErrorCode.INSUFFICIENT_HISTORY:
                return {
                    "root_id": root_id, "status": "insufficient_history", "items": [],
                    "message": "至少需要两次完整检查，才能判断哪些位置正在增长。当前占用不等于增长速度。",
                }
            raise
        rows = []
        for item in raw["changes"]:
            change = dict(item)
            change["before_bytes"] = int(change.get("before_bytes") or 0)
            change["after_bytes"] = int(change.get("after_bytes") or 0)
            change["byte_change"] = int(change.get("byte_change") or 0)
            rows.append(change)
        positive = self._deduplicate(rows, 1)
        negative = self._deduplicate(rows, -1)
        root_net = next((row["byte_change"] for row in rows if row["path"] == "."), None)
        gross_positive = sum(item["byte_change"] for item in positive)
        gross_negative = sum(item["byte_change"] for item in negative)
        items = sorted(positive + negative, key=lambda item: -abs(item["byte_change"]))[:max(1, min(limit, 100))]
        for item in items:
            sign_total = gross_positive if item["byte_change"] > 0 else abs(gross_negative)
            item["contribution_ratio"] = round(abs(item["byte_change"]) / sign_total, 4) if sign_total else None
            item["related_project"] = self._project_for_path(root_id, raw["after_scan_id"], item["path"])
            item["interpretation_limit"] = "这是空间变化贡献者，不是未经验证的根因。"
        return {
            "root_id": root_id, "status": "ok", "before_scan_id": raw["before_scan_id"],
            "after_scan_id": raw["after_scan_id"], "comparable": raw["comparable"],
            "warning": raw["warning"],
            "net_change_bytes": root_net if root_net is not None else gross_positive + gross_negative,
            "positive_change_bytes": gross_positive, "negative_change_bytes": gross_negative,
            "deduplication": "同一变化链上只保留一个主要贡献者；父目录与子目录不会重复相加。",
            "items": items,
        }

    @staticmethod
    def _deduplicate(rows: list[dict], sign: int) -> list[dict]:
        candidates = [row for row in rows if row["path"] != "." and row["byte_change"] * sign > 0]
        candidates.sort(key=lambda row: (-abs(row["byte_change"]), row["path"].count("/"), row["path"]))
        selected: list[dict] = []
        for candidate in candidates:
            if any(_is_descendant(candidate["path"], chosen["path"]) or
                   _is_descendant(chosen["path"], candidate["path"]) for chosen in selected):
                continue
            item = dict(candidate)
            item["child_evidence"] = [
                {"path": other["path"], "byte_change": other["byte_change"]}
                for other in candidates
                if other["path"] != candidate["path"] and _is_descendant(other["path"], candidate["path"])
            ][:10]
            selected.append(item)
        if not selected:
            root_change = next((row for row in rows if row["path"] == "." and row["byte_change"] * sign > 0), None)
            if root_change:
                selected.append(dict(root_change))
        return selected

    def diagnosis_evidence(self, root_id: str, relative_path: str = ".") -> dict:
        context = self.ctx.analysis.folder_context(root_id, relative_path)
        state = next((item for item in self.ctx.collection.list_states() if item["root_id"] == root_id), None)
        growth = self.growth_drivers(root_id)
        related_growth = [item for item in growth.get("items", [])
                          if item["path"] == relative_path or _is_descendant(item["path"], relative_path)
                          or _is_descendant(relative_path, item["path"])]
        project = self._project_for_path(root_id, context["scan_id"], relative_path)
        tools = self._related_tools(root_id, relative_path)
        profile = context.get("existing_profile")
        cache_hints = [part for part in relative_path.lower().split("/") if part in CACHE_COMPONENTS]
        unknown = []
        if growth.get("status") != "ok":
            unknown.append("缺少两次可比较的完整检查，不能确认增长速度。")
        if not profile:
            unknown.append("用户尚未说明这个位置的用途、重要性和保留要求。")
        if project and not project.get("manifest_content_read"):
            unknown.append("只识别到项目清单文件名，尚未读取或验证项目配置。")
        if not tools:
            unknown.append("尚未发现能直接对应此位置的开发工具缓存配置。")
        return {
            "observed": {
                "root_id": root_id, "relative_path": relative_path,
                "scan_id": context["scan_id"], "statistics": context["statistics"],
                "type_distribution": context["type_distribution"], "growth": related_growth,
                "collection_state": state,
            },
            "related": {
                "project": project, "tool_configurations": tools,
                "recent_activity": self.ctx.collection.recent_changes(root_id, relative_path, limit=50),
                "folder_profile": profile,
                "questions": self.ctx.governance.list_questions("pending", root_id),
                "saved_notes": self.list_notes(root_id=root_id, relative_path=relative_path),
            },
            "inferred": {
                "cache_path_name_hints": cache_hints,
                "warning": "目录名称只是线索，不能据此判定可以删除。",
            },
            "unknown": unknown,
            "file_name_samples": context["file_name_samples"],
            "reads_file_content": False,
        }

    def _project_for_path(self, root_id: str, scan_id: str, relative_path: str) -> dict | None:
        prefix = "" if relative_path == "." else relative_path.rstrip("/") + "/"
        exact_markers = sorted(name for name in PROJECT_MARKERS if not name.startswith("*."))
        placeholders = ",".join("?" for _ in exact_markers)
        ancestors = []
        if relative_path != ".":
            parts = relative_path.split("/")
            ancestors = ["/".join(parts[:index]) for index in range(1, len(parts) + 1)] + ["."]
        ancestor_placeholders = ",".join("?" for _ in ancestors)
        ancestor_filter = f" OR parent_path IN ({ancestor_placeholders})" if ancestors else ""
        with self.db.read() as conn:
            markers = conn.execute(
                f"""SELECT relative_path,parent_path,name FROM file_entries
                    WHERE scan_id=? AND kind='file' AND (relative_path LIKE ?{ancestor_filter})
                      AND (name IN ({placeholders}) OR name LIKE '%.sln' OR name LIKE '%.csproj')""",
                (scan_id, prefix + "%", *ancestors, *exact_markers),
            ).fetchall()
        if not markers:
            return None
        ancestor_markers = [row for row in markers if row["parent_path"] in ancestors]
        if ancestor_markers:
            markers = ancestor_markers
            markers.sort(key=lambda row: (-row["parent_path"].count("/"), -len(row["parent_path"])))
        else:
            markers.sort(key=lambda row: (row["parent_path"].count("/"), len(row["parent_path"])))
        marker = markers[0]
        return {
            "project_root_relative_path": marker["parent_path"],
            "marker_file_names": sorted({row["name"] for row in markers if row["parent_path"] == marker["parent_path"]}),
            "manifest_content_read": False,
            "evidence_type": "file_name_only",
        }

    def _related_tools(self, root_id: str, relative_path: str) -> list[dict]:
        root = self.ctx.scans.get_root(root_id)
        target = str((Path(root["path"]) / ("" if relative_path == "." else relative_path)).resolve())
        target_fold = target.casefold()
        related = []
        for tool in self.ctx.tools.list():
            cache = tool.get("cache_path")
            if not cache:
                continue
            try:
                cache_fold = str(Path(cache).resolve()).casefold()
            except (OSError, RuntimeError):
                continue
            if target_fold == cache_fold or target_fold.startswith(cache_fold.rstrip("\\/") + "\\") or \
                    cache_fold.startswith(target_fold.rstrip("\\/") + "\\") or \
                    target_fold.startswith(cache_fold.rstrip("\\/") + "/") or \
                    cache_fold.startswith(target_fold.rstrip("\\/") + "/"):
                related.append(tool)
        return related

    def start_project_analysis(self, root_id: str, *, allow_project_config_read: bool = False,
                               agent_name: str = "mcp-agent") -> dict:
        """后台生成项目证据；清单正文读取必须由当前会话明确授权。"""
        self.ctx.scans.get_root(root_id)
        job_id = new_id("job")
        now = utc_now()
        with self.db.write() as conn:
            active = conn.execute(
                """SELECT id FROM jobs WHERE job_type='project_analysis' AND status IN ('queued','running')
                   AND result_json LIKE ?""", (f'%{root_id}%',),
            ).fetchone()
            if active:
                raise AppError(ErrorCode.JOB_ACTIVE, "这个项目已有分析任务在进行。", exit_code=5)
            token = self.db.next_fencing_token(conn)
            conn.execute(
                """INSERT INTO jobs(id,job_type,status,fencing_token,created_at,result_json)
                   VALUES(?,'project_analysis','queued',?,?,?)""",
                (job_id, token, now, json.dumps({"root_id": root_id})),
            )
        thread = threading.Thread(
            target=self._run_project_analysis,
            args=(job_id, root_id, bool(allow_project_config_read), agent_name),
            name=f"file-governance-project-{job_id[-8:]}", daemon=True,
        )
        thread.start()
        return {"job_id": job_id, "status": "queued", "root_id": root_id,
                "project_config_read_allowed": bool(allow_project_config_read)}

    def _run_project_analysis(self, job_id: str, root_id: str, allow_read: bool, agent_name: str) -> None:
        with self.db.write() as conn:
            conn.execute("UPDATE jobs SET status='running',started_at=? WHERE id=?", (utc_now(), job_id))
        try:
            report = self.ctx.planning.analyze(
                root_id, allow_project_config_read=allow_read, actor=agent_name, entry_point="mcp",
            )
            result = {"root_id": root_id, "planning_id": report["id"],
                      "project_config_read": bool(allow_read)}
            with self.db.write() as conn:
                conn.execute(
                    """UPDATE jobs SET status='completed',progress=1,result_json=?,completed_at=? WHERE id=?""",
                    (json.dumps(result), utc_now(), job_id),
                )
        except Exception as exc:
            with self.db.write() as conn:
                conn.execute(
                    "UPDATE jobs SET status='failed',error_summary=?,completed_at=? WHERE id=?",
                    (str(exc), utc_now(), job_id),
                )

    def save_note(self, *, note_type: str, title: str, body: str, evidence: dict,
                  root_id: str | None = None, relative_path: str | None = None,
                  confidence: float | None = None, source: str = "agent",
                  agent_name: str = "mcp-agent") -> dict:
        if note_type not in NOTE_TYPES:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "分析记录类型不正确。", exit_code=2)
        if not title.strip() or not body.strip() or len(title) > 500 or len(body) > 50000:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "分析标题和内容不能为空，且不能超过长度限制。", exit_code=2)
        if not isinstance(evidence, dict) or (not evidence and note_type != "user_explanation"):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "事实、假设、结论和验证结果必须附上证据编号或路径。", exit_code=2)
        if confidence is not None and not 0 <= confidence <= 1:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "置信度必须在 0 到 1 之间。", exit_code=2)
        if source not in {"agent", "user_conversation"}:
            raise AppError(ErrorCode.PERMISSION_DENIED, "分析记录来源不正确。", exit_code=4)
        if root_id:
            self.ctx.scans.get_root(root_id)
        note_id = new_id("note")
        with self.db.write() as conn:
            conn.execute(
                """INSERT INTO analysis_notes
                   (id,root_id,relative_path,note_type,title,body,evidence_json,confidence,source,agent_name,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (note_id, root_id, relative_path, note_type, title.strip(), body.strip(),
                 json.dumps(evidence, ensure_ascii=False), confidence, source, agent_name, utc_now()),
            )
            self.db.audit(conn, actor=agent_name, entry_point="mcp", object_type="analysis_note",
                          object_id=note_id, action="save", result="success")
        return self.get_note(note_id)

    def get_note(self, note_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM analysis_notes WHERE id=?", (note_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这条分析记录。", exit_code=3)
        return self._note(row)

    def list_notes(self, *, root_id: str | None = None, relative_path: str | None = None,
                   note_type: str | None = None, limit: int = 100) -> list[dict]:
        where = ["status='active'"]
        params: list[Any] = []
        if root_id:
            where.append("root_id=?")
            params.append(root_id)
        if relative_path is not None:
            where.append("relative_path=?")
            params.append(relative_path)
        if note_type:
            where.append("note_type=?")
            params.append(note_type)
        params.append(max(1, min(limit, 200)))
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT * FROM analysis_notes WHERE {' AND '.join(where)} ORDER BY created_at DESC LIMIT ?", params,
            ).fetchall()
        return [self._note(row) for row in rows]

    @staticmethod
    def _note(row) -> dict:
        item = dict(row)
        item["evidence"] = json.loads(item.pop("evidence_json"))
        return item

    @staticmethod
    def _overall_quality(states: list[dict]) -> dict:
        if not states:
            return {"level": "not_started", "message": "尚未开始磁盘检查。"}
        if any(item.get("baseline_status") == "not_started" for item in states):
            return {"level": "collecting", "message": "部分磁盘仍在等待首次完整检查。"}
        if any(item.get("quality") == "degraded" for item in states):
            return {"level": "degraded", "message": "部分变化记录存在缺口，结论需结合完整检查。"}
        return {"level": "usable", "message": "可以基于现有完整检查分析；仍须查看每个位置的限制。"}

    @staticmethod
    def _next_steps(roots: list[dict], growth: list[dict], notes: list[dict]) -> list[str]:
        if not roots:
            return ["启动自动磁盘检查。"]
        if not growth:
            return ["先取得一次完整基线，再在文件变化后进行第二次完整检查。"]
        if not notes:
            return ["查看增长贡献者和对应证据，区分事实、可能原因与缺失信息。"]
        return ["验证已有结论是否仍符合最新完整检查，再决定长期治理或处理计划。"]
