import { api } from './api'
import type { AppInstallRecommendation, AppInstance, AppTemplate, BackupRecord, BackupSchedule, ChatOpsResponse, ComposeConfig, ComposeConfigFile, ComposeProjectLogs, DockerContainer, DockerNetwork, DockerVolume, OperationRecord, SubscriptionRecord, User, VpsBootstrapRequest, VpsBootstrapResult, VpsInstallPlan, VpsInventoryDiff, VpsOperationRecord, VpsServerRecord } from '@/types'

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

export const stackpilotApi = {
  bootstrapStatus: () => api.get<{ initialized: boolean }>('/bootstrap/status').then((r) => r.data),
  bootstrap: (payload: { email: string; display_name: string; password: string }) =>
    api.post<{ access_token: string; user: User }>('/bootstrap', payload).then((r) => r.data),
  login: (payload: { email: string; password: string }) =>
    api.post<{ access_token: string; user: User }>('/auth/login', payload).then((r) => r.data),
  me: () => api.get<User>('/auth/me').then((r) => r.data),
  overview: () => api.get('/overview').then((r) => r.data),
  vpsServers: () => api.get<VpsServerRecord[]>('/vps/servers').then((r) => r.data),
  bootstrapVps: (payload: VpsBootstrapRequest) => api.post<VpsBootstrapResult>('/vps/bootstrap', payload).then((r) => r.data),
  createVpsServer: (payload: Partial<VpsServerRecord>) => api.post<VpsServerRecord>('/vps/servers', payload).then((r) => r.data),
  updateVpsServer: (id: number, payload: Partial<VpsServerRecord>) => api.patch<VpsServerRecord>(`/vps/servers/${id}`, payload).then((r) => r.data),
  deleteVpsServer: (id: number) => api.delete(`/vps/servers/${id}`).then((r) => r.data),
  checkVpsServer: (id: number) => api.post<{ server: VpsServerRecord; check: Record<string, unknown> }>(`/vps/servers/${id}/check`).then((r) => r.data),
  vpsInventoryDiff: () => api.get<VpsInventoryDiff>('/vps/inventory/diff').then((r) => r.data),
  syncVpsInventory: (payload: { names?: string[]; path?: string | null } = {}) =>
    api.post<{ created: number; updated: number; skipped: number; diff: VpsInventoryDiff }>('/vps/inventory/sync', payload).then((r) => r.data),
  vpsOperations: (id: number) => api.get<VpsOperationRecord[]>(`/vps/servers/${id}/operations`).then((r) => r.data),
  createVpsOperation: (id: number, payload: { operation_type: string; confirm?: boolean; config?: Record<string, unknown> }) =>
    api.post<{ operation: VpsOperationRecord; server: VpsServerRecord }>(`/vps/servers/${id}/operations`, payload).then((r) => r.data),
  createVpsInstallPlan: (payload: { server_id: number; config: Record<string, unknown> }) =>
    api.post<VpsInstallPlan>('/vps/install-plan', payload).then((r) => r.data),
  dockerSummary: () => api.get('/docker/summary').then((r) => r.data),
  containers: (includeStats = false) => api.get<DockerContainer[]>('/docker/containers', { params: { include_stats: includeStats } }).then((r) => r.data),
  container: (id: string) => api.get<DockerContainer>(`/docker/containers/${id}`).then((r) => r.data),
  containerLogs: (id: string, tail = 300) =>
    api.get<{ logs: string }>(`/docker/containers/${id}/logs`, { params: { tail } }).then((r) => r.data),
  containerAction: (id: string, action: 'start' | 'stop' | 'restart') =>
    api.post<DockerContainer>(`/docker/containers/${id}/actions`, { action }).then((r) => r.data),
  removeContainer: (id: string, force = false) =>
    api.delete(`/docker/containers/${id}`, { data: { force } }).then((r) => r.data),
  images: () => api.get('/docker/images').then((r) => r.data),
  imageCleanupPlan: () => api.get('/docker/images/cleanup-plan').then((r) => r.data),
  pullImage: (image: string) => api.post('/docker/images/pull', { image }).then((r) => r.data),
  removeImage: (id: string, force = false) =>
    api.delete(`/docker/images/${encodeURIComponent(id)}`, { data: { force } }).then((r) => r.data),
  removeImages: (imageIds: string[], force = false) =>
    api.delete('/docker/images', { data: { image_ids: imageIds, force } }).then((r) => r.data),
  volumes: () => api.get<DockerVolume[]>('/docker/volumes').then((r) => r.data),
  removeVolume: (name: string, force = false) =>
    api.delete(`/docker/volumes/${encodeURIComponent(name)}`, { data: { force } }).then((r) => r.data),
  removeVolumes: (volumeNames: string[], force = false) =>
    api.delete('/docker/volumes', { data: { volume_names: volumeNames, force } }).then((r) => r.data),
  networks: () => api.get<DockerNetwork[]>('/docker/networks').then((r) => r.data),
  removeNetwork: (id: string) => api.delete(`/docker/networks/${encodeURIComponent(id)}`).then((r) => r.data),
  removeNetworks: (networkIds: string[]) => api.delete('/docker/networks', { data: { network_ids: networkIds } }).then((r) => r.data),
  composeProjects: () => api.get('/docker/compose-projects').then((r) => r.data),
  composeFiles: (name: string) => api.get<ComposeConfigFile[]>(`/docker/compose-projects/${encodeURIComponent(name)}/files`).then((r) => r.data),
  composeConfig: (name: string, path?: string) => api.get<ComposeConfig>(`/docker/compose-projects/${encodeURIComponent(name)}/config`, { params: { path: path || undefined } }).then((r) => r.data),
  saveComposeConfig: (name: string, payload: { content: string; config_path?: string; baseline_sha256?: string }) =>
    api.put(`/docker/compose-projects/${encodeURIComponent(name)}/config`, payload).then((r) => r.data),
  composeUpdatePlan: (name: string) => api.get(`/docker/compose-projects/${encodeURIComponent(name)}/update-plan`).then((r) => r.data),
  composeProjectAction: (name: string, action: 'up' | 'down' | 'restart') =>
    api.post(`/docker/compose-projects/${encodeURIComponent(name)}/actions`, { action }).then((r) => r.data),
  removeComposeProject: (name: string, payload: { delete_manifest?: boolean } = {}) =>
    api.delete(`/docker/compose-projects/${encodeURIComponent(name)}`, { data: payload }).then((r) => r.data),
  composeProjectLogs: (
    name: string,
    params: { tail?: number; q?: string; service?: string; container?: string; since?: string; until?: string } = {},
  ) =>
    api
      .get<ComposeProjectLogs>(`/docker/compose-projects/${encodeURIComponent(name)}/logs`, {
        params: {
          tail: params.tail,
          q: params.q || undefined,
          service: params.service || undefined,
          container: params.container || undefined,
          since: params.since || undefined,
          until: params.until || undefined,
        },
      })
      .then((r) => r.data),
  appTemplates: () => api.get<AppTemplate[]>('/marketplace/apps').then((r) => r.data),
  appTemplate: (key: string) => api.get<AppTemplate>(`/marketplace/apps/${key}`).then((r) => r.data),
  appRecommendation: (key: string) => api.get<AppInstallRecommendation>(`/marketplace/apps/${key}/recommendation`).then((r) => r.data),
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
  installApp: (payload: { app_key: string; name: string; host_port: number; data_path?: string; data_volume_name?: string }) =>
    api.post<{ instance_id: number; url: string; operation: OperationRecord }>('/marketplace/install', payload).then((r) => r.data),
  appInstances: () => api.get<AppInstance[]>('/marketplace/instances').then((r) => r.data),
  updateAppInstance: (id: number) => api.post<{ instance_id: number; operation: OperationRecord }>(`/marketplace/instances/${id}/update`).then((r) => r.data),
  uninstallAppInstance: (id: number, delete_data: boolean) =>
    api.post<{ operation: OperationRecord }>(`/marketplace/instances/${id}/uninstall`, { delete_data }).then((r) => r.data),
  backupAppInstance: (id: number) => api.post<BackupRecord>(`/marketplace/instances/${id}/backup`).then((r) => r.data),
  monitoring: (includeContainerStats = false) => api.get('/monitoring', { params: { include_container_stats: includeContainerStats } }).then((r) => r.data),
  files: (path = '') => api.get('/files', { params: { path } }).then((r) => r.data),
  readFile: (path: string) => api.get('/files/read', { params: { path } }).then((r) => r.data),
  filePermissions: (path: string) => api.get('/files/permissions', { params: { path } }).then((r) => r.data),
  chmodFile: (path: string, mode: string) => api.post('/files/permissions', { path, mode }).then((r) => r.data),
  fileFavorites: () => api.get('/files/favorites').then((r) => r.data),
  addFileFavorite: (path: string, name = '') => api.post('/files/favorites', { path, name }).then((r) => r.data),
  deleteFileFavorite: (id: number) => api.delete(`/files/favorites/${id}`).then((r) => r.data),
  largeFiles: (path = '', min_size = 10485760, limit = 50) => api.get('/files/large', { params: { path, min_size, limit } }).then((r) => r.data),
  downloadFile: (path: string) =>
    api.get('/files/download', { params: { path }, responseType: 'blob' }).then((r) => saveBlob(r.data, filenameFromPath(path))),
  writeFile: (payload: { path: string; content: string }) => api.put('/files/write', payload).then((r) => r.data),
  createDirectory: (path: string) => api.post('/files/directories', { path }).then((r) => r.data),
  uploadFile: (path: string, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api.post('/files/upload', form, { params: { path }, headers: { 'Content-Type': 'multipart/form-data' } }).then((r) => r.data)
  },
  deleteFile: (path: string) => api.delete('/files', { data: { path } }).then((r) => r.data),
  renameFile: (path: string, new_name: string) => api.post('/files/rename', { path, new_name }).then((r) => r.data),
  moveFile: (path: string, destination: string) => api.post('/files/move', { path, destination }).then((r) => r.data),
  copyFile: (path: string, destination: string) => api.post('/files/copy', { path, destination }).then((r) => r.data),
  searchFiles: (q: string, path = '', limit = 100) => api.get('/files/search', { params: { q, path, limit } }).then((r) => r.data),
  archiveFile: (path: string) => api.post('/files/archive', { path }).then((r) => r.data),
  extractFile: (path: string) => api.post('/files/extract', { path }).then((r) => r.data),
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
  chatops: (message: string) => api.post<ChatOpsResponse>('/chatops/messages', { message }).then((r) => r.data),
  approveChatopsConfirmation: (action: Record<string, unknown>) =>
    api.post<ChatOpsResponse>('/chatops/confirmations/approve', { action }).then((r) => r.data),
}
