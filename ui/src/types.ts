export type ApiEnvelope<T> = {
  data: T | null
  error: { code: string; message: string; details?: Record<string, unknown> } | null
  meta: { page?: { next_cursor?: string | null; total?: number | null }; warnings: string[] }
}

export type Risk = {
  level: 'normal' | 'notice' | 'elevated' | 'critical' | 'unknown'
  reasons: Array<Record<string, unknown>>
  trend?: { status: string; message?: string; days_to_threshold?: number | null; slope_bytes_per_day?: number | null }
}

export type Volume = {
  name?: string | null
  mountpoint: string
  device: string
  filesystem: string
  total_bytes: number | null
  used_bytes: number | null
  free_bytes: number | null
  used_ratio: number | null
  risk: Risk
}

export type Scan = {
  id: string
  root_id: string
  status: string
  started_at: string
  completed_at?: string | null
  file_count: number
  directory_count: number
  logical_bytes: number
  unique_bytes?: number | null
  error_count: number
  coverage_ratio: number
  error_summary?: string | null
}

export type Root = {
  id: string
  path: string
  logical_name: string
  enabled: boolean
  latest_scan?: Scan | null
  active_scan?: Scan | null
  top_directories?: Array<{ relative_path: string; total_bytes: number; file_count: number }>
}

export type Overview = {
  volumes: Volume[]
  roots: Root[]
  active_jobs: number
  pending_questions: number
  active_recommendations: number
  top_recommendations?: Recommendation[]
  data_quality: string
}

export type Directory = {
  scan_id: string
  root_id: string
  relative_path: string
  parent_path: string | null
  direct_bytes: number
  total_bytes: number
  direct_file_count: number
  file_count: number
  directory_count: number
  error_count: number
  coverage_ratio: number
  type_distribution: Record<string, { bytes: number; files: number }>
}

export type FileItem = {
  relative_path: string
  parent_path: string
  name: string
  extension?: string | null
  kind: string
  size_bytes: number
  mtime_ns?: number | null
}

export type Profile = {
  id: string
  root_id: string
  relative_path: string
  purpose?: string | null
  origin?: string | null
  importance: string
  sensitivity: string
  retention_policy: string
  allowed_actions: string[]
  forbidden_actions: string[]
  status: string
  profile_version: number
  updated_at: string
}

export type Question = {
  id: string
  root_id: string
  relative_path: string
  question: string
  options: string[]
  status: string
  source: string
  created_at: string
}

export type Rule = {
  id: string
  logical_name: string
  rule_type: string
  condition: Record<string, unknown>
  action: Record<string, unknown>
  retention_policy?: string | null
  source: string
  enabled: boolean
  version: number
}

export type Recommendation = {
  id: string
  root_id?: string | null
  relative_path?: string | null
  title: string
  explanation: string
  estimated_bytes: number
  risk: string
  recoverability: 'recoverable' | 'depends_on_action' | 'not_recoverable' | string
  source: string
  status: string
  generated_at: string
}

export type Job = {
  id: string
  job_type: string
  status: string
  progress: number
  processed_items: number
  total_items: number
  created_at: string
  completed_at?: string | null
  result: Record<string, unknown>
  error_summary?: string | null
}

export type DuplicateCandidate = {
  size_bytes: number
  path_count: number
  paths: string[]
  message: string
}

export type DuplicateGroups = {
  duplicate_groups: Array<{
    sha256: string
    potential_bytes: number
    copies: Array<{ path: string; size_bytes: number; hardlink_paths: string[] }>
  }>
  hardlink_groups: Array<{ paths: string[]; message: string }>
}

export type Capabilities = {
  scan: boolean
  folder_classification: boolean
  duplicate_verification: boolean
  cleanup: boolean
  move: boolean
  recovery: boolean
  quarantine: boolean
  cross_volume_move: boolean
  message: string
}

export type ProjectEvidence = {
  evidence_type: string
  source_path: string
  status: 'metadata_only' | 'parsed' | 'parse_failed' | 'not_read' | 'changed'
  details: Record<string, unknown>
}

export type Project = {
  id: string
  relative_path: string
  display_name: string
  ecosystems: string[]
  package_managers: Record<string, string | null>
  status: 'confirmed' | 'possible' | 'uncertain'
  coverage_ratio: number
  evidence: ProjectEvidence[]
  uncertainties: string[]
}

export type CacheFinding = {
  id: string
  project_id: string | null
  relative_path: string
  observed_bytes: number
  purpose: string
  ownership: string
  rebuildability: string
  sharing_eligibility: { status: string; reasons: string[] }
  cleanup_eligibility: { status: string; reasons: string[] }
  uncertainties: string[]
}

export type ProjectCause = {
  project_id: string
  categories: Record<string, number>
  growth_bytes: number | null
  summary: string
  coverage_ratio: number
}

export type GovernancePlan = {
  id: string
  plan_type: 'cache_review' | 'shared_download_cache'
  title: string
  status: 'ready_for_user_review' | 'needs_information' | 'not_supported'
  summary: string
  affected_project_ids: string[]
  related_cache_ids: string[]
  observed_cache_bytes: number
  current_reclaimable_bytes: number
  requires_later_cleanup_bytes: number | null
  future_avoidance_bytes: number | null
  target_layout: string | null
  prerequisites: string[]
  steps: string[]
  validation: string[]
  rollback: string[]
  open_questions: string[]
}

