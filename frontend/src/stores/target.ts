import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { stackpilotApi, targetScopeParam } from '@/services/stackpilot'
import type { ServerCapability, TargetContext, TargetScope, VpsServerRecord } from '@/types'

export const useTargetStore = defineStore('target', () => {
  const servers = ref<VpsServerRecord[]>([])
  const scope = ref<TargetScope | null>(null)
  const context = ref<TargetContext | null>(null)
  const loading = ref(false)
  const error = ref('')
  let contextVersion = 0

  const scopeQuery = computed(() => targetScopeParam(scope.value))
  const selectedServers = computed(() => {
    if (!scope.value) return []
    if (context.value?.servers?.length) return context.value.servers
    if (scope.value.type === 'server') return servers.value.filter((server) => server.id === scope.value?.server_id)
    if (scope.value.type === 'manual') {
      const ids = new Set(scope.value.server_ids || [])
      return servers.value.filter((server) => ids.has(server.id))
    }
    if (scope.value.type === 'all-online') return servers.value.filter((server) => server.status === 'online' || server.ssh_status === 'available')
    return []
  })
  const isMultiTarget = computed(() => selectedServers.value.length > 1 || scope.value?.type === 'manual' || scope.value?.type === 'all-online')
  const targetLabel = computed(() => {
    if (!scope.value) return '未选择目标'
    if (scope.value.type === 'server') return selectedServers.value[0]?.name || '单台服务器'
    if (scope.value.type === 'manual') return `手动选择 ${selectedServers.value.length} 台`
    if (scope.value.type === 'all-online') return `全部在线 ${selectedServers.value.length} 台`
    return '不可用的目标范围'
  })

  async function loadServers() {
    loading.value = true
    error.value = ''
    try {
      servers.value = await stackpilotApi.targetServers()
      if (!scope.value) {
        const deploymentHost = servers.value.find((server) => server.auth_type === 'local-docker-socket')
        if (deploymentHost) setScope({ type: 'server', server_id: deploymentHost.id })
      }
    } catch (err) {
      error.value = err instanceof Error ? err.message : '服务器列表读取失败'
    } finally {
      loading.value = false
    }
  }

  async function refreshContext(requiredCapability?: string) {
    const version = ++contextVersion
    if (!scope.value) {
      context.value = null
      return null
    }
    try {
      const nextContext = await stackpilotApi.targetContext(scope.value, requiredCapability)
      if (version !== contextVersion) return context.value
      context.value = nextContext
      return context.value
    } catch (err) {
      if (version !== contextVersion) return context.value
      error.value = err instanceof Error ? err.message : '目标状态读取失败'
      context.value = null
      return null
    }
  }

  function setScope(next: TargetScope | null) {
    contextVersion += 1
    scope.value = normalizeScope(next)
    context.value = null
  }

  function capabilityFor(serverId: number, key: string): ServerCapability | null {
    const rows = context.value?.capabilities?.[String(serverId)] || []
    return rows.find((item) => item.key === key) || null
  }

  function hasCapability(key: string) {
    const targets = selectedServers.value
    if (!targets.length) return false
    return targets.every((server) => {
      const capability = capabilityFor(server.id, key)
      return capability?.status === 'available' || capability?.status === 'ready'
    })
  }

  return {
    servers,
    scope,
    context,
    loading,
    error,
    scopeQuery,
    selectedServers,
    isMultiTarget,
    targetLabel,
    loadServers,
    refreshContext,
    setScope,
    capabilityFor,
    hasCapability,
  }
})

export function parseTargetQuery(raw: unknown): TargetScope | null {
  const value = Array.isArray(raw) ? raw[0] : raw
  const text = String(value || '').trim()
  if (!text) return null
  if (text === 'all-online') return { type: 'all-online' }
  if (text.startsWith('server:')) {
    const id = Number(text.slice('server:'.length))
    return Number.isFinite(id) && id > 0 ? { type: 'server', server_id: id } : null
  }
  if (text.startsWith('manual:')) {
    const ids = text
      .slice('manual:'.length)
      .split(',')
      .map((part) => Number(part.trim()))
      .filter((id) => Number.isFinite(id) && id > 0)
    return ids.length ? { type: 'manual', server_ids: Array.from(new Set(ids)) } : null
  }
  if (text.startsWith('group:')) return { type: 'group', group_id: Number(text.slice('group:'.length)) }
  if (text.startsWith('tags:')) return { type: 'tags', tags: text.slice('tags:'.length) }
  return null
}

function normalizeScope(scope: TargetScope | null): TargetScope | null {
  if (!scope) return null
  if (scope.type === 'server') return scope.server_id ? { type: 'server', server_id: Number(scope.server_id) } : null
  if (scope.type === 'manual') return { type: 'manual', server_ids: Array.from(new Set((scope.server_ids || []).map(Number).filter(Boolean))) }
  if (scope.type === 'all-online') return { type: 'all-online' }
  if (scope.type === 'group') return { type: 'group', group_id: scope.group_id }
  if (scope.type === 'tags') return { type: 'tags', tags: scope.tags || '' }
  return null
}
