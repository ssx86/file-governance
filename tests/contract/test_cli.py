from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def run_cli(data_dir: Path, *args: str):
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    result = subprocess.run(
        [sys.executable, "-m", "file_governance", "--data-dir", str(data_dir), "--format", "json", *args],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=30,
    )
    payload = json.loads(result.stdout)
    return result, payload


def test_cli_real_scan_and_json_contract(tmp_path):
    data_dir = tmp_path / "data"
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_bytes(b"a" * 10)

    result, payload = run_cli(data_dir, "version")
    assert result.returncode == 0
    assert payload["schema_version"] == "1.0"

    result, payload = run_cli(data_dir, "root", "add", str(root), "--name", "CLI 测试")
    root_id = payload["data"]["id"]
    assert result.returncode == 0

    result, payload = run_cli(data_dir, "scan", "start", root_id)
    assert payload["data"]["file_count"] == 1

    result, payload = run_cli(data_dir, "analyze", "directories", root_id, "--limit", "1")
    assert payload["data"][0]["total_bytes"] == 10
    assert payload["meta"]["page"]["limit"] == 1

    result, payload = run_cli(data_dir, "folder", "context", root_id)
    assert payload["data"]["file_name_samples"][0]["name"] == "a.txt"

    items = json.dumps([{"relative_path": "a.txt", "action": "delete_permanently"}])
    result, planned = run_cli(data_dir, "plan", "create", root_id, "--items", items)
    assert result.returncode == 0
    plan_id = planned["data"]["id"]
    assert planned["data"]["estimated_bytes"] == 10
    result, checked = run_cli(data_dir, "plan", "dry-run", plan_id)
    assert checked["data"]["status"] == "ready"
    assert (root / "a.txt").exists()
    result, requested = run_cli(data_dir, "grant", "request", plan_id, "--reason", "清理临时测试文件")
    assert requested["data"]["status"] == "pending"
    _, shown = run_cli(data_dir, "grant", "show", requested["data"]["id"])
    assert shown["data"]["display"]["files"] == ["永久删除：a.txt"]

    from file_governance.app import create_context
    ctx = create_context(data_dir)
    request_id = requested["data"]["id"]
    challenge = ctx.grants.create_challenge(request_id, actor="local_ui_user", entry_point="local_ui")
    grant = ctx.grants.approve(request_id, challenge["challenge_id"], challenge["display_hash"],
                               actor="local_ui_user", entry_point="local_ui")
    result, executed = run_cli(data_dir, "plan", "execute", plan_id, grant["id"])
    assert result.returncode == 0
    assert executed["data"]["status"] == "completed"
    assert not (root / "a.txt").exists()


def test_cli_rule_pack_preview_and_path_mapping(tmp_path):
    source_data = tmp_path / "source-data"
    source_root = tmp_path / "source-root"
    source_root.mkdir()
    _, added = run_cli(source_data, "root", "add", str(source_root), "--name", "CLI 旧位置")
    old_root_id = added["data"]["id"]
    condition = json.dumps({"root_id": old_root_id, "glob": "**/*.cache"}, ensure_ascii=False)
    run_cli(source_data, "rule", "set", "CLI 缓存", "cache", condition, '{"type":"review"}')
    package = tmp_path / "cli-rules.json"
    result, exported = run_cli(source_data, "rule", "export", str(package))
    assert result.returncode == 0
    assert exported["data"]["contains_absolute_paths"] is False
    assert str(source_root) not in package.read_text(encoding="utf-8")

    target_data = tmp_path / "target-data"
    _, preview = run_cli(target_data, "rule", "import", str(package))
    assert preview["data"]["imported"] is False
    reference = preview["data"]["required_mappings"][0]["reference"]
    target_root = tmp_path / "target-root"
    target_root.mkdir()
    _, target_added = run_cli(target_data, "root", "add", str(target_root), "--name", "CLI 新位置")
    new_root_id = target_added["data"]["id"]
    mapping = json.dumps({reference: new_root_id}, ensure_ascii=False)
    result, imported = run_cli(target_data, "rule", "import", str(package), "--mapping", mapping)
    assert result.returncode == 0
    assert imported["data"]["imported"] is True
    _, rules = run_cli(target_data, "rule", "list")
    assert rules["data"][0]["condition"]["root_id"] == new_root_id
    assert rules["data"][0]["source"] == "imported"


def test_cli_structured_error(tmp_path):
    result, payload = run_cli(tmp_path / "data", "scan", "status", "scan_missing")
    assert result.returncode == 3
    assert payload["error"]["code"] == "NOT_FOUND"
    assert payload["data"] is None


def test_cli_planning_analyze_show_and_export(tmp_path):
    data_dir = tmp_path / "data"
    root = tmp_path / "root"
    project = root / "project"
    project.mkdir(parents=True)
    (project / "package.json").write_text(json.dumps({
        "name": "cli-project", "packageManager": "pnpm@9.12.0", "privateNote": "not-exported",
    }), encoding="utf-8")
    (project / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'", encoding="utf-8")

    _, added = run_cli(data_dir, "root", "add", str(root), "--name", "规划测试")
    root_id = added["data"]["id"]
    run_cli(data_dir, "scan", "start", root_id)
    result, analyzed = run_cli(data_dir, "planning", "analyze", root_id, "--read-project-config")
    assert result.returncode == 0
    assert analyzed["data"]["project_config_read"] is True
    assert analyzed["data"]["projects"][0]["display_name"] == "cli-project"

    _, shown = run_cli(data_dir, "planning", "show", root_id)
    assert shown["data"]["id"] == analyzed["data"]["id"]
    target = tmp_path / "exported-plan.json"
    result, exported = run_cli(data_dir, "planning", "export", analyzed["data"]["id"], str(target))
    assert result.returncode == 0
    assert exported["data"]["contains_authorization"] is False
    raw = target.read_text(encoding="utf-8")
    assert str(root) not in raw
    assert "not-exported" not in raw
