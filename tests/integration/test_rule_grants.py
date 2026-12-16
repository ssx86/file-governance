from __future__ import annotations

import pytest

from file_governance.errors import AppError
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.execution_service import ExecutionService
from file_governance.services.governance_service import GovernanceService
from file_governance.services.grant_service import GrantService
from file_governance.services.scan_service import ScanService


def setup_rule(db, tmp_path, *, rule_type="cache", category="cache", actions=None, path_glob="*.cache"):
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir(exist_ok=True)
    target.mkdir(exist_ok=True)
    for name in ("a.cache", "b.cache", "c.cache", "personal.txt"):
        (source / name).write_bytes(name.encode() * 10)
    scans = ScanService(db)
    source_root = scans.add_root(str(source), "项目缓存")
    target_root = scans.add_root(str(target), "缓存归档")
    rule = GovernanceService(db).set_rule(
        "可再生缓存", rule_type, {"root_id": source_root["id"], "path_glob": path_glob, "category": category},
        {"actions": actions or ["move"]}, source="user", actor="local_ui_user", entry_point="local_ui",
    )
    return source, target, source_root, target_root, rule


def request_and_approve(db, rule, source_root, target_root, *, uses=3, lifetime_items=3, lifetime_bytes=100000):
    grants = GrantService(db)
    request = grants.request_rule(
        rule["id"], source_root_id=source_root["id"], target_root_id=target_root["id"], actions=["move"],
        per_job_item_limit=1, per_job_byte_limit=1000, lifetime_item_limit=lifetime_items,
        lifetime_byte_limit=lifetime_bytes, uses=uses, ttl_minutes=60,
        requester="agent", entry_point="mcp", reason="重复归档可再生缓存",
    )
    assert request["request_type"] == "rule"
    assert request["plan_hash"] is None
    assert request["display"]["permanent_delete"] is False
    challenge = grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")
    return grants.approve(request["id"], challenge["challenge_id"], request["display_hash"],
                          actor="local_ui_user", entry_point="local_ui")


def make_plan(db, source_root, target_root, rule, name="a.cache"):
    ScanService(db).start_scan(source_root["id"])
    return CleanupService(db).create(source_root["id"], [{
        "relative_path": name, "action": "move", "destination_root_id": target_root["id"],
        "destination_path": name, "evidence": {"rule_id": rule["id"], "rule_version": rule["version"]},
    }], actor="agent", entry_point="mcp")


def test_rule_grant_approval_scope_and_plain_language(db, tmp_path):
    _, _, source_root, target_root, rule = setup_rule(db, tmp_path)
    grant = request_and_approve(db, rule, source_root, target_root)
    plan = make_plan(db, source_root, target_root, rule)

    assert grant["grant_type"] == "rule"
    assert grant["remaining_uses"] == 3
    assert grant["rule_version"] == rule["version"]
    assert GrantService(db).validate_rule(plan["id"], grant["id"])["id"] == grant["id"]
    assert any(event["grant_type"] == "rule" for event in GrantService(db).events(grant_id=grant["id"]))


def test_rule_grant_rejects_personal_permanent_and_out_of_scope(db, tmp_path):
    _, _, source_root, target_root, personal = setup_rule(db, tmp_path, category="personal")
    grants = GrantService(db)
    with pytest.raises(AppError, match="个人文件"):
        request_and_approve(db, personal, source_root, target_root)
    _, _, source_root, target_root, rule = setup_rule(db, tmp_path, category="cache")
    with pytest.raises(AppError, match="永久删除"):
        grants.request_rule(rule["id"], source_root_id=source_root["id"], target_root_id=None,
                            actions=["delete_permanently"], per_job_item_limit=1, per_job_byte_limit=100,
                            lifetime_item_limit=1, lifetime_byte_limit=100, uses=2, ttl_minutes=60,
                            requester="agent", entry_point="mcp")
    grant = request_and_approve(db, rule, source_root, target_root)
    plan = make_plan(db, source_root, target_root, rule, "personal.txt")
    with pytest.raises(AppError, match="规则依据不匹配|路径范围"):
        grants.validate_rule(plan["id"], grant["id"])


