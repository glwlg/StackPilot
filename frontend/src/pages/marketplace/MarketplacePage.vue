<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Activity,
  Box,
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Gauge,
  Layers,
  Package,
  PackageSearch,
  Pencil,
  PlayCircle,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
} from 'lucide-vue-next'
import AppInstallDialog from '@/components/marketplace/AppInstallDialog.vue'
import ComposeTemplateInstallDialog from '@/components/marketplace/ComposeTemplateInstallDialog.vue'
import BrandLogo from '@/components/marketplace/BrandLogo.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { useRouteQueryState } from '@/composables/useRouteQueryState'
import { stackpilotApi } from '@/services/stackpilot'
import { formatError } from '@/services/api'
import { useTargetStore } from '@/stores/target'
import {
  domainHostForInstance,
  domainUrlForInstance,
  lanAddressLabelForInstance,
  lanUrlForInstance,
  launchUrlForInstance,
  logoKeyForInstance,
  portSummaryForInstance,
} from '@/utils/appRuntime'
import type { AppInstance, AppTemplate, OperationRecord, OperationStep } from '@/types'

const route = useRoute()
const router = useRouter()
const target = useTargetStore()
const apps = ref<AppTemplate[]>([])
const instances = ref<AppInstance[]>([])
const operations = ref<OperationRecord[]>([])
const error = ref('')
const query = ref('')
const category = ref('all')
const sortKey = ref('default')
const sourceFilter = ref('all')
const runtimeFilter = ref('all')
const loading = ref(false)
const deleting = ref<AppTemplate | null>(null)
const installingApp = ref<AppTemplate | null>(null)
const pageSize = ref(10)
const currentPage = ref(1)
const categoryTabScroller = ref<HTMLElement | null>(null)
const sessionOperationIds = new Set<string>()
let operationRefreshTimer: number | undefined

const sortOptions = [
  { value: 'default', label: '默认排序' },
  { value: 'installed', label: '已安装优先' },
  { value: 'name', label: '名称排序' },
]

useRouteQueryState('q', query, { defaultValue: '' })
useRouteQueryState('sort', sortKey, { defaultValue: 'default', allowedValues: ['default', 'installed', 'name'] })

function isInstallable(app: AppTemplate) {
  return app.install_enabled === true
}

const filteredApps = computed(() => {
  const needle = query.value.trim().toLowerCase()
  const rows = apps.value.filter((app) => {
    const matchesCategory = category.value === 'all' || app.category === category.value
    const matchesSource = sourceFilter.value === 'all' || app.source.key === sourceFilter.value
    const matchesRuntime = runtimeFilter.value === 'all' || app.runtime === runtimeFilter.value
    const matchesQuery =
      !needle || [app.name, app.key, app.category, app.description, app.image, app.version, ...app.capabilities].some((item) => item.toLowerCase().includes(needle))
    return matchesCategory && matchesSource && matchesRuntime && matchesQuery
  })
  return rows.sort((left, right) => {
    if (sortKey.value === 'installed') return Number(installed(right)) - Number(installed(left)) || left.name.localeCompare(right.name)
    if (sortKey.value === 'name') return left.name.localeCompare(right.name)
    return 0
  })
})

const categories = computed(() => Array.from(new Set(apps.value.map((app) => app.category))).sort())
const sources = computed(() => Array.from(new Map(apps.value.map((app) => [app.source.key, app.source])).values()))

const categoryTabs = computed(() => ['all', ...categories.value])

const totalPages = computed(() => Math.max(1, Math.ceil(filteredApps.value.length / pageSize.value)))

const pageStart = computed(() => (filteredApps.value.length ? (currentPage.value - 1) * pageSize.value + 1 : 0))

const pageEnd = computed(() => Math.min(currentPage.value * pageSize.value, filteredApps.value.length))

const pagedApps = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  return filteredApps.value.slice(start, start + pageSize.value)
})

