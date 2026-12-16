from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from file_governance.data.db import Database
from file_governance.models.common import new_id, utc_now


class ToolInventoryService:
    """只读探测常用开发工具；不读取凭据，不执行清理，不使用命令解释器。"""

    TOOL_NAMES = ("pnpm", "npm", "uv", "pip", "docker")

    def __init__(self, db: Database, *, timeout_seconds: int = 8,
                 runner: Callable = subprocess.run):
        self.db = db
        self.timeout_seconds = timeout_seconds
        self.runner = runner

    def refresh(self) -> list[dict]:
        results = []
        for name in self.TOOL_NAMES:
            try:
                observation = self._probe(name)
            except Exception:
                observation = {
                    "tool_name": name, "status": "unavailable", "version": None,
                    "cache_path": None, "facts": {}, "error_message": "无法完成只读探测。",
                }
            results.append(self._save(observation))
        return results

    def list(self) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute(
                """SELECT t.* FROM tool_observations AS t
                   JOIN (SELECT tool_name,MAX(observed_at) AS latest FROM tool_observations GROUP BY tool_name) AS latest
                   ON latest.tool_name=t.tool_name AND latest.latest=t.observed_at
                   ORDER BY t.tool_name"""
            ).fetchall()
        return [self._dict(row) for row in rows]

    def _probe(self, name: str) -> dict:
        executable = shutil.which(name)
        base = {"tool_name": name, "cache_path": None, "facts": {}, "error_message": None}
        if not executable:
            return {**base, "status": "not_installed", "version": None,
                    "error_message": "没有在这台电脑上找到这个工具。"}
        version_result = self._run([executable, "--version"])
        if version_result.returncode != 0:
            return {**base, "status": "unavailable", "version": None,
                    "error_message": "工具已安装，但无法读取版本。"}
        version = self._version(version_result.stdout)
        if name == "docker":
            return self._probe_docker(executable, base, version)
        commands = {
            "pnpm": ["store", "path"], "npm": ["config", "get", "cache"],
            "uv": ["cache", "dir"], "pip": ["cache", "dir"],
        }
        cache_result = self._run([executable, *commands[name]])
        cache_path = self._safe_cache_path(cache_result.stdout) if cache_result.returncode == 0 else None
        status = "available" if cache_path else "partial"
        return {
            **base, "status": status, "version": version, "cache_path": cache_path,
            "facts": {
                "cache_location_verified": bool(cache_path),
                "native_management": {
                    "pnpm": "pnpm store prune", "npm": "npm cache",
                    "uv": "uv cache clean / uv cache prune", "pip": "pip cache",
                }[name],
                "configuration_change_performed": False,
            },
            "error_message": None if cache_path else "已读取版本，但无法确认缓存位置。",
        }

    def _probe_docker(self, executable: str, base: dict, version: str | None) -> dict:
        result = self._run([executable, "system", "df", "--format", "{{json .}}"])
        categories = []
        if result.returncode == 0:
            for line in result.stdout.splitlines()[:100]:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                categories.append({
                    key: item.get(key) for key in ("Type", "TotalCount", "Active", "Size", "Reclaimable")
                    if key in item
                })
        return {
            **base, "status": "available" if result.returncode == 0 else "partial",
            "version": version,
            "facts": {
                "categories": categories,
                "native_management": "docker system df / 按类别审慎使用 prune",
                "virtual_disks_require_dedicated_workflow": True,
                "configuration_change_performed": False,
            },
            "error_message": None if result.returncode == 0 else "已读取版本，但 Docker 服务当前不可用。",
        }

    def _run(self, arguments: list[str]):
        return self.runner(
            arguments, shell=False, capture_output=True, text=True,
            timeout=self.timeout_seconds, check=False,
        )

    @staticmethod
    def _version(output: str) -> str | None:
        match = re.search(r"\d+(?:\.\d+){0,3}(?:[-+][0-9A-Za-z.-]+)?", output[:1000])
        return match.group(0) if match else None

    @staticmethod
    def _safe_cache_path(output: str) -> str | None:
        value = output.strip().splitlines()[0].strip() if output.strip() else ""
        if not value or len(value) > 4096 or any(ord(char) < 32 for char in value):
            return None
        try:
            return str(Path(value).expanduser().resolve())
        except (OSError, RuntimeError, ValueError):
            return None

    def _save(self, observation: dict) -> dict:
        item = {
            "id": new_id("tool"), "tool_name": observation["tool_name"],
            "status": observation["status"], "version": observation.get("version"),
            "cache_path": observation.get("cache_path"),
            "facts": observation.get("facts") or {},
            "error_message": observation.get("error_message"), "observed_at": utc_now(),
        }
        with self.db.write() as conn:
            conn.execute(
                """INSERT INTO tool_observations
                   (id,tool_name,status,version,cache_path,facts_json,error_message,observed_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (item["id"], item["tool_name"], item["status"], item["version"], item["cache_path"],
                 json.dumps(item["facts"], ensure_ascii=False), item["error_message"], item["observed_at"]),
            )
        return item

    @staticmethod
    def _dict(row) -> dict:
        item = dict(row)
        item["facts"] = json.loads(item.pop("facts_json"))
        return item
