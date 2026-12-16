from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
BUILD = ROOT / ".validation" / "installer-build"
EMBED = BUILD / "python-embed.zip"
EMBED_URL = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
EMBED_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
PAYLOAD = DIST / "windows-installer-payload"
VERSION = "0.2.0"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_payload() -> None:
    if not EMBED.is_file():
        BUILD.mkdir(parents=True, exist_ok=True)
        print("下载官方 Windows 嵌入式 Python……", flush=True)
        urllib.request.urlretrieve(EMBED_URL, EMBED)
    if sha256(EMBED) != EMBED_SHA256:
        raise SystemExit("Python 运行环境校验失败，请重新下载。")
    wheels = sorted((DIST / "offline-packages").glob("*.whl"))
    if not wheels:
        raise SystemExit("请先运行 tools/build_release.py 生成离线组件。")
    shutil.rmtree(PAYLOAD, ignore_errors=True)
    runtime = PAYLOAD / "runtime"
    site_packages = runtime / "Lib" / "site-packages"
    site_packages.mkdir(parents=True)
    with zipfile.ZipFile(EMBED) as archive:
        archive.extractall(runtime)
    pth_files = list(runtime.glob("python*._pth"))
    if len(pth_files) != 1:
        raise RuntimeError("无法识别 Python 运行环境配置。")
    pth = pth_files[0]
    lines = [line for line in pth.read_text(encoding="utf-8").splitlines() if line.strip() != "#import site"]
    lines.extend(["Lib\\site-packages", "import site"])
    pth.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(site_packages)

    (PAYLOAD / "启动 File Governance.cmd").write_text(
        '@echo off\r\nstart "" "%~dp0runtime\\pythonw.exe" -m file_governance.adapters.cli ui\r\n',
        encoding="utf-8-sig",
    )
    (PAYLOAD / "关闭 File Governance.cmd").write_text(
        '@echo off\r\nset "FG_INSTALL_DIR=%~dp0"\r\n'
        'powershell -NoProfile -WindowStyle Hidden -Command "Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq \'python.exe\' -or $_.Name -eq \'pythonw.exe\') -and $_.ExecutablePath -and $_.ExecutablePath.StartsWith($env:FG_INSTALL_DIR, [System.StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"\r\n',
        encoding="utf-8-sig",
    )
    (PAYLOAD / "file-governance.cmd").write_text(
        '@echo off\r\n"%~dp0runtime\\python.exe" -m file_governance.adapters.cli %*\r\n',
        encoding="utf-8-sig",
    )
    (PAYLOAD / "请先阅读.txt").write_text(
        "File Governance 已自带全部运行组件，不需要安装 Python。\n\n"
        "双击桌面或开始菜单中的 File Governance 即可使用。\n"
        "程序启动后会自动读取所有磁盘的信息。在首页复制连接配置、下载会话技能，\n"
        "即可让支持 MCP 的会话助手分析磁盘持续变满的原因。任何文件处理都需要你批准。\n\n"
        "退出：使用开始菜单中的“退出 File Governance”；只关闭浏览器不会停止监控。\n"
        "卸载：使用开始菜单中的“卸载 File Governance”，或 Windows 设置中的应用卸载入口。\n"
        "卸载只删除程序，不删除管理数据库、分类记录和规则。\n",
        encoding="utf-8-sig",
    )
    for source, target in [
        (ROOT / "docs" / "06-user-guide.md", PAYLOAD / "普通用户使用指南.md"),
        (ROOT / "docs" / "07-technical-reference.md", PAYLOAD / "进阶与技术参考.md"),
        (ROOT / "mcp-config.example.json", PAYLOAD / "mcp-config.example.json"),
        (ROOT / "LICENSE", PAYLOAD / "LICENSE"),
    ]:
        shutil.copy2(source, target)


def build_installer() -> Path:
    output = DIST / "installer"
    work = BUILD / "pyinstaller-work"
    spec = BUILD / "pyinstaller-spec"
    for path in (output, work, spec):
        shutil.rmtree(path, ignore_errors=True)
        path.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--onefile", "--windowed", "--name", "File-Governance-Setup",
        "--distpath", str(output), "--workpath", str(work), "--specpath", str(spec),
        "--add-data", f"{PAYLOAD};payload",
        str(ROOT / "packaging" / "windows" / "installer.py"),
    ]
    subprocess.run(command, cwd=ROOT, check=True)
    return output / "File-Governance-Setup.exe"


def main() -> None:
    build_payload()
    executable = build_installer()
    checksum = sha256(executable)
    (DIST / "File-Governance-Setup.exe.sha256.txt").write_text(f"{checksum}  {executable.name}\n", encoding="utf-8")
    manifest = {
        "name": executable.name, "version": VERSION, "platform": "windows-x64",
        "requires_python": False, "requires_administrator": False,
        "bytes": executable.stat().st_size, "sha256": checksum,
        "payload_python": "3.12.10", "payload_wheels": len(list((DIST / "offline-packages").glob("*.whl"))),
    }
    (DIST / "installer-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
