from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
VERSION = "0.2.0"
WHEEL_NAME = f"file_governance-{VERSION}-py3-none-any.whl"


def run(command: list[str], cwd: Path = ROOT) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_directory(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def main() -> None:
    if os.name != "nt" or platform.architecture()[0] != "64bit":
        raise SystemExit("Windows 离线包请在 64 位 Windows 上构建。")
    python_tag = f"py{sys.version_info.major}{sys.version_info.minor}"
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise SystemExit("构建图形界面需要 Node.js 和 npm。")

    run([npm, "ci"], ROOT / "ui")
    run([npm, "run", "lint"], ROOT / "ui")
    run([npm, "run", "build"], ROOT / "ui")

    python_dist = DIST / "python"
    packages = DIST / "offline-packages"
    prepare_directory(python_dist)
    prepare_directory(packages)
    run([sys.executable, "-m", "pip", "wheel", ".", "--no-deps", "--no-build-isolation", "--wheel-dir", str(python_dist)])
    wheel = python_dist / WHEEL_NAME
    run([sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--dest", str(packages), str(wheel)])
    if "--components-only" in sys.argv[1:]:
        print("已生成安装器所需的程序组件；最终离线包将在安装验收后构建。")
        return

    package_name = f"File-Governance-{VERSION}-windows-x64-{python_tag}"
    package_dir = DIST / package_name
    prepare_directory(package_dir)
    shutil.copytree(packages, package_dir / "packages")
    for source in (ROOT / "packaging" / "windows").iterdir():
        if source.is_file():
            shutil.copy2(source, package_dir / source.name)
    docs = package_dir / "docs"
    docs.mkdir()
    for source_name, target_name in [
        ("06-user-guide.md", "普通用户使用指南.md"),
        ("07-technical-reference.md", "进阶与技术参考.md"),
        ("08-verification-summary.md", "交付验收摘要.md"),
        ("09-agent-first-blueprint.md", "会话中心设计.md"),
    ]:
        shutil.copy2(ROOT / "docs" / source_name, docs / target_name)
    shutil.copy2(ROOT / "mcp-config.example.json", package_dir / "mcp-config.example.json")
    shutil.copy2(ROOT / "LICENSE", package_dir / "LICENSE")
    shutil.copy2(ROOT / "README.md", package_dir / "README.md")

    evidence_dir = docs / "evidence"
    evidence_dir.mkdir()
    for name in [
        "agent-first-tests.txt", "agent-first-ui-lint.txt", "agent-first-ui-build.txt",
        "agent-first-browser.json", "agent-first-real-session.json",
        "agent-first-installed-connection.json", "agent-first-cold-start.json",
    ]:
        shutil.copy2(ROOT / "docs" / "evidence" / name, evidence_dir / name)
    for name in ["agent-first-companion.png"]:
        shutil.copy2(ROOT / "docs" / "evidence" / name, evidence_dir / name)

    lines = []
    for path in sorted(package_dir.rglob("*")):
        if path.is_file() and path.name != "SHA256SUMS.txt":
            lines.append(f"{sha256(path)}  {path.relative_to(package_dir).as_posix()}")
    (package_dir / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    archive = DIST / f"{package_name}.zip"
    if archive.exists():
        archive.unlink()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as output:
        for path in sorted(package_dir.rglob("*")):
            if path.is_file():
                output.write(path, f"{package_name}/{path.relative_to(package_dir).as_posix()}")

    checksums = f"{sha256(wheel)}  {wheel.name}\n{sha256(archive)}  {archive.name}\n"
    (DIST / "SHA256SUMS.txt").write_text(checksums, encoding="utf-8")
    manifest = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "version": VERSION,
        "python": platform.python_version(),
        "platform": "windows-x64",
        "wheel": {"name": wheel.name, "bytes": wheel.stat().st_size, "sha256": sha256(wheel)},
        "offline_zip": {"name": archive.name, "bytes": archive.stat().st_size, "sha256": sha256(archive)},
        "dependency_wheel_count": len(list(packages.glob("*.whl"))),
        "package_file_count": len([path for path in package_dir.rglob("*") if path.is_file()]),
    }
    (DIST / "release-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