const metrics = computed(() => ({
  total: apps.value.length,
  installable: apps.value.filter(isInstallable).length,
  installed: instances.value.length,
  custom: apps.value.filter((app) => app.custom).length,
  running: instances.value.filter((instance) => instance.status === 'running' || instance.container?.state === 'running').length,
}))

const recommendedApps = computed(() => filteredApps.value.filter((app) => isInstallable(app) && !installed(app)).slice(0, 4))

const installedTemplates = computed(() => apps.value.filter((app) => installed(app)))

const visibleInstalledTemplates = computed(() => installedTemplates.value.slice(0, 6))

type QueueItem = {
  key: string
  name: string
  action: string
  statusLabel: string
  progress: number
  detail: string
  stateClass: string
  sortTime: number
  sortPriority: number
}

const installQueue = computed<QueueItem[]>(() =>
  operations.value
    .map((operation) => ({
      key: String(operation.id),
      name: operation.title,
      action: operationTypeLabel(operation.task_type),
      statusLabel: operationStatusLabel(operation.status),
      progress: operationProgress(operation),
      detail: operationDetail(operation),
      stateClass: `status-${operation.status || 'unknown'}`,
      sortTime: operationTimestamp(operation),
      sortPriority: operationPriority(operation.status),
    }))
    .sort((left, right) => left.sortPriority - right.sortPriority || right.sortTime - left.sortTime)
    .slice(0, 6),
)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [templates, appInstances, appOperationRows] = await Promise.all([
      stackpilotApi.appTemplates({ skipGlobalError: true }),
      stackpilotApi.appInstances({ skipGlobalError: true }),
      stackpilotApi.appOperations({ skipGlobalError: true })
    ])
    apps.value = templates
    instances.value = appInstances
    syncActiveOperations(appOperationRows)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function refreshMarketplaceData() {
  const [templates, appInstances] = await Promise.all([
    stackpilotApi.appTemplates({ skipGlobalError: true }),
    stackpilotApi.appInstances({ skipGlobalError: true })
  ])
  apps.value = templates
  instances.value = appInstances
}

function operationId(operation: OperationRecord) {
  return String(operation.id)
}

function isActiveOperation(operation: OperationRecord) {
  return operation.status === 'queued' || operation.status === 'running'
}

function isTerminalOperation(operation: OperationRecord) {
  return ['success', 'failed', 'cancelled', 'canceled'].includes(operation.status)
}

function sortOperationRows(rows: OperationRecord[]) {
  return rows.sort((left, right) => operationPriority(left.status) - operationPriority(right.status) || operationTimestamp(right) - operationTimestamp(left))
}

function setOperationRows(rows: OperationRecord[]) {
  const unique = new Map<string, OperationRecord>()
  for (const row of rows) {
    const id = operationId(row)
    if (isActiveOperation(row) || (sessionOperationIds.has(id) && isTerminalOperation(row))) unique.set(id, row)
  }
  operations.value = sortOperationRows(Array.from(unique.values())).slice(0, 6)
}

function upsertOperation(operation: OperationRecord) {
  sessionOperationIds.add(operationId(operation))
  setOperationRows([...operations.value.filter((row) => row.id !== operation.id), operation])
}

function syncActiveOperations(activeRows: OperationRecord[], completedRows: OperationRecord[] = []) {
  for (const row of [...activeRows, ...completedRows]) sessionOperationIds.add(operationId(row))
  const activeIds = new Set(activeRows.map(operationId))
  const stickyCompleted = operations.value.filter((row) => !activeIds.has(operationId(row)) && sessionOperationIds.has(operationId(row)) && isTerminalOperation(row))
  setOperationRows([...activeRows, ...completedRows, ...stickyCompleted])
}

