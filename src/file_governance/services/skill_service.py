from __future__ import annotations

import shutil
from pathlib import Path

from file_governance.errors import AppError, ErrorCode


class SkillService:
    """提供同一份标准 Skill 的本机安装与 MCP 资源读取。"""

    def __init__(self):
        self.root = Path(__file__).resolve().parents[1] / "bundled_skill" / "file-governance"
        if not (self.root / "SKILL.md").is_file():
            raise RuntimeError("随附会话技能未正确安装。")

    def read(self, relative_path: str = "SKILL.md") -> str:
        candidate = (self.root / relative_path).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise AppError(ErrorCode.INVALID_ARGUMENT, "技能文件路径不正确。", exit_code=2) from exc
        if candidate.suffix not in {".md", ".json"} or not candidate.is_file():
            raise AppError(ErrorCode.NOT_FOUND, "没有找到这个技能文件。", exit_code=3)
        return candidate.read_text(encoding="utf-8")

    def install(self, target_directory: str | Path) -> dict:
        target = Path(target_directory).expanduser().resolve()
        if target.name != "file-governance":
            target = target / "file-governance"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise AppError(ErrorCode.CONFLICT, "目标位置已有 file-governance，请先备份或选择新位置。", exit_code=5)
        shutil.copytree(self.root, target)
        return {
            "installed": True, "path": str(target), "entry": str(target / "SKILL.md"),
            "message": "会话技能已安装。新会话中让它阅读 SKILL.md，或按客户端的技能目录规则加载。",
        }

    def manifest(self) -> dict:
        files = sorted(path.relative_to(self.root).as_posix() for path in self.root.rglob("*") if path.is_file())
        return {"name": "file-governance", "entry": "SKILL.md", "files": files,
                "resources": ["skill://file-governance/SKILL.md"]}
