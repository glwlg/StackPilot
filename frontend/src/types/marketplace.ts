import type { ComposeConfigFile, ComposeStorageMount, DockerContainer } from './docker'
import type { TargetScope } from './ops'

export interface AppBackupScope {
  objects: string[]
  unavailable: string[]
  can_create: boolean
  contains_volume: boolean
}

export interface AppBackupResource {
  kind: 'volume' | 'bind'
  name?: string
  path?: string
  fingerprint: string
  selectable: boolean
  reason: string
  mounts: ComposeStorageMount[]
}

export interface AppBackupResources {
  container_id: string
  resources: AppBackupResource[]
}

export interface AppBackupSelection {
  container_id: string
  resources: Array<{ kind: 'volume' | 'bind'; identifier: string; fingerprint: string }>
}

export interface AppTemplateMount {
  type: 'bind' | 'volume'
  source: string
  destination: string
  read_only: boolean
  description: string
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
  mounts?: AppTemplateMount[]
  environment?: Record<string, string>
  environment_fields?: Array<{ key: string; label: string; type?: 'text' | 'password'; required?: boolean }>
  runtime_options?: { host_pid?: boolean; host_network?: boolean }
  custom?: boolean
  install_enabled?: boolean
  runtime: 'docker' | 'compose'
  template_revision: string
  compose_content?: string
  source: { key: string; name: string; kind: 'builtin' | 'custom' | 'external'; maintainer: string; version: string }
  maintainer?: string
  homepage?: string
  template_version?: string
  updated_at?: string
}

export interface AppTemplatePayload {
  key: string
  name: string
  category: string
  description: string
  image: string
  version: string
  default_port: number
  container_port: number
  risk_level: 'low' | 'medium' | 'high'
  capabilities: string[]
  volumes: string[]
  mounts: AppTemplateMount[]
  environment_fields: Array<{ key: string; label: string; type: 'text' | 'password'; required: boolean }>
  runtime_options: { host_pid: boolean; host_network: boolean }
}

export interface ComposeTemplatePayload {
  key: string
  name: string
  category: string
  description: string
  version: string
  risk_level: 'low' | 'medium' | 'high'
  capabilities: string[]
  environment_fields: AppTemplatePayload['environment_fields']
  compose_content: string
}

export interface ComposeTemplateInstallDraft {
  target_scope: TargetScope
  app_key: string
  template_revision: string
  environment: Record<string, string>
  profiles: string[]
}

export interface AppCatalogSource {
  key: string
  name: string
  maintainer: string
  version: string
  template_count: number
  updated_at: string
}

export interface AppCatalogSourcePreview extends Omit<AppCatalogSource, 'updated_at'> {
  revision: string
  updating: boolean
  added: string[]
  removed: string[]
  changed: string[]
  templates: Array<{ key: string; name: string; image: string; version: string; risk_level: string; runtime: 'docker' | 'compose'; compose_content?: string | null; runtime_options: Record<string, boolean>; mounts: AppTemplateMount[] }>
}

export interface AppInstance {
  id: number
  server_id: number
  app_key: string
  name: string
  version: string
  compose_project: string
  install_path: string
  status: string
  url?: string | null
  access_url?: string | null
  container_name?: string | null
  host_port?: number | null
  config: Record<string, unknown>
  container?: DockerContainer | null
  compose?: { name: string; services: string[]; container_count: number; running_count: number; config_files: ComposeConfigFile[]; containers: DockerContainer[] } | null
  service?: SystemServiceInfo | null
  service_error?: string
  created_at: string
  updated_at: string
}

export interface SystemServiceDiscovery {
  unit: string
  description: string
  active: string
  sub: string
  unit_file_state: string
}

export interface SystemServiceInfo extends SystemServiceDiscovery {
  load: string
  fragment_path: string
  dropin_paths: string
  revision: string
}

export interface AppConfiguration {
  revision: string
  name: string
  image: string
  host_port: number | null
  host_pid: boolean
  pid_mode: string
  pid_editable: boolean
  network_mode: string
  network_editable: boolean
  service_port: number | null
  bridge_port: number | null
  environment: Array<{ key: string; value: string | null; sensitive: boolean }>
  mounts: Array<{ type: string; source: string; destination: string; read_only: boolean; editable: boolean; edit_reason: string }>
  running: boolean
  advanced: {
    command_set: boolean
    restart_policy: string
    restart_maximum_retry_count: number
    memory_bytes: number
    nano_cpus: number
    cpu_editable: boolean
    ports: Array<{ container_port: number | null; protocol: string; host_ip: string; host_port: number | null; primary: boolean; editable: boolean }>
  }
}

export interface AppPortMapping {
  container_port: number
  protocol: 'tcp' | 'udp'
  host_ip: string
  host_port: number
}

export interface AppAdvancedChanges {
  command: string[] | null
  restart_policy: { name: 'no' | 'always' | 'unless-stopped' | 'on-failure'; maximum_retry_count: number } | null
  memory_bytes: number | null
  nano_cpus: number | null
  add_ports: AppPortMapping[]
  remove_ports: AppPortMapping[]
  add_mounts: Array<{ type: 'bind' | 'volume'; source: string; destination: string; read_only: boolean }>
  remove_mounts: string[]
}

export interface AppConfigurationChanges {
  revision: string
  name: string
  host_port: number | null
  host_pid: boolean
  network_mode: 'bridge' | 'host' | null
  environment_updates: Record<string, string>
  environment_remove: string[]
  advanced?: AppAdvancedChanges | null
}

export interface AppConfigurationPreview {
  revision: string
  changes: Array<{ label: string; before: string | number; after: string | number }>
  recreate: boolean
  running: boolean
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