async function refreshOperations() {
  const previousActive = operations.value.filter(isActiveOperation)
  const activeRows = await stackpilotApi.appOperations({ skipGlobalError: true })
  const activeIds = new Set(activeRows.map(operationId))
  const missingRows = previousActive.filter((row) => !activeIds.has(operationId(row)))
  const completedRows = (
    await Promise.all(
      missingRows.map((row) =>
        stackpilotApi.appOperation(row.id, { skipGlobalError: true }).catch(() => null),
      ),
    )
  ).filter((row): row is OperationRecord => Boolean(row))
  syncActiveOperations(activeRows, completedRows)
  if (completedRows.some(isTerminalOperation)) await refreshMarketplaceData()
}

async function handleOperationFinished(operation: OperationRecord) {
  upsertOperation(operation)
  await refreshMarketplaceData()
}

function installed(app: AppTemplate) {
  return instances.value.some((instance) => matchesTemplate(instance, app))
}

function installedInstance(app: AppTemplate) {
  return instances.value.find((instance) => matchesTemplate(instance, app))
}

function matchesTemplate(instance: AppInstance, app: AppTemplate) {
  if (instance.app_key !== app.key) return false
  if (app.runtime === 'compose') return instance.config?.runtime === 'compose'
  return instance.config?.runtime !== 'compose' && instance.config?.runtime !== 'systemd'
    && instance.config?.origin !== 'external-container'
}

function serverHostFor(instance: AppInstance) {
  return target.servers.find((s) => s.id === instance.server_id)?.host
}

function instanceUrl(app: AppTemplate) {
  const inst = installedInstance(app)
  if (!inst) return ''
  return launchUrlForInstance(inst, serverHostFor(inst)) || ''
}

function instanceLanUrl(app: AppTemplate) {
  const inst = installedInstance(app)
  if (!inst) return ''
  const domain = domainUrlForInstance(inst)
  const lan = lanUrlForInstance(inst, serverHostFor(inst))
  return domain && lan ? lan : ''
}

function instanceLanTitle(app: AppTemplate) {
  const inst = installedInstance(app)
  if (!inst) return ''
  return lanAddressLabelForInstance(inst, serverHostFor(inst)) || portSummaryForInstance(inst)
}

function portText(app: AppTemplate) {
  if (!app.default_port && !app.container_port) return '端口按模板配置'
  if (app.default_port === app.container_port) return `端口 ${app.default_port}`
  return `端口 ${app.default_port}:${app.container_port}`
}

function shortPortText(app: AppTemplate) {
  if (!app.default_port) return '--'
  return String(app.default_port)
}

function instanceStatusLabel(app: AppTemplate) {
  const instance = installedInstance(app)
  if (!instance) return ''
  const state = (instance.status || '').toLowerCase()
  const containerState = (instance.container?.state || '').toLowerCase()
  const states = [state, containerState]
  if (states.includes('running')) return '运行中'
  if (states.includes('exited') || states.includes('stopped')) return '已停止'
  if (states.includes('missing')) return '已丢失'
  if (states.includes('error') || states.includes('failed')) return '错误'
  return instance.status || '已登记'
}

function instanceStatusClass(app: AppTemplate) {
  const instance = installedInstance(app)
  if (!instance) return 'status-unknown'
  const state = (instance.status || '').toLowerCase()
  const containerState = (instance.container?.state || '').toLowerCase()
  const states = [state, containerState]
  if (states.includes('running')) return 'status-running'
  if (states.some((value) => ['exited', 'stopped'].includes(value))) return 'status-stopped'
  if (states.some((value) => ['missing', 'error', 'failed'].includes(value))) return 'status-error'
  return 'status-unknown'
}

function categoryLabel(value: string) {
  return value === 'all' ? '全部' : value
}

function selectCategory(value: string) {
  category.value = value
  currentPage.value = 1
  keepActiveCategoryVisible('smooth')
}

function keepActiveCategoryVisible(behavior: ScrollBehavior = 'auto') {
  void nextTick(() => {
    window.requestAnimationFrame(() => {
      const activeTab = categoryTabScroller.value?.querySelector<HTMLButtonElement>('.category-tab.active')
      activeTab?.scrollIntoView({ behavior, inline: 'center', block: 'nearest' })
    })
  })
}

