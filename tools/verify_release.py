from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def main() -> None:
    manifest = json.loads((DIST / "release-manifest.json").read_text(encoding="utf-8"))
    archive = DIST / manifest["offline_zip"]["name"]
    wheel = DIST / "python" / manifest["wheel"]["name"]
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == manifest["offline_zip"]["sha256"]
    assert hashlib.sha256(wheel.read_bytes()).hexdigest() == manifest["wheel"]["sha256"]
    with zipfile.ZipFile(wheel) as wheel_package:
        wheel_names = wheel_package.namelist()
        assert "file_governance/bundled_skill/file-governance/SKILL.md" in wheel_names
        assert "file_governance/data/migrations_sql/0007_agent_first.sql" in wheel_names
        assert "file_governance/web_static/index.html" in wheel_names
        metadata_name = next(name for name in wheel_names if name.endswith(".dist-info/METADATA"))
        metadata = wheel_package.read(metadata_name).decode("utf-8")
        assert "watchdog" in metadata
    with zipfile.ZipFile(archive) as package:
        names = package.namelist()
        required_suffixes = [
            "/安装.cmd", "/启动 File Governance.cmd", "/file-governance.cmd",
            "/docs/普通用户使用指南.md", "/docs/进阶与技术参考.md", "/docs/交付验收摘要.md",
            "/mcp-config.example.json", "/SHA256SUMS.txt",
            "/docs/evidence/agent-first-tests.txt",
            "/docs/evidence/agent-first-real-session.json",
            "/docs/evidence/agent-first-installed-connection.json",
        ]
        for suffix in required_suffixes:
            assert any(name.endswith(suffix) for name in names), suffix
        assert not any("/.venv/" in name or "/.validation/" in name or "/node_modules/" in name for name in names)
        for name in names:
            if name.endswith("/SHA256SUMS.txt"):
                prefix = name.rsplit("/", 1)[0]
                lines = package.read(name).decode("utf-8").splitlines()
                for line in lines:
                    expected, relative = line.split("  ", 1)
                    assert sha256_bytes(package.read(f"{prefix}/{relative}")) == expected, relative
        wheel_names = [name for name in names if "/packages/" in name and name.endswith(".whl")]
        assert len(wheel_names) == manifest["dependency_wheel_count"]
        assert not any(b"local-e2e-validation-token" in package.read(name) for name in names if not name.endswith("/"))
    print(json.dumps({
        "archive": archive.name,
        "archive_bytes": archive.stat().st_size,
        "wheel": wheel.name,
        "dependency_wheels": manifest["dependency_wheel_count"],
        "checksum_verification": "passed",
        "required_files": "passed",
        "test_token_absent": True,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
