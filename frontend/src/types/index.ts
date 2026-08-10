export interface User {
  id: number
  email: string
  display_name: string
  role: string
  is_active: boolean
}

export interface MetricMap {
  [key: string]: number | string | null | undefined
}

export interface DockerPort {
  container: string
  host_ip?: string | null
  host_port?: number | null
}

export interface DockerContainer {
  id: string
  short_id: string
  name: string
  image: string
  status: string
  state: string
  health?: string | null
  ports: DockerPort[]
  mounts: Array<Record<string, unknown>>
  labels: Record<string, string>
  compose_project?: string | null
  compose_service?: string | null
  stats: {
    cpu_percent?: number | null
    memory_usage?: number | null
    memory_limit?: number | null
    memory_percent?: number | null
  }
}

export interface AppTemplate {
  key: string
  name: string
  category: string
  description: string
  image: string
  version: string
  default_port: number
  container_port: number
  risk_level: string
  capabilities: string[]
  volumes: string[]
  environment?: Record<string, string>
  environment_fields?: Array<{ key: string; label: string; type?: 'text' | 'password'; required?: boolean }>
  custom?: boolean
  install_enabled?: boolean
}

export interface AppInstance {
  id: number
  app_key: string
  name: string
  version: string
  compose_project: string
  install_path: string
  status: string
  url?: string | null
  container_name?: string | null
  host_port?: number | null
  config: Record<string, unknown>
  container?: DockerContainer | null
  created_at: string
  updated_at: string
}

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
  confirmations?: ChatOpsConfirmation[]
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

