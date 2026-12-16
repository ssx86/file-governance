from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Generic, TypeVar
from uuid import uuid4

from pydantic import BaseModel, Field

from file_governance.version import SCHEMA_VERSION

T = TypeVar("T")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


class Page(BaseModel):
    cursor: str | None = None
    next_cursor: str | None = None
    limit: int = Field(default=100, ge=1, le=200)
    total: int | None = None


class Meta(BaseModel):
    request_id: str = Field(default_factory=lambda: new_id("req"))
    generated_at: str = Field(default_factory=utc_now)
    page: Page | None = None
    warnings: list[str] = Field(default_factory=list)


class ErrorBody(BaseModel):
    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class Envelope(BaseModel, Generic[T]):
    schema_version: str = SCHEMA_VERSION
    data: T | None = None
    meta: Meta = Field(default_factory=Meta)
    error: ErrorBody | None = None


def ok(data: T, *, page: Page | None = None, warnings: list[str] | None = None) -> dict[str, Any]:
    return Envelope[T](data=data, meta=Meta(page=page, warnings=warnings or [])).model_dump(mode="json")


def failure(code: str, message: str, *, details: dict[str, Any] | None = None,
            retryable: bool = False) -> dict[str, Any]:
    return Envelope[None](data=None, error=ErrorBody(
        code=code, message=message, details=details or {}, retryable=retryable
    )).model_dump(mode="json")
