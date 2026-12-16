from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import typer

from file_governance.app import AppContext, create_context
from file_governance.errors import AppError, ErrorCode
from file_governance.models.common import failure, ok
from file_governance.version import __version__


class CLIState:
    def __init__(self):
        self.data_dir: str | None = None
        self.format = "human"
        self._ctx: AppContext | None = None

    @property
    def ctx(self) -> AppContext:
        if self._ctx is None:
            self._ctx = create_context(self.data_dir)
        return self._ctx


state = CLIState()
app = typer.Typer(name="file-governance", help="本地文件与磁盘治理工具", no_args_is_help=True, add_completion=False)
volume_app = typer.Typer(no_args_is_help=True)
root_app = typer.Typer(no_args_is_help=True)
scan_app = typer.Typer(no_args_is_help=True)
analyze_app = typer.Typer(no_args_is_help=True)
folder_app = typer.Typer(no_args_is_help=True)
question_app = typer.Typer(no_args_is_help=True)
rule_app = typer.Typer(no_args_is_help=True)
recommendation_app = typer.Typer(no_args_is_help=True)
duplicate_app = typer.Typer(no_args_is_help=True)
planning_app = typer.Typer(no_args_is_help=True)
plan_app = typer.Typer(no_args_is_help=True)
grant_app = typer.Typer(no_args_is_help=True)
recovery_app = typer.Typer(no_args_is_help=True)
quarantine_app = typer.Typer(no_args_is_help=True)
mcp_app = typer.Typer(no_args_is_help=True)
workspace_app = typer.Typer(no_args_is_help=True)
collection_app = typer.Typer(no_args_is_help=True)
skill_app = typer.Typer(no_args_is_help=True)
tool_app = typer.Typer(no_args_is_help=True)
job_app = typer.Typer(no_args_is_help=True)

for name, subapp, help_text in [
    ("volume", volume_app, "查看磁盘"), ("root", root_app, "管理扫描位置"),
    ("scan", scan_app, "扫描和快照"), ("analyze", analyze_app, "统计与风险分析"),
    ("folder", folder_app, "目录档案"), ("question", question_app, "待回答问题"),
    ("rule", rule_app, "治理规则"), ("recommendation", recommendation_app, "处理建议"),
    ("duplicate", duplicate_app, "重复文件核对"), ("planning", planning_app, "项目成因与缓存治理规划"),
    ("plan", plan_app, "处理计划与安全预演"), ("grant", grant_app, "操作许可申请与查看"),
    ("quarantine", quarantine_app, "管理安全隔离位置"), ("recovery", recovery_app, "生成独立恢复计划"),
    ("mcp", mcp_app, "连接智能助手"),
    ("workspace", workspace_app, "会话诊断工作台"),
    ("collection", collection_app, "自动采集与完整检查"),
    ("skill", skill_app, "安装和读取随附会话技能"),
    ("tools", tool_app, "只读探测开发工具"),
    ("job", job_app, "查看后台任务"),
]:
    app.add_typer(subapp, name=name, help=help_text)


@app.callback()
def callback(
    data_dir: str | None = typer.Option(None, "--data-dir", help="独立数据目录"),
    output_format: str = typer.Option("human", "--format", help="human 或 json"),
):
    state.data_dir = data_dir
    state.format = output_format.lower()
    if state.format not in ("human", "json"):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "--format 只支持 human 或 json", exit_code=2)