export interface CredentialStatus {
  configured: boolean
  status: string
  fingerprint?: string | null
  host_key_fingerprint?: string | null
  host_key_status: string
  updated_at?: string | null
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

export interface ChatOpsConfirmation {
  title: string
  message: string
  status: string
  action: Record<string, unknown>
}

export interface ChatOpsResponse {
  answer: string
  confirmations?: ChatOpsConfirmation[]
  operation?: {
    status: string
    risk_level: string
    steps: OperationStep[]
  }
  abnormal_containers?: DockerContainer[]
  high_memory_containers?: DockerContainer[]
  monitoring?: Record<string, unknown>
  result?: Record<string, unknown>
  batch?: OpsBatch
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
  interval_minutes: number
  status: string
  last_run_at?: string | null
  next_run_at: string
  last_result: Record<string, unknown>
  created_at: string
}

export interface ComposeLogContainer {
  id: string
  short_id?: string
  name: string
  service?: string | null
  status?: string | null
  health?: string | null
}

export interface ComposeLogPartialError {
  container_id: string
  container_name: string
  service?: string | null
  message: string
}

export interface ComposeProjectLogs {
  project: string
  logs: string
  tail: number
  q: string
  service?: string | null
  container?: string | null
  services: string[]
  containers: ComposeLogContainer[]
  sources: ComposeLogContainer[]
  partial_errors: ComposeLogPartialError[]
}

export interface DockerVolume {
  name: string
  driver: string
  mountpoint: string
  labels: Record<string, string>
  created?: string | null
  size?: number | null
  in_use: boolean
  containers: Array<{ id: string; name: string; status: string; destination: string }>
}

export interface DockerNetwork {
  id: string
  short_id: string
  name: string
  driver: string
  scope: string
  containers: number
  container_rows: Array<{ id: string; name: string; ipv4_address: string }>
  internal: boolean
  attachable: boolean
  labels: Record<string, string>
  removable: boolean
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

export interface VpsServerRecord {
  id: number
  name: string
  host: string
  port: number
  auth_type: string
  ssh_user: string
  provider?: string | null
  region?: string | null
  environment: string
  status: string
  ssh_status: string
  ssh_latency_ms?: number | null
  sing_box_status: string
  sing_box_version?: string | null
  nginx_status: string
  nginx_version?: string | null
  certificate_days?: number | null
  certificate_status: string
  load_15m?: string | null
  memory_percent?: number | null
  disk_percent?: number | null
  subscription_total: number
  subscription_healthy: number
  subscription_status: string
  public_endpoint?: string | null
  subscription_url?: string | null
  subscription_url_masked?: string | null
  subscription_domain?: string | null
  subscription_scheme?: string | null
  expected_node_host?: string | null
  sni?: string | null
  rathole_endpoint?: string | null
  tunnel_mode?: string | null
  notes?: string | null
  install_config: Record<string, any>
  os?: string | null
  arch?: string | null
  tags: string[]
  capabilities?: ServerCapability[]
  credential_status?: CredentialStatus
  last_checked_at?: string | null
  created_at: string
  updated_at: string
}

export interface VpsInstallStep {
  name: string
  status: string
  detail: string
  confidence: number
}

export interface VpsInstallPlan {
  server_id: number
  server_name: string
  risk_level: string
  risk_items: Array<{ level: string; message: string }>
  configured: number
  required: number
  steps: VpsInstallStep[]
  summary: string
  server: VpsServerRecord
}

export interface VpsOperationRecord {
  id: number
  server_id: number
  title: string
  task_type: string
  status: string
  risk_level: string
  plan: OperationStep[]
  steps: OperationStep[]
  confirmations: ChatOpsConfirmation[]
  result: Record<string, any>
  created_at: string
  updated_at: string
}

export interface VpsSubscriptionUrl {
  url: string
  masked_url: string
  source: string
}

export interface VpsBootstrapConfig {
  node_name?: string
  region_label?: string
  sni?: string
  protocols?: string[]
  warp_enabled?: boolean
  web_entry?: string
  subscription_domain?: string
  subscription_scheme?: string
  expected_node_host?: string
  blocked_domains?: string[]
  template?: string
}

export interface VpsBootstrapRequest {
  name: string
  host: string
  port?: number
  ssh_user?: string
  password: string
  provider?: string | null
  region?: string | null
  environment?: string
  tags?: string[]
  config?: VpsBootstrapConfig
  run_install?: boolean
  confirm_install?: boolean
}

export interface VpsBootstrapResult {
  status: string
  created: boolean
  server: VpsServerRecord
  operation: VpsOperationRecord
  steps: OperationStep[]
  key: {
    fingerprint: string
    public_key_path: string
  }
  credential_status?: CredentialStatus | null
  install?: Record<string, unknown> | null
}

export interface VpsInventoryServer {
  name: string
  host: string
  ssh_user: string
  ssh_port: number
  region: string
  expected_node_host: string
  subscription_scheme: string
  subscription_host: string
  notes: string
  blocked_domains: string[]
  has_subscription_url: boolean
}

export interface VpsInventoryDiffRow {
  status: 'matched' | 'drift' | 'missing_in_stackpilot' | 'missing_in_inventory'
  inventory?: VpsInventoryServer | null
  stackpilot?: {
    id: number
    name: string
    host: string
    region?: string | null
    subscription_scheme: string
    subscription_host: string
    expected_node_host: string
  } | null
  diffs: Array<{ field: string; stackpilot: string; inventory: string }>
}

export interface VpsInventoryDiff {
  inventory_path: string
  summary: {
    inventory_total: number
    stackpilot_total: number
    matched: number
    missing_in_stackpilot: number
    drift: number
    missing_in_inventory: number
  }
  rows: VpsInventoryDiffRow[]
}

export interface AppInstallRecommendation {
  app_key: string
  recommended_port: number
  data_paths: string[]
  primary_data_path: string
  volume_name: string
  checks: {
    status: string
    summary: string
    checks: Array<{ name: string; status: string; detail: string }>
  }
}

export interface ComposeConfig {
  project: string
  path: string
  host_path: string
  container_path: string
  editable: boolean
  file: ComposeConfigFile
  files: ComposeConfigFile[]
  content: string
  content_sha256?: string
}

export interface ComposeConfigFile {
  project: string
  name: string
  host_path: string
  container_path: string
  path: string
  source: string
  primary: boolean
  mounted: boolean
  exists: boolean
  readable: boolean
  writable: boolean
  editable: boolean
  save_allowed?: boolean
  readonly_reason?: string
  status: 'editable' | 'readable' | 'permission_denied' | 'missing' | 'unmounted'
  status_label: string
  size?: number | null
  modified_at?: string | null
}
