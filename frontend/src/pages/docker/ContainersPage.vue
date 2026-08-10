<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { FileText, RefreshCw, Search, Terminal } from 'lucide-vue-next'
import ActionMenu from '@/components/shared/ActionMenu.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import EmptyState from '@/components/shared/EmptyState.vue'
import ErrorState from '@/components/shared/ErrorState.vue'
import LoadingState from '@/components/shared/LoadingState.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { useRouteQueryState } from '@/composables/useRouteQueryState'
import { formatBytes } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { DockerContainer } from '@/types'

const target = useTargetStore()
const containers = ref<DockerContainer[]>([])
const error = ref('')
const status = ref('')
const loading = ref(false)
const statsLoading = ref(false)
const query = ref('')
const statusFilter = ref('all')
const composeFilter = ref('')
const elapsedSeconds = ref(0)
const scanTimer = ref<number | null>(null)

useRouteQueryState('q', query, { defaultValue: '' })
useRouteQueryState('status', statusFilter, { defaultValue: 'all', allowedValues: ['all', 'abnormal', 'running', 'exited', 'created'] })
useRouteQueryState('compose', composeFilter, { defaultValue: '' })

const filteredContainers = computed(() => {
  const needle = query.value.trim().toLowerCase()
  const compose = composeFilter.value.trim()
  return containers.value
    .filter((container) => {
    const isAbnormal = container.status !== 'running' || container.health === 'unhealthy'
    const matchesStatus = statusFilter.value === 'all' || statusFilter.value === container.status || (statusFilter.value === 'abnormal' && isAbnormal)
    const matchesCompose = !compose || container.compose_project === compose
    const haystack = [container.name, container.image, container.compose_project || '', container.compose_service || ''].join(' ').toLowerCase()
    return matchesCompose && matchesStatus && (!needle || haystack.includes(needle))
  })
    .sort((a, b) => Number(containerNeedsAttention(b)) - Number(containerNeedsAttention(a)) || a.name.localeCompare(b.name))
})

const hasRouteFilter = computed(() => Boolean(composeFilter.value || statusFilter.value !== 'all'))
const routeScopedContainers = computed(() => {
  const compose = composeFilter.value.trim()
  return containers.value.filter((container) => {
    const isAbnormal = containerNeedsAttention(container)
    const matchesStatus = statusFilter.value === 'all' || statusFilter.value === container.status || (statusFilter.value === 'abnormal' && isAbnormal)
    const matchesCompose = !compose || container.compose_project === compose
    return matchesCompose && matchesStatus
  })
})
const summaryContainers = computed(() => (hasRouteFilter.value ? routeScopedContainers.value : containers.value))

const metrics = computed(() => ({
  total: summaryContainers.value.length,
  running: summaryContainers.value.filter((container) => container.status === 'running').length,
  abnormal: summaryContainers.value.filter(containerNeedsAttention).length,
  compose: new Set(summaryContainers.value.map((container) => container.compose_project).filter(Boolean)).size,
}))

const attentionContainers = computed(() => summaryContainers.value.filter(containerNeedsAttention).slice(0, 5))
const globalAttentionCount = computed(() => containers.value.filter(containerNeedsAttention).length)
const outOfScopeAttentionCount = computed(() => Math.max(0, globalAttentionCount.value - summaryContainers.value.filter(containerNeedsAttention).length))
const summaryDescription = computed(() => {
  if (composeFilter.value) return `当前范围：Compose ${composeFilter.value}。`
  if (statusFilter.value === 'abnormal') return '当前范围：需关注容器。'
  if (statusFilter.value !== 'all') return `当前范围：${statusFilter.value} 容器。`
  return '按 Compose 项目聚合容器，优先呈现退出、健康异常和需要查看日志的对象。'
})
const groupedContainers = computed(() => {
  const groups = new Map<string, { key: string; label: string; containers: DockerContainer[]; abnormal: number; running: number }>()
  for (const container of filteredContainers.value) {
    const key = container.compose_project || '__standalone__'
    const group = groups.get(key) || {
      key,
      label: container.compose_project || '独立容器',
      containers: [],
      abnormal: 0,
      running: 0,
    }
    group.containers.push(container)
    if (containerNeedsAttention(container)) group.abnormal += 1
    if (container.status === 'running') group.running += 1
    groups.set(key, group)
  }
  return Array.from(groups.values()).sort((a, b) => b.abnormal - a.abnormal || a.label.localeCompare(b.label))
})
const logsRouteForCurrentScope = computed(() => {
  const visibleContainers = filteredContainers.value
  const target = visibleContainers.length === 1 ? visibleContainers[0] : attentionContainers.value[0] || visibleContainers[0] || summaryContainers.value[0] || containers.value[0]
  return target ? `/docker/containers/${target.id}#logs` : ''
})
const logsActionLabel = computed(() => {
  if (filteredContainers.value.length === 1) return '查看容器日志'
  return '查看容器日志'
})

