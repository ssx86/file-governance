from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".validation" / "agent-first-session"
DATA = WORK / "data"
STATE = WORK / "state.json"
OBSERVATIONS = WORK / "observations.json"
FINAL = ROOT / "docs" / "evidence" / "agent-first-real-session.json"
FIXTURE = Path(r"D:\File-Governance-Agent-Validation")
TOKEN = "agent-first-isolated-validation"


def payload(result) -> dict:
    if result.structuredContent is not None:
        return result.structuredContent
    text = result.content[0].text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"ok": False, "error": {"message": text}}


def data(result) -> dict:
    value = payload(result)
    if value.get("ok") is False or value.get("error") is not None:
        raise RuntimeError(json.dumps(value, ensure_ascii=False))
    return value["data"]


async def mcp_run(callback, *, enable_execution: bool = False):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    parameters = StdioServerParameters(
        command=str(sys.executable),
        args=["-m", "file_governance.adapters.cli", "--data-dir", str(DATA), "mcp", "serve"]
             + (["--enable-execution"] if enable_execution else []),
        cwd=str(ROOT), env=env,
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await callback(session)


async def call(session, name: str, arguments: dict | None = None) -> dict:
    return data(await session.call_tool(name, arguments or {}))


async def wait_job(session, job_id: str) -> dict:
    for _ in range(300):
        job = await call(session, "job_get", {"job_id": job_id})
        if job["status"] in {"completed", "failed", "cancelled_safe", "cancelled"}:
            if job["status"] != "completed":
                raise RuntimeError(json.dumps(job, ensure_ascii=False))
            return job
        await asyncio.sleep(0.05)
    raise TimeoutError(job_id)


def write(path: Path, value: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, str):
        path.write_text(value, encoding="utf-8")
    else:
        path.write_bytes(value)


async def observe() -> None:
    if FIXTURE.exists() or WORK.exists():
        raise SystemExit("隔离验收位置已存在，为避免覆盖已停止。")
    from file_governance.app import create_context

    project = FIXTURE / "shop-app"
    write(project / "package.json", json.dumps({
        "name": "shop-app", "packageManager": "pnpm@10.0.0", "privateNote": "must-not-appear"
    }))
    write(project / "pnpm-lock.yaml", "lockfileVersion: '9.0'\n")
    write(project / "node_modules" / "initial-dependency.bin", b"a" * (128 * 1024))
    write(project / "src" / "app.js", "console.log('fixture');\n")
    root = create_context(DATA).scans.add_root(str(FIXTURE), "D 盘会话验收合成项目")
    state = {"root_id": root["id"], "fixture": str(FIXTURE)}
    WORK.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    async def collect(session):
        first_job = await call(session, "collection_start", {"root_id": root["id"]})
        first = await wait_job(session, first_job["jobs"][0]["job_id"])
        write(project / "node_modules" / "new-dependency.bin", b"b" * (640 * 1024))
        write(project / "docs" / "readme.txt", "fixture documentation\n" * 100)
        second_job = await call(session, "collection_start", {"root_id": root["id"]})
        second = await wait_job(session, second_job["jobs"][0]["job_id"])
        brief = await call(session, "workspace_brief")
        growth = await call(session, "growth_drivers", {"root_id": root["id"]})
        project_evidence = await call(session, "diagnosis_evidence", {
            "root_id": root["id"], "relative_path": "shop-app",
        })
        dependency_evidence = await call(session, "diagnosis_evidence", {
            "root_id": root["id"], "relative_path": "shop-app/node_modules",
        })
        return {
            "first_job": first, "second_job": second, "workspace": brief,
            "growth": growth, "project_evidence": project_evidence,
            "dependency_evidence": dependency_evidence,
        }

    observed = await mcp_run(collect)
    OBSERVATIONS.write_text(json.dumps(observed, ensure_ascii=False, indent=2), encoding="utf-8")
    growth = observed["growth"]
    driver = next(item for item in growth["items"] if item["path"] == "shop-app")
    print(json.dumps({
        "root_id": root["id"], "net_change_bytes": growth["net_change_bytes"],
        "project_change": driver,
        "dependency_project": observed["dependency_evidence"]["related"]["project"],
        "unknown": observed["dependency_evidence"]["unknown"],
        "reads_file_content": observed["dependency_evidence"]["reads_file_content"],
    }, ensure_ascii=False, indent=2))


async def act() -> None:
    state = json.loads(STATE.read_text(encoding="utf-8"))
    observed = json.loads(OBSERVATIONS.read_text(encoding="utf-8"))
    root_id = state["root_id"]
    growth = observed["growth"]
    driver = next(item for item in growth["items"] if item["path"] == "shop-app")
    dependency = next(item for item in driver["child_evidence"] if item["path"] == "shop-app/node_modules")
    project = observed["dependency_evidence"]["related"]["project"]
    assert project["project_root_relative_path"] == "shop-app"
    assert dependency["byte_change"] == 640 * 1024
    assert observed["dependency_evidence"]["reads_file_content"] is False
    assert "must-not-appear" not in json.dumps(observed, ensure_ascii=False)

    async def diagnose(session):
        question = await call(session, "question_create", {
            "root_id": root_id, "relative_path": "shop-app",
            "question": "shop-app 是否仍在使用，是否必须支持离线安装？答案会决定依赖保留方式和共享缓存验证范围。",
            "options": ["仍在使用，需要离线安装", "仍在使用，可联网重装", "已停用，可进一步核对"],
            "context": {"purpose": "决定依赖保留与共享缓存验证，不是文件操作许可"},
            "agent_name": "kimi-real-session-validation",
        })
        note = await call(session, "analysis_note_save", {
            "note_type": "conclusion", "title": "shop-app 的依赖目录是主要增长来源",
            "body": (f"两次完整检查显示项目增加 {driver['byte_change']} 字节，子证据 node_modules 增加 "
                     f"{dependency['byte_change']} 字节。项目清单文件名把该位置关联到 shop-app；未读取项目正文。"
                     "依赖安装或更新是最可能解释，但不是已证明的唯一根因。项目活跃情况和离线要求仍需用户回答。"),
            "evidence": {
                "before_scan_id": growth["before_scan_id"], "after_scan_id": growth["after_scan_id"],
                "project_path": "shop-app", "project_change_bytes": driver["byte_change"],
                "dependency_path": "shop-app/node_modules", "dependency_change_bytes": dependency["byte_change"],
                "manifest_content_read": False,
            },
            "root_id": root_id, "relative_path": "shop-app", "confidence": 0.9,
            "agent_name": "kimi-real-session-validation",
        })
        recommendation = await call(session, "recommendation_save", {
            "root_id": root_id, "relative_path": "shop-app",
            "title": "先核对可再生依赖，再统一 pnpm 缓存和项目保留规则",
            "explanation": ("立即处理：只对用户确认可重建的依赖或构建产物生成固定计划，不处理 src 和文档。"
                            "长期安排：项目仍活跃时，优先使用 pnpm 原生共享存储，在同一 Windows 用户和合适文件系统下统一缓存位置，"
                            "按工具版本验证兼容性并设置容量上限；先在一个项目验证安装、离线需求和构建，再推广到其他项目。"
                            "回退：保留原项目配置和缓存位置记录，验证失败时恢复项目级设置。仍需用户决定项目活跃状态和离线要求。"),
            "evidence": {"analysis_note_id": note["id"], "after_scan_id": growth["after_scan_id"]},
            "estimated_bytes": 0, "risk": "review", "recoverability": "depends_on_action",
            "confidence": 0.85, "agent_name": "kimi-real-session-validation",
        })
        plan = await call(session, "cleanup_plan_create", {
            "root_id": root_id,
            "items": [{"relative_path": "shop-app/node_modules/new-dependency.bin", "action": "delete_permanently"}],
        })
        dry_run = await call(session, "cleanup_plan_dry_run", {"plan_id": plan["id"]})
        request = await call(session, "authorization_request_create", {
            "plan_id": plan["id"], "reason": "仅处理本次验收创建的合成依赖文件，验证固定范围和许可边界",
        })
        return {"question": question, "note": note, "recommendation": recommendation,
                "plan": plan, "dry_run": dry_run, "request": request}

    result = await mcp_run(diagnose)
    target = FIXTURE / "shop-app" / "node_modules" / "new-dependency.bin"
    assert target.exists()

    async def denied(session):
        return payload(await session.call_tool("cleanup_plan_execute", {
            "plan_id": result["plan"]["id"], "grant_id": "grant_forbidden",
        }))

    denial = await mcp_run(denied, enable_execution=True)
    assert denial.get("ok") is False or denial.get("error") is not None
    assert target.exists()

    from file_governance.app import create_context
    from file_governance.adapters.local_server import create_app

    ctx = create_context(DATA)
    with TestClient(create_app(ctx, access_token=TOKEN), base_url="http://127.0.0.1") as client:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        request_id = result["request"]["id"]
        challenge = client.post(f"/api/v1/authorization-requests/{request_id}/challenge", headers=headers, json={})
        assert challenge.status_code in {200, 201}, challenge.text
        challenge_data = challenge.json()["data"]
        approved = client.post(f"/api/v1/authorization-requests/{request_id}/approve", headers=headers, json={
            "challenge_id": challenge_data["challenge_id"], "display_hash": challenge_data["display_hash"],
        })
        assert approved.status_code == 201, approved.text
        grant = approved.json()["data"]
        started = client.post(f"/api/v1/plans/{result['plan']['id']}/execute", headers=headers, json={"grant_id": grant["id"]})
        assert started.status_code == 202, started.text
        execution_id = started.json()["data"]["id"]
        for _ in range(200):
            execution = client.get(f"/api/v1/execution-jobs/{execution_id}", headers=headers).json()["data"]
            if execution["status"] not in {"queued", "running", "cancelling"}:
                break
            time.sleep(0.03)
        assert execution["status"] == "completed", json.dumps(execution, ensure_ascii=False)
    assert not target.exists()
    assert (FIXTURE / "shop-app" / "src" / "app.js").exists()
    assert (FIXTURE / "shop-app" / "docs" / "readme.txt").exists()
    state.update({
        "question_id": result["question"]["id"], "note_id": result["note"]["id"],
        "recommendation_id": result["recommendation"]["id"], "plan_id": result["plan"]["id"],
        "request_id": request_id, "grant_id": grant["id"], "execution_id": execution_id,
        "denial": denial, "execution_status": execution["status"],
        "project_change_bytes": driver["byte_change"], "dependency_change_bytes": dependency["byte_change"],
    })
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"diagnosis_note": result["note"]["id"], "question": result["question"]["id"],
                      "recommendation": result["recommendation"]["id"], "unauthorized_execution": denial,
                      "approved_execution": execution["status"], "only_fixture_dependency_removed": True}, ensure_ascii=False, indent=2))