export type PlanningReport = {
  id: string
  root_id: string
  scan_id: string
  created_at: string
  project_config_read: boolean
  coverage_ratio: number
  projects: Project[]
  caches: CacheFinding[]
  causes: ProjectCause[]
  plans: GovernancePlan[]
  warnings: string[]
}

export type PlanningExport = {
  payload: { format_version: string; exported_at: string; report: PlanningReport; authorization_included: boolean }
  sha256: string
  canonicalization: string
}


export type CleanupItem = {
  id: string
  relative_path: string
  action: 'move' | 'quarantine' | 'recycle' | 'delete_permanently'
  destination_root_id?: string | null
  destination_path?: string | null
  size_bytes: number
  risk: string
  recovery_type: string
}

export type DryRunReport = {
  id: string
  status: 'ready' | 'blocked'
  files_changed: boolean
  message: string
  items: Array<{ plan_item_id: string; relative_path: string; code: string; message: string }>
  summary: { total: number; ready: number; blocked: number }
}

export type CleanupPlan = {
  id: string
  root_id: string
  status: string
  created_at: string
  expires_at: string
  risk: string
  items: CleanupItem[]
  logical_selected_bytes: number
  estimated_bytes: number
  estimate_complete: boolean
  space_explanation: string
  plan_hash: string
  latest_dry_run?: DryRunReport | null
}

export type AuthorizationRequest = {
  id: string
  request_type?: 'plan' | 'rule'
  requester: string
  reason: string
  status: string
  effective_status: string
  created_at: string
  expires_at: string
  display_valid: boolean
  display_hash: string
  display: {
    title: string
    root_name: string
    item_count: number
    total_bytes: number
    estimated_release_bytes: number
    files?: string[]
    rule_name?: string
    actions?: string[]
    uses?: number
    per_job_item_limit?: number
    per_job_byte_limit?: number
    lifetime_item_limit?: number
    lifetime_byte_limit?: number
    permanent_delete: boolean
    consequence: string
  }
}

export type ApprovalChallenge = {
  challenge_id: string
  request_id: string
  display_hash: string
  expires_at: string
  display: AuthorizationRequest['display']
}

export type PlanGrant = {
  id: string
  grant_type?: 'plan' | 'rule'
  actions: Array<'move' | 'quarantine' | 'recycle' | 'delete_permanently'>
  request_id: string
  plan_id: string
  logical_name: string
  max_items: number
  max_bytes: number
  remaining_uses: number
  status: string
  effective_status: string
  approved_at: string
  expires_at: string
  version: number
  rule_id?: string
  rule_version?: number
  per_job_item_limit?: number
  per_job_byte_limit?: number
  lifetime_item_limit?: number
  lifetime_byte_limit?: number
  used_items?: number
  used_bytes?: number
}


export type ExecutionJob = {
  id: string
  job_type: string
  plan_id: string
  grant_id?: string | null
  created_at: string
  started_at?: string | null
  completed_at?: string | null
  status: string
  progress: number
  processed_items: number
  total_items: number
  cancel_requested: boolean
  result: { message?: string; completed?: number; files_changed?: boolean }
  error_summary?: string | null
  actions: Array<{
    id: string
    plan_item_id: string
    action: string
    state: string
    source_path: string
    destination_path?: string | null
    error_message?: string | null
  }>
}

export type RecoveryRecord = {
  id: string
  file_action_id: string
  job_id: string
  action: string
  original_path: string
  current_path: string
  status: string
  capability: string
  created_at: string
  recovered_at?: string | null
}

export type QuarantineRoot = {
  id: string
  path: string
  logical_name: string
  enabled: boolean
  capabilities: {
    scan_root_id?: string
    safe_same_volume_quarantine?: boolean
    automatic_recovery_supported?: boolean
    message?: string
    last_tested_at?: string
  }
}

export type CollectionState = {
  root_id: string
  path: string
  enabled: boolean
  baseline_status: string
  observation_mode: string
  observer_status: string
  last_event_at?: string | null
  last_full_calibration_at?: string | null
  gap_count: number
  quality: string
  limitations: string[]
}

export type GrowthDriver = {
  path: string
  byte_change: number
  contribution_ratio?: number | null
  related_project?: { project_root_relative_path: string; marker_file_names: string[] } | null
}

export type WorkspaceBrief = {
  generated_at: string
  volumes: Volume[]
  collection: {
    automatic_volume_discovery: boolean
    reads_file_content: boolean
    states: CollectionState[]
    recorded_change_events: number
  }
  growth: Array<{
    root_id: string
    path: string
    net_change_bytes: number
    comparable: boolean
    top_drivers: GrowthDriver[]
  }>
  saved_analysis: Array<{ id: string; title: string; note_type: string }>
  active_recommendations: Array<Recommendation>
  pending_authorization_requests: number
  data_quality: { level: string; message: string }
  next_steps: string[]
  safety: { agent_can_approve_file_operations: boolean }
}

export type ConnectionInfo = {
  version: string
  config_text: string
  skill: { name: string; entry: string; files: string[] }
  starter_prompt: string
  privacy: string
}
