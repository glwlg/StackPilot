import type { AxiosRequestConfig } from 'axios'
import { api } from './api'
import type { AppInstallRecommendation, AppInstance, AppTemplate, BackupRecord, BackupSchedule, ChatOpsResponse, ComposeConfig, ComposeConfigFile, ComposeProjectLogs, CredentialStatus, DockerContainer, DockerNetwork, DockerVolume, OperationRecord, OpsBatch, ServerCapability, SubscriptionRecord, TargetContext, TargetScope, User, VpsBootstrapRequest, VpsBootstrapResult, VpsInstallPlan, VpsInventoryDiff, VpsOperationRecord, VpsServerRecord, VpsSubscriptionUrl } from '@/types'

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
  overview: (scope?: TargetScope | null) => api.get('/overview', { params: targetParams(scope) }).then((r) => r.data),
  targetContext: (scope: TargetScope, requiredCapability?: string) =>
    api.get<TargetContext>('/targets/scope', { params: targetParams(scope, { required_capability: requiredCapability || undefined }) }).then((r) => r.data),
  targetServers: () => api.get<VpsServerRecord[]>('/targets/servers').then((r) => r.data),
  credentialStatus: (serverId: number) => api.get<CredentialStatus>(`/targets/servers/${serverId}/credential/status`).then((r) => r.data),
  saveCredential: (serverId: number, payload: { username: string; private_key: string; host_key_fingerprint?: string; trust_host_key?: boolean }) =>
    api.post<CredentialStatus>(`/targets/servers/${serverId}/credential`, payload).then((r) => r.data),
  confirmHostKey: (serverId: number, payload: { fingerprint: string }) =>
    api.post<CredentialStatus>(`/targets/servers/${serverId}/credential/host-key/confirm`, payload).then((r) => r.data),
  probeCapabilities: (serverId: number) =>
    api.post<{ server: VpsServerRecord; capabilities: ServerCapability[] }>(`/targets/servers/${serverId}/capabilities/probe`).then((r) => r.data),
  vpsServers: () => api.get<VpsServerRecord[]>('/vps/servers').then((r) => r.data),
  bootstrapVps: (payload: VpsBootstrapRequest) => api.post<VpsBootstrapResult>('/vps/bootstrap', payload).then((r) => r.data),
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
    api.post<{ operation: VpsOperationRecord; server: VpsServerRecord }>(`/vps/servers/${id}/operations`, payload).then((r) => r.data),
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
  pullImage: (image: string, scope?: TargetScope | null) => api.post('/docker/images/pull', { image }, { params: targetParams(scope) }).then((r) => r.data),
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
  removeComposeProject: (name: string, payload: { delete_manifest?: boolean } = {}, scope?: TargetScope | null) =>
    api.delete(`/docker/compose-projects/${encodeURIComponent(name)}`, { params: targetParams(scope), data: payload }).then((r) => r.data),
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
  appTemplate: (key: string, config?: AxiosRequestConfig) => api.get<AppTemplate>(`/marketplace/apps/${key}`, config).then((r) => r.data),
  appRecommendation: (key: string, scope: TargetScope) => api.get<AppInstallRecommendation>(`/marketplace/apps/${key}/recommendation`, { params: targetParams(scope) }).then((r) => r.data),
  createAppTemplate: (payload: {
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
  }) => api.post<AppTemplate>('/marketplace/apps', payload).then((r) => r.data),
  deleteAppTemplate: (key: string) => api.delete(`/marketplace/apps/${encodeURIComponent(key)}`).then((r) => r.data),
  installApp: (payload: { target_scope: TargetScope; app_key: string; name: string; host_port: number; data_path?: string; data_volume_name?: string; environment?: Record<string, string> }) =>
    api.post<{ instance_id?: number; url?: string; operation: OperationRecord }>('/marketplace/install', payload).then((r) => r.data),
  appOperations: (config?: AxiosRequestConfig) => api.get<OperationRecord[]>('/marketplace/operations', config).then((r) => r.data),
  appOperation: (id: number, config?: AxiosRequestConfig) => api.get<OperationRecord>(`/marketplace/operations/${id}`, config).then((r) => r.data),
  appInstances: (config?: AxiosRequestConfig) => api.get<AppInstance[]>('/marketplace/instances', config).then((r) => r.data),
  updateAppInstance: (id: number, version?: string) => api.post<{ instance_id: number; operation: OperationRecord }>(`/marketplace/instances/${id}/update`, { version }).then((r) => r.data),
  uninstallAppInstance: (id: number, delete_data: boolean) =>
    api.post<{ operation: OperationRecord }>(`/marketplace/instances/${id}/uninstall`, { delete_data }).then((r) => r.data),
  backupAppInstance: (id: number) => api.post<BackupRecord>(`/marketplace/instances/${id}/backup`).then((r) => r.data),
  monitoring: (includeContainerStats = false, scope?: TargetScope | null) => api.get('/monitoring', { params: targetParams(scope, { include_container_stats: includeContainerStats }) }).then((r) => r.data),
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
  createBackupSchedule: (payload: { name: string; target_type: string; target_id?: string | null; interval_minutes: number }) =>
    api.post<BackupSchedule>('/backups/schedules', payload).then((r) => r.data),
  updateBackupSchedule: (id: number, payload: { name?: string; interval_minutes?: number; status?: string }) =>
    api.patch<BackupSchedule>(`/backups/schedules/${id}`, payload).then((r) => r.data),
  deleteBackupSchedule: (id: number) => api.delete(`/backups/schedules/${id}`).then((r) => r.data),
  downloadBackup: (id: number, filename: string) =>
    api.get(`/backups/${id}/download`, { responseType: 'blob' }).then((r) => saveBlob(r.data, filenameFromPath(filename, `backup-${id}`))),
  backupPreview: (id: number) => api.get(`/backups/${id}/preview`).then((r) => r.data),
  restoreBackup: (id: number) => api.post<BackupRecord>(`/backups/${id}/restore`).then((r) => r.data),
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
  batches: () => api.get<OpsBatch[]>('/batches').then((r) => r.data),
  batch: (id: number) => api.get<OpsBatch>(`/batches/${id}`).then((r) => r.data),
  createBatch: (payload: { target_scope: TargetScope; operation_type: string; params?: Record<string, unknown>; concurrency?: number; confirmed?: boolean }) =>
    api.post<OpsBatch>('/batches', payload).then((r) => r.data),
  retryBatchFailed: (id: number) => api.post<OpsBatch>(`/batches/${id}/retry-failed`).then((r) => r.data),
  tasks: () => api.get<{ batches: OpsBatch[]; tasks: OperationRecord[] }>('/tasks').then((r) => r.data),
  chatops: (message: string, target_scope: TargetScope) => api.post<ChatOpsResponse>('/chatops/messages', { message, target_scope }).then((r) => r.data),
  approveChatopsConfirmation: (action: Record<string, unknown>) =>
    api.post<ChatOpsResponse>('/chatops/confirmations/approve', { action }).then((r) => r.data),
}
