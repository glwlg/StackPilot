export interface ZoraxyConnectionStatus {
  configured: boolean
  id?: number | null
  name: string
  base_url: string
  username: string
  has_password: boolean
  verify_tls: boolean
  public_scheme: 'http' | 'https' | string
  status: string
  last_error?: string | null
  last_synced_at?: string | null
  updated_at?: string | null
}

export interface ZoraxyConnectionPayload {
  name?: string
  base_url: string
  username: string
  password?: string
  verify_tls?: boolean
  public_scheme?: 'http' | 'https'
  test_connection?: boolean
}

export interface ZoraxyConnectionTestPayload {
  base_url?: string
  username?: string
  password?: string
  verify_tls?: boolean
}

export interface ZoraxyConnectionTestResult {
  ok: boolean
  rule_count: number
  global_tls: boolean
  message: string
}

export interface ZoraxyUpstream {
  origin: string
  require_tls: boolean
  skip_cert_validation: boolean
  skip_ws_origin_check: boolean
  active: boolean
  weight: number
  max_conn: number
  resp_timeout: number
}

export interface ZoraxyRule {
  domain: string
  aliases: string[]
  upstream: string
  upstreams: ZoraxyUpstream[]
  enabled: boolean
  require_tls: boolean
  skip_cert_validation: boolean
  bypass_global_tls: boolean
  websocket_enabled: boolean
  skip_ws_origin_check: boolean
  tags: string[]
  matched_instance_id?: number | null
  matched_instance_name?: string | null
}

export interface ZoraxyRuleListResponse {
  rules: ZoraxyRule[]
  global_tls: boolean
  synced_at: string
}

export interface ZoraxyRuleCreatePayload {
  domain: string
  upstream: string
  require_tls?: boolean
  skip_cert_validation?: boolean
  bypass_global_tls?: boolean
  websocket_enabled?: boolean
  skip_ws_origin_check?: boolean
  tags?: string[]
  app_instance_id?: number | null
}

export interface ZoraxyRuleUpdatePayload {
  new_domain?: string
  upstream?: string
  enabled?: boolean
  require_tls?: boolean
  skip_cert_validation?: boolean
  bypass_global_tls?: boolean
  websocket_enabled?: boolean
  skip_ws_origin_check?: boolean
  tags?: string[]
  app_instance_id?: number | null
}

export interface ZoraxyDomainMapping {
  instance_id: number
  instance_name: string
  domain: string
  access_url: string
  lan_url?: string | null
  matched_by: string
  applied: boolean
}

export interface ZoraxySyncResponse {
  total_rules: number
  matched_count: number
  updated_count: number
  mappings: ZoraxyDomainMapping[]
}