async function load(clearStatus = true) {
  loading.value = true
  startScanTimer()
  error.value = ''
  if (clearStatus) status.value = ''
  if (!target.scope) {
    containers.value = []
    loading.value = false
    stopScanTimer()
    return
  }
  try {
    containers.value = await stackpilotApi.containers(false, target.scope)
    void refreshStats()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
    stopScanTimer()
  }
}

async function refreshStats() {
  statsLoading.value = true
  try {
    if (!target.scope) return
    containers.value = await stackpilotApi.containers(true, target.scope)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    statsLoading.value = false
  }
}

function startScanTimer() {
  elapsedSeconds.value = 0
  if (scanTimer.value) window.clearInterval(scanTimer.value)
  scanTimer.value = window.setInterval(() => {
    elapsedSeconds.value += 1
  }, 1000)
}

function stopScanTimer() {
  if (scanTimer.value) {
    window.clearInterval(scanTimer.value)
    scanTimer.value = null
  }
}

function hostPorts(container: DockerContainer) {
  const exposed = container.ports.filter((port) => port.host_port).map((port) => `${port.host_port}:${port.container}`)
  if (!exposed.length) return '未暴露端口'
  return exposed.slice(0, 3).join('、') + (exposed.length > 3 ? ` 等 ${exposed.length} 个` : '')
}

function portChips(container: DockerContainer) {
  return container.ports.filter((port) => port.host_port).slice(0, 4).map((port) => `${port.host_port}:${port.container}`)
}

function imageName(image: string) {
  const atDigest = image.split('@')[0] || image
  const parts = atDigest.split(':')
  return parts.length > 1 ? parts.slice(0, -1).join(':') : atDigest
}

function imageTag(image: string) {
  const atDigest = image.includes('@') ? image.split('@')[1]?.slice(0, 12) : ''
  if (atDigest) return `@${atDigest}`
  const parts = image.split(':')
  return parts.length > 1 ? parts[parts.length - 1] : 'latest'
}

function statsText(value?: number | null) {
  return value == null ? '未采集' : `${value}%`
}

function containerNeedsAttention(container: DockerContainer) {
  return container.status !== 'running' || container.health === 'unhealthy'
}

function riskLabel(container: DockerContainer) {
  if (container.health === 'unhealthy') return '健康检查失败'
  if (container.status !== 'running') return '未运行'
  return '正常'
}

function riskStatus(container: DockerContainer) {
  if (container.health === 'unhealthy') return 'failed'
  if (container.status !== 'running') return 'warning'
  return 'running'
}

function statsState(container: DockerContainer) {
  if (container.stats.cpu_percent == null && container.stats.memory_percent == null) {
    return statsLoading.value ? '正在采集资源' : '未采集资源'
  }
  return `CPU ${statsText(container.stats.cpu_percent)} · 内存 ${statsText(container.stats.memory_percent)}`
}

function resourceWidth(value?: number | null) {
  if (value == null) return 0
  return Math.max(0, Math.min(100, value))
}

function resourceTone(value?: number | null) {
  if (value == null) return 'ok'
  if (value >= 90) return 'danger'
  if (value >= 75) return 'warning'
  return 'ok'
}

function clearRouteFilters() {
  composeFilter.value = ''
  statusFilter.value = 'all'
}

