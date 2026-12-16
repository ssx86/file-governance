from __future__ import annotations

import asyncio
import hmac
import io
import json
import platform
import secrets
import socket
import sys
import threading
import time
import webbrowser
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import uvicorn
from fastapi import Body, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from file_governance.app import AppContext
from file_governance.core.volumes import list_volumes
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import failure, new_id, ok, utc_now
from file_governance.services.monitoring_service import MonitoringService
from file_governance.version import __version__

API_PREFIX = "/api/v1"
MAX_BODY_BYTES = 1024 * 1024
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
TERMINAL_JOBS = {"completed", "completed_with_errors", "failed", "cancelled_safe", "cancelled"}


class LocalConfirmations:
    """短时效、一次性确认；只证明请求来自已打开的本机页面。"""

    def __init__(self, ttl_seconds: int = 120):
        self.ttl_seconds = ttl_seconds
        self._items: dict[str, tuple[str, str, float]] = {}
        self._lock = threading.Lock()

    def issue(self, action: str, object_id: str) -> dict:
        confirmation_id = new_id("confirm")
        expires = time.monotonic() + self.ttl_seconds
        with self._lock:
            self._purge_locked()
            self._items[confirmation_id] = (action, object_id, expires)
        return {
            "confirmation_id": confirmation_id,
            "expires_at": datetime.fromtimestamp(time.time() + self.ttl_seconds, timezone.utc).isoformat(),
        }

    def consume(self, confirmation_id: str, action: str, object_id: str) -> None:
        with self._lock:
            self._purge_locked()
            item = self._items.pop(confirmation_id, None)
        if not item or item[:2] != (action, object_id):
            raise AppError(
                ErrorCode.PERMISSION_DENIED,
                "确认信息已失效，请重新提交。",
                exit_code=4,
            )

    def _purge_locked(self) -> None:
        now = time.monotonic()
        for key, (_, _, expires) in list(self._items.items()):
            if expires < now:
                self._items.pop(key, None)


