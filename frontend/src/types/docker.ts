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

export interface ComposeStorageMount {
  container: string
  destination: string
}

export interface ComposeStorageVolume {
  name: string
  mounts: ComposeStorageMount[]
  shared_by: string[]
  removable: boolean
  reason: string
  bind_device: string
  fingerprint: string
}

export interface ComposeStorageBind {
  path: string
  kind: 'directory' | 'file' | 'unknown'
  mounts: ComposeStorageMount[]
  shared_by: string[]
  covered_by: string[]
  removable: boolean
  reason: string
  fingerprint: string
}

export interface ComposeStoragePreview {
  project: string
  container_count: number
  volumes: ComposeStorageVolume[]
  binds: ComposeStorageBind[]
}

export interface AppStoragePreview extends ComposeStoragePreview {
  container_id: string
}

export interface ManagedComposeContext {
  working_dir: string
  files: string[]
  env_files: string[]
  profiles: string[]
  registry_config_dir?: string
}

export interface ManagedComposePreview {
  project: string
  context: ManagedComposeContext
  revision: string
  runtime_revision: string
  drift?: boolean
  previous_services?: ManagedComposePreview['services']
  previous_volumes?: ManagedComposePreview['volumes']
  previous_networks?: ManagedComposePreview['networks']
  services: Array<{
    name: string
    image: string
    container_name: string
    network_mode: string
    pid: string
    privileged: boolean
    cap_add: string[]
    ports: Array<{ published: string | number; target: number; protocol: string }>
    mounts: Array<{ type: string; source: string; target: string }>
  }>
  volumes: Array<{ key: string; name: string; external: boolean }>
  networks: Array<{ key: string; name: string; external: boolean }>
  containers: Array<{
    id: string; name: string; service: string; status: string; drift: boolean
    source_match: 'match' | 'different' | 'unknown'
    source_working_dir: string
    source_files: string[]
  }>
  builds: Array<{ service: string; context: string; dockerfile: string }>
}

export interface ComposeEnvironmentFile {
  path: string
  revision: string
  editable: boolean
  variables: Array<{ key: string }>
}

export interface ComposeEnvironmentChange {
  path: string
  revision: string
  base_revision: string
  runtime_revision: string
  variable_updates: Record<string, string>
  variable_remove: string[]
}

export interface ComposeDeleteResult {
  removed: boolean
  manifest_deleted: boolean
  manifest_errors: string[]
  volumes_deleted: string[]
  binds_deleted: string[]
  errors: Array<{ type: string; name: string; message: string }>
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
  managed_instance_id?: number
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
