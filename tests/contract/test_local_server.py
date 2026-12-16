from __future__ import annotations

import copy
import io
import json
import os
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from file_governance.adapters.local_server import create_app
from file_governance.app import create_context


@pytest.fixture
def local_client(tmp_path):
    ctx = create_context(tmp_path / "app-data")
    app = create_app(ctx, access_token="test-local-token")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client, ctx, {"Authorization": "Bearer test-local-token"}


def test_local_service_rejects_missing_or_unsafe_credentials(local_client):
    client, _, headers = local_client

    missing = client.get("/api/v1/overview")
    assert missing.status_code == 401
    assert missing.json()["error"]["message"] == "请从 File Governance 打开本机页面。"

    query_token = client.get("/api/v1/overview?access_token=test-local-token", headers=headers)
    assert query_token.status_code == 400

    foreign_origin = client.get(
        "/api/v1/overview", headers={**headers, "Origin": "https://example.invalid"}
    )
    assert foreign_origin.status_code == 403

    foreign_host = client.get(
        "/api/v1/overview", headers={**headers, "Host": "example.invalid"}
    )
    assert foreign_host.status_code == 403

    wrong_format = client.post(
        "/api/v1/roots", headers=headers, content="path=C%3A%5C",
    )
    assert wrong_format.status_code == 415


def test_scan_overview_directories_and_core_results_agree(local_client, tmp_path):
    client, ctx, headers = local_client
    source = tmp_path / "资料"
    source.mkdir()
    (source / "报告.txt").write_text(" monthly report " * 20, encoding="utf-8")
    (source / "照片").mkdir()
    (source / "照片" / "样本.bin").write_bytes(b"pixels" * 100)

    added = client.post("/api/v1/roots", headers=headers, json={"path": str(source), "logical_name": "测试资料"})
    assert added.status_code == 201
    root = added.json()["data"]

    started = client.post(f"/api/v1/roots/{root['id']}/scans", headers=headers, json={})
    assert started.status_code == 202
    scan_id = started.json()["data"]["scan_id"]
    job_id = started.json()["data"]["job_id"]
    for _ in range(100):
        current = client.get(f"/api/v1/scans/{scan_id}", headers=headers).json()["data"]
        if current["status"] in ("completed", "completed_with_errors", "failed"):
            break
        time.sleep(0.03)
    assert current["status"] == "completed"
    assert current["file_count"] == 2

    job = client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()["data"]
    assert job["status"] == "completed"
    assert job["result"]["scan_id"] == scan_id

    response = client.get(f"/api/v1/directories?root_id={root['id']}", headers=headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    payload = response.json()
    assert payload["data"][0]["relative_path"] == "."
    core_items, _ = ctx.analysis.directories(root["id"])
    assert payload["data"] == core_items

    files = client.get(f"/api/v1/files?root_id={root['id']}", headers=headers).json()["data"]
    assert {item["name"] for item in files} == {"报告.txt", "样本.bin"}
    overview = client.get("/api/v1/overview", headers=headers).json()["data"]
    assert overview["roots"][0]["latest_scan"]["id"] == scan_id


def test_user_confirmations_are_single_use_and_agent_cannot_answer(local_client, tmp_path):
    client, ctx, headers = local_client
    source = tmp_path / "root"
    source.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    root = ctx.scans.add_root(str(source))
    ctx.scans.start_scan(root["id"])

    direct = client.put(f"/api/v1/profiles/{root['id']}", headers=headers, json={
        "relative_path": ".", "purpose": "工作资料", "importance": "high",
        "sensitivity": "normal", "retention_policy": "keep", "confirmation_id": "forged",
    })
    assert direct.status_code == 403

    confirmation = client.post("/api/v1/confirmations", headers=headers, json={
        "action": "confirm_profile", "object_id": root["id"] + ":.",
    }).json()["data"]["confirmation_id"]
    body = {
        "relative_path": ".", "purpose": "工作资料", "importance": "high",
        "sensitivity": "normal", "retention_policy": "keep", "confirmation_id": confirmation,
    }
    saved = client.put(f"/api/v1/profiles/{root['id']}", headers=headers, json=body)
    assert saved.status_code == 200
    assert saved.json()["data"]["status"] == "confirmed"
    reused = client.put(f"/api/v1/profiles/{root['id']}", headers=headers, json=body)
    assert reused.status_code == 403

    question = ctx.governance.create_question(
        root["id"], ".", "这个文件夹有什么用途？", context={"reopen_reason": "需要重新确认"}, actor="agent-test"
    )
    confirmation = client.post("/api/v1/confirmations", headers=headers, json={
        "action": "answer_question", "object_id": question["id"],
    }).json()["data"]["confirmation_id"]
    answered = client.post(f"/api/v1/questions/{question['id']}/answer", headers=headers, json={
        "answer": "工作资料", "note": "需要长期保留", "confirmation_id": confirmation,
    })
    assert answered.status_code == 200
    assert answered.json()["data"]["status"] == "answered"


def test_frontend_routes_and_capability_message(local_client):
    client, _, headers = local_client
    capabilities = client.get("/api/v1/capabilities", headers=headers)
    assert capabilities.status_code == 200
    data = capabilities.json()["data"]
    assert data["cleanup"] is (os.name == "nt")
    assert data["cross_volume_move"] is (os.name == "nt")
    assert "每次执行仍需单独许可" in data["message"]

    page = client.get("/folders")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert page.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]


