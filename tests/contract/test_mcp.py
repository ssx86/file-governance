from __future__ import annotations

import json
import os
import sys
import time

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl

from file_governance.app import create_context


@pytest.mark.asyncio
async def test_real_mcp_agent_workflow_resources_diagnosis_and_safety(tmp_path):
    root = tmp_path / "root"
    (root / "project" / "node_modules").mkdir(parents=True)
    (root / "project" / "package.json").write_text(json.dumps({
        "name": "mcp-project", "packageManager": "pnpm@10.0.0", "privateNote": "agent-must-not-read",
    }), encoding="utf-8")
    (root / "project" / "node_modules" / "a.bin").write_bytes(b"a" * 100)
    data_dir = tmp_path / "data"
    ctx = create_context(data_dir)
    root_info = ctx.scans.add_root(str(root), "MCP 测试")
    ctx.scans.start_scan(root_info["id"])
    (root / "project" / "node_modules" / "b.bin").write_bytes(b"b" * 400)
    ctx.scans.start_scan(root_info["id"])

    env = os.environ.copy()
    env["FILE_GOVERNANCE_DATA_DIR"] = str(data_dir)
    env["PYTHONUTF8"] = "1"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "file_governance.adapters.mcp_server"],
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            assert {"workspace_brief", "collection_start", "growth_drivers", "diagnosis_evidence",
                    "analysis_note_save", "question_answer_in_conversation", "job_get"} <= names
            assert "scan_root_add" not in names
            assert "approve_grant" not in names
            assert "grant_state" not in names
            assert "cleanup_plan_execute" not in names

            skill = await session.read_resource(AnyUrl("skill://file-governance/SKILL.md"))
            assert "固定工作流程" in skill.contents[0].text
            reference = await session.read_resource(
                AnyUrl("skill://file-governance/references/diagnosis.md")
            )
            assert "多假设规则" in reference.contents[0].text

            brief = await session.call_tool("workspace_brief", {})
            brief_data = brief.structuredContent["data"]
            assert brief_data["growth"][0]["root_id"] == root_info["id"]
            assert brief_data["growth"][0]["top_drivers"][0]["path"] == "project"
            assert brief_data["safety"]["agent_can_approve_file_operations"] is False

            growth = await session.call_tool("growth_drivers", {"root_id": root_info["id"]})
            driver = growth.structuredContent["data"]["items"][0]
            assert driver["byte_change"] == 400
            assert driver["related_project"]["project_root_relative_path"] == "project"
            assert any(item["path"] == "project/node_modules" for item in driver["child_evidence"])

            evidence = await session.call_tool("diagnosis_evidence", {
                "root_id": root_info["id"], "relative_path": "project",
            })
            assert evidence.structuredContent["data"]["reads_file_content"] is False
            assert "agent-must-not-read" not in json.dumps(evidence.structuredContent, ensure_ascii=False)

            note = await session.call_tool("analysis_note_save", {
                "note_type": "hypothesis", "title": "依赖增长", "body": "等待用户确认项目状态",
                "evidence": {"scan_id": growth.structuredContent["data"]["after_scan_id"]},
                "root_id": root_info["id"], "relative_path": "project", "confidence": 0.7,
            })
            assert note.structuredContent["data"]["note_type"] == "hypothesis"
            notes = await session.call_tool("analysis_note_list", {"root_id": root_info["id"]})
            assert notes.structuredContent["data"][0]["title"] == "依赖增长"
            recommendation = await session.call_tool("recommendation_save", {
                "root_id": root_info["id"], "relative_path": "project",
                "title": "核对依赖并统一缓存", "explanation": "先确认项目状态，再使用工具原生共享缓存。",
                "evidence": {"analysis_note_id": note.structuredContent["data"]["id"]},
                "estimated_bytes": 0, "risk": "review", "recoverability": "depends_on_action",
                "confidence": 0.8,
            })
            assert recommendation.structuredContent["data"]["title"] == "核对依赖并统一缓存"
            assert recommendation.structuredContent["error"] is None

            question = await session.call_tool("question_create", {
                "root_id": root_info["id"], "relative_path": "project", "question": "项目仍在使用吗？",
            })
            question_id = question.structuredContent["data"]["id"]
            answered = await session.call_tool("question_answer_in_conversation", {
                "question_id": question_id, "answer": "仍在使用",
            })
            assert answered.structuredContent["data"]["status"] == "answered"

            started = await session.call_tool("collection_start", {"root_id": root_info["id"]})
            job_id = started.structuredContent["data"]["jobs"][0]["job_id"]
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                job = await session.call_tool("job_get", {"job_id": job_id})
                status = job.structuredContent["data"]["status"]
                if status not in ("queued", "running"):
                    break
                await __import__("asyncio").sleep(0.05)
            assert status == "completed"

            project = await session.call_tool("project_analysis_start", {"root_id": root_info["id"]})
            project_job_id = project.structuredContent["data"]["job_id"]
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                job = await session.call_tool("job_get", {"job_id": project_job_id})
                status = job.structuredContent["data"]["status"]
                if status not in ("queued", "running"):
                    break
                await __import__("asyncio").sleep(0.05)
            assert status == "completed"
            latest = await session.call_tool("project_analysis_latest", {"root_id": root_info["id"]})
            assert latest.structuredContent["data"]["project_config_read"] is False
            assert "agent-must-not-read" not in json.dumps(latest.structuredContent, ensure_ascii=False)

            cleanup = await session.call_tool("cleanup_plan_create", {
                "root_id": root_info["id"],
                "items": [{"relative_path": "project/node_modules/a.bin", "action": "delete_permanently"}],
            })
            plan = cleanup.structuredContent["data"]
            checked = await session.call_tool("cleanup_plan_dry_run", {"plan_id": plan["id"]})
            assert checked.structuredContent["data"]["status"] == "ready"
            requested = await session.call_tool("authorization_request_create", {
                "plan_id": plan["id"], "reason": "用户可在本机页面核对",
            })
            assert requested.structuredContent["data"]["status"] == "pending"
            assert (root / "project" / "node_modules" / "a.bin").read_bytes() == b"a" * 100
