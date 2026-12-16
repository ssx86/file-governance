from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ProjectEvidence(BaseModel):
    evidence_type: str
    source_path: str
    parser_version: str
    status: Literal["metadata_only", "parsed", "parse_failed", "not_read", "changed"]
    details: dict[str, Any] = Field(default_factory=dict)


class ProjectIdentity(BaseModel):
    id: str
    relative_path: str
    display_name: str
    ecosystems: list[str]
    package_managers: dict[str, str | None] = Field(default_factory=dict)
    status: Literal["confirmed", "possible", "uncertain"]
    coverage_ratio: float
    evidence: list[ProjectEvidence]
    uncertainties: list[str] = Field(default_factory=list)


class ProjectMembership(BaseModel):
    relative_path: str
    project_id: str | None
    relationship: Literal["project_root", "member", "workspace_member", "outside", "uncertain"]
    reason: str


class Eligibility(BaseModel):
    status: Literal["supported", "unsupported", "uncertain", "review_only"]
    reasons: list[str] = Field(default_factory=list)


class CacheFinding(BaseModel):
    id: str
    project_id: str | None
    relative_path: str
    observed_bytes: int
    purpose: Literal["source", "dependency", "build_output", "download_cache", "logs", "tool_cache", "unknown"]
    ownership: Literal["project_private", "already_shared", "sharing_candidate", "unknown"]
    rebuildability: Literal["confirmed", "expensive", "not_rebuildable", "unknown"]
    sharing_eligibility: Eligibility
    cleanup_eligibility: Eligibility
    evidence: list[ProjectEvidence]
    uncertainties: list[str] = Field(default_factory=list)


class ProjectCause(BaseModel):
    project_id: str
    categories: dict[str, int]
    growth_bytes: int | None = None
    summary: str
    coverage_ratio: float


class GovernancePlan(BaseModel):
    id: str
    plan_type: Literal["cache_review", "shared_download_cache"]
    title: str
    status: Literal["ready_for_user_review", "needs_information", "not_supported"]
    summary: str
    affected_project_ids: list[str]
    related_cache_ids: list[str]
    observed_cache_bytes: int
    current_reclaimable_bytes: int = 0
    requires_later_cleanup_bytes: int | None = None
    future_avoidance_bytes: int | None = None
    target_layout: str | None = None
    prerequisites: list[str]
    steps: list[str]
    validation: list[str]
    rollback: list[str]
    open_questions: list[str] = Field(default_factory=list)
    compatibility: dict[str, Any] = Field(default_factory=dict)


class PlanningReport(BaseModel):
    analysis_version: str
    id: str
    root_id: str
    scan_id: str
    created_at: str
    project_config_read: bool
    coverage_ratio: float
    projects: list[ProjectIdentity]
    memberships: list[ProjectMembership]
    caches: list[CacheFinding]
    causes: list[ProjectCause]
    plans: list[GovernancePlan]
    warnings: list[str] = Field(default_factory=list)
    registry_version: str
