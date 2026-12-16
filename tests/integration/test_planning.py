from __future__ import annotations

import json

from file_governance.services.planning_service import PlanningService
from file_governance.services.scan_service import ScanService


def make_pnpm_project(root, name, version="9.12.0", size=400):
    project = root / name
    (project / "node_modules" / "demo").mkdir(parents=True)
    (project / "package.json").write_text(json.dumps({
        "name": name, "private": True, "packageManager": f"pnpm@{version}",
        "workspaces": ["packages/*"] if name == "workspace" else [],
    }), encoding="utf-8")
    (project / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'", encoding="utf-8")
    (project / "node_modules" / "demo" / "index.js").write_bytes(b"x" * size)
    return project


def scanned(db, root):
    scans = ScanService(db)
    info = scans.add_root(str(root), "测试项目")
    scan = scans.start_scan(info["id"])
    return info, scan


def test_metadata_only_does_not_read_manifests_or_guess_cache(db, tmp_path):
    root = tmp_path / "root"
    make_pnpm_project(root, "project-a")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "not-a-project.bin").write_bytes(b"x" * 200)
    info, _ = scanned(db, root)

    report = PlanningService(db).analyze(info["id"], actor="cli_noninteractive", entry_point="cli")
    assert report["project_config_read"] is False
    assert len(report["projects"]) == 1
    assert report["projects"][0]["status"] == "possible"
    assert report["projects"][0]["package_managers"] == {"pnpm": None}
    assert len(report["caches"]) == 1
    assert report["caches"][0]["relative_path"] == "project-a/node_modules"
    assert all(plan["plan_type"] != "shared_download_cache" for plan in report["plans"])
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_events WHERE object_type='project_config_read'").fetchone()[0] == 0


def test_project_causes_shared_planning_persistence_and_export(db, tmp_path):
    root = tmp_path / "root"
    make_pnpm_project(root, "project-a", "9.12.0", 400)
    make_pnpm_project(root, "project-b", "9.11.0", 300)
    info, scan = scanned(db, root)
    service = PlanningService(db)

    report = service.analyze(info["id"], allow_project_config_read=True)
    assert report["project_config_read"] is True
    assert len(report["projects"]) == 2
    assert all(project["status"] == "confirmed" for project in report["projects"])
    shared = next(plan for plan in report["plans"] if plan["plan_type"] == "shared_download_cache")
    assert shared["status"] == "ready_for_user_review"
    assert shared["current_reclaimable_bytes"] == 0
    assert shared["future_avoidance_bytes"] is None
    assert "不会立即释放空间" in shared["compatibility"]["current_reclaimable_explanation"]
    assert len(shared["affected_project_ids"]) == 2
    assert shared["related_cache_ids"] == []  # 项目依赖不等于已观察到的下载缓存

    node_cache = next(cache for cache in report["caches"] if cache["relative_path"] == "project-a/node_modules")
    assert node_cache["observed_bytes"] == 400
    assert node_cache["purpose"] == "dependency"
    assert node_cache["sharing_eligibility"]["status"] == "unsupported"
    assert node_cache["cleanup_eligibility"]["status"] == "review_only"
    cause = next(cause for cause in report["causes"] if cause["project_id"] == node_cache["project_id"])
    assert cause["categories"]["dependency"] == 400
    assert service.latest(info["id"])["id"] == report["id"]

    target = tmp_path / "plan.json"
    exported = service.export(report["id"], target)
    raw = target.read_text(encoding="utf-8")
    assert exported["contains_authorization"] is False
    assert str(root) not in raw
    assert "lockfileVersion" not in raw
    assert scan["id"] in raw


def test_incompatible_versions_and_broken_manifest_degrade_to_review(db, tmp_path):
    root = tmp_path / "root"
    make_pnpm_project(root, "project-a", "8.15.0")
    make_pnpm_project(root, "project-b", "9.12.0")
    info, _ = scanned(db, root)
    service = PlanningService(db)
    report = service.analyze(info["id"], allow_project_config_read=True)
    shared = next(plan for plan in report["plans"] if plan["plan_type"] == "shared_download_cache")
    assert shared["status"] == "needs_information"
    assert shared["current_reclaimable_bytes"] == 0

    broken = tmp_path / "broken"
    project = make_pnpm_project(broken, "bad-project")
    (project / "package.json").write_text("{not-json-secret", encoding="utf-8")
    info2, _ = scanned(db, broken)
    report2 = service.analyze(info2["id"], allow_project_config_read=True)
    assert report2["projects"][0]["status"] == "uncertain"
    assert report2["projects"][0]["evidence"][0]["status"] == "parse_failed"
    assert "secret" not in json.dumps(report2, ensure_ascii=False)


def test_manifest_changed_after_scan_is_not_used(db, tmp_path):
    root = tmp_path / "root"
    project = make_pnpm_project(root, "project-a")
    info, _ = scanned(db, root)
    (project / "package.json").write_text(json.dumps({
        "name": "changed-outside-snapshot", "packageManager": "pnpm@9.12.0", "extra": "x" * 100,
    }), encoding="utf-8")

    report = PlanningService(db).analyze(info["id"], allow_project_config_read=True)
    evidence = report["projects"][0]["evidence"][0]
    assert evidence["status"] == "changed"
    assert report["projects"][0]["display_name"] == "project-a"
    assert "changed-outside-snapshot" not in json.dumps(report)


def test_workspace_membership_and_nested_project_totals_are_not_mixed(db, tmp_path):
    root = tmp_path / "root"
    workspace = make_pnpm_project(root, "workspace", size=400)
    member = make_pnpm_project(workspace / "packages", "member", size=300)
    (member / "notes.txt").write_bytes(b"important source" * 10)
    info, _ = scanned(db, root)

    report = PlanningService(db).analyze(info["id"], allow_project_config_read=True)
    projects = {project["display_name"]: project for project in report["projects"]}
    causes = {cause["project_id"]: cause for cause in report["causes"]}
    member_total = causes[projects["member"]["id"]]["categories"]
    parent_total = causes[projects["workspace"]["id"]]["categories"]
    assert parent_total["nested_projects"] == sum(member_total.values())
    assert parent_total["source_and_unconfirmed"] < 200
    member_directories = [item for item in report["memberships"]
                          if item["project_id"] == projects["member"]["id"]]
    assert member_directories
    assert all(item["relationship"] == "workspace_member" for item in member_directories)
