import type { AppBackupSelection } from './marketplace'
import type { VpsServerRecord } from './vps'

export interface OperationStep {
  label: string
  status: string
  detail?: string
}

export interface OperationRecord {
  id: number
  server_id?: number
  source?: string
  title: string
  task_type?: string
  status: string
  risk_level: string
  plan?: OperationStep[]
  steps?: OperationStep[]
  confirmations?: OperationConfirmation[]
  result?: Record<string, unknown>
  created_at?: string
  updated_at?: string
}

export type TargetScopeType = 'server' | 'manual' | 'all-online' | 'group' | 'tags'

export interface TargetScope {
  type: TargetScopeType
  server_id?: number | null
  server_ids?: number[]
  group_id?: number | null
  tags?: string | null
}

export interface ServerCapability {
  id?: number
  server_id: number
  key: 'ssh' | 'sudo' | 'systemd' | 'files' | 'metrics' | 'docker' | 'network_service'
  status: string
  version?: string | null
  detail?: Record<string, unknown>
  last_checked_at?: string | null
}

export interface TargetContext {
  scope: TargetScope
  mode: 'single' | 'multi'
  servers: VpsServerRecord[]
  capabilities: Record<string, ServerCapability[]>
  required_capability?: string | null
  missing_capabilities: VpsServerRecord[]
  available: boolean
}

export interface HostKeyProbe {
  fingerprint: string
  previous_fingerprint: string
  changed: boolean
}

export interface CredentialStatus {
  configured: boolean
  status: string
  fingerprint?: string | null
  host_key_fingerprint?: string | null
  host_key_status: string
  updated_at?: string | null
}

export interface ServerPublicKey {
  username: string
  public_key: string
  fingerprint: string
}

export interface OpsBatchTarget {
  id: number
  batch_id: number
  server_id: number
  status: string
  started_at?: string | null
  finished_at?: string | null
  duration_ms?: number | null
  stdout_summary?: string | null
  stderr_summary?: string | null
  exit_code?: number | null
  result: Record<string, unknown>
}

export interface OpsBatch {
  id: number
  title: string
  target_scope: TargetScope
  operation_type: string
  status: string
  risk_level: string
  plan: OperationStep[]
  confirmation: Record<string, unknown>
  concurrency: number
  created_by?: string | null
  created_at: string
  updated_at: string
  targets: OpsBatchTarget[]
  summary: Record<string, number>
}

export interface OperationConfirmation {
  title: string
  message: string
  status: string
  action: Record<string, unknown>
}

export interface BackupRecord {
  id: number
  target_type: string
  target_id?: string | null
  name: string
  path: string
  size: number
  status: string
  record_status?: string
  status_label?: string
  file_exists?: boolean
  restorable?: boolean
  can_download?: boolean
  can_preview?: boolean
  next_step?: string
  created_at: string
}

export interface BackupSchedule {
  id: number
  name: string
  target_type: string
  target_id?: string | null
  resource_selection?: { resources: AppBackupSelection['resources'] } | null
  interval_minutes: number
  status: string
  last_run_at?: string | null
  next_run_at: string
  last_result: Record<string, unknown>
  created_at: string
}

export interface SubscriptionRecord {
  id: number
  name: string
  url: string
  status: string
  node_count: number
  check_result: Record<string, any>
  last_checked_at?: string | null
  created_at: string
  updated_at: string
}
