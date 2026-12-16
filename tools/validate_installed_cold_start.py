from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def request(url: str, token: str | None = None) -> tuple[int, bytes, dict[str, str]]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("用法：validate_installed_cold_start.py <独立安装目录> <独立数据目录>")
    install = Path(sys.argv[1]).resolve()
    data = Path(sys.argv[2]).resolve()
    install.relative_to(ROOT)
    data.relative_to(ROOT / ".validation")
    python = install / "runtime" / "python.exe"
    if not python.is_file():
        raise SystemExit("没有找到独立安装目录中的 Python。")
    data.mkdir(parents=True, exist_ok=True)

    version_result = subprocess.run(
        [str(python), "-m", "file_governance.adapters.cli", "--data-dir", str(data),
         "--format", "json", "version"],
        cwd=install, capture_output=True, text=True, encoding="utf-8", timeout=30, check=True,
    )
    version = json.loads(version_result.stdout)["data"]["version"]
    if version != "0.2.0":
        raise RuntimeError(f"安装版本不符：{version}")

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    if port == 8765:
        raise RuntimeError("验收端口与正式服务冲突。")
    token = "isolated-cold-start-validation"
    env = os.environ.copy()
    env.update({
        "FILE_GOVERNANCE_DATA_DIR": str(data),
        "FG_VALIDATION_TOKEN": token,
        "FG_VALIDATION_PORT": str(port),
        "PYTHONUTF8": "1",
    })
    command = (
        "import os,uvicorn; "
        "from file_governance.app import create_context; "
        "from file_governance.adapters.local_server import create_app; "
        "app=create_app(create_context(os.environ['FILE_GOVERNANCE_DATA_DIR']),"
        "access_token=os.environ['FG_VALIDATION_TOKEN']); "
        "uvicorn.run(app,host='127.0.0.1',port=int(os.environ['FG_VALIDATION_PORT']),"
        "log_level='warning',access_log=False)"
    )
    log_dir = ROOT / ".validation" / "agent-first-cold-start"
    log_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    report: dict = {}
    with (log_dir / "server.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [str(python), "-c", command], cwd=install, env=env,
            stdout=log, stderr=subprocess.STDOUT,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError(f"安装后的服务提前退出，退出码 {process.returncode}")
                try:
                    page_status, page, headers = request(base + "/")
                    if page_status == 200:
                        break
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                raise TimeoutError("安装后的页面未在限定时间内启动。")

            missing_status, _, _ = request(base + "/api/v1/workspace")
            workspace_status, workspace_raw, _ = request(base + "/api/v1/workspace", token)
            connection_status, connection_raw, _ = request(base + "/api/v1/connection-info", token)
            skill_status, skill_raw, _ = request(base + "/api/v1/connection/skill", token)
            service_status, service_raw, _ = request(base + "/api/v1/service-status", token)
            assert missing_status == 401
            assert workspace_status == connection_status == skill_status == service_status == 200
            assert b"text/html" not in page and b"<div id=\"root\"></div>" in page
            workspace = json.loads(workspace_raw)["data"]
            connection = json.loads(connection_raw)["data"]
            service = json.loads(service_raw)["data"]
            config_command = connection["config"]["mcpServers"]["file-governance"]["command"]
            assert Path(config_command) == python
            assert connection["version"] == "0.2.0"
            assert workspace["collection"]["automatic_volume_discovery"] is True
            assert workspace["collection"]["reads_file_content"] is False
            assert workspace["safety"]["agent_can_approve_file_operations"] is False
            with zipfile.ZipFile(io.BytesIO(skill_raw)) as archive:
                assert "file-governance/SKILL.md" in archive.namelist()
                assert "File Governance 会话诊断" in archive.read("file-governance/SKILL.md").decode("utf-8")
            report = {
                "schema_version": "1.0",
                "application_version": version,
                "result": "passed",
                "independent_install_directory": str(install),
                "isolated_data_directory": str(data),
                "bundled_python_used": True,
                "cold_start_seconds": round(time.monotonic() - started, 3),
                "page_http_status": page_status,
                "missing_credentials_http_status": missing_status,
                "workspace_http_status": workspace_status,
                "connection_info_http_status": connection_status,
                "skill_download_http_status": skill_status,
                "skill_zip_content_verified": True,
                "service_status_http_status": service_status,
                "database_schema_version": service["schema_version"],
                "database_quick_check": service["database_check"],
                "automatic_volume_discovery": workspace["collection"]["automatic_volume_discovery"],
                "reads_file_content": workspace["collection"]["reads_file_content"],
                "agent_can_approve_file_operations": workspace["safety"]["agent_can_approve_file_operations"],
                "production_service_touched": False,
            }
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            report["server_stopped"] = process.poll() is not None
    output = ROOT / "docs" / "evidence" / "agent-first-cold-start.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
