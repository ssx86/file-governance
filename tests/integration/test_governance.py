from __future__ import annotations

import json

import pytest

from file_governance.errors import AppError
from file_governance.services.governance_service import GovernanceService
from file_governance.services.scan_service import ScanService


def scanned_root(db, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("a", encoding="utf-8")
    info = ScanService(db).add_root(str(root))
    ScanService(db).start_scan(info["id"])
    return info


def test_agent_and_user_provenance_and_question_flow(db, tmp_path):
    root = scanned_root(db, tmp_path)
    service = GovernanceService(db)
    profile = service.upsert_profile(
        root["id"], ".", {"purpose": "项目资料", "importance": "high"},
        source="agent", confidence=0.72, explanation="包含项目文件", actor="agent-test", entry_point="mcp",
    )
    assert profile["status"] == "unconfirmed"

    with pytest.raises(AppError):
        service.upsert_profile(
            root["id"], ".", {"purpose": "伪造用户"}, source="user", actor="agent-test", entry_point="mcp"
        )

    confirmed = service.upsert_profile(
        root["id"], ".", {"purpose": "项目资料"}, source="user", actor="local_ui_user", entry_point="api"
    )
    assert confirmed["status"] == "confirmed"

    with pytest.raises(AppError):
        service.create_question(root["id"], ".", "还需要保留吗？", actor="agent-test")

    question = service.create_question(
        root["id"], ".", "需要重新评估这个目录吗？", context={"reopen_reason": "user_requested"}, actor="agent-test"
    )
    with pytest.raises(AppError):
        service.answer_question(question["id"], "需要", None, actor="agent-test", entry_point="api")
    answered = service.answer_question(question["id"], "需要", "用途有变化", actor="local_ui_user", entry_point="api")
    assert answered["status"] == "answered"


def test_rule_roundtrip_downgrades_imported_source(db, tmp_path):
    service = GovernanceService(db)
    rule = service.set_rule(
        "缓存清理", "cache", {"directory": "cache"}, {"action": "review"},
        source="user", actor="local_ui_user", entry_point="api",
    )
    target = tmp_path / "rules.json"
    exported = service.export_rules(target)
    assert exported["sha256"]

    package = json.loads(target.read_text(encoding="utf-8"))
    package["payload"]["rules"][0]["source"] = "user"
    # 重新计算摘要以验证来源降级不是简单篡改检测。
    import hashlib
    import jcs
    package["sha256"] = hashlib.sha256(jcs.canonicalize(package["payload"])).hexdigest()
    target.write_text(json.dumps(package, ensure_ascii=False), encoding="utf-8")

    result = service.import_rules(target, actor="local_ui_user", entry_point="api")
    assert result["requires_new_authorization"] is True
    imported = [item for item in service.list_rules() if item["source"] == "imported"]
    assert imported
    assert all(item["source"] != "user" for item in imported)
    assert rule["version"] == 1