class RootInput(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    logical_name: str | None = Field(default=None, max_length=200)


class RootStateInput(BaseModel):
    enabled: bool


class ExclusionInput(BaseModel):
    expression: str = Field(min_length=1, max_length=1000)
    reason: str = Field(default="用户设置的排除规则", max_length=1000)


class ConfirmationInput(BaseModel):
    action: str
    object_id: str


class AnswerInput(BaseModel):
    answer: str = Field(min_length=1, max_length=10000)
    note: str | None = Field(default=None, max_length=10000)
    confirmation_id: str


class PlanningInput(BaseModel):
    root_id: str
    allow_project_config_read: bool = False
    confirmation_id: str | None = None


class CleanupItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relative_path: str = Field(min_length=1, max_length=4096)
    action: str
    destination_root_id: str | None = None
    destination_path: str | None = Field(default=None, max_length=4096)
    evidence: dict[str, Any] = Field(default_factory=dict)
    keep_item_id: str | None = None


class CleanupPlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    root_id: str
    items: list[CleanupItemInput] = Field(min_length=1, max_length=1000)
    ttl_minutes: int = Field(default=60, ge=5, le=1440)


class ExecutePlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grant_id: str


class GrantRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: str
    reason: str = Field(default="", max_length=2000)


class RuleGrantRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_id: str
    source_root_id: str
    target_root_id: str | None = None
    actions: list[str] = Field(min_length=1)
    per_job_item_limit: int = Field(gt=0, le=1000)
    per_job_byte_limit: int = Field(gt=0)
    lifetime_item_limit: int = Field(gt=0)
    lifetime_byte_limit: int = Field(gt=0)
    uses: int = Field(gt=0, le=100)
    ttl_minutes: int = Field(default=1440, ge=5, le=43200)
    reason: str = Field(default="", max_length=2000)


class RulePlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relative_paths: list[str] = Field(min_length=1, max_length=1000)
    action: str


class ApprovalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: str
    display_hash: str = Field(min_length=64, max_length=64)


class GrantStateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str


class RiskConfigInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mountpoint: str | None = Field(default=None, max_length=1024)
    thresholds: dict[str, Any]
    confirmation_id: str


class RiskResetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mountpoint: str | None = Field(default=None, max_length=1024)
    confirmation_id: str


class RuleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    logical_name: str = Field(min_length=1, max_length=200)
    rule_type: str
    root_id: str
    path_glob: str = Field(min_length=1, max_length=1000)
    actions: list[str] = Field(min_length=1)


class ProfileInput(BaseModel):
    relative_path: str = Field(min_length=1, max_length=4096)
    purpose: str | None = Field(default=None, max_length=2000)
    origin: str | None = Field(default=None, max_length=2000)
    importance: str = "unknown"
    sensitivity: str = "unknown"
    retention_policy: str = "unspecified"
    allowed_actions: list[str] = Field(default_factory=list)
    forbidden_actions: list[str] = Field(default_factory=list)
    confirmation_id: str


def _status_for(exc: AppError) -> int:
    if exc.code == ErrorCode.INVALID_ARGUMENT:
        return 400
    if exc.code == ErrorCode.NOT_FOUND:
        return 404
    if exc.code in (ErrorCode.PERMISSION_DENIED, ErrorCode.GRANT_REQUIRED, ErrorCode.CHALLENGE_INVALID):
        return 403
    if exc.code == ErrorCode.INTERNAL_ERROR:
        return 500
    return 409


def _json_error(status: int, code: str, message: str, *, details: dict | None = None) -> JSONResponse:
    return JSONResponse(failure(code, message, details=details), status_code=status)


def _local_host(request: Request) -> bool:
    host = request.headers.get("host", "")
    try:
        parsed = urlsplit(f"http://{host}")
        return parsed.hostname in LOCAL_HOSTS and parsed.username is None
    except ValueError:
        return False


def _valid_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    if origin == "null":
        return False
    try:
        parsed = urlsplit(origin)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in LOCAL_HOSTS:
            return False
        request_host = urlsplit(f"http://{request.headers.get('host', '')}")
        return parsed.hostname == request_host.hostname and parsed.port == request_host.port
    except ValueError:
        return False


def create_app(ctx: AppContext, *, access_token: str | None = None,
               auto_monitor: bool = False) -> FastAPI:
    token = access_token or secrets.token_urlsafe(32)
    confirmations = LocalConfirmations()
    executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="file-governance")
    monitoring = MonitoringService(ctx) if auto_monitor else None
    if monitoring:
        monitoring.prepare()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if monitoring:
            monitoring.start()
        yield
        if monitoring:
            monitoring.stop()
        executor.shutdown(wait=False, cancel_futures=False)

    app = FastAPI(
        title="File Governance 本机服务",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.access_token = token
    app.state.monitoring = monitoring

    @app.middleware("http")
    async def protect_local_service(request: Request, call_next):
        path = request.url.path
        if path.startswith(API_PREFIX):
            if "access_token" in request.query_params or "token" in request.query_params:
                response = _json_error(400, "INVALID_ARGUMENT", "访问凭证不能放在网址中。")
            elif not _local_host(request) or not _valid_origin(request):
                response = _json_error(403, "PERMISSION_DENIED", "只允许从这台电脑上的页面访问。")
            elif request.headers.get("sec-fetch-site") == "cross-site":
                response = _json_error(403, "PERMISSION_DENIED", "已阻止其他网站发起的请求。")
            else:
                authorization = request.headers.get("authorization", "")
                supplied = authorization[7:] if authorization.startswith("Bearer ") else ""
                if not supplied or not hmac.compare_digest(supplied, token):
                    response = _json_error(401, "PERMISSION_DENIED", "请从 File Governance 打开本机页面。")
                elif int(request.headers.get("content-length", "0") or 0) > MAX_BODY_BYTES:
                    response = _json_error(413, "INVALID_ARGUMENT", "提交的内容过大。")
                elif request.method in ("POST", "PUT", "PATCH") and request.headers.get(
                    "content-type", ""
                ).split(";", 1)[0].strip().lower() != "application/json":
                    response = _json_error(415, "INVALID_ARGUMENT", "提交格式不正确，请刷新页面后重试。")
                else:
                    response = await call_next(request)
        else:
            response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if path.startswith(API_PREFIX):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError):
        return _json_error(_status_for(exc), exc.code, exc.message, details=exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_: Request, exc: RequestValidationError):
        fields = [{"field": ".".join(str(part) for part in item["loc"]), "message": item["msg"]}
                  for item in exc.errors()[:20]]
        return _json_error(422, "INVALID_ARGUMENT", "提交的信息不完整或格式不正确。", details={"fields": fields})

    @app.exception_handler(Exception)
    async def unexpected_error_handler(_: Request, exc: Exception):
        print(f"本机服务发生未预期错误：{type(exc).__name__}: {exc}")
        return _json_error(500, "INTERNAL_ERROR", "处理时遇到问题，没有执行文件清理。请稍后重试。")

    @app.get(f"{API_PREFIX}/overview")
    def overview():
        return ok(ctx.analysis.overview())

    @app.get(f"{API_PREFIX}/workspace")
    def workspace():
        return ok(ctx.workspace.workspace_brief())

    @app.get(f"{API_PREFIX}/connection-info")
    def connection_info():
        executable = Path(sys.executable)
        if executable.name.lower() == "pythonw.exe" and executable.with_name("python.exe").is_file():
            executable = executable.with_name("python.exe")
        config = {"mcpServers": {"file-governance": {
            "command": str(executable), "args": ["-m", "file_governance", "mcp", "serve"],
        }}}
        return ok({
            "version": __version__, "config": config,
            "config_text": json.dumps(config, ensure_ascii=False, indent=2),
            "skill": ctx.skills.manifest(),
            "starter_prompt": "请检查这台电脑哪些项目或缓存正在让磁盘持续变满。先分析原因和数据是否足够，不要清理任何文件。",
            "privacy": "扫描结果保存在这台电脑。会话助手只会收到你在会话中调用的数据；其隐私范围取决于你使用的助手平台。",
        })

    @app.get(f"{API_PREFIX}/connection/skill")
    def download_skill():
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for relative in ctx.skills.manifest()["files"]:
                archive.writestr(f"file-governance/{relative}", ctx.skills.read(relative))
        return Response(
            content=buffer.getvalue(), media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="file-governance-skill.zip"'},
        )

    @app.post(f"{API_PREFIX}/collection/start")
    def start_collection(payload: dict[str, Any] = Body(default_factory=dict)):
        return ok(ctx.collection.start(payload.get("root_id")))

    @app.get(f"{API_PREFIX}/volumes")
    def volumes():
        return ok([ctx.analysis.with_risk(volume) for volume in list_volumes()])

    @app.get(f"{API_PREFIX}/risk-config")
    def risk_config(mountpoint: str | None = None):
        return ok(ctx.analysis.risk_config(mountpoint))

    @app.put(f"{API_PREFIX}/risk-config")
    def set_risk_config(item: RiskConfigInput):
        selected = item.mountpoint or "*"
        confirmations.consume(item.confirmation_id, "set_risk_config", selected)
        return ok(ctx.analysis.set_risk_config(
            item.thresholds, selected, actor="local_ui_user", entry_point="local_ui",
        ))

    @app.post(f"{API_PREFIX}/risk-config/reset")
    def reset_risk_config(item: RiskResetInput):
        selected = item.mountpoint or "*"
        confirmations.consume(item.confirmation_id, "reset_risk_config", selected)
        return ok(ctx.analysis.reset_risk_config(
            selected, actor="local_ui_user", entry_point="local_ui",
        ))

    @app.get(f"{API_PREFIX}/service-status")
    def service_status():
        with ctx.db.read() as conn:
            schema_version = conn.execute("PRAGMA user_version").fetchone()[0]
            database_check = conn.execute("PRAGMA quick_check").fetchone()[0]
            active_jobs = conn.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0]
        return ok({
            "status": "ok" if database_check == "ok" else "needs_attention",
            "version": __version__, "schema_version": schema_version,
            "latest_schema_version": ctx.db.latest_version,
            "database_path": str(ctx.db.config.database_path), "data_directory": str(ctx.db.config.data_dir),
            "platform": platform.system(), "active_jobs": active_jobs,
            "database_check": database_check, "checked_at": utc_now(),
        })

    @app.get(f"{API_PREFIX}/monitoring")
    def monitoring_status():
        if not monitoring:
            return ok({"enabled": False, "automatic_volume_discovery": False,
                       "automatic_metadata_scan": False, "reads_file_content": False})
        return ok(monitoring.status())

    @app.get(f"{API_PREFIX}/capabilities")
    def capabilities():
        execution = ctx.execution.capabilities()
        available = execution["same_volume_move"]
        return ok({
            "scan": True,
            "folder_classification": True,
            "duplicate_verification": True,
            "cleanup": execution["permanent_delete"],
            "move": available,
            "quarantine": execution["quarantine"],
            "recycle": execution["recycle"],
            "recycle_mode": execution["recycle_mode"],
            "automatic_recycle_recovery": execution["automatic_recycle_recovery"],
            "recovery": execution["recovery"],
            "cross_volume_move": execution["cross_volume_move"],
            "message": ("同盘和跨盘移动、安全隔离、永久删除和恢复已经通过本机基础安全验证；"
                        "每次执行仍需单独许可。" if available else execution["message"]),
        })

    @app.get(f"{API_PREFIX}/roots")
    def roots(include_disabled: bool = True):
        return ok(ctx.scans.list_roots(include_disabled=include_disabled))

    @app.post(f"{API_PREFIX}/roots", status_code=201)
    def add_root(item: RootInput):
        return ok(ctx.scans.add_root(item.path, item.logical_name, actor="local_ui_user", entry_point="local_ui"))

    @app.patch(f"{API_PREFIX}/roots/{{root_id}}")
    def set_root_state(root_id: str, item: RootStateInput):
        return ok(ctx.scans.set_root_enabled(root_id, item.enabled, actor="local_ui_user", entry_point="local_ui"))

    @app.delete(f"{API_PREFIX}/roots/{{root_id}}")
    def remove_root(root_id: str):
        ctx.scans.remove_root(root_id, actor="local_ui_user", entry_point="local_ui")
        return ok({"removed_configuration": root_id, "files_changed": False})

    @app.get(f"{API_PREFIX}/roots/{{root_id}}/exclusions")
    def exclusions(root_id: str):
        return ok(ctx.scans.list_exclusions(root_id))

    @app.post(f"{API_PREFIX}/roots/{{root_id}}/exclusions", status_code=201)
    def add_exclusion(root_id: str, item: ExclusionInput):
        return ok(ctx.scans.add_exclusion(root_id, item.expression, item.reason, source="user"))

    @app.post(f"{API_PREFIX}/roots/{{root_id}}/scans", status_code=202)
    def start_scan(root_id: str):
        prepared = ctx.scans.prepare_scan(root_id, actor="local_ui_user", entry_point="local_ui")
        try:
            executor.submit(ctx.scans.run_prepared_scan, prepared["scan_id"], prepared["job_id"], root_id)
        except Exception:
            with ctx.db.write() as conn:
                conn.execute("UPDATE scan_runs SET status='failed',error_summary=? WHERE id=?",
                             ("无法启动后台扫描，请重试。", prepared["scan_id"]))
                conn.execute("UPDATE jobs SET status='failed',error_summary=? WHERE id=?",
                             ("无法启动后台扫描，请重试。", prepared["job_id"]))
            raise AppError(ErrorCode.INTERNAL_ERROR, "无法启动后台扫描，请重试。") from None
        return ok(prepared)

    @app.get(f"{API_PREFIX}/scans")
    def scans(root_id: str | None = None, limit: int = Query(50, ge=1, le=200)):
        return ok(ctx.scans.list_scans(root_id, limit))

    @app.get(f"{API_PREFIX}/scans/{{scan_id}}")
    def scan(scan_id: str):
        return ok(ctx.scans.get_scan(scan_id))

    @app.post(f"{API_PREFIX}/scans/{{scan_id}}/cancel")
    def cancel_scan(scan_id: str, _: dict[str, Any] = Body(default_factory=dict)):
        return ok(ctx.scans.cancel_scan(scan_id))

    @app.get(f"{API_PREFIX}/directories")
    def directories(
        root_id: str,
        scan_id: str | None = None,
        parent: str | None = None,
        min_bytes: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=200),
        cursor: str | None = None,
    ):
        items, page = ctx.analysis.directories(
            root_id, scan_id, parent=parent, min_bytes=min_bytes, limit=limit, cursor=cursor
        )
        return ok(items, page=page)

    @app.get(f"{API_PREFIX}/files")
    def files(
        root_id: str,
        scan_id: str | None = None,
        directory: str | None = None,
        extension: str | None = None,
        min_bytes: int = Query(0, ge=0),
        older_than_days: int | None = Query(None, ge=0),
        limit: int = Query(100, ge=1, le=200),
        cursor: str | None = None,
    ):
        items, page = ctx.analysis.files(
            root_id, scan_id, directory=directory, extension=extension, min_bytes=min_bytes,
            older_than_days=older_than_days, limit=limit, cursor=cursor,
        )
        return ok(items, page=page)

    @app.get(f"{API_PREFIX}/growth")
    def growth(root_id: str, before: str | None = None, after: str | None = None):
        return ok(ctx.analysis.growth(root_id, before, after))

    @app.get(f"{API_PREFIX}/risk")
    def risk(mountpoint: str | None = None):
        selected = list_volumes()
        if mountpoint:
            selected = [item for item in selected if item["mountpoint"] == mountpoint]
            if not selected:
                raise AppError(ErrorCode.NOT_FOUND, "没有找到这个磁盘。", exit_code=3)
        return ok([ctx.analysis.with_risk(item) for item in selected])

    @app.get(f"{API_PREFIX}/duplicates/candidates")
    def duplicate_candidates(root_id: str, scan_id: str | None = None):
        return ok(ctx.analysis.duplicate_candidates(root_id, scan_id))

    @app.post(f"{API_PREFIX}/duplicates/verify")
    def verify_duplicates(item: dict[str, str] = Body(...)):
        root_id = item.get("root_id")
        if not root_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "请选择要核对的扫描位置。", exit_code=2)
        return ok(ctx.duplicates.hash_candidates(root_id, actor="local_ui_user", entry_point="local_ui"))

    @app.get(f"{API_PREFIX}/duplicates/groups")
    def duplicate_groups(root_id: str, scan_id: str | None = None):
        return ok(ctx.duplicates.groups(root_id, scan_id))

    @app.get(f"{API_PREFIX}/planning")
    def latest_planning(root_id: str):
        return ok(ctx.planning.latest(root_id))

    @app.get(f"{API_PREFIX}/planning/{{planning_id}}")
    def get_planning(planning_id: str):
        return ok(ctx.planning.get(planning_id))

    @app.post(f"{API_PREFIX}/planning/analyze", status_code=201)
    def analyze_planning(item: PlanningInput):
        if item.allow_project_config_read:
            if not item.confirmation_id:
                raise AppError(ErrorCode.PERMISSION_DENIED, "读取项目配置前，需要你在本机页面明确允许。", exit_code=4)
            confirmations.consume(item.confirmation_id, "analyze_planning", item.root_id)
        return ok(ctx.planning.analyze(
            item.root_id, allow_project_config_read=item.allow_project_config_read,
            actor="local_ui_user", entry_point="local_ui",
        ))

    @app.get(f"{API_PREFIX}/planning/{{planning_id}}/export")
    def export_planning(planning_id: str):
        return ok(ctx.planning.export_package(planning_id))

    @app.get(f"{API_PREFIX}/plans")
    def cleanup_plans(root_id: str | None = None, limit: int = Query(100, ge=1, le=200)):
        return ok(ctx.cleanup.list(root_id, limit))

    @app.post(f"{API_PREFIX}/plans", status_code=201)
    def create_cleanup_plan(item: CleanupPlanInput):
        values = [value.model_dump(exclude_none=True) for value in item.items]
        return ok(ctx.cleanup.create(item.root_id, values, actor="local_ui_user", entry_point="local_ui",
                                     ttl_minutes=item.ttl_minutes))

    @app.get(f"{API_PREFIX}/plans/{{plan_id}}")
    def cleanup_plan(plan_id: str):
        return ok(ctx.cleanup.get(plan_id))

    @app.post(f"{API_PREFIX}/plans/{{plan_id}}/dry-run")
    def dry_run_cleanup_plan(plan_id: str, _: dict[str, Any] = Body(default_factory=dict)):
        return ok(ctx.cleanup.dry_run(plan_id, actor="local_ui_user", entry_point="local_ui"))

    @app.post(f"{API_PREFIX}/plans/{{plan_id}}/execute", status_code=202)
    def execute_cleanup_plan(plan_id: str, item: ExecutePlanInput):
        queued = ctx.execution.start(plan_id, item.grant_id, actor="local_ui_user", entry_point="local_ui")
        try:
            executor.submit(ctx.execution.run, queued["id"])
        except Exception:
            ctx.jobs.cancel(queued["id"])
            ctx.execution.run(queued["id"])
            raise AppError(ErrorCode.INTERNAL_ERROR, "无法启动后台任务，文件没有被改动。") from None
        return ok(queued)

    @app.get(f"{API_PREFIX}/execution-jobs")
    def execution_jobs(limit: int = Query(100, ge=1, le=200)):
        return ok(ctx.execution.list(limit))

    @app.get(f"{API_PREFIX}/execution-jobs/{{job_id}}/export")
    def export_execution_job(job_id: str, output_format: str = Query("json", alias="format")):
        return ok(ctx.execution.export(job_id, output_format))

    @app.get(f"{API_PREFIX}/execution-jobs/{{job_id}}")
    def execution_job(job_id: str):
        return ok(ctx.execution.get(job_id))

    @app.get(f"{API_PREFIX}/recovery")
    def recovery_records(include_history: bool = False):
        return ok(ctx.recovery.list(include_history))

    @app.post(f"{API_PREFIX}/recovery/{{recovery_id}}/plans", status_code=201)
    def create_recovery_plan(recovery_id: str, _: dict[str, Any] = Body(default_factory=dict)):
        return ok(ctx.recovery.create_plan(recovery_id, actor="local_ui_user", entry_point="local_ui"))

    @app.get(f"{API_PREFIX}/quarantine-roots")
    def quarantine_roots(include_disabled: bool = True):
        return ok(ctx.quarantine.list(include_disabled))

    @app.post(f"{API_PREFIX}/quarantine-roots", status_code=201)
    def add_quarantine_root(item: RootInput):
        return ok(ctx.quarantine.add(item.path, item.logical_name, actor="local_ui_user", entry_point="local_ui"))

    @app.post(f"{API_PREFIX}/quarantine-roots/{{root_id}}/test")
    def test_quarantine_root(root_id: str, _: dict[str, Any] = Body(default_factory=dict)):
        return ok(ctx.quarantine.test(root_id))

    @app.patch(f"{API_PREFIX}/quarantine-roots/{{root_id}}")
    def set_quarantine_root_state(root_id: str, item: RootStateInput):
        return ok(ctx.quarantine.set_enabled(root_id, item.enabled, actor="local_ui_user", entry_point="local_ui"))

    @app.get(f"{API_PREFIX}/authorization-requests")
    def authorization_requests(status: str | None = None, limit: int = Query(100, ge=1, le=200)):
        return ok(ctx.grants.list_requests(status, limit))

    @app.post(f"{API_PREFIX}/authorization-requests", status_code=201)
    def create_authorization_request(item: GrantRequestInput):
        return ok(ctx.grants.request(item.plan_id, requester="local_ui_user", entry_point="local_ui",
                                     reason=item.reason))

    @app.post(f"{API_PREFIX}/rule-authorization-requests", status_code=201)
    def create_rule_authorization_request(item: RuleGrantRequestInput):
        return ok(ctx.grants.request_rule(
            item.rule_id, source_root_id=item.source_root_id, target_root_id=item.target_root_id,
            actions=item.actions, per_job_item_limit=item.per_job_item_limit,
            per_job_byte_limit=item.per_job_byte_limit, lifetime_item_limit=item.lifetime_item_limit,
            lifetime_byte_limit=item.lifetime_byte_limit, uses=item.uses, ttl_minutes=item.ttl_minutes,
            requester="local_ui_user", entry_point="local_ui", reason=item.reason,
        ))

    @app.get(f"{API_PREFIX}/authorization-requests/{{request_id}}")
    def authorization_request(request_id: str):
        return ok(ctx.grants.get_request(request_id))

    @app.post(f"{API_PREFIX}/authorization-requests/{{request_id}}/challenge", status_code=201)
    def create_approval_challenge(request_id: str, _: dict[str, Any] = Body(default_factory=dict)):
        return ok(ctx.grants.create_challenge(request_id, actor="local_ui_user", entry_point="local_ui"))

    @app.post(f"{API_PREFIX}/authorization-requests/{{request_id}}/approve", status_code=201)
    def approve_authorization_request(request_id: str, item: ApprovalInput):
        return ok(ctx.grants.approve(request_id, item.challenge_id, item.display_hash,
                                     actor="local_ui_user", entry_point="local_ui"))

    @app.get(f"{API_PREFIX}/rule-grants/{{grant_id}}/matches")
    def rule_grant_matches(grant_id: str):
        return ok(ctx.grants.rule_matches(grant_id))

    @app.post(f"{API_PREFIX}/rule-grants/{{grant_id}}/plans", status_code=201)
    def create_rule_grant_plan(grant_id: str, item: RulePlanInput):
        return ok(ctx.grants.create_rule_plan(
            grant_id, item.relative_paths, item.action,
            actor="local_ui_user", entry_point="local_ui",
        ))

    @app.get(f"{API_PREFIX}/grants")
    def plan_grants(limit: int = Query(100, ge=1, le=200)):
        return ok(ctx.grants.list_grants(limit))

    @app.get(f"{API_PREFIX}/grants/{{grant_id}}")
    def plan_grant(grant_id: str):
        return ok(ctx.grants.get_grant(grant_id))

    @app.post(f"{API_PREFIX}/grants/{{grant_id}}/state")
    def change_plan_grant_state(grant_id: str, item: GrantStateInput):
        return ok(ctx.grants.set_state(grant_id, item.state, actor="local_ui_user", entry_point="local_ui"))

    @app.get(f"{API_PREFIX}/grant-events")
    def grant_events(request_id: str | None = None, grant_id: str | None = None,
                     limit: int = Query(200, ge=1, le=200)):
        return ok(ctx.grants.events(request_id=request_id, grant_id=grant_id, limit=limit))

    @app.get(f"{API_PREFIX}/profiles")
    def profiles(root_id: str | None = None):
        return ok(ctx.governance.list_profiles(root_id))

    @app.get(f"{API_PREFIX}/folders/context")
    def folder_context(root_id: str, path: str = ".", sample_limit: int = Query(20, ge=1, le=50)):
        return ok(ctx.analysis.folder_context(root_id, path, sample_limit=sample_limit))

    @app.put(f"{API_PREFIX}/profiles/{{root_id}}")
    def confirm_profile(root_id: str, item: ProfileInput):
        confirmations.consume(item.confirmation_id, "confirm_profile", root_id + ":" + item.relative_path)
        values = item.model_dump(exclude={"relative_path", "confirmation_id"})
        return ok(ctx.governance.upsert_profile(
            root_id, item.relative_path, values, source="user", actor="local_ui_user", entry_point="local_ui"
        ))

    @app.get(f"{API_PREFIX}/questions")
    def questions(status: str = "pending", root_id: str | None = None):
        return ok(ctx.governance.list_questions(status, root_id))

    @app.post(f"{API_PREFIX}/questions/{{question_id}}/answer")
    def answer_question(question_id: str, item: AnswerInput):
        confirmations.consume(item.confirmation_id, "answer_question", question_id)
        return ok(ctx.governance.answer_question(
            question_id, item.answer, item.note, actor="local_ui_user", entry_point="local_ui"
        ))

    @app.post(f"{API_PREFIX}/confirmations", status_code=201)
    def create_confirmation(item: ConfirmationInput):
        if item.action not in ("answer_question", "confirm_profile", "analyze_planning", "set_risk_config", "reset_risk_config"):
            raise AppError(ErrorCode.INVALID_ARGUMENT, "这个操作不需要页面确认。", exit_code=2)
        return ok(confirmations.issue(item.action, item.object_id))

    @app.get(f"{API_PREFIX}/rules")
    def rules():
        return ok(ctx.governance.list_rules())

    @app.post(f"{API_PREFIX}/rules", status_code=201)
    def create_rule(item: RuleInput):
        return ok(ctx.governance.set_rule(
            item.logical_name, item.rule_type,
            {"root_id": item.root_id, "path_glob": item.path_glob, "category": item.rule_type},
            {"actions": item.actions}, source="user", actor="local_ui_user", entry_point="local_ui",
        ))

    @app.get(f"{API_PREFIX}/recommendations")
    def recommendations(root_id: str | None = None, status: str = "active"):
        return ok(ctx.analysis.list_recommendations(root_id=root_id, status=status))

    @app.post(f"{API_PREFIX}/recommendations/generate")
    def generate_recommendations(item: dict[str, str] = Body(...)):
        root_id = item.get("root_id")
        if not root_id:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "请选择扫描位置。", exit_code=2)
        return ok(ctx.analysis.generate_recommendations(root_id, item.get("scan_id")))

    @app.delete(f"{API_PREFIX}/recommendations/{{recommendation_id}}")
    def dismiss_recommendation(recommendation_id: str):
        ctx.governance.dismiss_recommendation(recommendation_id, actor="local_ui_user", entry_point="local_ui")
        return ok({"dismissed": recommendation_id})

    @app.get(f"{API_PREFIX}/jobs")
    def jobs(status: str | None = None, limit: int = Query(100, ge=1, le=200)):
        return ok(ctx.jobs.list(status=status, limit=limit))

    @app.get(f"{API_PREFIX}/jobs/{{job_id}}")
    def job(job_id: str):
        return ok(ctx.jobs.get(job_id))

    @app.get(f"{API_PREFIX}/jobs/{{job_id}}/events")
    def job_events(job_id: str, after_id: int = Query(0, ge=0)):
        return ok(ctx.jobs.events(job_id, after_id))

    @app.get(f"{API_PREFIX}/jobs/{{job_id}}/events/stream")
    async def job_event_stream(job_id: str, request: Request, after_id: int = Query(0, ge=0)):
        ctx.jobs.get(job_id)

        async def stream():
            cursor = after_id
            while True:
                if await request.is_disconnected():
                    break
                events = ctx.jobs.events(job_id, cursor)
                for event in events:
                    cursor = max(cursor, event["id"])
                    yield f"id: {cursor}\nevent: progress\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
                current = ctx.jobs.get(job_id)
                yield f"event: status\ndata: {json.dumps(current, ensure_ascii=False)}\n\n"
                if current["status"] in TERMINAL_JOBS:
                    break
                await asyncio.sleep(1)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.post(f"{API_PREFIX}/jobs/{{job_id}}/cancel")
    def cancel_job(job_id: str, _: dict[str, Any] = Body(default_factory=dict)):
        return ok(ctx.jobs.cancel(job_id))

    @app.get(f"{API_PREFIX}/audit")
    def audit(limit: int = Query(100, ge=1, le=200)):
        with ctx.db.read() as conn:
            rows = conn.execute("SELECT * FROM audit_events ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["details"] = json.loads(item.pop("details_json"))
            items.append(item)
        return ok(items)

    static_dir = Path(__file__).resolve().parent.parent / "web_static"
    if not static_dir.is_dir():
        static_dir = Path(__file__).resolve().parents[3] / "ui" / "dist"

    @app.get("/{full_path:path}", include_in_schema=False)
    def frontend(full_path: str):
        if full_path.startswith("api/"):
            return _json_error(404, "NOT_FOUND", "没有找到这个服务地址。")
        index = static_dir / "index.html"
        if not index.is_file():
            return _json_error(503, "NOT_FOUND", "图形界面尚未安装，请重新安装 File Governance。")
        candidate = (static_dir / full_path).resolve()
        try:
            candidate.relative_to(static_dir.resolve())
        except ValueError:
            return _json_error(404, "NOT_FOUND", "没有找到这个页面。")
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index)

    return app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _browser_url(port: int, token: str, section: str) -> str:
    safe_section = section if section in {
        "overview", "space", "planning", "cleanup", "folders", "questions", "jobs", "recovery", "permissions", "settings"
    } else "overview"
    suffix = "" if safe_section == "overview" else f"/{safe_section}"
    return f"http://127.0.0.1:{port}{suffix}#access_token={token}"


def run_dashboard(ctx: AppContext, *, host: str = "127.0.0.1", port: int = 8765,
                  section: str = "overview", open_browser: bool = True) -> None:
    if host not in LOCAL_HOSTS:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "本机页面只能绑定回环地址。", exit_code=2)
    app = create_app(ctx, auto_monitor=True)
    url = _browser_url(port, app.state.access_token, section)
    print(f"File Governance 已启动：http://127.0.0.1:{port}")
    print("请在打开的页面中操作。按 Ctrl+C 可停止本机服务。")
    if open_browser:
        threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False)


def open_dashboard(ctx: AppContext, section: str = "overview") -> str:
    """在独立的本机服务线程中打开页面；线程不会在命令返回时终止。"""
    port = _free_port()
    app = create_app(ctx)
    url = _browser_url(port, app.state.access_token, section)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="file-governance-dashboard", daemon=False)
    thread.start()
    threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    return url
