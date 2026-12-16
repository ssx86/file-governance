from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from file_governance.config import AppConfig
from file_governance.data.db import Database
from file_governance.services.agent_workspace_service import AgentWorkspaceService
from file_governance.services.analysis_service import AnalysisService
from file_governance.services.cleanup_service import CleanupService
from file_governance.services.collection_service import CollectionService
from file_governance.services.duplicate_service import DuplicateService
from file_governance.services.execution_service import ExecutionService
from file_governance.services.grant_service import GrantService
from file_governance.services.governance_service import GovernanceService
from file_governance.services.job_service import JobService
from file_governance.services.planning_service import PlanningService
from file_governance.services.quarantine_service import QuarantineService
from file_governance.services.recovery_service import RecoveryService
from file_governance.services.scan_service import ScanService
from file_governance.services.skill_service import SkillService
from file_governance.services.tool_inventory_service import ToolInventoryService


@dataclass
class AppContext:
    config: AppConfig
    db: Database
    scans: ScanService
    analysis: AnalysisService
    governance: GovernanceService
    duplicates: DuplicateService
    jobs: JobService
    planning: PlanningService
    cleanup: CleanupService
    grants: GrantService
    execution: ExecutionService
    quarantine: QuarantineService
    recovery: RecoveryService
    collection: CollectionService
    tools: ToolInventoryService
    workspace: AgentWorkspaceService = field(init=False)
    skills: SkillService = field(init=False)


def create_context(data_dir: str | Path | None = None) -> AppContext:
    config = AppConfig.resolve(data_dir)
    db = Database(config)
    db.initialize()
    analysis = AnalysisService(db)
    scans = ScanService(db)
    ctx = AppContext(
        config=config,
        db=db,
        scans=scans,
        analysis=analysis,
        governance=GovernanceService(db),
        duplicates=DuplicateService(db),
        jobs=JobService(db),
        planning=PlanningService(db),
        cleanup=CleanupService(db),
        grants=GrantService(db),
        execution=ExecutionService(db),
        quarantine=QuarantineService(db),
        recovery=RecoveryService(db),
        collection=CollectionService(db, scans),
        tools=ToolInventoryService(db),
    )
    ctx.workspace = AgentWorkspaceService(ctx)
    ctx.skills = SkillService()
    return ctx