onMounted(load)
watch(() => target.scopeQuery, () => load())
onBeforeUnmount(stopScanTimer)
</script>

<template>
  <section class="page">
    <PageHeader title="容器" description="查看容器状态、端口、资源占用和 Compose 归属。">
      <span v-if="statsLoading" class="muted">资源统计更新中</span>
      <button class="btn" type="button" @click="refreshStats" :disabled="statsLoading || loading">
        <RefreshCw :size="17" />
        资源统计
      </button>
      <button class="btn" type="button" @click="load()" :disabled="loading">
        <RefreshCw :size="17" />
        刷新
      </button>
    </PageHeader>
    <ErrorState v-if="error" title="容器扫描失败" :message="error">
      <button class="btn" type="button" @click="load()">重试</button>
    </ErrorState>
    <div v-if="status" class="alert">{{ status }}</div>
    <TargetCapabilityGate capability="docker" single>
    <LoadingState
      v-if="loading && !containers.length"
      title="正在扫描容器"
      description="正在读取 Docker 容器、端口、Compose 标签和资源统计。"
      stage="Docker API"
      :elapsed-seconds="elapsedSeconds"
    />
    <section v-if="containers.length" class="docker-compose-hero">
      <div class="docker-hero-copy">
        <StatusBadge :status="metrics.abnormal ? 'warning' : 'running'" :label="metrics.abnormal ? '需要关注' : '运行稳定'" />
        <h2>{{ metrics.running }} / {{ metrics.total }} 容器运行中</h2>
        <p>{{ summaryDescription }}</p>
        <div class="docker-hero-stats">
          <div><span>容器</span><strong>{{ metrics.total }}</strong></div>
          <div><span>运行中</span><strong>{{ metrics.running }}</strong></div>
          <div><span>需关注</span><strong>{{ metrics.abnormal }}</strong></div>
          <div><span>Compose</span><strong>{{ metrics.compose }}</strong></div>
        </div>
      </div>
      <div class="docker-focus-panel">
        <div class="docker-focus-head">
          <strong>{{ attentionContainers.length ? '优先处理容器' : '运行面稳定' }}</strong>
          <RouterLink v-if="logsRouteForCurrentScope" class="btn" :to="logsRouteForCurrentScope">{{ logsActionLabel }}</RouterLink>
        </div>
        <div v-if="attentionContainers.length" class="stack-sm">
          <RouterLink v-for="container in attentionContainers" :key="container.id" class="docker-focus-item" :to="`/docker/containers/${container.id}`">
            <span class="text-ellipsis">{{ container.name }}</span>
            <StatusBadge :status="riskStatus(container)" :label="riskLabel(container)" />
          </RouterLink>
        </div>
        <div v-else class="docker-focus-empty">
          <span>当前没有退出或健康异常容器。</span>
        </div>
        <div v-if="hasRouteFilter && outOfScopeAttentionCount" class="docker-focus-note">
          全局另有 {{ outOfScopeAttentionCount }} 个需关注容器
        </div>
      </div>
    </section>
    <section class="panel panel-flat">
      <div class="panel-header">
        <h2 class="panel-title">容器列表</h2>
        <span class="muted">{{ filteredContainers.length }} 个匹配</span>
      </div>
      <div class="container-filter-bar">
        <div v-if="hasRouteFilter" class="filter-pill container-filter-pill">
          <span v-if="composeFilter">Compose：{{ composeFilter }}</span>
          <span v-if="statusFilter !== 'all'">{{ statusFilter === 'abnormal' ? '需关注' : statusFilter }}</span>
          <button class="btn btn-small" type="button" @click="clearRouteFilters">清除</button>
        </div>
        <div class="field">
          <label>搜索</label>
          <div class="toolbar input-with-icon">
            <Search :size="16" class="muted" />
            <input v-model="query" class="input" placeholder="名称、镜像或项目" />
          </div>
        </div>
        <div class="field">
          <label>状态</label>
          <select v-model="statusFilter" class="select">
            <option value="all">全部</option>
            <option value="abnormal">需关注</option>
            <option value="running">运行中</option>
            <option value="exited">已退出</option>
            <option value="created">已创建</option>
          </select>
        </div>
      </div>
      <div v-if="groupedContainers.length" class="object-list container-card-list">
        <section v-for="group in groupedContainers" :key="group.key" class="object-group">
          <div class="object-group-header">
            <strong class="object-group-title">{{ group.label }}</strong>
            <div class="object-group-meta">
              <span class="chip">{{ group.running }} 运行</span>
              <span v-if="group.abnormal" class="chip">需关注 {{ group.abnormal }}</span>
              <span class="chip">{{ group.containers.length }} 容器</span>
            </div>
          </div>
          <article v-for="container in group.containers" :key="container.id" class="object-row" :class="{ 'object-row-warning': containerNeedsAttention(container) }">
            <div class="object-main">
              <StatusBadge :status="riskStatus(container)" :label="riskLabel(container)" />
              <div class="stack-xs min-w-0">
                <RouterLink class="object-title" :to="`/docker/containers/${container.id}`">{{ container.name }}</RouterLink>
                <div class="docker-image">
                  <strong>{{ imageName(container.image) }}</strong>
                  <span class="mono">{{ container.short_id }} · {{ imageTag(container.image) }}</span>
                </div>
              </div>
            </div>
            <div class="object-meta object-meta-resource">
              <span class="meta-label">资源</span>
              <div v-if="container.stats.cpu_percent != null || container.stats.memory_percent != null" class="resource-signal">
                <div class="resource-signal-line">
                  <span>CPU</span>
                  <strong class="mono">{{ statsText(container.stats.cpu_percent) }}</strong>
                  <span class="resource-signal-track">
                    <span
                      class="resource-signal-fill"
                      :class="`resource-${resourceTone(container.stats.cpu_percent)}`"
                      :style="{ width: `${resourceWidth(container.stats.cpu_percent)}%` }"
                    />
                  </span>
                </div>
                <div class="resource-signal-line">
                  <span>内存</span>
                  <strong class="mono">{{ statsText(container.stats.memory_percent) }}</strong>
                  <span class="resource-signal-track">
                    <span
                      class="resource-signal-fill"
                      :class="`resource-${resourceTone(container.stats.memory_percent)}`"
                      :style="{ width: `${resourceWidth(container.stats.memory_percent)}%` }"
                    />
                  </span>
                </div>
                <span v-if="container.stats.memory_usage" class="muted resource-signal-detail">{{ formatBytes(container.stats.memory_usage) }}</span>
              </div>
              <strong v-else class="resource-signal-muted">{{ statsState(container) }}</strong>
            </div>
            <div class="object-meta">
              <span class="meta-label">端口</span>
              <div v-if="portChips(container).length" class="chip-list chip-list-compact">
                <span v-for="port in portChips(container)" :key="`${container.id}:${port}`" class="chip mono">{{ port }}</span>
              </div>
              <strong v-else class="muted">{{ hostPorts(container) }}</strong>
            </div>
            <div class="object-meta">
              <span class="meta-label">服务</span>
              <strong class="text-ellipsis">{{ container.compose_service || '独立容器' }}</strong>
            </div>
            <div class="object-actions object-actions-sticky">
              <RouterLink class="btn btn-small" :to="`/docker/containers/${container.id}`">详情</RouterLink>
              <ActionMenu label="更多">
                <RouterLink class="btn" :to="`/docker/containers/${container.id}#logs`"><FileText :size="15" />日志</RouterLink>
                <RouterLink v-if="container.status === 'running'" class="btn" :to="`/docker/containers/${container.id}/terminal`"><Terminal :size="15" />终端</RouterLink>
              </ActionMenu>
            </div>
          </article>
        </section>
      </div>
      <EmptyState v-if="!loading && !containers.length && !error" title="未发现容器" description="Docker 当前没有容器。镜像和网络仍可在对应页面查看。" />
      <EmptyState v-else-if="containers.length && !filteredContainers.length" title="没有匹配的容器" description="调整搜索关键词或状态筛选后再试。" />
    </section>
    </TargetCapabilityGate>
  </section>
</template>
