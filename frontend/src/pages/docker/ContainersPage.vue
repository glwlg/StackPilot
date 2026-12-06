<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { AlertTriangle, CheckCircle2, Container, FileText, Layers, RefreshCw, Search, Terminal, Trash2 } from 'lucide-vue-next'
import ActionMenu from '@/components/shared/ActionMenu.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { containerBadgeStatus, containerDeleteNeedsForce, containerNeedsAttention, containerStatusLabel } from '@/components/docker/containerStatus'
import MetricCard from '@/components/shared/MetricCard.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import EmptyState from '@/components/shared/EmptyState.vue'
import ErrorState from '@/components/shared/ErrorState.vue'
import LoadingState from '@/components/shared/LoadingState.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { DOCKER_WORKSPACE_TABS } from '@/data/workspaceTabs'
import { useRouteQueryState } from '@/composables/useRouteQueryState'
import { formatBytes } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { notifySuccess } from '@/services/notifications'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { DockerContainer, TargetScope } from '@/types'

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
const pendingDelete = ref<{ container: DockerContainer; scope: TargetScope; scopeKey: string } | null>(null)
const deleteBusy = ref(false)
const deleteError = ref('')
let loadVersion = 0
let statsVersion = 0

useRouteQueryState('q', query, { defaultValue: '' })
useRouteQueryState('status', statusFilter, { defaultValue: 'all', allowedValues: ['all', 'abnormal', 'running', 'exited', 'created'] })
useRouteQueryState('compose', composeFilter, { defaultValue: '' })

