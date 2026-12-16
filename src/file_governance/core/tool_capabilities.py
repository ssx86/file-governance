from __future__ import annotations

import platform
from typing import Any

REGISTRY_VERSION = "tool-capabilities-1.0"

# 注册表只用于生成候选规划，不构成配置修改或清理授权。
TOOL_CAPABILITIES: dict[str, dict[str, Any]] = {
    "pnpm": {
        "adapter_version": "pnpm-store-planner-1.0",
        "supported_major_versions": {"8", "9", "10"},
        "cache_format": "content_addressable_store",
        "config_format": "package.json#packageManager + pnpm 配置（执行前复核）",
        "capability_basis": "pnpm 的内容寻址存储可由兼容项目共用；实际切换仍须本机复核版本、配置和工具状态。",
        "operating_systems": {"windows", "linux", "darwin"},
        "filesystems": {"ntfs", "apfs", "ext4", "xfs"},
        "concurrency": "tool_managed_requires_no_live_process_during_switch",
        "cache_key_scope": ["lockfile", "operating_system", "cpu_architecture", "runtime_environment"],
        "same_user_required": True,
        "same_volume_required_for_default_links": True,
    },
}


def compatibility_for(tool: str, version: str | None, *, filesystem: str, coverage_ratio: float) -> dict[str, Any]:
    capability = TOOL_CAPABILITIES.get(tool)
    if not capability:
        return {"status": "uncertain", "reasons": ["这个工具还没有经过验证的共享缓存适配器。"]}
    reasons: list[str] = []
    major = version.split(".", 1)[0] if version else None
    if not major:
        reasons.append("尚未确认工具版本。")
    elif major not in capability["supported_major_versions"]:
        reasons.append(f"当前适配器尚未验证这个工具版本：{version}。")
    system = platform.system().lower()
    if system not in capability["operating_systems"]:
        reasons.append("当前操作系统尚未通过这个共享缓存适配器的验证。")
    if filesystem.lower() not in capability["filesystems"]:
        reasons.append("当前文件系统尚未通过共享缓存与链接语义验证。")
    if coverage_ratio < 1:
        reasons.append("项目扫描不完整，无法确认所有缓存和配置。")
    return {
        "status": "review_only" if not reasons else "uncertain",
        "reasons": reasons,
        "tool": tool,
        "version": version,
        "major_version": major,
        "operating_system": system,
        "cpu_architecture": platform.machine(),
        "filesystem": filesystem.lower(),
        "adapter_version": capability["adapter_version"],
        "registry_version": REGISTRY_VERSION,
        "capability_basis": capability["capability_basis"],
        "remaining_runtime_checks": [
            "所有项目属于同一用户，目标目录权限没有被放宽",
            "目标与项目位于适合的同一磁盘，并重新核验目标身份",
            "切换时没有运行中的包管理器或构建任务",
            "缓存键能够覆盖锁文件、系统、架构和运行环境差异",
            "环境变量、用户级和项目级配置优先级已复核",
        ],
    }
