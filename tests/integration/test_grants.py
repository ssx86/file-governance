from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from file_governance.errors import AppError
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.grant_service import GrantService
from file_governance.services.scan_service import ScanService


def make_plan(db, tmp_path, relative="a.bin"):
    root = tmp_path / "source"
    root.mkdir(exist_ok=True)
    (root / "a.bin").write_bytes(b"a" * 100)
    (root / "b.bin").write_bytes(b"b" * 50)
    scans = ScanService(db)
    root_info = scans.add_root(str(root), "下载")
    scans.start_scan(root_info["id"])
    return CleanupService(db).create(root_info["id"], [
        {"relative_path": relative, "action": "delete_permanently"}
    ], actor="agent", entry_point="mcp")


def request_for(db, plan):
    return GrantService(db).request(plan["id"], requester="agent", entry_point="mcp", reason="清理测试文件")


def approve(db, request, challenge=None):
    grants = GrantService(db)
    challenge = challenge or grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")
    return grants.approve(request["id"], challenge["challenge_id"], request["display_hash"],
                          actor="local_ui_user", entry_point="local_ui")


def test_only_local_user_can_approve_and_scope_is_plain_language(db, tmp_path):
    plan = make_plan(db, tmp_path)
    grants = GrantService(db)
    request = request_for(db, plan)
    with pytest.raises(AppError, match="只有本机页面"):
        grants.approve(request["id"], "fake", request["display_hash"], actor="agent", entry_point="mcp")
    challenge = grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")
    assert challenge["display"]["files"] == ["永久删除：a.bin"]
    assert challenge["display"]["permanent_delete"] is True
    grant = grants.approve(request["id"], challenge["challenge_id"], request["display_hash"],
                           actor="local_ui_user", entry_point="local_ui")
    assert grant["remaining_uses"] == 1
    assert grants.validate(plan["id"], grant["id"], plan["plan_hash"])["id"] == grant["id"]


def test_challenge_replay_cross_request_and_wrong_display_are_denied(db, tmp_path):
    plan = make_plan(db, tmp_path)
    grants = GrantService(db)
    first = request_for(db, plan)
    second = request_for(db, plan)
    challenge = grants.create_challenge(first["id"], actor="local_ui_user", entry_point="local_ui")
    with pytest.raises(AppError):
        grants.approve(second["id"], challenge["challenge_id"], second["display_hash"],
                       actor="local_ui_user", entry_point="local_ui")
    with pytest.raises(AppError):
        grants.approve(first["id"], challenge["challenge_id"], "0" * 64,
                       actor="local_ui_user", entry_point="local_ui")
    approve(db, first, challenge)
    with pytest.raises(AppError):
        grants.approve(first["id"], challenge["challenge_id"], first["display_hash"],
                       actor="local_ui_user", entry_point="local_ui")
    assert len(grants.list_grants()) == 1


def test_pause_resume_revoke_and_expiry_are_enforced(db, tmp_path):
    plan = make_plan(db, tmp_path)
    grants = GrantService(db)
    request = request_for(db, plan)
    grant = approve(db, request)
    paused = grants.set_state(grant["id"], "paused", actor="local_ui_user", entry_point="local_ui")
    assert paused["version"] == grant["version"] + 1
    with pytest.raises(AppError, match="暂停"):
        grants.validate(plan["id"], grant["id"], plan["plan_hash"])
    resumed = grants.set_state(grant["id"], "active", actor="local_ui_user", entry_point="local_ui")
    assert grants.validate(plan["id"], resumed["id"], plan["plan_hash"])["status"] == "active"
    grants.set_state(grant["id"], "revoked", actor="local_ui_user", entry_point="local_ui")
    with pytest.raises(AppError, match="撤销"):
        grants.validate(plan["id"], grant["id"], plan["plan_hash"])
    with pytest.raises(AppError):
        grants.set_state(grant["id"], "active", actor="local_ui_user", entry_point="local_ui")


def test_expired_grant_is_denied_and_recorded(db, tmp_path):
    plan = make_plan(db, tmp_path)
    grants = GrantService(db)
    grant = approve(db, request_for(db, plan))
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with db.write() as conn:
        conn.execute("UPDATE plan_grants SET expires_at=? WHERE id=?", (past, grant["id"]))
    with pytest.raises(AppError, match="过期"):
        grants.validate(plan["id"], grant["id"], plan["plan_hash"])
    assert grants.get_grant(grant["id"])["effective_status"] == "expired"
    assert any(event["event_type"] == "use_denied" for event in grants.events(grant_id=grant["id"]))


def test_plan_tampering_invalidates_request_and_validation(db, tmp_path):
    plan = make_plan(db, tmp_path)
    grants = GrantService(db)
    request = request_for(db, plan)
    altered = dict(plan)
    altered["estimated_bytes"] = 999999
    altered.pop("plan_hash", None)
    altered.pop("latest_dry_run", None)
    with db.write() as conn:
        conn.execute("UPDATE cleanup_plans SET plan_json=? WHERE id=?",
                     (json.dumps(altered, ensure_ascii=False, separators=(",", ":")), plan["id"]))
    with pytest.raises(AppError, match="摘要"):
        grants.get_request(request["id"])
    with pytest.raises(AppError, match="摘要"):
        grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")


def test_scope_tampering_cannot_be_approved(db, tmp_path):
    plan = make_plan(db, tmp_path)
    grants = GrantService(db)
    request = request_for(db, plan)
    challenge = grants.create_challenge(request["id"], actor="local_ui_user", entry_point="local_ui")
    scope = dict(request["scope"])
    scope["max_bytes"] = 1
    with db.write() as conn:
        conn.execute("UPDATE authorization_requests SET scope_json=? WHERE id=?",
                     (json.dumps(scope, ensure_ascii=False), request["id"]))
    with pytest.raises(AppError):
        grants.approve(request["id"], challenge["challenge_id"], request["display_hash"],
                       actor="local_ui_user", entry_point="local_ui")
    assert grants.list_grants() == []


def test_agent_cannot_pause_or_revoke_user_grant(db, tmp_path):
    plan = make_plan(db, tmp_path)
    grants = GrantService(db)
    grant = approve(db, request_for(db, plan))
    with pytest.raises(AppError, match="只有本机页面"):
        grants.set_state(grant["id"], "revoked", actor="agent", entry_point="mcp")
    assert grants.get_grant(grant["id"])["status"] == "active"