def test_companion_connection_workspace_skill_and_collection(local_client, tmp_path):
    client, ctx, headers = local_client
    source = tmp_path / "project"
    source.mkdir()
    (source / "package.json").write_text('{"name":"demo"}', encoding="utf-8")
    root = ctx.scans.add_root(str(source))
    ctx.scans.start_scan(root["id"])

    connection = client.get("/api/v1/connection-info", headers=headers)
    assert connection.status_code == 200
    info = connection.json()["data"]
    config = json.loads(info["config_text"])
    assert config["mcpServers"]["file-governance"]["args"] == ["-m", "file_governance", "mcp", "serve"]
    assert info["skill"]["name"] == "file-governance"

    downloaded = client.get("/api/v1/connection/skill", headers=headers)
    assert downloaded.status_code == 200
    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
        assert "file-governance/SKILL.md" in archive.namelist()
        assert b"MCP" in archive.read("file-governance/SKILL.md")

    workspace = client.get("/api/v1/workspace", headers=headers)
    assert workspace.status_code == 200
    brief = workspace.json()["data"]
    assert brief["collection"]["reads_file_content"] is False
    assert brief["safety"]["agent_can_approve_file_operations"] is False
    assert brief["latest_scans"][0]["root_id"] == root["id"]

    started = client.post("/api/v1/collection/start", headers=headers, json={"root_id": root["id"]})
    assert started.status_code == 200
    job = started.json()["data"]["jobs"][0]
    assert job["root_id"] == root["id"]
    assert job.get("status", "queued") in {"queued", "already_running"}
    assert (source / "package.json").read_text(encoding="utf-8") == '{"name":"demo"}'


