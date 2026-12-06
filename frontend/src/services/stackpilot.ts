import type { DerpAdmissionLog, DerpAlert, DerpAudit, DerpChange, DerpCheckResult, DerpDeployResult, DerpDevice, DerpDeviceInput, DerpRelay, DerpRelayTestResult, DerpServerCandidate, DerpSourceInput, DerpTakeoverInput } from '@/types'
import type { ZoraxyConnectionPayload, ZoraxyConnectionStatus, ZoraxyConnectionTestPayload, ZoraxyConnectionTestResult, ZoraxyRule, ZoraxyRuleCreatePayload, ZoraxyRuleListResponse, ZoraxyRuleUpdatePayload, ZoraxySyncResponse } from '@/types'
import type { AxiosRequestConfig } from 'axios'
import type { HostKeyProbe } from '@/types'
import type { AppBackupResources, AppBackupScope, AppBackupSelection, AppConfiguration, AppConfigurationChanges, AppConfigurationPreview, AppStoragePreview, ManagedComposeContext, ManagedComposePreview } from '@/types'
import type { AppCatalogSource, AppCatalogSourcePreview, AppTemplatePayload, ComposeTemplateInstallDraft, ComposeTemplatePayload } from '@/types'
import type { SystemServiceDiscovery, SystemServiceInfo } from '@/types'
import type { ComposeEnvironmentChange, ComposeEnvironmentFile } from '@/types'
import { api } from './api'
import type { AppInstallRecommendation, AppInstance, AppTemplate, BackupRecord, BackupSchedule, ComposeConfig, ComposeConfigFile, ComposeDeleteResult, ComposeProjectLogs, ComposeStoragePreview, CredentialStatus, DockerContainer, DockerNetwork, DockerVolume, NetworkSnapshot, OperationRecord, OpsBatch, ServerCapability, ServerPublicKey, SubscriptionRecord, TargetContext, TargetScope, User, VpsBootstrapRequest, VpsBootstrapResult, VpsInstallPlan, VpsInventoryDiff, VpsOperationRecord, VpsServerRecord, VpsSubscriptionUrl } from '@/types'

export interface OpenClashOverwriteScript {
  id: 'openclash' | 'debian'
  path: string
  content: string | null
}