function scrollCategoryTabs(direction: -1 | 1) {
  const scroller = categoryTabScroller.value
  if (!scroller) return
  scroller.scrollBy({ left: direction * Math.max(240, scroller.clientWidth * 0.72), behavior: 'smooth' })
}

function changePage(direction: -1 | 1) {
  currentPage.value = Math.min(totalPages.value, Math.max(1, currentPage.value + direction))
}

async function requestInstall(app: AppTemplate) {
  if (!isInstallable(app)) return
  installingApp.value = app
  await router.replace({ path: '/marketplace', query: { ...route.query, install: app.key } })
}

async function closeInstallDialog() {
  installingApp.value = null
  if (!route.query.install) return
  const query = { ...route.query }
  delete query.install
  await router.replace({ path: '/marketplace', query })
}

function operationTypeLabel(value?: string) {
  if (value === 'app_install') return '安装'
  if (value === 'app_update') return '更新'
  if (value === 'app_uninstall') return '卸载'
  return '操作'
}

function operationStatusLabel(value?: string) {
  if (value === 'queued') return '排队中'
  if (value === 'running') return '进行中'
  if (value === 'success') return '已完成'
  if (value === 'failed') return '失败'
  if (value === 'cancelled' || value === 'canceled') return '已取消'
  return value || '未知'
}

function operationPriority(value?: string) {
  if (value === 'queued' || value === 'running') return 0
  if (value === 'failed') return 1
  if (value === 'success') return 2
  return 3
}

function operationTimestamp(operation: OperationRecord) {
  return Date.parse(operation.updated_at || operation.created_at || '') || 0
}

function isStepDone(step: OperationStep) {
  return step.status === 'done' || step.status === 'success'
}

function operationProgress(operation: OperationRecord) {
  if (operation.status === 'success') return 100
  if (operation.status === 'queued') return 0
  const plan = operation.plan || []
  const steps = operation.steps || []
  const total = Math.max(plan.length, steps.length, 1)
  const reached = Math.max(plan.filter(isStepDone).length, steps.filter((step) => isStepDone(step) || step.status === 'failed').length)
  return Math.min(100, Math.round((reached / total) * 100))
}

function operationDetail(operation: OperationRecord) {
  const steps = operation.steps || []
  const plan = operation.plan || []
  const failed = [...steps].reverse().find((step) => step.status === 'failed')
  if (failed) return failed.label
  const latest = [...steps].reverse().find((step) => step.label)
  if (latest) return latest.label
  const next = plan.find((step) => !isStepDone(step))
  return next?.label || ''
}

watch([query, category, sourceFilter, runtimeFilter, sortKey, pageSize], () => {
  currentPage.value = 1
})

watch([category, categoryTabs], () => {
  keepActiveCategoryVisible()
})

watch(totalPages, (value) => {
  if (currentPage.value > value) currentPage.value = value
})

watch(
  [apps, () => route.query.install],
  ([rows, installKey]) => {
    const key = typeof installKey === 'string' ? installKey : ''
    if (!key) return
    const next = rows.find((app) => app.key === key)
    if (next) installingApp.value = next
  },
  { immediate: true },
)

async function deleteTemplate() {
  if (!deleting.value) return
  error.value = ''
  try {
    await stackpilotApi.deleteAppTemplate(deleting.value.key)
    deleting.value = null
    await load()
  } catch (err) {
    error.value = formatError(err)
  }
}

onMounted(() => {
  load()
  operationRefreshTimer = window.setInterval(() => {
    refreshOperations().catch((err) => {
      error.value = formatError(err)
    })
  }, 2200)
})

onUnmounted(() => {
  if (operationRefreshTimer) window.clearInterval(operationRefreshTimer)
})
</script>