def test_planning_confirmation_export_and_core_agree(local_client, tmp_path):
    client, ctx, headers = local_client
    source = tmp_path / "projects"
    for name in ("one", "two"):
        project = source / name
        project.mkdir(parents=True)
        (project / "package.json").write_text(
            '{"name":"' + name + '","packageManager":"pnpm@9.12.0","privateNote":"do-not-export"}',
            encoding="utf-8",
        )
        (project / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'", encoding="utf-8")
    root = ctx.scans.add_root(str(source), "项目集合")
    ctx.scans.start_scan(root["id"])

    denied = client.post("/api/v1/planning/analyze", headers=headers, json={
        "root_id": root["id"], "allow_project_config_read": True,
    })
    assert denied.status_code == 403
    confirmation = client.post("/api/v1/confirmations", headers=headers, json={
        "action": "analyze_planning", "object_id": root["id"],
    }).json()["data"]["confirmation_id"]
    body = {"root_id": root["id"], "allow_project_config_read": True, "confirmation_id": confirmation}
    analyzed = client.post("/api/v1/planning/analyze", headers=headers, json=body)
    assert analyzed.status_code == 201
    report = analyzed.json()["data"]
    assert report["project_config_read"] is True
    assert report == ctx.planning.latest(root["id"])
    reused = client.post("/api/v1/planning/analyze", headers=headers, json=body)
    assert reused.status_code == 403

    latest = client.get(f"/api/v1/planning?root_id={root['id']}", headers=headers)
    assert latest.json()["data"]["id"] == report["id"]
    exported = client.get(f"/api/v1/planning/{report['id']}/export", headers=headers)
    assert exported.status_code == 200
    raw = exported.text
    assert str(source) not in raw
    assert "do-not-export" not in raw
    assert "privateNote" not in raw
    assert exported.json()["data"]["payload"]["authorization_included"] is False


def test_plan_dry_run_and_persistent_approval_challenge(local_client, tmp_path):
    client, ctx, headers = local_client
    source = tmp_path / "cleanup"
    source.mkdir()
    (source / "temporary.txt").write_bytes(b"temporary" * 10)
    root = ctx.scans.add_root(str(source), "待清理")
    ctx.scans.start_scan(root["id"])

    created = client.post("/api/v1/plans", headers=headers, json={
        "root_id": root["id"],
        "items": [{"relative_path": "temporary.txt", "action": "delete_permanently"}],
    })
    assert created.status_code == 201
    plan = created.json()["data"]
    assert plan["estimated_bytes"] == 90
    checked = client.post(f"/api/v1/plans/{plan['id']}/dry-run", headers=headers, json={})
    assert checked.json()["data"]["status"] == "ready"
    assert (source / "temporary.txt").exists()

    requested = client.post("/api/v1/authorization-requests", headers=headers, json={
        "plan_id": plan["id"], "reason": "清理明确选择的临时文件",
    })
    request = requested.json()["data"]
    forged = client.post(f"/api/v1/authorization-requests/{request['id']}/approve", headers=headers, json={
        "challenge_id": "forged", "display_hash": request["display_hash"],
    })
    assert forged.status_code == 403
    challenge = client.post(f"/api/v1/authorization-requests/{request['id']}/challenge",
                            headers=headers, json={}).json()["data"]
    approved = client.post(f"/api/v1/authorization-requests/{request['id']}/approve", headers=headers, json={
        "challenge_id": challenge["challenge_id"], "display_hash": challenge["display_hash"],
    })
    assert approved.status_code == 201
    grant = approved.json()["data"]
    assert grant["remaining_uses"] == 1
    replay = client.post(f"/api/v1/authorization-requests/{request['id']}/approve", headers=headers, json={
        "challenge_id": challenge["challenge_id"], "display_hash": challenge["display_hash"],
    })
    assert replay.status_code == 403
    paused = client.post(f"/api/v1/grants/{grant['id']}/state", headers=headers, json={"state": "paused"})
    assert paused.json()["data"]["status"] == "paused"
    resumed = client.post(f"/api/v1/grants/{grant['id']}/state", headers=headers, json={"state": "active"})
    assert resumed.json()["data"]["status"] == "active"
    events = client.get(f"/api/v1/grant-events?grant_id={grant['id']}", headers=headers).json()["data"]
    assert {event["event_type"] for event in events} >= {"approved", "paused", "active"}
    assert (source / "temporary.txt").read_bytes() == b"temporary" * 10

    started = client.post(f"/api/v1/plans/{plan['id']}/execute", headers=headers, json={"grant_id": grant["id"]})
    assert started.status_code == 202
    job_id = started.json()["data"]["id"]
    for _ in range(100):
        current = client.get(f"/api/v1/execution-jobs/{job_id}", headers=headers).json()["data"]
        if current["status"] not in ("queued", "running", "cancelling"):
            break
        time.sleep(0.03)
    assert current["status"] == "completed"
    assert current["actions"][0]["state"] == "done"
    assert not (source / "temporary.txt").exists()
    assert client.get(f"/api/v1/grants/{grant['id']}", headers=headers).json()["data"]["remaining_uses"] == 0


def test_service_status_and_recycle_capability(local_client):
    client, ctx, headers = local_client

    response = client.get("/api/v1/service-status", headers=headers)
    assert response.status_code == 200
    status = response.json()["data"]
    assert status["status"] == "ok"
    assert status["database_check"] == "ok"
    assert status["schema_version"] == ctx.db.latest_version == 7
    assert status["active_jobs"] == 0
    assert status["checked_at"]

    capabilities = client.get("/api/v1/capabilities", headers=headers).json()["data"]
    assert capabilities["recycle"] is True
    assert capabilities["recycle_mode"] == "quarantine_fallback"
    assert capabilities["automatic_recycle_recovery"] is False


def test_rule_creation_and_repeatable_authorization_http_flow(local_client, tmp_path):
    client, ctx, headers = local_client
    source = tmp_path / "cache-source"
    target = tmp_path / "cache-target"
    source.mkdir()
    target.mkdir()
    (source / "a.cache").write_bytes(b"cache-content")
    (source / "personal.txt").write_text("keep", encoding="utf-8")
    source_root = ctx.scans.add_root(str(source), "项目缓存")
    target_root = ctx.scans.add_root(str(target), "缓存归档")
    ctx.scans.start_scan(source_root["id"])

    created = client.post("/api/v1/rules", headers=headers, json={
        "logical_name": "可再生缓存",
        "rule_type": "cache",
        "root_id": source_root["id"],
        "path_glob": "**/*.cache",
        "actions": ["move"],
    })
    assert created.status_code == 201
    rule = created.json()["data"]
    assert rule["condition"]["category"] == "cache"
    assert rule["version"] == 1

    requested = client.post("/api/v1/rule-authorization-requests", headers=headers, json={
        "rule_id": rule["id"], "source_root_id": source_root["id"],
        "target_root_id": target_root["id"], "actions": ["move"],
        "per_job_item_limit": 10, "per_job_byte_limit": 1024,
        "lifetime_item_limit": 20, "lifetime_byte_limit": 2048,
        "uses": 3, "ttl_minutes": 60, "reason": "归档明确匹配的缓存文件",
    })
    assert requested.status_code == 201
    request = requested.json()["data"]
    assert request["request_type"] == "rule"
    assert request["display"]["uses"] == 3
    assert request["display"]["permanent_delete"] is False

    challenge = client.post(
        f"/api/v1/authorization-requests/{request['id']}/challenge", headers=headers, json={}
    ).json()["data"]
    approved = client.post(
        f"/api/v1/authorization-requests/{request['id']}/approve", headers=headers,
        json={"challenge_id": challenge["challenge_id"], "display_hash": challenge["display_hash"]},
    )
    assert approved.status_code == 201
    grant = approved.json()["data"]
    assert grant["grant_type"] == "rule"
    assert grant["rule_id"] == rule["id"]
    assert grant["rule_version"] == 1
    assert grant["remaining_uses"] == 3
    assert grant["lifetime_item_limit"] == 20
    replay = client.post(
        f"/api/v1/authorization-requests/{request['id']}/approve", headers=headers,
        json={"challenge_id": challenge["challenge_id"], "display_hash": challenge["display_hash"]},
    )
    assert replay.status_code == 403

    matches = client.get(f"/api/v1/rule-grants/{grant['id']}/matches", headers=headers)
    assert matches.status_code == 200
    assert [item["relative_path"] for item in matches.json()["data"]["files"]] == ["a.cache"]
    created_plan = client.post(f"/api/v1/rule-grants/{grant['id']}/plans", headers=headers, json={
        "relative_paths": ["a.cache"], "action": "move",
    })
    assert created_plan.status_code == 201
    plan = created_plan.json()["data"]
    assert plan["items"][0]["evidence"]["rule_id"] == rule["id"]
    assert (source / "a.cache").read_bytes() == b"cache-content"
    checked = client.post(f"/api/v1/plans/{plan['id']}/dry-run", headers=headers, json={})
    assert checked.json()["data"]["status"] == "ready"
    assert (source / "a.cache").exists()


def test_risk_settings_require_single_use_confirmation(local_client):
    client, _, headers = local_client
    original = client.get("/api/v1/risk-config", headers=headers).json()["data"]
    original_thresholds = copy.deepcopy(original["thresholds"])
    thresholds = original["thresholds"]
    thresholds["notice"]["free_ratio"] = 0.23
    body = {"mountpoint": None, "thresholds": thresholds}

    denied = client.put("/api/v1/risk-config", headers=headers,
                        json={**body, "confirmation_id": "forged"})
    assert denied.status_code == 403
    confirmation = client.post("/api/v1/confirmations", headers=headers, json={
        "action": "set_risk_config", "object_id": "*",
    }).json()["data"]["confirmation_id"]
    saved = client.put("/api/v1/risk-config", headers=headers,
                       json={**body, "confirmation_id": confirmation})
    assert saved.status_code == 200
    assert saved.json()["data"]["saved_override"] is True
    assert saved.json()["data"]["thresholds"]["notice"]["free_ratio"] == 0.23
    reused = client.put("/api/v1/risk-config", headers=headers,
                        json={**body, "confirmation_id": confirmation})
    assert reused.status_code == 403

    reset_confirmation = client.post("/api/v1/confirmations", headers=headers, json={
        "action": "reset_risk_config", "object_id": "*",
    }).json()["data"]["confirmation_id"]
    restored = client.post("/api/v1/risk-config/reset", headers=headers, json={
        "mountpoint": None, "confirmation_id": reset_confirmation,
    })
    assert restored.status_code == 200
    assert restored.json()["data"]["saved_override"] is False
    assert restored.json()["data"]["thresholds"] == original_thresholds