function filenameFromPath(path: string, defaultName = 'download') {
  return path.split(/[\\/]/).filter(Boolean).pop() || defaultName
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

export function targetScopeParam(scope?: TargetScope | null) {
  if (!scope) return ''
  if (scope.type === 'server' && scope.server_id) return `server:${scope.server_id}`
  if (scope.type === 'manual') return `manual:${(scope.server_ids || []).join(',')}`
  if (scope.type === 'all-online') return 'all-online'
  if (scope.type === 'group' && scope.group_id) return `group:${scope.group_id}`
  if (scope.type === 'tags' && scope.tags) return `tags:${scope.tags}`
  return ''
}

function targetParams(scope?: TargetScope | null, extra: Record<string, unknown> = {}) {
  const target_scope = targetScopeParam(scope)
  return target_scope ? { ...extra, target_scope } : extra
}

export const stackpilotApi = {
  bootstrapStatus: () => api.get<{ initialized: boolean }>('/bootstrap/status').then((r) => r.data),
  bootstrap: (payload: { email: string; display_name: string; password: string }) =>
    api.post<{ access_token: string; user: User }>('/bootstrap', payload).then((r) => r.data),
  login: (payload: { email: string; password: string }) =>
    api.post<{ access_token: string; user: User }>('/auth/login', payload).then((r) => r.data),
  me: () => api.get<User>('/auth/me').then((r) => r.data),
  openclashEmbedTicket: () => api.post<{ ticket: string; gateway_origin: string }>('/openclash/embed-ticket').then((r) => r.data),
  openclashStatus: () =>
    api.get<{ running: boolean; subscription_proxy: string; operation: { state: string; message: string } }>('/openclash/status', { skipGlobalError: true }).then((r) => r.data),
  openclashApply: () => api.post<{ ok: boolean; message: string }>('/openclash/apply', {}, { timeout: 1210000 }).then((r) => r.data),
  openclashOverwriteScripts: () =>
    api.get<{ scripts: OpenClashOverwriteScript[] }>('/openclash/overwrite-scripts', { skipGlobalError: true }).then((r) => r.data),
  overview: (scope?: TargetScope | null, config?: AxiosRequestConfig) =>
    api.get('/overview', { ...config, params: targetParams(scope, config?.params) }).then((r) => r.data),
  targetContext: (scope: TargetScope, requiredCapability?: string) =>
    api.get<TargetContext>('/targets/scope', { params: targetParams(scope, { required_capability: requiredCapability || undefined }) }).then((r) => r.data),
  targetServers: () => api.get<VpsServerRecord[]>('/targets/servers').then((r) => r.data),
  credentialStatus: (serverId: number) => api.get<CredentialStatus>(`/targets/servers/${serverId}/credential/status`).then((r) => r.data),
  credentialPublicKey: (serverId: number) => api.get<ServerPublicKey>(`/targets/servers/${serverId}/credential/public-key`).then((r) => r.data),
  saveCredential: (serverId: number, payload: { username: string; private_key: string; host_key_fingerprint?: string; trust_host_key?: boolean }) =>
    api.post<CredentialStatus>(`/targets/servers/${serverId}/credential`, payload).then((r) => r.data),
  probeHostKey: (serverId: number) =>
    api.post<HostKeyProbe>(`/targets/servers/${serverId}/credential/host-key/probe`).then((r) => r.data),
  confirmHostKey: (serverId: number, payload: { fingerprint: string; previous_fingerprint?: string }) =>
    api.post<CredentialStatus>(`/targets/servers/${serverId}/credential/host-key/confirm`, payload).then((r) => r.data),
  probeCapabilities: (serverId: number) =>
    api.post<{ server: VpsServerRecord; capabilities: ServerCapability[] }>(`/targets/servers/${serverId}/capabilities/probe`).then((r) => r.data),
  vpsServers: () => api.get<VpsServerRecord[]>('/vps/servers').then((r) => r.data),
  bootstrapVps: (payload: VpsBootstrapRequest) => api.post<VpsBootstrapResult>('/vps/bootstrap', payload).then((r) => r.data),
  vpsBootstrapProgress: (id: number) => api.get<VpsBootstrapResult>(`/vps/bootstrap/${id}`).then((r) => r.data),
  confirmVpsBootstrapHostKey: (id: number, fingerprint: string) =>
    api.post<VpsBootstrapResult>(`/vps/bootstrap/${id}/confirm-host-key`, { fingerprint }).then((r) => r.data),
  createVpsServer: (payload: Partial<VpsServerRecord>) => api.post<VpsServerRecord>('/vps/servers', payload).then((r) => r.data),
  updateVpsServer: (id: number, payload: Partial<VpsServerRecord>) => api.patch<VpsServerRecord>(`/vps/servers/${id}`, payload).then((r) => r.data),
  deleteVpsServer: (id: number) => api.delete(`/vps/servers/${id}`).then((r) => r.data),
  checkVpsServer: (id: number) => api.post<{ server: VpsServerRecord; check: Record<string, unknown> }>(`/vps/servers/${id}/check`).then((r) => r.data),
  vpsSubscriptionUrl: (id: number) => api.get<VpsSubscriptionUrl>(`/vps/servers/${id}/subscription-url`).then((r) => r.data),
  vpsInventoryDiff: () => api.get<VpsInventoryDiff>('/vps/inventory/diff').then((r) => r.data),
  syncVpsInventory: (payload: { names?: string[]; path?: string | null } = {}) =>
    api.post<{ created: number; updated: number; exported: number; skipped: number; diff: VpsInventoryDiff }>('/vps/inventory/sync', payload).then((r) => r.data),
  vpsOperations: (id: number) => api.get<VpsOperationRecord[]>(`/vps/servers/${id}/operations`).then((r) => r.data),
  createVpsOperation: (id: number, payload: { operation_type: string; confirm?: boolean; config?: Record<string, unknown> }) =>
    api.post<{ operation: VpsOperationRecord; server: VpsServerRecord }>(`/vps/servers/${id}/operations`, payload, {
      timeout: payload.operation_type === 'install' ? 1860000 : payload.operation_type === 'update-sing-box' ? 600000 : undefined,
    }).then((r) => r.data),
  createVpsInstallPlan: (payload: { server_id: number; config: Record<string, unknown> }) =>
    api.post<VpsInstallPlan>('/vps/install-plan', payload).then((r) => r.data),
  dockerSummary: (scope?: TargetScope | null) => api.get('/docker/summary', { params: targetParams(scope) }).then((r) => r.data),
  containers: (includeStats = false, scope?: TargetScope | null) => api.get<DockerContainer[]>('/docker/containers', { params: targetParams(scope, { include_stats: includeStats }) }).then((r) => r.data),
  container: (id: string, scope?: TargetScope | null) => api.get<DockerContainer>(`/docker/containers/${id}`, { params: targetParams(scope) }).then((r) => r.data),
  containerLogs: (id: string, tail = 300, scope?: TargetScope | null) =>
    api.get<{ logs: string }>(`/docker/containers/${id}/logs`, { params: targetParams(scope, { tail }) }).then((r) => r.data),
  containerAction: (id: string, action: 'start' | 'stop' | 'restart', scope?: TargetScope | null) =>
    api.post<DockerContainer>(`/docker/containers/${id}/actions`, { action }, { params: targetParams(scope) }).then((r) => r.data),
  removeContainer: (id: string, force = false, scope?: TargetScope | null) =>
    api.delete(`/docker/containers/${id}`, { params: targetParams(scope), data: { force } }).then((r) => r.data),
  images: (scope?: TargetScope | null) => api.get('/docker/images', { params: targetParams(scope) }).then((r) => r.data),
  imageCleanupPlan: (scope?: TargetScope | null) => api.get('/docker/images/cleanup-plan', { params: targetParams(scope) }).then((r) => r.data),
  pullImage: (image: string, scope?: TargetScope | null, registryConfigDir = '') => api.post('/docker/images/pull', { image, registry_config_dir: registryConfigDir }, { params: targetParams(scope), timeout: 650000 }).then((r) => r.data),
  removeImage: (id: string, force = false, scope?: TargetScope | null) =>
    api.delete(`/docker/images/${encodeURIComponent(id)}`, { params: targetParams(scope), data: { force } }).then((r) => r.data),
  removeImages: (imageIds: string[], force = false, scope?: TargetScope | null) =>
    api.delete('/docker/images', { params: targetParams(scope), data: { image_ids: imageIds, force } }).then((r) => r.data),
  volumes: (scope?: TargetScope | null) => api.get<DockerVolume[]>('/docker/volumes', { params: targetParams(scope) }).then((r) => r.data),
  removeVolume: (name: string, force = false, scope?: TargetScope | null) =>
    api.delete(`/docker/volumes/${encodeURIComponent(name)}`, { params: targetParams(scope), data: { force } }).then((r) => r.data),
  removeVolumes: (volumeNames: string[], force = false, scope?: TargetScope | null) =>
    api.delete('/docker/volumes', { params: targetParams(scope), data: { volume_names: volumeNames, force } }).then((r) => r.data),
  networks: (scope?: TargetScope | null) => api.get<DockerNetwork[]>('/docker/networks', { params: targetParams(scope) }).then((r) => r.data),
  removeNetwork: (id: string, scope?: TargetScope | null) => api.delete(`/docker/networks/${encodeURIComponent(id)}`, { params: targetParams(scope) }).then((r) => r.data),
  removeNetworks: (networkIds: string[], scope?: TargetScope | null) => api.delete('/docker/networks', { params: targetParams(scope), data: { network_ids: networkIds } }).then((r) => r.data),
  composeProjects: (scope?: TargetScope | null, config?: AxiosRequestConfig) => api.get('/docker/compose-projects', { ...config, params: targetParams(scope, config?.params) }).then((r) => r.data),
  composeFiles: (name: string, scope?: TargetScope | null) => api.get<ComposeConfigFile[]>(`/docker/compose-projects/${encodeURIComponent(name)}/files`, { params: targetParams(scope) }).then((r) => r.data),
  composeConfig: (name: string, path?: string, scope?: TargetScope | null) => api.get<ComposeConfig>(`/docker/compose-projects/${encodeURIComponent(name)}/config`, { params: targetParams(scope, { path: path || undefined }) }).then((r) => r.data),
  saveComposeConfig: (name: string, payload: { content: string; config_path?: string; baseline_sha256?: string }, scope?: TargetScope | null) =>
    api.put(`/docker/compose-projects/${encodeURIComponent(name)}/config`, payload, { params: targetParams(scope) }).then((r) => r.data),
  composeUpdatePlan: (name: string, scope?: TargetScope | null) => api.get(`/docker/compose-projects/${encodeURIComponent(name)}/update-plan`, { params: targetParams(scope) }).then((r) => r.data),
  composeProjectAction: (name: string, action: 'up' | 'down' | 'restart', configPath?: string, scope?: TargetScope | null) =>
    api.post(`/docker/compose-projects/${encodeURIComponent(name)}/actions`, { action, config_path: configPath || undefined }, { params: targetParams(scope) }).then((r) => r.data),
  composeProjectUpdate: (name: string, configPath?: string, scope?: TargetScope | null) =>
    api.post(`/docker/compose-projects/${encodeURIComponent(name)}/update`, { config_path: configPath || undefined }, { params: targetParams(scope) }).then((r) => r.data),
  composeProjectStorage: (name: string, scope?: TargetScope | null) =>
    api.get<ComposeStoragePreview>(`/docker/compose-projects/${encodeURIComponent(name)}/storage`, { params: targetParams(scope), skipGlobalError: true }).then((r) => r.data),
  removeComposeProject: (name: string, payload: { delete_manifest: boolean; volumes: Array<{ name: string; fingerprint: string }>; binds: Array<{ path: string; fingerprint: string }> }, scope?: TargetScope | null) =>
    api.delete<ComposeDeleteResult>(`/docker/compose-projects/${encodeURIComponent(name)}`, { params: targetParams(scope), data: payload, skipGlobalError: true }).then((r) => r.data),
  composeProjectLogs: (
    name: string,
    params: { tail?: number; q?: string; service?: string; container?: string; since?: string; until?: string } = {},
    scope?: TargetScope | null,
  ) =>
    api
      .get<ComposeProjectLogs>(`/docker/compose-projects/${encodeURIComponent(name)}/logs`, {
        params: targetParams(scope, {
          tail: params.tail,
          q: params.q || undefined,
          service: params.service || undefined,
          container: params.container || undefined,
          since: params.since || undefined,
          until: params.until || undefined,
        }),
      })
      .then((r) => r.data),
  appTemplates: (config?: AxiosRequestConfig) => api.get<AppTemplate[]>('/marketplace/apps', config).then((r) => r.data),
  appCatalogSources: () => api.get<AppCatalogSource[]>('/marketplace/sources').then((r) => r.data),
  previewAppCatalogSource: (manifest: string) => api.post<AppCatalogSourcePreview>('/marketplace/sources/preview', { manifest }).then((r) => r.data),
  saveAppCatalogSource: (manifest: string, revision: string) => api.post<AppCatalogSource>('/marketplace/sources', { manifest, revision }).then((r) => r.data),
  deleteAppCatalogSource: (key: string) => api.delete(`/marketplace/sources/${encodeURIComponent(key)}`).then((r) => r.data),
  appTemplate: (key: string, config?: AxiosRequestConfig) => api.get<AppTemplate>(`/marketplace/apps/${key}`, config).then((r) => r.data),
  appRecommendation: (key: string, scope: TargetScope) => api.get<AppInstallRecommendation>(`/marketplace/apps/${key}/recommendation`, { params: targetParams(scope) }).then((r) => r.data),
  appInstallPortCheck: (key: string, port: number, scope: TargetScope) =>
    api.get<{ port: number; available: boolean }>(`/marketplace/apps/${key}/port-check`, { params: targetParams(scope, { host_port: port }) }).then((r) => r.data),
  createAppTemplate: (payload: AppTemplatePayload) => api.post<AppTemplate>('/marketplace/apps', payload).then((r) => r.data),
  updateAppTemplate: (key: string, payload: AppTemplatePayload & { revision: string }) =>
    api.put<AppTemplate>(`/marketplace/apps/${encodeURIComponent(key)}`, payload).then((r) => r.data),
  createComposeTemplate: (payload: ComposeTemplatePayload) =>
    api.post<AppTemplate>('/marketplace/apps/compose', payload).then((r) => r.data),
  composeTemplateSource: (key: string) =>
    api.get<AppTemplate>(`/marketplace/apps/compose/${encodeURIComponent(key)}/source`).then((r) => r.data),
  updateComposeTemplate: (key: string, payload: ComposeTemplatePayload & { revision: string }) =>
    api.put<AppTemplate>(`/marketplace/apps/compose/${encodeURIComponent(key)}`, payload).then((r) => r.data),
  previewComposeTemplate: (payload: ComposeTemplateInstallDraft) =>
    api.post<ManagedComposePreview>('/marketplace/compose/templates/preview', payload).then((r) => r.data),
  installComposeTemplate: (payload: ComposeTemplateInstallDraft & { name: string; project: string; revision: string; runtime_revision: string }) =>
    api.post<{ instance_id: number; status: string; error: string }>('/marketplace/compose/templates/install', payload, { timeout: 600000 }).then((r) => r.data),
  deleteAppTemplate: (key: string) => api.delete(`/marketplace/apps/${encodeURIComponent(key)}`).then((r) => r.data),
  installApp: (payload: { target_scope: TargetScope; app_key: string; template_revision?: string; name: string; host_port: number; data_path?: string; data_volume_name?: string; registry_config_dir?: string; environment?: Record<string, string>; mounts: Array<{ type: 'bind' | 'volume'; source: string; destination: string; read_only: boolean; description: string }>; runtime_options?: { host_pid: boolean; host_network: boolean } }) =>
    api.post<{ instance_id?: number; url?: string; operation: OperationRecord }>('/marketplace/install', payload).then((r) => r.data),
  appOperations: (config?: AxiosRequestConfig) => api.get<OperationRecord[]>('/marketplace/operations', config).then((r) => r.data),
  appOperation: (id: number, config?: AxiosRequestConfig) => api.get<OperationRecord>(`/marketplace/operations/${id}`, config).then((r) => r.data),
  appInstances: (config?: AxiosRequestConfig) => api.get<AppInstance[]>('/marketplace/instances', config).then((r) => r.data),
  updateAppAccessUrl: (id: number, payload: { access_url?: string | null; lan_url?: string | null }) =>
    api.patch<{ id: number; access_url: string | null; url: string | null }>(`/marketplace/instances/${id}/access-url`, payload).then((r) => r.data),
  associateComposeApp: (payload: { target_scope: TargetScope; project: string; name: string }) =>
    api.post<{ instance_id: number }>('/marketplace/instances/associate-compose', payload).then((r) => r.data),
  associateContainerApp: (payload: { target_scope: TargetScope; container_id: string; name: string }) =>
    api.post<{ instance_id: number }>('/marketplace/instances/associate-container', payload).then((r) => r.data),
  discoverSystemServices: (scope: TargetScope) =>
    api.get<SystemServiceDiscovery[]>('/marketplace/services/discover', { params: targetParams(scope) }).then((r) => r.data),
  associateSystemService: (payload: { target_scope: TargetScope; unit: string; name: string }) =>
    api.post<{ instance_id: number }>('/marketplace/instances/associate-service', payload).then((r) => r.data),
  systemServiceInfo: (id: number) =>
    api.get<SystemServiceInfo>(`/marketplace/instances/${id}/service`).then((r) => r.data),
  takeOverSystemService: (id: number, revision: string) =>
    api.post(`/marketplace/instances/${id}/service/takeover`, { revision }).then((r) => r.data),
  systemServiceAction: (id: number, action: 'start' | 'stop' | 'restart', revision: string) =>
    api.post<{ service: SystemServiceInfo; operation: OperationRecord }>(`/marketplace/instances/${id}/service/actions`, { action, revision }, { timeout: 60000 }).then((r) => r.data),
  systemServiceLogs: (id: number) =>
    api.get<{ logs: string }>(`/marketplace/instances/${id}/service/logs`).then((r) => r.data),
  unregisterSystemService: (id: number) => api.delete(`/marketplace/instances/${id}/service`).then((r) => r.data),
  previewContainerTakeover: (id: number) =>
    api.get<{ revision: string; container_id: string; name: string; image: string; status: string; ports: DockerContainer['ports']; mounts: DockerContainer['mounts'] }>(`/marketplace/instances/${id}/container/takeover`).then((r) => r.data),
  takeOverContainer: (id: number, revision: string) =>
    api.post<{ instance_id: number; management: string }>(`/marketplace/instances/${id}/container/takeover`, { revision }, { timeout: 0 }).then((r) => r.data),
  previewComposeInstall: (payload: { target_scope: TargetScope; context: ManagedComposeContext }) =>
    api.post<ManagedComposePreview>('/marketplace/compose/preview', payload).then((r) => r.data),
  installComposeApp: (payload: { target_scope: TargetScope; context: ManagedComposeContext; name: string; project: string; revision: string; runtime_revision: string }) =>
    api.post<{ instance_id: number; status: string; error: string }>('/marketplace/compose/install', payload, { timeout: 0 }).then((r) => r.data),
  previewComposeTakeover: (id: number, context: ManagedComposeContext) =>
    api.post<ManagedComposePreview>(`/marketplace/instances/${id}/compose/takeover/preview`, context).then((r) => r.data),
  takeOverCompose: (id: number, payload: { context: ManagedComposeContext; revision: string; runtime_revision: string }) =>
    api.post<{ instance_id: number; management: string }>(`/marketplace/instances/${id}/compose/takeover`, payload, { timeout: 0 }).then((r) => r.data),
  managedComposePreview: (id: number) => api.get<ManagedComposePreview>(`/marketplace/instances/${id}/compose`).then((r) => r.data),
  previewComposeContext: (id: number, payload: { context: ManagedComposeContext; base_revision: string; runtime_revision: string }) =>
    api.post<ManagedComposePreview>(`/marketplace/instances/${id}/compose/context/preview`, payload).then((r) => r.data),
  saveComposeContext: (id: number, payload: { context: ManagedComposeContext; base_revision: string; runtime_revision: string; revision: string }) =>
    api.put(`/marketplace/instances/${id}/compose/context`, payload).then((r) => r.data),
  composeEnvironmentFile: (id: number, path: string) =>
    api.get<ComposeEnvironmentFile>(`/marketplace/instances/${id}/compose/environment`, { params: { path } }).then((r) => r.data),
  previewComposeEnvironment: (id: number, payload: ComposeEnvironmentChange) =>
    api.post<{ path: string; revision: string; changes: Array<{ key: string; action: string }> }>(`/marketplace/instances/${id}/compose/environment/preview`, payload).then((r) => r.data),
  saveComposeEnvironment: (id: number, payload: ComposeEnvironmentChange) =>
    api.put<{ path: string; changed: boolean }>(`/marketplace/instances/${id}/compose/environment`, payload).then((r) => r.data),
  acceptManagedComposeConfiguration: (id: number, revision: string) =>
    api.put(`/marketplace/instances/${id}/compose/configuration`, { revision }).then((r) => r.data),
  managedComposeAction: (id: number, action: 'up' | 'stop' | 'restart' | 'pull' | 'pull_up', revision: string, runtimeRevision: string) =>
    api.post(`/marketplace/instances/${id}/compose/actions`, { action, revision, runtime_revision: runtimeRevision }, { timeout: 0 }).then((r) => r.data),
  managedComposeStorage: (id: number) => api.get<ComposeStoragePreview>(`/marketplace/instances/${id}/compose/storage`).then((r) => r.data),
  uninstallManagedCompose: (id: number, payload: { revision: string; runtime_revision: string; volumes: Array<{ name: string; fingerprint: string }>; binds: Array<{ path: string; fingerprint: string }> }) =>
    api.post<{ removed: boolean; volumes_deleted: string[]; binds_deleted: string[]; errors: Array<{ type: string; name: string; message: string }> }>(`/marketplace/instances/${id}/compose/uninstall`, payload, { timeout: 0 }).then((r) => r.data),
  removeAppAssociation: (id: number) => api.delete(`/marketplace/instances/${id}/association`).then((r) => r.data),
  appConfiguration: (id: number) => api.get<AppConfiguration>(`/marketplace/instances/${id}/configuration`).then((r) => r.data),
  previewAppConfiguration: (id: number, payload: AppConfigurationChanges) =>
    api.post<AppConfigurationPreview>(`/marketplace/instances/${id}/configuration/preview`, payload).then((r) => r.data),
  applyAppConfiguration: (id: number, payload: AppConfigurationChanges) =>
    api.put<{ instance_id: number; changed: boolean; recreated: boolean }>(`/marketplace/instances/${id}/configuration`, payload, { timeout: 120000 }).then((r) => r.data),
  updateAppInstance: (id: number, version?: string, registryConfigDir?: string) => api.post<{ instance_id: number; operation: OperationRecord }>(`/marketplace/instances/${id}/update`, { version, registry_config_dir: registryConfigDir }, { timeout: 650000 }).then((r) => r.data),
  appInstanceStorage: (id: number) => api.get<AppStoragePreview>(`/marketplace/instances/${id}/storage`).then((r) => r.data),
  uninstallAppInstance: (id: number, payload: { container_id: string; volumes: Array<{ name: string; fingerprint: string }>; binds: Array<{ path: string; fingerprint: string }> }) =>
    api.post<{ operation: OperationRecord }>(`/marketplace/instances/${id}/uninstall`, payload, { timeout: 120000 }).then((r) => r.data),
  appBackupScope: (id: number) => api.get<AppBackupScope>(`/marketplace/instances/${id}/backup/preview`).then((r) => r.data),
  appBackupResources: (id: number) => api.get<AppBackupResources>(`/marketplace/instances/${id}/backup/resources`).then((r) => r.data),
  backupAppInstance: (id: number, selection: AppBackupSelection) => api.post<BackupRecord>(`/marketplace/instances/${id}/backup`, selection, { timeout: 0 }).then((r) => r.data),
  monitoring: (includeContainerStats = false, scope?: TargetScope | null) => api.get('/monitoring', { params: targetParams(scope, { include_container_stats: includeContainerStats }) }).then((r) => r.data),
  monitoringContainerStats: (scope?: TargetScope | null) =>
    api.get<{ top_containers: DockerContainer[]; alerts: Array<{ level: string; title: string; message: string }> }>('/monitoring/container-stats', { params: targetParams(scope), skipGlobalError: true }).then((r) => r.data),
  networkMonitoring: (scope?: TargetScope | null) =>
    api.get<NetworkSnapshot>('/monitoring/network', { params: targetParams(scope), skipGlobalError: true, timeout: 20000 }).then((r) => r.data),
  files: (path = '', scope?: TargetScope | null) => api.get('/files', { params: targetParams(scope, { path }) }).then((r) => r.data),
  readFile: (path: string, scope?: TargetScope | null) => api.get('/files/read', { params: targetParams(scope, { path }) }).then((r) => r.data),
  filePermissions: (path: string, scope?: TargetScope | null) => api.get('/files/permissions', { params: targetParams(scope, { path }) }).then((r) => r.data),
  chmodFile: (path: string, mode: string, scope?: TargetScope | null) => api.post('/files/permissions', { path, mode }, { params: targetParams(scope) }).then((r) => r.data),
  fileFavorites: () => api.get('/files/favorites').then((r) => r.data),
  addFileFavorite: (path: string, name = '') => api.post('/files/favorites', { path, name }).then((r) => r.data),
  deleteFileFavorite: (id: number) => api.delete(`/files/favorites/${id}`).then((r) => r.data),
  largeFiles: (path = '', min_size = 10485760, limit = 50, scope?: TargetScope | null) => api.get('/files/large', { params: targetParams(scope, { path, min_size, limit }) }).then((r) => r.data),
  downloadFile: (path: string, scope?: TargetScope | null) =>
    api.get('/files/download', { params: targetParams(scope, { path }), responseType: 'blob' }).then((r) => saveBlob(r.data, filenameFromPath(path))),
  writeFile: (payload: { path: string; content: string }, scope?: TargetScope | null) => api.put('/files/write', payload, { params: targetParams(scope) }).then((r) => r.data),
  createDirectory: (path: string, scope?: TargetScope | null) => api.post('/files/directories', { path }, { params: targetParams(scope) }).then((r) => r.data),
  uploadFile: (path: string, file: File, scope?: TargetScope | null) => {
    const form = new FormData()
    form.append('file', file)
    return api.post('/files/upload', form, { params: targetParams(scope, { path }), headers: { 'Content-Type': 'multipart/form-data' } }).then((r) => r.data)
  },
  deleteFile: (path: string, scope?: TargetScope | null) => api.delete('/files', { params: targetParams(scope), data: { path } }).then((r) => r.data),
  renameFile: (path: string, new_name: string, scope?: TargetScope | null) => api.post('/files/rename', { path, new_name }, { params: targetParams(scope) }).then((r) => r.data),
  moveFile: (path: string, destination: string, scope?: TargetScope | null) => api.post('/files/move', { path, destination }, { params: targetParams(scope) }).then((r) => r.data),
  copyFile: (path: string, destination: string, scope?: TargetScope | null) => api.post('/files/copy', { path, destination }, { params: targetParams(scope) }).then((r) => r.data),
  searchFiles: (q: string, path = '', limit = 100, scope?: TargetScope | null) => api.get('/files/search', { params: targetParams(scope, { q, path, limit }) }).then((r) => r.data),
  archiveFile: (path: string, scope?: TargetScope | null) => api.post('/files/archive', { path }, { params: targetParams(scope) }).then((r) => r.data),
  extractFile: (path: string, scope?: TargetScope | null) => api.post('/files/extract', { path }, { params: targetParams(scope) }).then((r) => r.data),
  backups: () => api.get<BackupRecord[]>('/backups').then((r) => r.data),
  createSqliteBackup: () => api.post<BackupRecord>('/backups/sqlite').then((r) => r.data),
  backupSchedules: () => api.get<BackupSchedule[]>('/backups/schedules').then((r) => r.data),
  createBackupSchedule: (payload: { name: string; target_type: string; target_id?: string | null; interval_minutes: number; resource_selection?: AppBackupSelection | null }) =>
    api.post<BackupSchedule>('/backups/schedules', payload).then((r) => r.data),
  updateBackupSchedule: (id: number, payload: { name?: string; interval_minutes?: number; status?: string }) =>
    api.patch<BackupSchedule>(`/backups/schedules/${id}`, payload).then((r) => r.data),
  deleteBackupSchedule: (id: number) => api.delete(`/backups/schedules/${id}`).then((r) => r.data),
  downloadBackup: (id: number, filename: string) =>
    api.get(`/backups/${id}/download`, { responseType: 'blob' }).then((r) => saveBlob(r.data, filenameFromPath(filename, `backup-${id}`))),
  backupPreview: (id: number) => api.get(`/backups/${id}/preview`).then((r) => r.data),
  restoreBackup: (id: number, revision?: string) => api.post<BackupRecord>(`/backups/${id}/restore`, revision ? { revision } : undefined, { timeout: 0 }).then((r) => r.data),
  deleteMissingBackupRecord: (id: number) => api.delete(`/backups/${id}`).then((r) => r.data),
  plugins: () => api.get('/plugins').then((r) => r.data),
  updatePlugin: (id: number, status: 'enabled' | 'disabled' | 'available') => api.patch(`/plugins/${id}`, { status }).then((r) => r.data),
  subscriptions: () =>
    api
      .get<SubscriptionRecord[]>('/plugins/subscriptions', {
        headers: { 'Cache-Control': 'no-cache', Pragma: 'no-cache' },
      })
      .then((r) => r.data),
  addSubscription: (payload: { name: string; url: string }) =>
    api.post<SubscriptionRecord>('/plugins/subscriptions', payload).then((r) => r.data),
  updateSubscription: (id: number, payload: { name?: string; url?: string }) =>
    api.patch<SubscriptionRecord>(`/plugins/subscriptions/${id}`, payload).then((r) => r.data),
  deleteSubscription: (id: number) => api.delete(`/plugins/subscriptions/${id}`).then((r) => r.data),
  checkSubscription: (id: number) => api.post<SubscriptionRecord>(`/plugins/subscriptions/${id}/check`).then((r) => r.data),
  settings: () => api.get('/settings').then((r) => r.data),
  mcpTokens: () =>
    api
      .get<{
        env_token_configured: boolean
        endpoints: { streamable_http: string; sse: string; stdio_command: string }
        tokens: Array<{
          id: number
          name: string
          masked_token: string
          is_active: boolean
          last_used_at: string | null
          created_at: string | null
          updated_at: string | null
        }>
      }>('/settings/mcp-tokens')
      .then((r) => r.data),
  createMcpToken: (payload: { name: string }) =>
    api
      .post<{
        id: number
        name: string
        masked_token: string
        token: string
        is_active: boolean
        last_used_at: string | null
        created_at: string | null
      }>('/settings/mcp-tokens', payload)
      .then((r) => r.data),
  revealMcpToken: (tokenId: number) =>
    api
      .get<{ id: number; name: string; masked_token: string; token: string }>(`/settings/mcp-tokens/${tokenId}/reveal`)
      .then((r) => r.data),
  rotateMcpToken: (tokenId: number) =>
    api
      .post<{ id: number; name: string; masked_token: string; token: string }>(`/settings/mcp-tokens/${tokenId}/rotate`)
      .then((r) => r.data),
  deleteMcpToken: (tokenId: number) => api.delete(`/settings/mcp-tokens/${tokenId}`).then((r) => r.data),
  batches: () => api.get<OpsBatch[]>('/batches').then((r) => r.data),
  batch: (id: number) => api.get<OpsBatch>(`/batches/${id}`).then((r) => r.data),
  createBatch: (payload: { target_scope: TargetScope; operation_type: string; params?: Record<string, unknown>; concurrency?: number; confirmed?: boolean }) =>
    api.post<OpsBatch>('/batches', payload).then((r) => r.data),
  retryBatchFailed: (id: number) => api.post<OpsBatch>(`/batches/${id}/retry-failed`).then((r) => r.data),
  tasks: () => api.get<{ batches: OpsBatch[]; tasks: OperationRecord[] }>('/tasks').then((r) => r.data),
  derpServers: () => api.get<DerpServerCandidate[]>('/derp/servers').then((r) => r.data),
  derpRelays: () => api.get<DerpRelay[]>('/derp/relays').then((r) => r.data),
  derpRelay: (id: number) => api.get<DerpRelay>(`/derp/relays/${id}`).then((r) => r.data),
  derpTakeover: (payload: DerpTakeoverInput) => api.post<DerpRelay>('/derp/relays/takeover', payload).then((r) => r.data),
  derpRefresh: (id: number) => api.post<DerpRelay>(`/derp/relays/${id}/refresh`).then((r) => r.data),
  derpUpdateRegion: (id: number, derpRegionId: number) =>
    api.patch<DerpRelay>(`/derp/relays/${id}/region`, { derp_region_id: derpRegionId }).then((r) => r.data),
  derpDevices: (id: number) => api.get<DerpDevice[]>(`/derp/relays/${id}/devices`).then((r) => r.data),
  derpAddDevice: (id: number, payload: DerpDeviceInput) =>
    api.post<DerpDeployResult>(`/derp/relays/${id}/devices`, payload).then((r) => r.data),
  derpUpdateDevice: (id: number, deviceId: number, payload: DerpDeviceInput) =>
    api.patch<DerpDeployResult>(`/derp/relays/${id}/devices/${deviceId}`, payload).then((r) => r.data),
  derpRevokeDevice: (id: number, deviceId: number, payload: { confirm: boolean; disconnect_now: boolean }) =>
    api.post<DerpDeployResult>(`/derp/relays/${id}/devices/${deviceId}/revoke`, payload).then((r) => r.data),
  derpReauthorizeDevice: (id: number, deviceId: number, payload: { confirm: boolean }) =>
    api.post<DerpDeployResult>(`/derp/relays/${id}/devices/${deviceId}/reauthorize`, payload).then((r) => r.data),
  derpChanges: (id: number) => api.get<DerpChange[]>(`/derp/relays/${id}/changes`).then((r) => r.data),
  derpConfirmChange: (id: number, changeId: number, payload: { confirm: boolean; disconnect_now: boolean }) =>
    api.post<DerpDeployResult>(`/derp/relays/${id}/changes/${changeId}/confirm`, payload).then((r) => r.data),
  derpDismissChange: (id: number, changeId: number) =>
    api.post<DerpChange>(`/derp/relays/${id}/changes/${changeId}/dismiss`).then((r) => r.data),
  derpSaveSource: (id: number, payload: DerpSourceInput) =>
    api.put<DerpRelay>(`/derp/relays/${id}/tailscale-source`, payload).then((r) => r.data),
  derpRejectTest: (id: number) =>
    api.post<{ result: DerpCheckResult; relay: DerpRelay }>(`/derp/relays/${id}/tests/reject-random`).then((r) => r.data),
  derpRelayTest: (id: number) =>
    api.post<{ result: DerpRelayTestResult; relay: DerpRelay }>(`/derp/relays/${id}/tests/relay`).then((r) => r.data),
  derpAudits: (id: number) => api.get<DerpAudit[]>(`/derp/relays/${id}/audits`).then((r) => r.data),
  derpAlerts: (id: number) => api.get<DerpAlert[]>(`/derp/relays/${id}/alerts`).then((r) => r.data),
  derpAcknowledgeAlert: (id: number, alertId: number) =>
    api.post<DerpAlert>(`/derp/relays/${id}/alerts/${alertId}/acknowledge`).then((r) => r.data),
  derpAdmissionLog: (id: number) => api.get<DerpAdmissionLog>(`/derp/relays/${id}/admission-log`).then((r) => r.data),
  zoraxyConnection: (config?: AxiosRequestConfig) =>
    api.get<ZoraxyConnectionStatus>('/zoraxy/connection', config).then((r) => r.data),
  saveZoraxyConnection: (payload: ZoraxyConnectionPayload) =>
    api.put<ZoraxyConnectionStatus>('/zoraxy/connection', payload).then((r) => r.data),
  testZoraxyConnection: (payload?: ZoraxyConnectionTestPayload) =>
    api.post<ZoraxyConnectionTestResult>('/zoraxy/connection/test', payload || {}).then((r) => r.data),
  deleteZoraxyConnection: () =>
    api.delete<{ deleted: boolean }>('/zoraxy/connection').then((r) => r.data),
  zoraxyRules: (config?: AxiosRequestConfig) =>
    api.get<ZoraxyRuleListResponse>('/zoraxy/rules', config).then((r) => r.data),
  createZoraxyRule: (payload: ZoraxyRuleCreatePayload) =>
    api.post<ZoraxyRule>('/zoraxy/rules', payload).then((r) => r.data),
  updateZoraxyRule: (domain: string, payload: ZoraxyRuleUpdatePayload) =>
    api.put<ZoraxyRule>(`/zoraxy/rules/${encodeURIComponent(domain)}`, payload).then((r) => r.data),
  toggleZoraxyRule: (domain: string, enabled: boolean) =>
    api.post<ZoraxyRule>(`/zoraxy/rules/${encodeURIComponent(domain)}/toggle`, { enabled }).then((r) => r.data),
  deleteZoraxyRule: (domain: string) =>
    api.delete<{ domain: string; deleted: boolean }>(`/zoraxy/rules/${encodeURIComponent(domain)}`).then((r) => r.data),
  syncZoraxyDomains: (payload: { apply_mappings?: boolean; overwrite?: boolean } = {}) =>
    api.post<ZoraxySyncResponse>('/zoraxy/sync', payload).then((r) => r.data),
}