def emit(data: Any, *, page=None, warnings=None) -> None:
    if state.format == "json":
        typer.echo(json.dumps(ok(data, page=page, warnings=warnings), ensure_ascii=False, separators=(",", ":")))
    else:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def parse_json(value: str, label: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise AppError(ErrorCode.INVALID_ARGUMENT, f"{label} 不是有效 JSON：{exc.msg}", exit_code=2) from exc


@app.command("version")
def version():
    emit({"version": __version__})


@volume_app.command("list")
def volume_list():
    from file_governance.core.volumes import list_volumes
    emit(list_volumes())


@root_app.command("list")
def root_list():
    emit(state.ctx.scans.list_roots())


@root_app.command("add")
def root_add(path: str, name: str | None = typer.Option(None, "--name")):
    emit(state.ctx.scans.add_root(path, name, actor="cli_noninteractive", entry_point="cli"))


@root_app.command("disable")
def root_disable(root_id: str):
    emit(state.ctx.scans.set_root_enabled(root_id, False, actor="cli_noninteractive", entry_point="cli"))


@root_app.command("enable")
def root_enable(root_id: str):
    emit(state.ctx.scans.set_root_enabled(root_id, True, actor="cli_noninteractive", entry_point="cli"))


@root_app.command("remove")
def root_remove(root_id: str):
    state.ctx.scans.remove_root(root_id, actor="cli_noninteractive", entry_point="cli")
    emit({"removed_configuration": root_id, "files_changed": False})


@root_app.command("exclude")
def root_exclude(root_id: str, expression: str, reason: str = "用户设置的排除规则"):
    emit(state.ctx.scans.add_exclusion(root_id, expression, reason, source="imported"))


@scan_app.command("start")
def scan_start(root_id: str):
    emit(state.ctx.scans.start_scan(root_id, actor="cli_noninteractive", entry_point="cli"))


@scan_app.command("status")
def scan_status(scan_id: str):
    emit(state.ctx.scans.get_scan(scan_id))


@scan_app.command("list")
def scan_list(root_id: str | None = typer.Option(None), limit: int = typer.Option(50, min=1, max=200)):
    emit(state.ctx.scans.list_scans(root_id, limit))


@scan_app.command("cancel")
def scan_cancel(scan_id: str):
    emit(state.ctx.scans.cancel_scan(scan_id))


@analyze_app.command("overview")
def analyze_overview():
    emit(state.ctx.analysis.overview())


@analyze_app.command("directories")
def analyze_directories(
    root_id: str, scan_id: str | None = typer.Option(None), parent: str | None = typer.Option(None),
    min_bytes: int = typer.Option(0), limit: int = typer.Option(100, min=1, max=200),
    cursor: str | None = typer.Option(None),
):
    items, page = state.ctx.analysis.directories(
        root_id, scan_id, parent=parent, min_bytes=min_bytes, limit=limit, cursor=cursor
    )
    emit(items, page=page)


@analyze_app.command("files")
def analyze_files(
    root_id: str, scan_id: str | None = typer.Option(None), directory: str | None = typer.Option(None),
    extension: str | None = typer.Option(None), min_bytes: int = typer.Option(0),
    older_than_days: int | None = typer.Option(None), limit: int = typer.Option(100, min=1, max=200),
    cursor: str | None = typer.Option(None),
):
    items, page = state.ctx.analysis.files(
        root_id, scan_id, directory=directory, extension=extension, min_bytes=min_bytes,
        older_than_days=older_than_days, limit=limit, cursor=cursor,
    )
    emit(items, page=page)


@analyze_app.command("growth")
def analyze_growth(root_id: str, before: str | None = typer.Option(None), after: str | None = typer.Option(None)):
    emit(state.ctx.analysis.growth(root_id, before, after))


@analyze_app.command("risk")
def analyze_risk(mountpoint: str | None = typer.Option(None)):
    from file_governance.core.volumes import list_volumes
    volumes = list_volumes()
    if mountpoint:
        volumes = [item for item in volumes if item["mountpoint"] == mountpoint]
        if not volumes:
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个磁盘。", exit_code=3)
    emit([state.ctx.analysis.with_risk(item) for item in volumes])


@analyze_app.command("risk-config")
def analyze_risk_config(mountpoint: str | None = typer.Option(None)):
    emit(state.ctx.analysis.risk_config(mountpoint))


@analyze_app.command("risk-set")
def analyze_risk_set(
    thresholds: str = typer.Option(..., help="三个风险级别的完整 JSON 设置"),
    mountpoint: str | None = typer.Option(None),
):
    emit(state.ctx.analysis.set_risk_config(
        parse_json(thresholds, "风险设置"), mountpoint,
        actor="cli_noninteractive", entry_point="cli",
    ))


@analyze_app.command("risk-reset")
def analyze_risk_reset(mountpoint: str | None = typer.Option(None)):
    emit(state.ctx.analysis.reset_risk_config(
        mountpoint, actor="cli_noninteractive", entry_point="cli",
    ))


@analyze_app.command("duplicates")
def analyze_duplicates(root_id: str, scan_id: str | None = typer.Option(None)):
    emit(state.ctx.analysis.duplicate_candidates(root_id, scan_id))


@analyze_app.command("recommendations")
def analyze_recommendations(root_id: str, scan_id: str | None = typer.Option(None)):
    emit(state.ctx.analysis.generate_recommendations(root_id, scan_id))


@folder_app.command("list")
def folder_list(root_id: str | None = typer.Option(None)):
    emit(state.ctx.governance.list_profiles(root_id))


@folder_app.command("context")
def folder_context(root_id: str, path: str = ".", sample_limit: int = typer.Option(20, min=1, max=50)):
    emit(state.ctx.analysis.folder_context(root_id, path, sample_limit=sample_limit))


@folder_app.command("classify")
def folder_classify(
    root_id: str, path: str, values: str = typer.Option(..., help="分类 JSON"),
    confidence: float = typer.Option(..., min=0, max=1), explanation: str = "",
    agent_name: str = typer.Option("cli-agent"),
):
    emit(state.ctx.governance.upsert_profile(
        root_id, path, parse_json(values, "分类"), source="agent", confidence=confidence,
        explanation=explanation, actor=agent_name, entry_point="cli",
    ))


@question_app.command("list")
def question_list(status: str = "pending", root_id: str | None = typer.Option(None)):
    emit(state.ctx.governance.list_questions(status, root_id))


@question_app.command("create")
def question_create(
    root_id: str, path: str, question: str, options: str = typer.Option("[]"),
    context: str = typer.Option("{}"), agent_name: str = typer.Option("cli-agent"),
):
    emit(state.ctx.governance.create_question(
        root_id, path, question, options=parse_json(options, "选项"), context=parse_json(context, "上下文"),
        source="agent", actor=agent_name, entry_point="cli",
    ))


@question_app.command("review")
def question_review():
    from file_governance.adapters.local_server import open_dashboard
    open_dashboard(state.ctx, "questions")
    emit({"message": "已打开本机图形界面，请在页面中回答。"})


@rule_app.command("list")
def rule_list():
    emit(state.ctx.governance.list_rules())


@rule_app.command("set")
def rule_set(
    name: str, rule_type: str, condition: str, action: str, rule_id: str | None = typer.Option(None),
    retention_policy: str | None = typer.Option(None), priority: int = typer.Option(100),
    agent_name: str = typer.Option("cli-agent"),
):
    emit(state.ctx.governance.set_rule(
        name, rule_type, parse_json(condition, "条件"), parse_json(action, "动作"), source="agent",
        actor=agent_name, entry_point="cli", rule_id=rule_id, retention_policy=retention_policy, priority=priority,
    ))


@rule_app.command("export")
def rule_export(target: Path):
    emit(state.ctx.governance.export_rules(target))


@rule_app.command("import")
def rule_import(source: Path, mapping: str = typer.Option("{}", help="逻辑位置到本机位置 ID 的 JSON 映射")):
    emit(state.ctx.governance.import_rules(
        source, path_mappings=parse_json(mapping, "位置映射"), actor="cli_noninteractive", entry_point="cli",
    ))


@recommendation_app.command("list")
def recommendation_list(root_id: str | None = typer.Option(None), status: str = "active"):
    emit(state.ctx.analysis.list_recommendations(root_id=root_id, status=status))


@recommendation_app.command("create-agent")
def recommendation_create(
    title: str, explanation: str, evidence: str = typer.Option("{}"),
    root_id: str | None = typer.Option(None), path: str | None = typer.Option(None),
    estimated_bytes: int = typer.Option(0), risk: str = typer.Option("review"),
    recoverability: str = typer.Option("depends_on_action"), confidence: float = typer.Option(..., min=0, max=1),
    agent_name: str = typer.Option("cli-agent"),
):
    emit(state.ctx.governance.create_agent_recommendation(
        root_id, path, title, explanation, parse_json(evidence, "证据"), estimated_bytes, risk,
        recoverability, confidence, actor=agent_name, entry_point="cli",
    ))


@recommendation_app.command("dismiss")
def recommendation_dismiss(recommendation_id: str):
    state.ctx.governance.dismiss_recommendation(recommendation_id, actor="cli_noninteractive", entry_point="cli")
    emit({"dismissed": recommendation_id})


@duplicate_app.command("hash")
def duplicate_hash(root_id: str):
    emit(state.ctx.duplicates.hash_candidates(root_id, actor="cli_noninteractive", entry_point="cli"))


@duplicate_app.command("groups")
def duplicate_groups(root_id: str, scan_id: str | None = typer.Option(None)):
    emit(state.ctx.duplicates.groups(root_id, scan_id))


@planning_app.command("analyze")
def planning_analyze(
    root_id: str,
    read_project_config: bool = typer.Option(
        False, "--read-project-config", help="本次允许读取常见项目清单，单文件不超过 1 MiB"
    ),
):
    emit(state.ctx.planning.analyze(
        root_id, allow_project_config_read=read_project_config,
        actor="cli_noninteractive", entry_point="cli",
    ))


@planning_app.command("show")
def planning_show(root_id: str):
    emit(state.ctx.planning.latest(root_id))


@planning_app.command("export")
def planning_export(planning_id: str, target: Path):
    emit(state.ctx.planning.export(planning_id, target))


@plan_app.command("create")
def plan_create(
    root_id: str,
    items: str = typer.Option(..., "--items", help="文件与处理方式 JSON 数组"),
    ttl_minutes: int = typer.Option(60, min=5, max=1440),
):
    values = parse_json(items, "计划内容")
    if not isinstance(values, list):
        raise AppError(ErrorCode.INVALID_ARGUMENT, "计划内容必须是文件数组。", exit_code=2)
    emit(state.ctx.cleanup.create(root_id, values, actor="cli_noninteractive", entry_point="cli",
                                  ttl_minutes=ttl_minutes))


@plan_app.command("show")
def plan_show(plan_id: str):
    emit(state.ctx.cleanup.get(plan_id))


@plan_app.command("list")
def plan_list(root_id: str | None = typer.Option(None), limit: int = typer.Option(100, min=1, max=200)):
    emit(state.ctx.cleanup.list(root_id, limit))


@plan_app.command("dry-run")
def plan_dry_run(plan_id: str):
    emit(state.ctx.cleanup.dry_run(plan_id, actor="cli_noninteractive", entry_point="cli"))


@plan_app.command("execute")
def plan_execute(plan_id: str, grant_id: str):
    queued = state.ctx.execution.start(plan_id, grant_id, actor="cli_noninteractive", entry_point="cli")
    emit(state.ctx.execution.run(queued["id"]))


@quarantine_app.command("list")
def quarantine_list():
    emit(state.ctx.quarantine.list())


@quarantine_app.command("add")
def quarantine_add(path: str, name: str | None = typer.Option(None, "--name")):
    emit(state.ctx.quarantine.add(path, name, actor="cli_noninteractive", entry_point="cli"))


@quarantine_app.command("test")
def quarantine_test(root_id: str):
    emit(state.ctx.quarantine.test(root_id))


@quarantine_app.command("disable")
def quarantine_disable(root_id: str):
    emit(state.ctx.quarantine.set_enabled(root_id, False, actor="cli_noninteractive", entry_point="cli"))


@quarantine_app.command("enable")
def quarantine_enable(root_id: str):
    emit(state.ctx.quarantine.set_enabled(root_id, True, actor="cli_noninteractive", entry_point="cli"))


@recovery_app.command("list")
def recovery_list(include_history: bool = typer.Option(False, "--include-history")):
    emit(state.ctx.recovery.list(include_history))


@recovery_app.command("create-plan")
def recovery_create_plan(recovery_id: str):
    emit(state.ctx.recovery.create_plan(recovery_id, actor="cli_noninteractive", entry_point="cli"))


@grant_app.command("request")
def grant_request(plan_id: str, reason: str = ""):
    emit(state.ctx.grants.request(plan_id, requester="cli_noninteractive", entry_point="cli", reason=reason))


@grant_app.command("request-rule")
def grant_request_rule(
    rule_id: str, source_root_id: str, target_root_id: str | None = None,
    actions: list[str] = typer.Option(["move"], "--action", help="允许的处理方式，可重复提供；不支持永久删除"),
    per_job_items: int = typer.Option(100, min=1, max=1000),
    per_job_bytes: int = typer.Option(1024 * 1024 * 1024, min=1),
    lifetime_items: int = typer.Option(1000, min=1),
    lifetime_bytes: int = typer.Option(10 * 1024 * 1024 * 1024, min=1),
    uses: int = typer.Option(10, min=1, max=100), ttl_minutes: int = typer.Option(1440, min=5, max=43200),
    reason: str = "",
):
    emit(state.ctx.grants.request_rule(
        rule_id, source_root_id=source_root_id, target_root_id=target_root_id, actions=actions,
        per_job_item_limit=per_job_items, per_job_byte_limit=per_job_bytes,
        lifetime_item_limit=lifetime_items, lifetime_byte_limit=lifetime_bytes,
        uses=uses, ttl_minutes=ttl_minutes, requester="cli_noninteractive", entry_point="cli", reason=reason,
    ))


@grant_app.command("show")
def grant_show(request_id: str):
    emit(state.ctx.grants.get_request(request_id))


@grant_app.command("list")
def grant_list(status: str | None = typer.Option(None), limit: int = typer.Option(100, min=1, max=200)):
    emit(state.ctx.grants.list_requests(status, limit))


@grant_app.command("review")
def grant_review():
    from file_governance.adapters.local_server import open_dashboard
    open_dashboard(state.ctx, "permissions")
    emit({"message": "已打开本机操作许可页面，请核对实际文件后决定。"})


@workspace_app.command("brief")
def workspace_brief():
    emit(state.ctx.workspace.workspace_brief())


@workspace_app.command("growth")
def workspace_growth(root_id: str | None = typer.Option(None), limit: int = typer.Option(30, min=1, max=100)):
    emit(state.ctx.workspace.growth_drivers(root_id, limit=limit))


@workspace_app.command("evidence")
def workspace_evidence(root_id: str, path: str = "."):
    emit(state.ctx.workspace.diagnosis_evidence(root_id, path))


@collection_app.command("start")
def collection_start(root_id: str | None = typer.Option(None)):
    started = state.ctx.collection.start(root_id)
    jobs = []
    for item in started["jobs"]:
        if not item.get("job_id"):
            continue
        while True:
            job = state.ctx.jobs.get(item["job_id"])
            if job["status"] not in ("queued", "running"):
                jobs.append(job)
                break
            time.sleep(0.2)
    emit({"started": started, "jobs": jobs})


@collection_app.command("status")
def collection_status():
    emit(state.ctx.collection.list_states())


@skill_app.command("show")
def skill_show():
    content = state.ctx.skills.read("SKILL.md")
    if state.format == "human":
        typer.echo(content)
    else:
        emit({"skill": state.ctx.skills.manifest(), "content": content})


@skill_app.command("install")
def skill_install(target: Path):
    emit(state.ctx.skills.install(target))


@tool_app.command("refresh")
def tool_refresh():
    emit(state.ctx.tools.refresh())


@tool_app.command("list")
def tool_list():
    emit(state.ctx.tools.list())


@job_app.command("show")
def job_show(job_id: str):
    emit(state.ctx.jobs.get(job_id))


@job_app.command("cancel")
def job_cancel(job_id: str):
    emit(state.ctx.jobs.cancel(job_id))


@question_app.command("answer")
def question_answer(question_id: str, answer: str, note: str | None = typer.Option(None)):
    emit(state.ctx.governance.answer_question(
        question_id, answer, note, actor="conversation-user:cli", entry_point="cli",
    ))


@mcp_app.command("serve")
def mcp_serve(enable_execution: bool = typer.Option(False, "--enable-execution")):
    from file_governance.adapters.mcp_server import run_server
    run_server(state.ctx, enable_execution=enable_execution)


@app.command("ui")
def ui():
    from file_governance.adapters.local_server import run_dashboard
    run_dashboard(state.ctx)


def main() -> None:
    try:
        app()
    except AppError as exc:
        if state.format == "json":
            typer.echo(json.dumps(failure(exc.code, exc.message, details=exc.details, retryable=exc.retryable),
                                  ensure_ascii=False, separators=(",", ":")))
        else:
            typer.echo(f"错误：{exc.message}", err=True)
        raise SystemExit(exc.exit_code) from exc
    except KeyboardInterrupt:
        typer.echo("操作已停止。", err=True)
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
