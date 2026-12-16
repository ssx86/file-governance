from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def content(result) -> dict:
    if result.structuredContent:
        return result.structuredContent
    return json.loads(result.content[0].text)


async def main() -> None:
    install = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "File-Governance-App"
    python = install / "runtime" / "python.exe"
    if not python.is_file():
        raise SystemExit("没有找到独立安装目录中的运行环境。")
    data_dir = (Path(sys.argv[2]).resolve() if len(sys.argv) > 2
                else Path(__file__).resolve().parents[1] / ".validation" / "installed-verification-data")
    data_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["FILE_GOVERNANCE_DATA_DIR"] = str(data_dir)
    parameters = StdioServerParameters(
        command=str(python),
        args=["-m", "file_governance.adapters.cli", "--data-dir", str(data_dir), "mcp", "serve"],
        cwd=str(install), env=env,
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            initialized = await session.initialize()
            tools = await session.list_tools()
            capabilities = content(await session.call_tool("capabilities", {}))
            workspace = content(await session.call_tool("workspace_brief", {}))["data"]
            skill = await session.read_resource("skill://file-governance/SKILL.md")
            volumes = workspace["volumes"]
            report = {
                "connected": True,
                "server": initialized.serverInfo.name,
                "protocol_version": initialized.protocolVersion,
                "tool_count": len(tools.tools),
                "default_mode": capabilities["data"]["default_mode"],
                "skill_available": "File Governance 会话诊断" in skill.contents[0].text,
                "automatic_volume_discovery": workspace["collection"]["automatic_volume_discovery"],
                "volumes": [
                    {
                        "mountpoint": item["mountpoint"],
                        "free_bytes": item["free_bytes"],
                        "risk_level": item["risk"]["level"],
                    }
                    for item in volumes
                ],
            }
            print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