const filteredContainers = computed(() => {
  const needle = query.value.trim().toLowerCase()
  const compose = composeFilter.value.trim()
  return containers.value
    .filter((container) => {
      const isAbnormal = containerNeedsAttention(container)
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

async function load(clearStatus = true) {
  const version = ++loadVersion
  const scope = target.scope
  loading.value = true
  statsLoading.value = false
  startScanTimer()
  error.value = ''
  if (clearStatus) status.value = ''
  if (!scope) {
    containers.value = []
    loading.value = false
    stopScanTimer()
    return
  }
  try {
    const result = await stackpilotApi.containers(false, scope)
    if (version !== loadVersion) return
    containers.value = result
    void refreshStats(version, scope)
  } catch (err) {
    if (version === loadVersion) error.value = formatError(err)
  } finally {
    if (version === loadVersion) {
      loading.value = false
      stopScanTimer()
    }
  }
}

async function refreshStats(version = loadVersion, scope = target.scope) {
  if (!scope) return
  const request = ++statsVersion
  statsLoading.value = true
  try {
    const result = await stackpilotApi.containers(true, scope)
    if (version === loadVersion && request === statsVersion) containers.value = result
  } catch (err) {
    if (version === loadVersion && request === statsVersion) error.value = formatError(err)
  } finally {
    if (version === loadVersion && request === statsVersion) statsLoading.value = false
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
  const exposed = Array.from(new Set(container.ports.filter((port) => port.host_port).map((port) => `${port.host_port}:${port.container}`)))
  if (!exposed.length) return '未暴露端口'
  return exposed.slice(0, 3).join('、') + (exposed.length > 3 ? ` 等 ${exposed.length} 个` : '')
}

function portChips(container: DockerContainer) {
  return Array.from(new Set(container.ports.filter((port) => port.host_port).map((port) => `${port.host_port}:${port.container}`))).slice(0, 4)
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

function openDelete(container: DockerContainer) {
  if (!target.scope || deleteBusy.value) return
  deleteError.value = ''
  pendingDelete.value = { container, scope: target.scope, scopeKey: target.scopeQuery }
}

function closeDelete() {
  if (!deleteBusy.value) {
    pendingDelete.value = null
    deleteError.value = ''
  }
}

const deleteMessage = computed(() => {
  const container = pendingDelete.value?.container
  if (!container) return ''
  const running = containerDeleteNeedsForce(container) ? '容器仍在运行、暂停或重启中，将强制删除，相关服务可能中断。' : ''
  const compose = container.compose_project ? `该容器属于 Compose 项目 ${container.compose_project}，重新启动项目时可能被重新创建。` : ''
  return `将删除容器 ${container.name}，容器的可写层会被删除，挂载的数据卷和宿主机目录会保留。${running}${compose}`
})

async function deleteContainer() {
  const pending = pendingDelete.value
  if (!pending || deleteBusy.value || pending.scopeKey !== target.scopeQuery) return
  deleteBusy.value = true
  deleteError.value = ''
  try {
    await stackpilotApi.removeContainer(pending.container.id, containerDeleteNeedsForce(pending.container), pending.scope)
    pendingDelete.value = null
    notifySuccess(`已删除容器：${pending.container.name}`)
    if (pending.scopeKey === target.scopeQuery) {
      containers.value = containers.value.filter((item) => item.id !== pending.container.id)
      await load(false)
    }
  } catch (err) {
    if (pending.scopeKey === target.scopeQuery) deleteError.value = formatError(err)
    else pendingDelete.value = null
  } finally {
    deleteBusy.value = false
  }
}

onMounted(load)
watch(() => target.scopeQuery, () => {
  if (!deleteBusy.value) closeDelete()
  containers.value = []
  void load()
})
onBeforeUnmount(stopScanTimer)
</script>

<template>
  <section class="page">
    <PageHeader title="容器" description="按 Compose 归属查看容器实时 CPU / 内存占用、暴露端口、日志与终端入口。">
      <span v-if="statsLoading" class="header-meta-stamp">资源统计更新中…</span>
      <button class="btn" type="button" @click="refreshStats()" :disabled="statsLoading || loading">
        <RefreshCw :size="16" :class="{ 'is-spinning': statsLoading }" aria-hidden="true" />
        刷新资源
      </button>
      <button class="btn" type="button" @click="load()" :disabled="loading">
        <RefreshCw :size="16" :class="{ 'is-spinning': loading }" aria-hidden="true" />
        刷新
      </button>
    </PageHeader>
    <WorkspaceTabs :items="DOCKER_WORKSPACE_TABS" aria-label="Docker 工作区" />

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

      <div v-if="containers.length" class="metric-grid metric-grid-compact">
        <MetricCard label="容器总数" :value="metrics.total" :icon="Container" tone="blue" note="当前筛选范围" />
        <MetricCard
          label="运行中"
          :value="metrics.running"
          :icon="CheckCircle2"
          tone="green"
          :note="metrics.total ? `在线率 ${Math.round((metrics.running / metrics.total) * 100)}%` : '暂无容器'"
        />
        <MetricCard label="Compose 归属" :value="metrics.compose" :icon="Layers" tone="black" note="关联编排栈" />
        <MetricCard
          label="健康状态"
          :value="metrics.abnormal ? `${metrics.abnormal} 异常` : '全部健康'"
          :icon="metrics.abnormal ? AlertTriangle : CheckCircle2"
          :tone="metrics.abnormal ? 'orange' : 'green'"
          :note="metrics.abnormal ? '健康检查失败优先置顶' : '无健康告警'"
        />
      </div>

      <section v-if="attentionContainers.length" class="panel health-panel health-panel-warning">
        <div class="health-copy">
          <StatusBadge status="warning" label="需优先处理" />
          <div>
            <h2>{{ attentionContainers.length }} 个容器存在健康检查异常</h2>
            <p>点击容器名称可进入详情页查看日志与诊断信息。</p>
          </div>
        </div>
        <div class="compose-attention-links">
          <RouterLink v-for="container in attentionContainers" :key="container.id" class="btn btn-small mono" :to="`/docker/containers/${container.id}`">
            {{ container.name }}
          </RouterLink>
        </div>
      </section>

      <section class="panel panel-flat">
        <div class="panel-header instances-toolbar-header">
          <div class="toolbar">
            <div class="segmented" role="tablist" aria-label="按容器状态筛选">
              <button type="button" :class="{ active: statusFilter === 'all' }" @click="statusFilter = 'all'">全部</button>
              <button type="button" :class="{ active: statusFilter === 'running' }" @click="statusFilter = 'running'">运行中</button>
              <button type="button" :class="{ active: statusFilter === 'abnormal' }" @click="statusFilter = 'abnormal'">需关注</button>
              <button type="button" :class="{ active: statusFilter === 'exited' }" @click="statusFilter = 'exited'">已退出</button>
            </div>
            <div v-if="composeFilter" class="filter-pill">
              <span>Compose：{{ composeFilter }}</span>
              <button class="btn btn-small" type="button" @click="clearRouteFilters">清除</button>
            </div>
          </div>
          <div class="toolbar">
            <div class="search-input-wrap">
              <Search :size="15" class="search-input-icon" aria-hidden="true" />
              <input v-model="query" class="input search-input-field" placeholder="搜索名称、镜像或项目…" aria-label="搜索容器" />
            </div>
            <span class="panel-count mono">{{ filteredContainers.length }}</span>
          </div>
        </div>

        <div v-if="groupedContainers.length" class="object-list container-card-list">
          <section v-for="group in groupedContainers" :key="group.key" class="object-group">
            <div class="object-group-header">
              <strong class="object-group-title mono">{{ group.label }}</strong>
              <div class="object-group-meta">
                <span class="chip mono">{{ group.running }} / {{ group.containers.length }} 运行</span>
                <span v-if="group.abnormal" class="chip">需关注 {{ group.abnormal }}</span>
              </div>
            </div>
            <article v-for="container in group.containers" :key="container.id" class="object-row" :class="{ 'object-row-warning': containerNeedsAttention(container) }">
              <div class="object-main">
                <StatusBadge :status="containerBadgeStatus(container)" :label="containerStatusLabel(container)" />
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
                  <span v-if="container.stats.memory_usage" class="muted resource-signal-detail mono">{{ formatBytes(container.stats.memory_usage) }}</span>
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
                <button class="btn btn-small btn-ghost-danger" type="button" :disabled="deleteBusy" :aria-label="`删除容器 ${container.name}`" @click="openDelete(container)"><Trash2 :size="14" aria-hidden="true" />删除</button>
                <ActionMenu label="更多">
                  <RouterLink class="btn" :to="`/docker/containers/${container.id}#logs`"><FileText :size="15" aria-hidden="true" />日志</RouterLink>
                  <RouterLink v-if="container.status === 'running'" class="btn" :to="`/docker/containers/${container.id}/terminal`"><Terminal :size="15" aria-hidden="true" />终端</RouterLink>
                </ActionMenu>
              </div>
            </article>
          </section>
        </div>
        <EmptyState v-if="!loading && !containers.length && !error" title="未发现容器" description="Docker 当前没有容器。镜像和网络仍可在对应页面查看。" />
        <EmptyState v-else-if="containers.length && !filteredContainers.length" title="没有匹配的容器" description="调整搜索关键词或状态筛选后再试。" />
      </section>
      <ActionConfirmDialog
        :open="Boolean(pendingDelete)"
        title="删除容器"
        :message="deleteMessage"
        confirm-label="删除容器"
        busy-label="正在删除"
        danger
        :busy="deleteBusy"
        @close="closeDelete"
        @confirm="deleteContainer"
      >
        <div v-if="deleteError" class="alert alert-danger">{{ deleteError }}</div>
      </ActionConfirmDialog>
    </TargetCapabilityGate>
  </section>
</template>