<template>
  <section class="page marketplace-page">
    <PageHeader title="应用市场" :description="`发现、部署并管理服务器应用 · 当前安装目标：${target.targetLabel}`">
      <label class="marketplace-search" aria-label="搜索应用">
        <Search :size="15" />
        <input v-model="query" aria-label="搜索应用" placeholder="搜索应用名称、功能或关键词" />
      </label>
      <RouterLink class="btn btn-small" to="/marketplace/templates/new"><Plus :size="14" />自定义模板</RouterLink>
      <RouterLink class="btn btn-small" to="/marketplace/templates/compose/new"><Plus :size="14" />Compose 模板</RouterLink>
      <RouterLink class="btn btn-small" to="/marketplace/sources">应用源</RouterLink>
      <button class="btn btn-small" :disabled="loading" type="button" @click="load"><RefreshCw :size="14" />刷新</button>
    </PageHeader>

    <div class="marketplace-body">
      <div class="marketplace-maincolumn">
        <div v-if="error" class="alert alert-danger">{{ error }}</div>
        <StateBlock v-if="loading && !apps.length" title="正在读取应用市场" description="正在加载模板、安装状态和实例登记。" />

        <section v-if="recommendedApps.length" class="panel marketplace-block">
          <div class="panel-header">
            <h2 class="panel-title"><PlayCircle :size="15" />推荐安装</h2>
          </div>
          <div class="panel-body">
          <div class="recommended-rail recommended-rail-4">
            <article v-for="app in recommendedApps" :key="app.key" class="recommended-card">
              <div class="recommended-main">
                <BrandLogo :app-key="app.key" :app-name="app.name" size="small" />
                <div class="recommended-copy">
                  <h2>{{ app.name }}</h2>
                  <p>{{ app.category }}</p>
                </div>
              </div>
              <div class="recommended-meta">
                <span class="port-pill">{{ app.runtime === 'compose' ? 'Compose 多服务' : `端口 ${shortPortText(app)}` }}</span>
              </div>
              <button class="btn btn-accent-soft btn-small" type="button" @click="requestInstall(app)">安装</button>
            </article>
          </div>
          </div>
        </section>

        <section class="catalog-surface">
          <div class="catalog-head">
            <div>
              <h2>全部应用</h2>
              <p>{{ filteredApps.length }} / {{ apps.length }} 个应用</p>
            </div>
            <div class="toolbar">
              <select v-model="sourceFilter" class="sort-select" aria-label="模板来源">
                <option value="all">全部来源</option>
                <option v-for="item in sources" :key="item.key" :value="item.key">{{ item.name }}</option>
              </select>
              <select v-model="runtimeFilter" class="sort-select" aria-label="运行方式">
                <option value="all">全部运行方式</option>
                <option value="docker">Docker</option>
                <option value="compose">Compose</option>
              </select>
              <select v-model="sortKey" class="sort-select" aria-label="排序方式">
                <option v-for="item in sortOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </div>
          </div>
          <div v-if="apps.length" class="category-tabs-wrap" :class="{ 'has-overflow': categoryTabs.length > 6 }">
            <button class="category-scroll-btn" type="button" aria-label="上一组分类" @click="scrollCategoryTabs(-1)"><ChevronLeft :size="18" /></button>
            <div ref="categoryTabScroller" class="category-tabs" aria-label="应用分类">
              <button v-for="item in categoryTabs" :key="item" class="category-tab" :class="{ active: category === item }" type="button" @click="selectCategory(item)">
                {{ categoryLabel(item) }}
              </button>
            </div>
            <button class="category-scroll-btn" type="button" aria-label="下一组分类" @click="scrollCategoryTabs(1)"><ChevronRight :size="18" /></button>
          </div>
          <div v-if="filteredApps.length" class="marketplace-table">
            <div class="marketplace-table-head">
              <span>应用</span>
              <span>类别</span>
              <span>默认端口</span>
              <span>描述</span>
              <span>操作</span>
            </div>
            <article v-for="app in pagedApps" :key="app.key" class="marketplace-row" :class="{ 'is-disabled': !isInstallable(app) }">
              <div class="marketplace-app-cell">
                <BrandLogo :app-key="app.key" :app-name="app.name" size="small" />
                <div>
                  <strong>{{ app.name }}</strong>
                  <small>{{ app.description }}</small>
                  <small>{{ app.source.name }} · {{ app.runtime === 'compose' ? 'Compose' : 'Docker' }} · {{ app.template_version || app.version }}</small>
                </div>
              </div>
              <span class="category-chip">{{ app.category }}</span>
              <span class="mono marketplace-port">{{ shortPortText(app) }}</span>
              <span class="marketplace-description">{{ app.capabilities.slice(0, 3).join('、') || app.image }}</span>
              <div class="marketplace-row-actions">
                <a v-if="instanceUrl(app)" class="btn btn-small" :href="instanceUrl(app)" target="_blank" rel="noopener noreferrer"><ExternalLink :size="14" />打开</a>
                <a
                  v-if="instanceLanUrl(app)"
                  class="btn btn-small mono"
                  :href="instanceLanUrl(app)"
                  target="_blank"
                  rel="noopener noreferrer"
                  :title="`内网直连 ${instanceLanTitle(app)}`"
                >
                  LAN
                </a>
                <RouterLink v-if="installed(app)" class="btn btn-small" to="/marketplace/instances">实例详情</RouterLink>
                <button v-if="isInstallable(app)" class="btn btn-accent-soft btn-small" type="button" @click="requestInstall(app)">
                  <Download :size="14" />
                  {{ installed(app) ? '再安装' : '安装' }}
                </button>
                <RouterLink v-if="app.custom" class="btn btn-small" :to="{ name: app.runtime === 'compose' ? 'ComposeTemplateEdit' : 'AppTemplateEdit', params: { key: app.key } }"><Pencil :size="14" />编辑</RouterLink>
                <button v-if="app.custom" class="btn btn-small btn-ghost-danger" type="button" @click="deleting = app"><Trash2 :size="14" />删除</button>
              </div>
            </article>
          </div>
          <div v-if="filteredApps.length" class="marketplace-pagination" aria-label="应用分页">
            <span>{{ pageStart }}-{{ pageEnd }} / {{ filteredApps.length }}</span>
            <div class="marketplace-page-controls">
              <button type="button" :disabled="currentPage <= 1" @click="changePage(-1)"><ChevronLeft :size="17" />上一页</button>
              <strong>{{ currentPage }} / {{ totalPages }}</strong>
              <button type="button" :disabled="currentPage >= totalPages" @click="changePage(1)">下一页<ChevronRight :size="17" /></button>
            </div>
          </div>
          <StateBlock v-if="!loading && !apps.length && !error" title="暂无应用模板" description="当前没有可安装模板。可以创建自定义模板。" :icon="Layers">
            <RouterLink class="btn btn-primary" to="/marketplace/templates/new">自定义模板</RouterLink>
          </StateBlock>
          <StateBlock v-else-if="apps.length && !filteredApps.length" title="没有匹配的应用" description="调整搜索关键词或筛选条件后再试。" />
        </section>
      </div>

      <aside class="marketplace-sidecolumn">
        <section class="side-panel install-queue-panel">
          <div class="side-panel-head">
            <h2>操作队列</h2>
            <span class="count-badge">{{ installQueue.length }}</span>
          </div>
          <div v-if="installQueue.length" class="install-queue-list">
            <article v-for="item in installQueue" :key="item.key" class="queue-item">
              <div>
                <strong>{{ item.name }}</strong>
                <span>{{ item.action }} · {{ item.statusLabel }} · {{ item.progress }}%</span>
                <small v-if="item.detail">{{ item.detail }}</small>
              </div>
              <span class="queue-status" :class="item.stateClass">{{ item.statusLabel }}</span>
              <div class="queue-progress"><span :style="{ width: `${item.progress}%` }"></span></div>
            </article>
          </div>
          <div v-else class="queue-empty">
            <Activity :size="24" />
            <strong>当前没有应用操作</strong>
            <span>正在执行的安装、更新和卸载任务会显示在这里。</span>
          </div>
        </section>

        <section class="side-panel">
          <div class="side-panel-head">
            <h2>已托管实例</h2>
            <span class="count-badge">{{ instances.length }}</span>
            <RouterLink class="side-icon-link" to="/marketplace/instances" aria-label="查看应用实例"><PackageSearch :size="17" /></RouterLink>
          </div>
          <div v-if="instances.length" class="installed-list">
            <article v-for="inst in instances.slice(0, 6)" :key="inst.id" class="installed-row">
              <BrandLogo :app-key="logoKeyForInstance(inst)" :app-name="inst.name" size="tiny" />
              <div class="installed-copy">
                <strong class="text-ellipsis">{{ inst.name }}</strong>
                <span class="mono text-ellipsis">{{ domainHostForInstance(inst) || portSummaryForInstance(inst) }}</span>
              </div>
              <span class="running-dot" :class="inst.status === 'running' ? 'status-running' : 'status-stopped'"></span>
              <a
                v-if="launchUrlForInstance(inst, serverHostFor(inst))"
                class="btn mini-button"
                :href="launchUrlForInstance(inst, serverHostFor(inst))!"
                target="_blank"
                rel="noopener noreferrer"
              >
                打开
              </a>
              <a
                v-if="domainUrlForInstance(inst) && lanUrlForInstance(inst, serverHostFor(inst))"
                class="btn mini-button mono"
                :href="lanUrlForInstance(inst, serverHostFor(inst))!"
                target="_blank"
                rel="noopener noreferrer"
                :title="`内网直连 ${lanAddressLabelForInstance(inst, serverHostFor(inst))}`"
              >
                LAN
              </a>
              <RouterLink v-else-if="!launchUrlForInstance(inst, serverHostFor(inst))" class="btn mini-button" :to="{ path: '/marketplace/instances', query: { instance: String(inst.id) } }">详情</RouterLink>
            </article>
          </div>
          <div v-else class="side-empty">暂无已安装应用</div>
        </section>

        <div class="marketplace-stat-grid">
          <div class="marketplace-stat">
            <ShieldCheck :size="22" />
            <span>应用实例</span>
            <strong>{{ metrics.installed }}</strong>
          </div>
          <div class="marketplace-stat">
            <Gauge :size="22" />
            <span>运行中</span>
            <strong>{{ metrics.running }}</strong>
          </div>
          <div class="marketplace-stat">
            <Package :size="22" />
            <span>可安装</span>
            <strong>{{ metrics.installable }}</strong>
          </div>
          <div class="marketplace-stat">
            <Box :size="22" />
            <span>自定义</span>
            <strong>{{ metrics.custom }}</strong>
          </div>
        </div>
      </aside>
    </div>
    <ActionConfirmDialog
      :open="Boolean(deleting)"
      title="删除模板"
      :message="deleting ? `模板：${deleting.name}` : ''"
      confirm-label="删除"
      danger
      @close="deleting = null"
      @confirm="deleteTemplate"
    />
    <AppInstallDialog :open="Boolean(installingApp && installingApp.runtime === 'docker')" :app="installingApp?.runtime === 'docker' ? installingApp : null" @close="closeInstallDialog" @installed="handleOperationFinished" @operation-updated="upsertOperation" />
    <ComposeTemplateInstallDialog :open="Boolean(installingApp && installingApp.runtime === 'compose')" :app="installingApp?.runtime === 'compose' ? installingApp : null" @close="closeInstallDialog" @installed="refreshMarketplaceData" />
  </section>
</template>
