from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import tomllib
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Any

import jcs

from file_governance.core.paths import file_identity
from file_governance.core.tool_capabilities import REGISTRY_VERSION, compatibility_for
from file_governance.core.volumes import list_volumes
from file_governance.data.db import Database
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import new_id, utc_now
from file_governance.models.planning import (
    CacheFinding,
    Eligibility,
    GovernancePlan,
    PlanningReport,
    ProjectCause,
    ProjectEvidence,
    ProjectIdentity,
    ProjectMembership,
)

ANALYSIS_VERSION = "project-planning-1.0"
MAX_MANIFEST_BYTES = 1024 * 1024
MANIFESTS = {
    "package.json": "node",
    "pyproject.toml": "python",
    "Cargo.toml": "rust",
    "go.mod": "go",
}
AUXILIARY_FILES = {
    "pnpm-lock.yaml", "package-lock.json", "yarn.lock", "uv.lock", "poetry.lock", "Cargo.lock", "go.sum",
}
REVIEW_ONLY = "需要重新检查项目配置、运行中的工具和文件状态；这里只提供规划，不执行清理。"


class PlanningService:
    def __init__(self, db: Database):
        self.db = db

    def analyze(self, root_id: str, *, allow_project_config_read: bool = False,
                actor: str = "local_ui_user", entry_point: str = "local_ui") -> dict:
        scan = self._scan(root_id)
        root = self._root(root_id)
        report_id = new_id("planning")
        job_id = new_id("job")
        now = utc_now()
        with self.db.write() as conn:
            token = self.db.next_fencing_token(conn)
            conn.execute(
                """INSERT INTO jobs(id,job_type,status,fencing_token,created_at,started_at,result_json)
                   VALUES(?,'planning_analysis','running',?,?,?,?)""",
                (job_id, token, now, now, json.dumps({"planning_id": report_id, "root_id": root_id})),
            )
        try:
            report = self._build_report(
                report_id, root, scan, allow_project_config_read=allow_project_config_read,
                actor=actor, entry_point=entry_point,
            )
            payload = report.model_dump(mode="json")
            canonical = jcs.canonicalize(payload)
            report_hash = hashlib.sha256(canonical).hexdigest()
            with self.db.write() as conn:
                conn.execute(
                    """INSERT INTO planning_runs
                       (id,root_id,scan_id,status,project_config_read,analysis_version,registry_version,
                        coverage_ratio,report_json,report_hash,created_at)
                       VALUES(?,?,?,'completed',?,?,?,?,?,?,?)""",
                    (report_id, root_id, scan["id"], int(allow_project_config_read), ANALYSIS_VERSION,
                     REGISTRY_VERSION, scan["coverage_ratio"], json.dumps(payload, ensure_ascii=False),
                     report_hash, now),
                )
                conn.execute(
                    "UPDATE jobs SET status='completed',progress=1,completed_at=?,result_json=? WHERE id=?",
                    (utc_now(), json.dumps({"planning_id": report_id, "root_id": root_id}), job_id),
                )
                self.db.audit(
                    conn, actor=actor, entry_point=entry_point, object_type="planning", object_id=report_id,
                    action="analyze_project_causes", result="success",
                    details=json.dumps({"project_config_read": allow_project_config_read, "scan_id": scan["id"]}),
                )
            return payload
        except Exception as exc:
            with self.db.write() as conn:
                conn.execute(
                    "UPDATE jobs SET status='failed',completed_at=?,error_summary=? WHERE id=?",
                    (utc_now(), str(exc), job_id),
                )
            raise

    def latest(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT report_json FROM planning_runs WHERE root_id=? AND status='completed' ORDER BY created_at DESC LIMIT 1",
                (root_id,),
            ).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "这个位置还没有治理规划。", exit_code=3)
        return json.loads(row["report_json"])

    def get(self, planning_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT report_json FROM planning_runs WHERE id=?", (planning_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这份治理规划。", exit_code=3)
        return json.loads(row["report_json"])

    def export_package(self, planning_id: str) -> dict:
        report = self.get(planning_id)
        # 报告只含相对路径和筛选后的配置字段，不包含清单正文、授权或访问凭证。
        payload = {"format_version": "1.0", "exported_at": utc_now(), "report": report,
                   "path_mode": "relative_logical_paths", "authorization_included": False}
        digest = hashlib.sha256(jcs.canonicalize(payload)).hexdigest()
        return {"payload": payload, "sha256": digest, "canonicalization": "RFC8785-JCS"}

    def export(self, planning_id: str, target: str | Path) -> dict:
        package = self.export_package(planning_id)
        destination = Path(target).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"path": str(destination), "sha256": package["sha256"], "contains_absolute_paths": False,
                "contains_authorization": False}

    def _build_report(self, report_id: str, root: dict, scan: dict, *, allow_project_config_read: bool,
                      actor: str, entry_point: str) -> PlanningReport:
        root_id = root["id"]
        scan_id = scan["id"]
        names = tuple(MANIFESTS) + tuple(AUXILIARY_FILES)
        placeholders = ",".join("?" for _ in names)
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT * FROM file_entries WHERE scan_id=? AND root_id=? AND name IN ({placeholders})",
                (scan_id, root_id, *names),
            ).fetchall()
        # 目录记录可能在百万级，逐行读取，只保留项目根和候选缓存的必要信息。
        by_parent: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            by_parent[row["parent_path"]].append(dict(row))

        projects: list[ProjectIdentity] = []
        manifest_rows: dict[str, list[dict]] = {}
        workspace_patterns: dict[str, list[str]] = {}
        config_reads = 0
        for path in sorted(by_parent):
            manifests = [row for row in by_parent[path] if row["name"] in MANIFESTS]
            if not manifests:
                continue
            manifest_rows[path] = manifests
            project_id = self._stable_id("project", root_id, path)
            ecosystems = sorted({MANIFESTS[row["name"]] for row in manifests})
            evidence: list[ProjectEvidence] = []
            uncertainties: list[str] = []
            display_name = PurePosixPath(path).name if path != "." else root["logical_name"]
            package_managers: dict[str, str | None] = {}
            parsed_workspace_patterns: list[str] = []
            for row in manifests:
                parsed: dict[str, Any] = {}
                status = "metadata_only"
                if allow_project_config_read:
                    raw, status = self._read_manifest(root, row)
                    if raw is not None:
                        config_reads += 1
                        try:
                            parsed = self._parse_manifest(row["name"], raw)
                            status = "parsed"
                        except (ValueError, TypeError, tomllib.TOMLDecodeError, json.JSONDecodeError):
                            parsed = {}
                            status = "parse_failed"
                if status == "parsed":
                    if row["name"] == "package.json":
                        display_name = str(parsed.get("name") or display_name)
                        manager = parsed.get("package_manager")
                        if manager:
                            package_managers[manager[0]] = manager[1]
                        parsed_workspace_patterns = parsed.get("workspaces", [])
                    elif "display_name" in parsed:
                        display_name = str(parsed["display_name"] or display_name)
                elif status == "metadata_only":
                    uncertainties.append("未读取项目配置，工具版本和缓存设置尚未确认。")
                else:
                    uncertainties.append(f"项目配置 {row['name']} 未能读取或解析，相关结论已降级为不确定。")
                evidence.append(ProjectEvidence(
                    evidence_type="project_manifest", source_path=row["relative_path"],
                    parser_version=ANALYSIS_VERSION, status=status,
                    details={"ecosystem": MANIFESTS[row["name"]]},
                ))
            auxiliary_names = {row["name"] for row in by_parent[path] if row["name"] in AUXILIARY_FILES}
            if "node" in ecosystems and "pnpm" not in package_managers and "pnpm-lock.yaml" in auxiliary_names:
                package_managers["pnpm"] = None
            if "python" in ecosystems:
                if "uv.lock" in auxiliary_names:
                    package_managers["uv"] = None
                elif "poetry.lock" in auxiliary_names:
                    package_managers["poetry"] = None
            coverage = scan["coverage_ratio"]
            projects.append(ProjectIdentity(
                id=project_id, relative_path=path, display_name=display_name, ecosystems=ecosystems,
                package_managers=package_managers,
                status=("confirmed" if allow_project_config_read and all(item.status == "parsed" for item in evidence)
                        else "possible" if not allow_project_config_read else "uncertain"),
                coverage_ratio=coverage, evidence=evidence, uncertainties=list(dict.fromkeys(uncertainties)),
            ))
            workspace_patterns[project_id] = [
                pattern for pattern in parsed_workspace_patterns
                if not pattern.startswith(("/", "\\")) and ".." not in PurePosixPath(pattern).parts
            ]

        project_by_path = {project.relative_path: project for project in projects}
        project_roots = sorted(project_by_path, key=lambda value: len(PurePosixPath(value).parts), reverse=True)
        for project in projects:
            for row in manifest_rows[project.relative_path]:
                if row["name"] != "package.json" or not workspace_patterns[project.id]:
                    continue
                for other in projects:
                    if other.id == project.id:
                        continue
                    member = self._relative_to(other.relative_path, project.relative_path)
                    if member and any(fnmatch.fnmatchcase(member, pattern.rstrip("/")) for pattern in workspace_patterns[project.id]):
                        other.evidence.append(ProjectEvidence(
                            evidence_type="workspace_membership", source_path=project.relative_path + "/package.json",
                            parser_version=ANALYSIS_VERSION, status="parsed", details={"workspace_root": project.relative_path},
                        ))

        if allow_project_config_read:
            with self.db.write() as conn:
                self.db.audit(
                    conn, actor=actor, entry_point=entry_point, object_type="project_config_read", object_id=report_id,
                    action="read_project_manifests_for_planning", result="success",
                    details=json.dumps({"file_count": config_reads, "max_bytes_per_file": MAX_MANIFEST_BYTES,
                                        "allowed_names": sorted(MANIFESTS), "scan_id": scan_id}),
                )

        memberships: list[ProjectMembership] = []
        caches: list[CacheFinding] = []
        covered_cache_paths: list[str] = []
        project_causes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        workspace_project_ids = {
            project.id for project in projects
            if any(item.evidence_type == "workspace_membership" for item in project.evidence)
        }
        for row in self._directory_rows(scan_id, root_id):
            path = row["relative_path"]
            project_path = self._nearest_project(path, project_roots)
            project = project_by_path.get(project_path) if project_path else None
            if project and path == project.relative_path:
                project.coverage_ratio = row["coverage_ratio"]
                project_causes[project.id]["total_bytes"] = row["total_bytes"]
            if project and path != project.relative_path:
                membership = "workspace_member" if project.id in workspace_project_ids else "member"
                memberships.append(ProjectMembership(
                    relative_path=path, project_id=project.id, relationship=membership,
                    reason=("归属于最近的项目，且该项目已确认是工作区成员" if membership == "workspace_member"
                            else "归属于最近的已识别项目清单根"),
                ))
            if not project or path == project.relative_path:
                continue
            spec = self._cache_spec(project, path)
            if not spec:
                continue
            if any(self._relative_to(path, ancestor) is not None for ancestor in covered_cache_paths):
                continue
            covered_cache_paths.append(path)
            cache_id = self._stable_id("cache", root_id, path)
            finding = CacheFinding(
                id=cache_id, project_id=project.id, relative_path=path, observed_bytes=row["total_bytes"],
                purpose=spec["purpose"], ownership=spec["ownership"], rebuildability=spec["rebuildability"],
                sharing_eligibility=spec["sharing"], cleanup_eligibility=spec["cleanup"],
                evidence=[ProjectEvidence(
                    evidence_type="project_relative_structure", source_path=path,
                    parser_version=ANALYSIS_VERSION, status="metadata_only",
                    details={"project_root": project.relative_path, "ecosystems": project.ecosystems},
                )],
                uncertainties=spec["uncertainties"],
            )
            caches.append(finding)
            project_causes[project.id][finding.purpose] += finding.observed_bytes

        # 父项目的总大小包含嵌套子项目；子项目单列，避免被误报为父项目的未知资料。
        for child in projects:
            child_values = project_causes[child.id]
            if not child_values["total_bytes"]:
                continue
            ancestors = [path for path in project_roots
                         if path != child.relative_path
                         and self._relative_to(child.relative_path, path) not in (None, "")]
            parent_path = self._nearest_project(child.relative_path, ancestors)
            if parent_path:
                project_causes[project_by_path[parent_path].id]["nested_projects"] += child_values["total_bytes"]

        causes: list[ProjectCause] = []
        growth_by_project = self._growth_by_project(root_id, projects)
        for project in projects:
            values = project_causes[project.id]
            known = sum(value for key, value in values.items() if key != "total_bytes")
            categories = {key: value for key, value in values.items() if key != "total_bytes" and value > 0}
            categories["source_and_unconfirmed"] = max(0, values["total_bytes"] - known)
            dependency = categories.get("dependency", 0)
            cache_bytes = sum(categories.get(key, 0) for key in ("tool_cache", "download_cache", "build_output"))
            summary = (
                f"项目依赖约 {self._percent(dependency, values['total_bytes'])}%，"
                f"构建与工具缓存约 {self._percent(cache_bytes, values['total_bytes'])}%"
            )
            if categories.get("nested_projects", 0):
                summary += f"，其中子项目约 {self._percent(categories['nested_projects'], values['total_bytes'])}%"
            summary += "；其余内容包含项目原始资料和尚未确认用途的文件。"
            causes.append(ProjectCause(
                project_id=project.id, categories=categories, growth_bytes=growth_by_project.get(project.id),
                summary=summary, coverage_ratio=project.coverage_ratio,
            ))

        plans = self._review_plans(projects, caches) + self._shared_cache_plans(root, projects, caches)
        warnings: list[str] = []
        if not allow_project_config_read:
            warnings.append("本次只使用扫描得到的文件信息，没有读取项目配置正文；工具版本和共享兼容性仍需确认。")
        if not projects:
            warnings.append("没有找到足够的项目证据。不会仅根据文件夹名称猜测项目或缓存用途。")
        if scan["coverage_ratio"] < 1:
            warnings.append("扫描覆盖不完整，所有共享和清理结论都只能作为检查线索。")
        return PlanningReport(
            analysis_version=ANALYSIS_VERSION, id=report_id, root_id=root_id, scan_id=scan_id,
            created_at=utc_now(), project_config_read=allow_project_config_read,
            coverage_ratio=scan["coverage_ratio"], projects=projects, memberships=memberships,
            caches=caches, causes=causes, plans=plans, warnings=warnings, registry_version=REGISTRY_VERSION,
        )

    def _cache_spec(self, project: ProjectIdentity, path: str) -> dict[str, Any] | None:
        relative = self._relative_to(path, project.relative_path)
        if not relative:
            return None
        unsupported_sharing = Eligibility(status="unsupported", reasons=["项目内依赖或构建目录不能直接当作统一下载缓存。"])
        review_cleanup = Eligibility(status="review_only", reasons=[REVIEW_ONLY])
        uncertain_cleanup = Eligibility(status="uncertain", reasons=["尚未确认生成方式、是否仍在使用以及是否含有用户修改。"])
        if relative == "node_modules" and "node" in project.ecosystems:
            has_lock = any(manager in project.package_managers for manager in ("pnpm", "npm", "yarn"))
            return {"purpose": "dependency", "ownership": "project_private",
                    "rebuildability": "confirmed" if has_lock else "unknown",
                    "sharing": unsupported_sharing, "cleanup": review_cleanup, "uncertainties": [
                        "依赖可重新安装不等于可以直接删除；还需检查锁文件、包管理器和项目是否正在运行。"
                    ]}
        if relative in (".venv", "venv") and "python" in project.ecosystems:
            return {"purpose": "dependency", "ownership": "project_private", "rebuildability": "unknown",
                    "sharing": unsupported_sharing, "cleanup": review_cleanup,
                    "uncertainties": ["虚拟环境可能包含本地安装或手动修改，不能仅凭目录名删除。"]}
        parts = PurePosixPath(relative).parts
        if parts[-1] in ("__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache") and "python" in project.ecosystems:
            return {"purpose": "tool_cache", "ownership": "project_private", "rebuildability": "confirmed",
                    "sharing": unsupported_sharing, "cleanup": review_cleanup,
                    "uncertainties": ["可重建不代表当前可安全清理，执行前仍需确认相关工具没有运行。"]}
        if len(parts) == 1 and (
            (parts[0] == "target" and "rust" in project.ecosystems)
            or (parts[0] in ("dist", "build", ".next", ".nuxt", ".turbo", ".parcel-cache") and "node" in project.ecosystems)
        ):
            purpose = "tool_cache" if parts[0] in (".turbo", ".parcel-cache") else "build_output"
            return {"purpose": purpose, "ownership": "project_private", "rebuildability": "unknown",
                    "sharing": unsupported_sharing, "cleanup": uncertain_cleanup,
                    "uncertainties": ["构建目录可能含有用户需要的唯一产物，必须先核对生成脚本和发布流程。"]}
        return None

    def _review_plans(self, projects: list[ProjectIdentity], caches: list[CacheFinding]) -> list[GovernancePlan]:
        plans: list[GovernancePlan] = []
        ecosystems = sorted({ecosystem for project in projects for ecosystem in project.ecosystems})
        for ecosystem in ecosystems:
            members = [project for project in projects if ecosystem in project.ecosystems]
            related = [cache for cache in caches if cache.project_id in {project.id for project in members}]
            if not members or not related:
                continue
            ecosystem_name = {"node": "Node.js", "python": "Python", "rust": "Rust", "go": "Go"}.get(ecosystem, ecosystem)
            plans.append(GovernancePlan(
                id=new_id("gplan"), plan_type="cache_review",
                title=f"统一检查 {len(members)} 个 {ecosystem_name} 项目的缓存设置",
                status="needs_information" if any(project.package_managers == {} for project in members) else "ready_for_user_review",
                summary="这些项目存在依赖、构建或工具缓存。先统一核对工具和配置，再决定是否调整；观察到的大小不是可直接释放空间。",
                affected_project_ids=[project.id for project in members],
                related_cache_ids=[cache.id for cache in related],
                observed_cache_bytes=sum(cache.observed_bytes for cache in related),
                prerequisites=["确认每个项目的工具、版本、锁文件和当前配置", "确认相关构建和包管理器没有运行"],
                steps=["按项目列出当前缓存位置和用途", "选择一个项目检查并预演调整方案", "验证项目仍能正常安装、构建和运行", "再决定是否逐项目统一设置"],
                validation=["核对每个项目的安装与构建结果", "检查是否产生新的重复缓存", "分别记录每个项目的成功、失败和未执行状态"],
                rollback=["恢复该项目原配置和原缓存路径", "保留验证期间新增的数据，不删除其他项目仍在使用的缓存"],
                open_questions=["是否有项目使用了不同的工具、版本或特殊构建流程？"],
            ))
        return plans

    def _shared_cache_plans(self, root: dict, projects: list[ProjectIdentity], caches: list[CacheFinding]) -> list[GovernancePlan]:
        candidates = [project for project in projects if "pnpm" in project.package_managers]
        if len(candidates) < 2:
            return []
        versions = {project.package_managers["pnpm"] for project in candidates}
        majors = {version.split(".", 1)[0] for version in versions if version}
        filesystem = "unknown"
        for volume in list_volumes():
            if volume["mountpoint"].lower() == str(root["volume_identity"]).lower():
                filesystem = volume["filesystem"]
                break
        checks = [compatibility_for(
            "pnpm", project.package_managers["pnpm"], filesystem=filesystem, coverage_ratio=project.coverage_ratio,
        ) for project in candidates]
        reasons = [reason for check in checks for reason in check["reasons"]]
        if len(majors) != 1 or any(version is None for version in versions):
            reasons.append("需要所有项目使用已验证且兼容的同一 pnpm 主版本。")
        reasons = list(dict.fromkeys(reasons))
        ready = not reasons
        return [GovernancePlan(
            id=new_id("gplan"), plan_type="shared_download_cache",
            title=f"规划 {len(candidates)} 个 pnpm 项目的统一下载存储",
            status="ready_for_user_review" if ready else "needs_information",
            summary="可以进一步评审共享方案。" if ready else "这些项目暂时不能直接共用缓存，需要先补齐版本、权限或环境证据。",
            affected_project_ids=[project.id for project in candidates],
            related_cache_ids=[cache.id for cache in caches if cache.project_id in {project.id for project in candidates} and cache.purpose == "download_cache"],
            observed_cache_bytes=0,
            target_layout="由用户选择经过验证的同用户、同磁盘共享存储位置；不自动指定或修改配置。",
            prerequisites=(reasons or []) + checks[0].get("remaining_runtime_checks", []),
            steps=["保存每个项目的原设置", "复制并校验所需缓存，不删除原缓存", "只选择一个项目试运行共享设置", "验证成功后再逐项目决定切换"],
            validation=["逐项目验证依赖安装和构建", "核对共享存储没有跨用户或跨环境混用", "确认旧副本仍完整，当前释放空间按 0 计算"],
            rollback=["验证失败时恢复该项目原设置和原缓存路径，不删除现有文件", "保留切换后新增数据，不影响其他项目"],
            open_questions=[] if ready else ["请确认各项目实际使用的 pnpm 版本和缓存配置。"],
            compatibility={"projects": checks, "static_review_passed": ready,
                           "current_reclaimable_explanation": "仅调整设置不会立即释放空间；旧副本只能另行检查并授权清理。"},
        )]

    def _growth_by_project(self, root_id: str, projects: list[ProjectIdentity]) -> dict[str, int]:
        try:
            from file_governance.services.analysis_service import AnalysisService
            growth = AnalysisService(self.db).growth(root_id)
        except AppError:
            return {}
        result: dict[str, int] = {}
        roots = sorted((project.relative_path for project in projects), key=len, reverse=True)
        by_path = {project.relative_path: project.id for project in projects}
        for change in growth["changes"]:
            project_path = self._nearest_project(change["path"], roots)
            if project_path:
                result[by_path[project_path]] = result.get(by_path[project_path], 0) + change["byte_change"]
        return result

    def _read_manifest(self, root: dict, row: dict) -> tuple[bytes | None, str]:
        if row["kind"] != "file" or row["size_bytes"] > MAX_MANIFEST_BYTES:
            return None, "not_read"
        absolute = Path(root["path"]) / Path(*PurePosixPath(row["relative_path"]).parts)
        try:
            descriptor = os.open(absolute, os.O_RDONLY)
            try:
                before = os.fstat(descriptor)
                if (before.st_size != row["size_bytes"] or before.st_mtime_ns != row["mtime_ns"]
                        or file_identity(before) != row["file_identity"]):
                    return None, "changed"
                with os.fdopen(descriptor, "rb", closefd=False) as handle:
                    raw = handle.read(MAX_MANIFEST_BYTES + 1)
                after = os.fstat(descriptor)
                if len(raw) > MAX_MANIFEST_BYTES or after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns:
                    return None, "changed"
                return raw, "read"
            finally:
                os.close(descriptor)
        except OSError:
            return None, "not_read"

    @staticmethod
    def _parse_manifest(name: str, raw: bytes) -> dict[str, Any]:
        if name == "package.json":
            value = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(value, dict):
                raise TypeError("package.json 必须是对象")
            manager = None
            declaration = value.get("packageManager")
            if isinstance(declaration, str) and "@" in declaration:
                tool, version = declaration.rsplit("@", 1)
                if tool and version:
                    manager = (tool, version)
            workspaces = value.get("workspaces", [])
            if isinstance(workspaces, dict):
                workspaces = workspaces.get("packages", [])
            if not isinstance(workspaces, list):
                workspaces = []
            return {"name": value.get("name"), "package_manager": manager,
                    "workspaces": [item for item in workspaces if isinstance(item, str)]}
        if name in ("pyproject.toml", "Cargo.toml"):
            value = tomllib.loads(raw.decode("utf-8-sig"))
            if name == "pyproject.toml":
                return {"display_name": value.get("project", {}).get("name")}
            return {"display_name": value.get("package", {}).get("name")}
        if name == "go.mod":
            for line in raw.decode("utf-8-sig").splitlines():
                if line.startswith("module "):
                    return {"display_name": line.removeprefix("module ").strip().rsplit("/", 1)[-1]}
            return {}
        return {}

    @staticmethod
    def _nearest_project(path: str, roots: list[str]) -> str | None:
        for root in roots:
            if PlanningService._relative_to(path, root) is not None:
                return root
        return None

    @staticmethod
    def _relative_to(path: str, root: str) -> str | None:
        if root == ".":
            return path if path != "." else ""
        if path == root:
            return ""
        prefix = root.rstrip("/") + "/"
        return path[len(prefix):] if path.startswith(prefix) else None

    @staticmethod
    def _stable_id(prefix: str, root_id: str, path: str) -> str:
        return prefix + "_" + hashlib.sha256(f"{root_id}\0{path}".encode()).hexdigest()[:16]

    @staticmethod
    def _percent(value: int, total: int) -> str:
        return f"{value / total * 100:.0f}" if total else "0"

    def _directory_rows(self, scan_id: str, root_id: str):
        with self.db.read() as conn:
            cursor = conn.execute(
                "SELECT * FROM directory_stats WHERE scan_id=? AND root_id=? ORDER BY depth,relative_path",
                (scan_id, root_id),
            )
            yield from cursor

    def _scan(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute(
                """SELECT * FROM scan_runs WHERE root_id=? AND status IN ('completed','completed_with_errors')
                   ORDER BY completed_at DESC LIMIT 1""", (root_id,),
            ).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "请先完成一次扫描，再生成治理规划。", exit_code=3)
        return dict(row)

    def _root(self, root_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM scan_roots WHERE id=? AND removed_at IS NULL", (root_id,)).fetchone()
        if not row:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个扫描位置。", exit_code=3)
        return dict(row)
