from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from pathlib import Path

from file_governance.errors import AppError, ErrorCode


def is_reparse_point(path: str | Path) -> bool:
    """识别 Windows 目录联接等重解析点，其他平台始终返回 False。"""
    if os.name != "nt":
        return False
    attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    return bool(attributes & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


def normalize_root(path: str | Path) -> Path:
    candidate = Path(path).expanduser()
    if not candidate.exists() or not candidate.is_dir():
        raise AppError(ErrorCode.INVALID_ARGUMENT, "选择的位置不存在或不是文件夹。", exit_code=2)
    # 必须在 resolve 之前检查；解析后再检查会丢失“用户选择的是链接”这一事实。
    if candidate.is_symlink() or is_reparse_point(candidate):
        raise AppError(ErrorCode.PATH_ESCAPE, "扫描位置不能是链接或目录联接，请选择实际文件夹。", exit_code=2)
    resolved = candidate.resolve(strict=True)
    if resolved.is_symlink():
        raise AppError(ErrorCode.PATH_ESCAPE, "扫描位置不能是链接，请选择实际文件夹。", exit_code=2)
    return resolved


def to_relative(path: Path, root: Path) -> str:
    relative = path.relative_to(root)
    return "." if not relative.parts else relative.as_posix()


def path_depth(relative: str) -> int:
    return 0 if relative == "." else len(Path(relative).parts)


def parent_relative(relative: str) -> str | None:
    if relative == ".":
        return None
    parent = Path(relative).parent.as_posix()
    return "." if parent in ("", ".") else parent


def file_identity(stat: os.stat_result) -> str | None:
    # 某些 Windows DirEntry/文件系统不提供有效 inode；未知身份绝不能被当作同一文件。
    if stat.st_ino == 0:
        return None
    return f"{stat.st_dev}:{stat.st_ino}"


def config_hash(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def encode_cursor(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> dict:
    if not cursor:
        return {}
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError("cursor is not an object")
        return result
    except Exception as exc:
        raise AppError(ErrorCode.INVALID_ARGUMENT, "分页位置无效，请重新查询。", exit_code=2) from exc


def glob_regex(expression: str) -> re.Pattern[str]:
    """固定 / 分隔、* 不跨段、** 跨段、? 单字符的匹配规则。"""
    expression = expression.replace("\\", "/").strip("/")
    pattern = []
    index = 0
    while index < len(expression):
        if expression.startswith("**/", index):
            pattern.append("(?:.*/)?")
            index += 3
        elif expression.startswith("**", index):
            pattern.append(".*")
            index += 2
        elif expression[index] == "*":
            pattern.append("[^/]*")
            index += 1
        elif expression[index] == "?":
            pattern.append("[^/]")
            index += 1
        else:
            pattern.append(re.escape(expression[index]))
            index += 1
    flags = re.IGNORECASE if os.name == "nt" else 0
    return re.compile("^" + "".join(pattern) + "$", flags)


def is_excluded(relative: str, rules: list[tuple[str, str]]) -> tuple[str, str] | None:
    matches = []
    for rule_id, expression in rules:
        if glob_regex(expression).match(relative):
            matches.append((len(expression), rule_id, expression))
    if not matches:
        return None
    _, rule_id, expression = max(matches)
    return rule_id, expression
