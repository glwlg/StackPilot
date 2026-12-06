import type {
  CredentialStatus,
  HostKeyProbe,
  OperationConfirmation,
  OperationStep,
  ServerCapability,
} from './ops'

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
  confirmations: OperationConfirmation[]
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
  host_key_probe?: HostKeyProbe | null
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
