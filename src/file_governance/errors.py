from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    NOT_FOUND = "NOT_FOUND"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    CONFLICT = "CONFLICT"
    PARTIAL_FAILURE = "PARTIAL_FAILURE"
    INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
    DB_DOWNGRADE_UNSUPPORTED = "DB_DOWNGRADE_UNSUPPORTED"
    DB_VERSION_CHANGED = "DB_VERSION_CHANGED"
    SAFE_IO_UNSUPPORTED = "SAFE_IO_UNSUPPORTED"
    SOURCE_CHANGED = "SOURCE_CHANGED"
    PATH_ESCAPE = "PATH_ESCAPE"
    ROOT_CHANGED = "ROOT_CHANGED"
    GRANT_REQUIRED = "GRANT_REQUIRED"
    GRANT_EXPIRED = "GRANT_EXPIRED"
    GRANT_REVOKED = "GRANT_REVOKED"
    CHALLENGE_INVALID = "CHALLENGE_INVALID"
    JOB_ACTIVE = "JOB_ACTIVE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class AppError(Exception):
    def __init__(self, code: ErrorCode | str, message: str, *, details: dict[str, Any] | None = None,
                 retryable: bool = False, exit_code: int = 8):
        super().__init__(message)
        self.code = str(code)
        self.message = message
        self.details = details or {}
        self.retryable = retryable
        self.exit_code = exit_code


def require(condition: bool, code: ErrorCode | str, message: str, **details: Any) -> None:
    if not condition:
        raise AppError(code, message, details=details)