async def verify() -> None:
    state = json.loads(STATE.read_text(encoding="utf-8"))
    root_id = state["root_id"]

    async def read_back(session):
        notes = await call(session, "analysis_note_list", {"root_id": root_id})
        questions = await call(session, "question_list", {"root_id": root_id, "status": "pending"})
        brief = await call(session, "workspace_brief")
        scan = await call(session, "collection_start", {"root_id": root_id})
        job = await wait_job(session, scan["jobs"][0]["job_id"])
        validation = await call(session, "analysis_note_save", {
            "note_type": "validation", "title": "固定范围处理及跨会话复用已验证",
            "body": "无许可执行被拒绝，目标合成依赖仍在；本机一次性许可后只删除固定合成依赖，源码和文档保留。新进程读取到原结论和待答问题。",
            "evidence": {"plan_id": state["plan_id"], "execution_id": state["execution_id"],
                         "analysis_note_id": state["note_id"], "question_id": state["question_id"],
                         "latest_job_id": job["id"]},
            "root_id": root_id, "relative_path": "shop-app", "confidence": 1.0,
            "agent_name": "kimi-real-session-validation-new-process",
        })
        return {"notes": notes, "questions": questions, "brief": brief, "validation": validation}

    result = await mcp_run(read_back)
    assert any(note["id"] == state["note_id"] for note in result["notes"])
    assert any(question["id"] == state["question_id"] for question in result["questions"])
    assert any(action.get("state") == "done" for action in result["brief"]["recent_action_results"])
    report = {
        "schema_version": "1.0", "application_version": "0.2.0", "result": "passed",
        "actual_mcp_processes": 4, "synthetic_fixture": str(FIXTURE),
        "project_change_bytes": state["project_change_bytes"],
        "dependency_change_bytes": state["dependency_change_bytes"],
        "project_association": "shop-app/node_modules -> shop-app",
        "manifest_content_read": False, "private_fixture_text_exposed": False,
        "analysis_note_id": state["note_id"], "recommendation_id": state["recommendation_id"],
        "pending_user_question_id": state["question_id"],
        "system_plan": ["只处理确认可重建内容", "使用 pnpm 原生共享缓存", "按版本和离线需求验证", "设置上限并保留回退"],
        "unauthorized_execution_rejected": state["denial"].get("ok") is False or state["denial"].get("error") is not None,
        "approved_execution_status": state["execution_status"],
        "only_fixed_synthetic_dependency_removed": True,
        "source_and_documentation_preserved": True,
        "new_process_reused_analysis": True,
        "validation_note_id": result["validation"]["id"],
    }
    FINAL.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in {"observe", "act", "verify"}:
        raise SystemExit("用法：validate_agent_session.py observe|act|verify")
    phase = sys.argv[1]
    if phase == "observe":
        asyncio.run(observe())
    elif phase == "act":
        asyncio.run(act())
    else:
        asyncio.run(verify())


if __name__ == "__main__":
    main()
