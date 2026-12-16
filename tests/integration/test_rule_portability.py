from __future__ import annotations

import json

import pytest

from file_governance.config import AppConfig
from file_governance.data.db import Database
from file_governance.errors import AppError
from file_governance.services.governance_service import GovernanceService
from file_governance.services.scan_service import ScanService


def test_rule_pack_is_anonymized_previews_then_maps_to_an_independent_data_directory(db, tmp_path):
    source_path = tmp_path / "old-computer-root"
    source_path.mkdir()
    (source_path / "cache.tmp").write_text("temporary", encoding="utf-8")
    source_root = ScanService(db).add_root(str(source_path), "旧电脑项目")
    source_service = GovernanceService(db)
    source_service.upsert_profile(
        source_root["id"], ".", {"purpose": "项目缓存", "importance": "low"},
        source="user", actor="local_ui_user", entry_point="local_ui",
    )
    original_rule = source_service.set_rule(
        "临时文件规则", "temporary", {"root_id": source_root["id"], "glob": "**/*.tmp"},
        {"type": "review"}, source="user", actor="local_ui_user", entry_point="local_ui",
    )
    package_path = tmp_path / "portable-rules.json"
    exported = source_service.export_rules(package_path)
    raw = package_path.read_text(encoding="utf-8")
    package = json.loads(raw)

    assert exported["contains_absolute_paths"] is False
    assert str(source_path) not in raw
    assert source_root["id"] not in raw
    assert original_rule["id"] not in raw
    assert package["payload"]["profiles"][0]["status"] == "unconfirmed"
    reference = package["payload"]["profiles"][0]["root_id"]
    assert reference.startswith("location_")
    assert package["payload"]["path_mappings"][reference] == {
        "logical_name": "旧电脑项目", "root_kind": "scan",
    }

    target_db = Database(AppConfig.resolve(tmp_path / "new-computer-data"))
    target_db.initialize()
    target_service = GovernanceService(target_db)
    preview = target_service.import_rules(package_path, actor="agent", entry_point="mcp")
    assert preview["imported"] is False
    assert preview["requires_path_mapping"] is True
    assert preview["required_mappings"][0]["reference"] == reference
    assert target_service.list_rules() == []
    assert target_service.list_profiles() == []

    new_root_path = tmp_path / "new-computer-root"
    new_root_path.mkdir()
    new_root = ScanService(target_db).add_root(str(new_root_path), "新电脑项目")
    with pytest.raises(AppError, match="本机映射无效"):
        target_service.import_rules(
            package_path, path_mappings={reference: "root_does_not_exist"}, actor="agent", entry_point="mcp",
        )
    assert target_service.list_rules() == []

    imported = target_service.import_rules(
        package_path, path_mappings={reference: new_root["id"]}, actor="agent", entry_point="mcp",
    )
    assert imported == {
        "imported": True, "rules": 1, "profiles": 1, "mapped_locations": 1,
        "requires_path_mapping": False, "requires_new_authorization": True,
    }
    migrated_rule = target_service.list_rules()[0]
    migrated_profile = target_service.list_profiles()[0]
    assert migrated_rule["condition"]["root_id"] == new_root["id"]
    assert migrated_rule["source"] == "imported"
    assert migrated_profile["root_id"] == new_root["id"]
    assert migrated_profile["status"] == "unconfirmed"
    assert migrated_profile["purpose"] == "项目缓存"


def test_rule_export_rejects_unmapped_absolute_path_instead_of_leaking_it(db, tmp_path):
    root_path = tmp_path / "root"
    root_path.mkdir()
    root = ScanService(db).add_root(str(root_path), "项目")
    service = GovernanceService(db)
    service.set_rule(
        "本机路径规则", "cache", {"root_id": root["id"], "path": r"C:\private\cache"},
        {"type": "review"}, source="user", actor="local_ui_user", entry_point="local_ui",
    )
    with pytest.raises(AppError, match="绝对路径"):
        service.export_rules(tmp_path / "must-not-contain-private-path.json")
    assert not (tmp_path / "must-not-contain-private-path.json").exists()
