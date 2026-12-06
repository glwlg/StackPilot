export interface DerpPlanStep {
  label: string
  detail: string
}

export interface DerpCheckResult {
  status: string
  passed?: boolean
  detail: string
  allowed?: boolean
  status_code?: number
}

export interface DerpRelayTestResult {
  admission: DerpCheckResult
  relay: { status: string; detail: string }
}

export interface DerpServiceState {
  active: string
  sub: string
  error: string
}

export interface DerpSecurityCheck {
  key: string
  label: string
  status: string
  detail: string
}

export interface DerpRelay {
  id: number
  server_id: number
  server_name: string
  server_host: string
  server_port: number | null
  name: string
  public_host: string
  derp_port: number
  stun_port: number
  derp_region_id: number | null
  derper_unit: string
  admission_unit: string
  whitelist_path: string
  device_count: number
  revoked_count: number
  expected_device_count: number | null
  baseline_device_count: number
  pending_change_count: number
  open_alert_count: number
  last_checked_at: string | null
  compare_status: string
  compare_detail: string
  deploy_status: string
  ports: { status: string; derp_tcp: boolean | null; stun_udp: boolean | null; detail: string }
  services: Record<string, DerpServiceState>
  identity: { status: string; detail: string }
  relay: { status: string; detail: string }
  security: { checks: DerpSecurityCheck[]; identity_status?: string; detail?: string }
  reject_test: DerpCheckResult | null
  relay_test: DerpRelayTestResult | null
  tailscale_source: {
    kind: string
    server_id?: number | null
    tailnet?: string
    api_key_configured: boolean
    status: string
  }
  acl_policy: { managed_separately?: boolean; derp_allows_access?: boolean; statements?: string[] }
  verify_client_url: string | null
  fail_open: boolean | null
}

export interface DerpDevice {
  id: number
  relay_id: number
  name: string
  public_key: string
  fingerprint: string
  ipv4: string
  ipv6: string
  authorization: string
  origin: string
  tailscale_node_id: string
  updated_at: string | null
}

export interface DerpDeviceInput {
  name: string
  public_key: string
  ipv4: string
  ipv6: string
  confirm: boolean
}

export interface DerpDeployResult {
  needs_confirmation?: boolean
  plan?: DerpPlanStep[]
  warning?: string
  device_count?: number
  task?: { id: number; status: string; title: string } | null
  device?: DerpDevice
  relay?: DerpRelay
}

export interface DerpKeyState {
  name?: string
  public_key?: string
  fingerprint?: string
  ipv4?: string
  ipv6?: string
  tailscale_node_id?: string
  authorization?: string
  device_count?: number
}

export interface DerpChange {
  id: number
  relay_id: number
  kind: string
  status: string
  title: string
  before: DerpKeyState
  after: DerpKeyState
  disconnect_allowed: boolean
  created_at: string | null
  updated_at: string | null
}

export interface DerpAudit {
  id: number
  relay_id: number
  operator: string
  action: string
  before: Record<string, unknown>
  after: Record<string, unknown>
  execution_result: Record<string, unknown>
  verification_result: Record<string, unknown>
  task_id: number | null
  created_at: string | null
}

export interface DerpAlert {
  id: number
  relay_id: number
  level: string
  kind: string
  title: string
  message: string
  status: string
  created_at: string | null
  updated_at: string | null
}

export interface DerpServerPreset {
  public_host: string
  derp_port: number
  stun_port: number
  derper_unit: string
  admission_unit: string
  whitelist_path: string
  expected_device_count: number
}

export interface DerpServerCandidate {
  id: number
  name: string
  host: string
  port: number
  ssh_ready: boolean
  rainyun: boolean
  preset: DerpServerPreset | null
}

export interface DerpTakeoverInput {
  server_id: number
  name?: string
  public_host?: string
  derp_port?: number
  stun_port?: number
  derp_region_id?: number | null
  derper_unit?: string
  admission_unit?: string
  whitelist_path?: string
}

export interface DerpSourceInput {
  kind: 'none' | 'local' | 'ssh_status' | 'api'
  server_id?: number | null
  tailnet?: string | null
  api_key?: string | null
}

export interface DerpAdmissionLog {
  scope: string
  unit: string
  log: string
}
