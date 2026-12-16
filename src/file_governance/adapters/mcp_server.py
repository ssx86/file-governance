from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from mcp.server.fastmcp import FastMCP

from file_governance.app import AppContext
from file_governance.errors import AppError
from file_governance.models.common import failure, ok
from file_governance.version import __version__


def create_server(ctx: AppContext, *, enable_execution: bool = False) -> FastMCP:
    mcp = FastMCP(
        "File Governance",
        instructions=(
            "先读取 skill://file-governance/SKILL.md，再调用 workspace_brief。"
            "软件提供客观数据和安全动作；你负责诊断、追问和规划。"
            "不能替用户批准操作，真实执行必须已有本机固定许可。"
        ),
    )

    def guard(call: Callable[[], Any]) -> dict[str, Any]:
        try:
            return ok(call())
        except AppError as exc:
            return failure(exc.code, exc.message, details=exc.details, retryable=exc.retryable)

    @mcp.resource("file-governance://workspace/brief")
    def workspace_resource() -> str:
        """当前磁盘诊断工作台的只读摘要。"""
        return json.dumps(ctx.workspace.workspace_brief(), ensure_ascii=False)

    @mcp.resource("skill://file-governance/SKILL.md")
    def skill_resource() -> str:
        """随软件提供的标准诊断技能。"""
        return ctx.skills.read("SKILL.md")

    @mcp.resource("skill://file-governance/references/{name}")
    def skill_reference_resource(name: str) -> str:
        """按需读取诊断参考文件。"""
        return ctx.skills.read(f"references/{name}")

    @mcp.tool()
    def capabilities() -> dict[str, Any]:
        """查看版本、数据位置、安全边界和随附技能。"""
        return guard(lambda: {
            "version": __version__, "data_dir": str(ctx.config.data_dir),
            "execution_interface_enabled": enable_execution,
            "approval_available": False, "default_mode": "read_only",
            "reads_file_content_by_default": False,
            "skill": ctx.skills.manifest(),
        })

    @mcp.tool()
    def workspace_brief() -> dict[str, Any]:
        """开始诊断：一次取得磁盘风险、采集质量、增长线索、旧结论和下一步。"""
        return guard(ctx.workspace.workspace_brief)

    @mcp.tool()
    def collection_start(root_id: str | None = None) -> dict[str, Any]:
        """后台检查所有磁盘或指定位置，立即返回持久任务编号；不读取文件正文。"""
        return guard(lambda: ctx.collection.start(root_id))

    @mcp.tool()
    def collection_status() -> dict[str, Any]:
        """查看每个磁盘的基线、变化通知、完整校准时间和数据缺口。"""
        return guard(lambda: {"items": ctx.collection.list_states()})

    @mcp.tool()
    def growth_drivers(root_id: str | None = None, limit: int = 30) -> dict[str, Any]:
        """比较两次完整检查，返回父子目录去重后的增长贡献者和子证据。"""
        return guard(lambda: ctx.workspace.growth_drivers(root_id, limit=limit))

    @mcp.tool()
    def diagnosis_evidence(root_id: str, relative_path: str = ".") -> dict[str, Any]:
        """取得一个位置的事实、项目与工具关联、近期活动、推断限制和缺失信息。"""
        return guard(lambda: ctx.workspace.diagnosis_evidence(root_id, relative_path))

    @mcp.tool()
    def recent_changes(root_id: str, relative_path: str | None = None, limit: int = 100) -> dict[str, Any]:
        """查看近期文件活动；活动次数不等于净增长。"""
        return guard(lambda: ctx.collection.recent_changes(root_id, relative_path, limit=limit))

    @mcp.tool()
    def directories_query(root_id: str, scan_id: str | None = None, parent: str | None = None,
                          min_bytes: int = 0, limit: int = 100, cursor: str | None = None) -> dict[str, Any]:
        """按需查询目录统计。"""
        def call():
            items, page = ctx.analysis.directories(
                root_id, scan_id, parent=parent, min_bytes=min_bytes, limit=limit, cursor=cursor,
            )
            return {"items": items, "page": page.model_dump(mode="json")}
        return guard(call)

    @mcp.tool()
    def files_query(root_id: str, scan_id: str | None = None, directory: str | None = None,
                    extension: str | None = None, min_bytes: int = 0,
                    older_than_days: int | None = None, limit: int = 100,
                    cursor: str | None = None) -> dict[str, Any]:
        """按需查询文件元数据，不读取正文。"""
        def call():
            items, page = ctx.analysis.files(
                root_id, scan_id, directory=directory, extension=extension, min_bytes=min_bytes,
                older_than_days=older_than_days, limit=limit, cursor=cursor,
            )
            return {"items": items, "page": page.model_dump(mode="json")}
        return guard(call)

    @mcp.tool()
    def folder_context(root_id: str, relative_path: str = ".", sample_limit: int = 20) -> dict[str, Any]:
        """查看目录的文件类型、样例文件名和已保存用途。"""
        return guard(lambda: ctx.analysis.folder_context(root_id, relative_path, sample_limit=sample_limit))

    @mcp.tool()
    def project_analysis_start(root_id: str, allow_project_config_read: bool = False,
                               agent_name: str = "mcp-agent") -> dict[str, Any]:
        """后台分析项目。只有用户在本会话明确同意后，才能允许读取支持的清单正文。"""
        return guard(lambda: ctx.workspace.start_project_analysis(
            root_id, allow_project_config_read=allow_project_config_read, agent_name=agent_name,
        ))

    @mcp.tool()
    def project_analysis_latest(root_id: str) -> dict[str, Any]:
        """读取最近一次项目与缓存规划证据。"""
        return guard(lambda: ctx.planning.latest(root_id))

    @mcp.tool()
    def tool_inventory_refresh() -> dict[str, Any]:
        """只读探测 pnpm、npm、uv、pip 和 Docker 的真实版本、缓存位置或分类统计。"""
        return guard(ctx.tools.refresh)

    @mcp.tool()
    def tool_inventory_list() -> dict[str, Any]:
        """读取已保存的开发工具探测事实。"""
        return guard(ctx.tools.list)

    @mcp.tool()
    def analysis_note_save(note_type: str, title: str, body: str, evidence: dict,
                           root_id: str | None = None, relative_path: str | None = None,
                           confidence: float | None = None, agent_name: str = "mcp-agent") -> dict[str, Any]:
        """保存事实、假设、用户解释、结论或验证结果；除用户解释外必须附证据。"""
        return guard(lambda: ctx.workspace.save_note(
            note_type=note_type, title=title, body=body, evidence=evidence,
            root_id=root_id, relative_path=relative_path, confidence=confidence,
            source="user_conversation" if note_type == "user_explanation" else "agent",
            agent_name=agent_name,
        ))

    @mcp.tool()
    def analysis_note_list(root_id: str | None = None, relative_path: str | None = None,
                           note_type: str | None = None, limit: int = 100) -> dict[str, Any]:
        """读取跨会话保存的分析，旧推断仍需用最新数据验证。"""
        return guard(lambda: ctx.workspace.list_notes(
            root_id=root_id, relative_path=relative_path, note_type=note_type, limit=limit,
        ))

    @mcp.tool()
    def question_create(root_id: str, relative_path: str, question: str,
                        options: list[str] | None = None, context: dict | None = None,
                        agent_name: str = "mcp-agent") -> dict[str, Any]:
        """保存一个会改变诊断或处理决策的问题。"""
        return guard(lambda: ctx.governance.create_question(
            root_id, relative_path, question, options=options, context=context,
            source="agent", actor=agent_name, entry_point="mcp",
        ))

    @mcp.tool()
    def question_list(status: str = "pending", root_id: str | None = None) -> dict[str, Any]:
        """查看已有问题，避免重复询问。"""
        return guard(lambda: ctx.governance.list_questions(status, root_id))

    @mcp.tool()
    def question_answer_in_conversation(question_id: str, answer: str, note: str | None = None,
                                        agent_name: str = "mcp-agent") -> dict[str, Any]:
        """保存用户在当前会话中的回答；这不是文件操作许可。"""
        return guard(lambda: ctx.governance.answer_question(
            question_id, answer, note, actor=f"conversation-user:{agent_name}", entry_point="mcp",
        ))

    @mcp.tool()
    def folder_record_context(root_id: str, relative_path: str, values: dict,
                              confirmed_in_conversation: bool = False, confidence: float | None = None,
                              explanation: str = "", agent_name: str = "mcp-agent") -> dict[str, Any]:
        """保存目录用途与保留策略；只有用户明确回答时才能标记为会话确认。"""
        def call():
            confirmed = bool(confirmed_in_conversation)
            return ctx.governance.upsert_profile(
                root_id, relative_path, values,
                source="user_conversation" if confirmed else "agent",
                confidence=None if confirmed else confidence, explanation=explanation,
                actor=f"conversation-user:{agent_name}" if confirmed else agent_name,
                entry_point="mcp",
            )
        return guard(call)

    @mcp.tool()
    def recommendation_save(root_id: str | None, relative_path: str | None, title: str,
                            explanation: str, evidence: dict, estimated_bytes: int = 0,
                            risk: str = "review", recoverability: str = "depends_on_action",
                            confidence: float = 0.5, agent_name: str = "mcp-agent") -> dict[str, Any]:
        """保存包含证据、风险和恢复条件的治理建议。"""
        return guard(lambda: ctx.governance.create_agent_recommendation(
            root_id, relative_path, title, explanation, evidence, estimated_bytes,
            risk, recoverability, confidence, actor=agent_name, entry_point="mcp",
        ))

    @mcp.tool()
    def recommendation_list(root_id: str | None = None, status: str = "active") -> dict[str, Any]:
        """读取已保存的治理建议。"""
        return guard(lambda: ctx.analysis.list_recommendations(root_id=root_id, status=status))

    @mcp.tool()
    def job_get(job_id: str) -> dict[str, Any]:
        """查询后台任务，断线后仍可使用原任务编号。"""
        return guard(lambda: ctx.jobs.get(job_id))

    @mcp.tool()
    def job_cancel(job_id: str) -> dict[str, Any]:
        """请求在安全位置停止后台任务。"""
        return guard(lambda: ctx.jobs.cancel(job_id))

    @mcp.tool()
    def cleanup_plan_create(root_id: str, items: list[dict], ttl_minutes: int = 60) -> dict[str, Any]:
        """根据最新完整检查创建固定处理计划，不修改文件。"""
        return guard(lambda: ctx.cleanup.create(
            root_id, items, actor="agent", entry_point="mcp", ttl_minutes=ttl_minutes,
        ))

    @mcp.tool()
    def cleanup_plan_get(plan_id: str) -> dict[str, Any]:
        """核对固定计划的文件范围、动作、目标和恢复方式。"""
        return guard(lambda: ctx.cleanup.get(plan_id))

    @mcp.tool()
    def cleanup_plan_dry_run(plan_id: str) -> dict[str, Any]:
        """预演固定计划，重新检查源文件和目标，不修改文件。"""
        return guard(lambda: ctx.cleanup.dry_run(plan_id, actor="agent", entry_point="mcp"))

    @mcp.tool()
    def authorization_request_create(plan_id: str, reason: str = "") -> dict[str, Any]:
        """请本机用户审核固定计划；会话不能批准自己的申请。"""
        return guard(lambda: ctx.grants.request(
            plan_id, requester="agent", entry_point="mcp", reason=reason,
        ))

    @mcp.tool()
    def authorization_request_get(request_id: str) -> dict[str, Any]:
        """查看本机许可申请状态。"""
        return guard(lambda: ctx.grants.get_request(request_id))

    @mcp.tool()
    def recovery_list(include_history: bool = False) -> dict[str, Any]:
        """查看实际移动或隔离后的恢复记录。"""
        return guard(lambda: ctx.recovery.list(include_history))

    @mcp.tool()
    def recovery_create_plan(recovery_id: str) -> dict[str, Any]:
        """生成独立恢复计划，仍需新的本机许可。"""
        return guard(lambda: ctx.recovery.create_plan(recovery_id, actor="agent", entry_point="mcp"))

    if enable_execution:
        @mcp.tool()
        def cleanup_plan_execute(plan_id: str, grant_id: str) -> dict[str, Any]:
            """使用本机用户已授予的固定许可执行；不能扩大范围或自行批准。"""
            def call():
                queued = ctx.execution.start(plan_id, grant_id, actor="agent", entry_point="mcp")
                return ctx.execution.run(queued["id"])
            return guard(call)

    # 故意不存在：approve_grant、grant_state、approval_challenge 等本机用户批准能力。
    return mcp


def run_server(ctx: AppContext, *, enable_execution: bool = False) -> None:
    create_server(ctx, enable_execution=enable_execution).run(transport="stdio")


if __name__ == "__main__":
    from file_governance.app import create_context
    run_server(create_context())