def test_rule_change_pause_and_revoke_invalidate_grant(db, tmp_path):
    _, _, source_root, target_root, rule = setup_rule(db, tmp_path)
    grants = GrantService(db)
    grant = request_and_approve(db, rule, source_root, target_root)
    plan = make_plan(db, source_root, target_root, rule)
    grants.set_state(grant["id"], "paused", actor="local_ui_user", entry_point="local_ui")
    with pytest.raises(AppError, match="暂停"):
        grants.validate_rule(plan["id"], grant["id"])
    grants.set_state(grant["id"], "active", actor="local_ui_user", entry_point="local_ui")
    changed = GovernanceService(db).set_rule(
        rule["logical_name"], rule["rule_type"], rule["condition"], rule["action"], source="user",
        actor="local_ui_user", entry_point="local_ui", rule_id=rule["id"],
    )
    assert changed["version"] == rule["version"] + 1
    assert grants.get_rule_grant(grant["id"])["effective_status"] == "rule_changed"
    with pytest.raises(AppError, match="规则已经修改"):
        grants.validate_rule(plan["id"], grant["id"])
    grants.set_state(grant["id"], "revoked", actor="local_ui_user", entry_point="local_ui")
    with pytest.raises(AppError, match="撤销"):
        grants.validate_rule(plan["id"], grant["id"])


@pytest.mark.skipif(__import__("os").name != "nt", reason="真实移动需要 Windows 安全句柄")
def test_repeatable_execution_consumes_real_lifetime_limits_and_can_be_revoked(db, tmp_path):
    source, target, source_root, target_root, rule = setup_rule(db, tmp_path)
    grants = GrantService(db)
    execution = ExecutionService(db)
    grant = request_and_approve(db, rule, source_root, target_root, uses=3, lifetime_items=2)

    first = make_plan(db, source_root, target_root, rule, "a.cache")
    first_job = execution.run(execution.start(first["id"], grant["id"], actor="agent", entry_point="mcp")["id"])
    assert first_job["status"] == "completed"
    assert not (source / "a.cache").exists()
    assert (target / "a.cache").read_bytes() == (b"a.cache" * 10)
    current = grants.get_rule_grant(grant["id"])
    assert (current["remaining_uses"], current["used_items"], current["used_bytes"]) == (2, 1, 70)

    second = make_plan(db, source_root, target_root, rule, "b.cache")
    second_job = execution.run(execution.start(second["id"], grant["id"], actor="cli_noninteractive", entry_point="cli")["id"])
    assert second_job["status"] == "completed"
    current = grants.get_rule_grant(grant["id"])
    assert (current["remaining_uses"], current["used_items"]) == (1, 2)

    third = make_plan(db, source_root, target_root, rule, "c.cache")
    with pytest.raises(AppError, match="累计"):
        execution.start(third["id"], grant["id"], actor="agent", entry_point="mcp")
    assert (source / "c.cache").exists()

    grants.set_state(grant["id"], "revoked", actor="local_ui_user", entry_point="local_ui")
    with pytest.raises(AppError, match="撤销"):
        execution.start(third["id"], grant["id"], actor="agent", entry_point="mcp")
    assert (source / "c.cache").exists()


def test_rule_match_listing_and_server_side_plan_creation(db, tmp_path):
    _, _, source_root, target_root, rule = setup_rule(db, tmp_path, path_glob="**/*.cache")
    ScanService(db).start_scan(source_root["id"])
    grants = GrantService(db)
    grant = request_and_approve(db, rule, source_root, target_root)

    matches = grants.rule_matches(grant["id"])
    assert {item["relative_path"] for item in matches["files"]} == {"a.cache", "b.cache", "c.cache"}
    assert all(item["relative_path"] != "personal.txt" for item in matches["files"])

    plan = grants.create_rule_plan(
        grant["id"], ["a.cache"], "move", actor="local_ui_user", entry_point="local_ui",
    )
    assert plan["items"][0]["destination_path"] == "a.cache"
    assert plan["items"][0]["evidence"] == {"rule_id": rule["id"], "rule_version": rule["version"]}
    assert grants.validate_rule(plan["id"], grant["id"])["id"] == grant["id"]

    with pytest.raises(AppError, match="未匹配"):
        grants.create_rule_plan(
            grant["id"], ["personal.txt"], "move", actor="local_ui_user", entry_point="local_ui",
        )
    with pytest.raises(AppError, match="数量"):
        grants.create_rule_plan(
            grant["id"], ["a.cache", "b.cache"], "move", actor="local_ui_user", entry_point="local_ui",
        )
    grants.set_state(grant["id"], "paused", actor="local_ui_user", entry_point="local_ui")
    with pytest.raises(AppError, match="不可用"):
        grants.rule_matches(grant["id"])
