from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from file_governance.app import create_context
from file_governance.errors import AppError


def make_project(root):
    (root / "project" / "node_modules").mkdir(parents=True)
    (root / "project" / "src").mkdir()
    (root / "project" / "package.json").write_text(json.dumps({
        "name": "growth-fixture", "privateNote": "must-not-be-read"
    }), encoding="utf-8")
    (root / "project" / "node_modules" / "a.bin").write_bytes(b"a" * 100)
    (root / "project" / "src" / "app.js").write_bytes(b"s" * 20)


def test_growth_drivers_do_not_double_count_parent_and_child(tmp_path):
    source = tmp_path / "disk"
    make_project(source)
    ctx = create_context(tmp_path / "data")
    root = ctx.scans.add_root(str(source))
    first = ctx.scans.start_scan(root["id"])
    (source / "project" / "node_modules" / "b.bin").write_bytes(b"b" * 500)
    (source / "project" / "docs").mkdir()
    (source / "project" / "docs" / "readme.txt").write_bytes(b"r" * 30)
    second = ctx.scans.start_scan(root["id"])

    result = ctx.workspace.growth_drivers(root["id"])

    assert result["status"] == "ok"
    assert result["net_change_bytes"] == 530
    assert result["before_scan_id"] == first["id"]
    assert result["after_scan_id"] == second["id"]
    paths = {item["path"] for item in result["items"]}
    assert "project" in paths
    assert "project/node_modules" not in paths
    assert sum(item["byte_change"] for item in result["items"] if item["byte_change"] > 0) == 530
    driver = next(item for item in result["items"] if item["path"] == "project")
    assert any(item["path"] == "project/node_modules" for item in driver["child_evidence"])
    assert driver["related_project"]["project_root_relative_path"] == "project"
    assert driver["related_project"]["manifest_content_read"] is False
    child = ctx.workspace.diagnosis_evidence(root["id"], "project/node_modules")
    assert child["related"]["project"]["project_root_relative_path"] == "project"
    assert child["related"]["project"]["manifest_content_read"] is False


def test_diagnosis_notes_questions_and_changes_survive_new_context(tmp_path):
    source = tmp_path / "disk"
    make_project(source)
    ctx = create_context(tmp_path / "data")
    root = ctx.scans.add_root(str(source))
    scan = ctx.scans.start_scan(root["id"])
    ctx.collection.record_events(root["id"], [{
        "relative_path": "project/node_modules/a.bin", "event_type": "modified", "size_bytes": 100,
    }])

    evidence = ctx.workspace.diagnosis_evidence(root["id"], "project")
    assert evidence["observed"]["scan_id"] == scan["id"]
    assert evidence["related"]["project"]["marker_file_names"] == ["package.json"]
    assert evidence["related"]["recent_activity"]["activity_by_type"] == {"modified": 1}
    assert evidence["reads_file_content"] is False
    assert "must-not-be-read" not in json.dumps(evidence, ensure_ascii=False)
    assert evidence["unknown"]

    with pytest.raises(AppError):
        ctx.workspace.save_note(note_type="hypothesis", title="可能是缓存", body="待验证", evidence={})
    note = ctx.workspace.save_note(
        note_type="hypothesis", title="依赖目录可能推动增长",
        body="需要第二次完整检查确认，不能只凭目录名清理。",
        evidence={"scan_id": scan["id"], "path": "project/node_modules"},
        root_id=root["id"], relative_path="project", confidence=0.55,
    )
    question = ctx.governance.create_question(root["id"], "project", "这个项目仍在使用吗？")
    answered = ctx.governance.answer_question(
        question["id"], "仍在使用", "保留依赖，规划统一缓存",
        actor="conversation-user", entry_point="mcp",
    )
    assert answered["status"] == "answered"

    reopened = create_context(tmp_path / "data")
    brief = reopened.workspace.workspace_brief()
    saved = reopened.workspace.list_notes(root_id=root["id"])
    assert saved[0]["id"] == note["id"]
    assert saved[0]["note_type"] == "hypothesis"
    assert brief["pending_questions"] == []
    assert brief["collection"]["recorded_change_events"] == 1
    assert brief["safety"]["agent_can_approve_file_operations"] is False


def test_tool_inventory_uses_argument_arrays_and_whitelisted_facts(tmp_path, monkeypatch):
    ctx = create_context(tmp_path / "data")
    calls = []

    def fake_run(arguments, **kwargs):
        calls.append((arguments, kwargs))
        outputs = {
            "pnpm": "10.1.0\n", "npm": "11.0.0\n", "uv": "uv 0.9.0\n",
            "pip": "pip 25.0\n", "docker": "29.0.0\n",
        }
        name = arguments[0].split("/")[-1]
        if arguments[1:] == ["--version"]:
            return SimpleNamespace(returncode=0, stdout=outputs[name])
        if name == "docker":
            return SimpleNamespace(returncode=0, stdout=json.dumps({
                "Type": "Images", "TotalCount": "2", "Active": "1", "Size": "1GB",
                "Reclaimable": "500MB", "Secret": "must-not-be-returned"
            }) + "\n")
        return SimpleNamespace(returncode=0, stdout=str(tmp_path / name / "cache") + "\n")

    monkeypatch.setattr("file_governance.services.tool_inventory_service.shutil.which", lambda name: f"/usr/bin/{name}")
    ctx.tools.runner = fake_run
    items = ctx.tools.refresh()

    assert {item["tool_name"] for item in items} == {"pnpm", "npm", "uv", "pip", "docker"}
    assert all(call[1]["shell"] is False for call in calls)
    assert all(call[1]["timeout"] == 8 for call in calls)
    docker = next(item for item in items if item["tool_name"] == "docker")
    assert docker["facts"]["categories"][0]["Type"] == "Images"
    assert "Secret" not in json.dumps(docker)
    assert ctx.tools.list()[0]["facts"]
