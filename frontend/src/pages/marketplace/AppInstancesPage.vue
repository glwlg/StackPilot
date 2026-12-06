<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  AlertTriangle,
  Archive,
  Box,
  Cog,
  ExternalLink,
  Layers,
  LayoutGrid,
  List,
  Plus,
  RefreshCw,
  RotateCw,
  Search,
  Trash2,
} from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import ActionMenu from '@/components/shared/ActionMenu.vue'
import DetailDrawer from '@/components/shared/DetailDrawer.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import BrandLogo from '@/components/marketplace/BrandLogo.vue'
import AppConfigurationDialog from '@/components/marketplace/AppConfigurationDialog.vue'
import AppBackupDialog from '@/components/marketplace/AppBackupDialog.vue'
import ComposeInstallDialog from '@/components/marketplace/ComposeInstallDialog.vue'
import ManagedComposeDialog from '@/components/marketplace/ManagedComposeDialog.vue'
import AppUninstallDialog from '@/components/marketplace/AppUninstallDialog.vue'
import AssociateComposeDialog from '@/components/marketplace/AssociateComposeDialog.vue'
import ComposeTakeoverDialog from '@/components/marketplace/ComposeTakeoverDialog.vue'
import AssociateContainerDialog from '@/components/marketplace/AssociateContainerDialog.vue'
import ContainerTakeoverDialog from '@/components/marketplace/ContainerTakeoverDialog.vue'
import AssociateServiceDialog from '@/components/marketplace/AssociateServiceDialog.vue'
import SystemServiceDialog from '@/components/marketplace/SystemServiceDialog.vue'
import ComposeContextDialog from '@/components/marketplace/ComposeContextDialog.vue'
import ComposeEnvironmentDialog from '@/components/marketplace/ComposeEnvironmentDialog.vue'
import { containerBadgeStatus, containerNeedsAttention, containerStatusLabel } from '@/components/docker/containerStatus'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useAuthStore } from '@/stores/auth'
import { useTargetStore } from '@/stores/target'
import {
  domainHostForInstance,
  domainUrlForInstance,
  exposedPortsForInstance,
  imageVersionForInstance,
  isAssociatedInstance,
  isComposeInstance,
  isManagedComposeInstance,
  isSystemdInstance,
  lanAddressLabelForInstance,
  lanUrlForInstance,
  launchUrlForInstance,
  logoKeyForInstance,
  portSummaryForInstance,
} from '@/utils/appRuntime'
import type { AppInstance, BackupRecord, DockerContainer, OperationRecord } from '@/types'

const target = useTargetStore()
const auth = useAuthStore()
const route = useRoute()
const rows = ref<AppInstance[]>([])
const composeProjects = ref<any[]>([])
const containers = ref<DockerContainer[]>([])
const error = ref('')
const status = ref('')
const loading = ref(false)
const query = ref('')
const runtimeFilter = ref<'all' | 'compose' | 'docker' | 'systemd'>('all')
const viewMode = ref<'grid' | 'list'>(readViewMode())
const pending = ref<AppInstance | null>(null)
const pendingBackup = ref<AppInstance | null>(null)
const uninstalling = ref<AppInstance | null>(null)
const associating = ref(false)
const associatingContainer = ref(false)
const associatingService = ref(false)
const installingCompose = ref(false)
const managingCompose = ref<AppInstance | null>(null)
const takingOverCompose = ref<AppInstance | null>(null)
const takingOverContainer = ref<AppInstance | null>(null)
const managingService = ref<AppInstance | null>(null)
const editingComposeContext = ref<AppInstance | null>(null)
const editingComposeEnvironment = ref<AppInstance | null>(null)
const disconnecting = ref<AppInstance | null>(null)
const disconnectBusy = ref(false)
const updateVersion = ref('')
const updateRegistryDir = ref('')
const selected = ref<AppInstance | null>(null)
const editingAccessUrl = ref(false)
const accessUrlDraft = ref('')
const accessUrlBusy = ref(false)
const accessUrlError = ref('')
const configuring = ref<AppInstance | null>(null)
const operationResult = ref<{ action: 'update' | 'uninstall'; instanceName: string; operation: OperationRecord } | null>(null)
const backupResult = ref<{ instanceName: string; backup: BackupRecord } | null>(null)
let initialRouteHandled = false
let loadVersion = 0

function readViewMode(): 'grid' | 'list' {
  if (typeof window === 'undefined') return 'grid'
  try {
    return window.localStorage.getItem('sp-instances-view') === 'list' ? 'list' : 'grid'
  } catch {
    return 'grid'
  }
}

function setViewMode(mode: 'grid' | 'list') {
  viewMode.value = mode
  try {
    window.localStorage.setItem('sp-instances-view', mode)
  } catch {
    // ignore
  }
}

const isAdmin = computed(() => auth.user?.role === 'admin')
const isAssociated = isAssociatedInstance
const isCompose = isComposeInstance
const isSystemd = isSystemdInstance
const isManagedCompose = isManagedComposeInstance
const logoKeyFor = logoKeyForInstance
const imageVersion = imageVersionForInstance
const exposedPorts = exposedPortsForInstance
const portSummary = portSummaryForInstance

const metrics = computed(() => ({
  total: rows.value.length,
  running: rows.value.filter((row) => row.status === 'running').length,
  missing: rows.value.filter(instanceNeedsAttention).length,
  withEntry: rows.value.filter((row) => Boolean(openUrl(row))).length,
}))

const runtimeCounts = computed(() => ({
  all: rows.value.length,
  compose: rows.value.filter(isCompose).length,
  docker: rows.value.filter((row) => !isCompose(row) && !isSystemd(row)).length,
  systemd: rows.value.filter(isSystemd).length,
}))

const filteredRows = computed(() => {
  const needle = query.value.trim().toLowerCase()
  return rows.value.filter((row) => {
    if (runtimeFilter.value === 'compose' && !isCompose(row)) return false
    if (runtimeFilter.value === 'systemd' && !isSystemd(row)) return false
    if (runtimeFilter.value === 'docker' && (isCompose(row) || isSystemd(row))) return false
    if (!needle) return true
    const haystack = [
      row.name,
      row.app_key,
      row.compose_project,
      row.container_name || '',
      row.access_url || '',
      domainHostForInstance(row) || '',
      lanLabel(row) || '',
      imageVersion(row),
      portSummary(row),
      ...(row.compose?.services || []),
    ]
      .join(' ')
      .toLowerCase()
    return haystack.includes(needle)
  })
})

const unregisteredProjects = computed(() => {
  const known = new Set(rows.value.filter((row) => row.server_id === target.selectedServers[0]?.id).map((row) => row.compose_project))
  return composeProjects.value.filter((project) => String(project.name).startsWith('stackpilot-app-') && !known.has(project.name))
})

const associableProjects = computed(() => {
  const known = new Set(rows.value.filter((row) => row.server_id === target.selectedServers[0]?.id).map((row) => row.compose_project))
  return composeProjects.value.filter((project) => !known.has(project.name))
})

const associableContainers = computed(() => {
  const known = new Set(rows.value.filter(isAssociated).map((row) => String(row.config?.container_id || '')))
  return containers.value.filter((container) => !known.has(container.id)
    && container.labels['stackpilot.managed'] !== 'true'
    && !Object.keys(container.labels).some((key) => key.startsWith('com.docker.compose.')))
})

const dockerTarget = computed(() => target.selectedServers.length === 1 && !target.isMultiTarget)
const knownServiceUnits = computed(() => rows.value
  .filter((row) => isSystemd(row) && row.server_id === target.selectedServers[0]?.id)
  .map((row) => String(row.config?.service_unit || '')))

function isLocalInstance(instance: AppInstance) {
  return target.servers.find((server) => server.id === instance.server_id)?.auth_type === 'local-docker-socket'
}

function selectInstanceTarget(instance: AppInstance) {
  target.setScope({ type: 'server', server_id: instance.server_id })
}

function serverHostFor(instance: AppInstance) {
  return target.servers.find((s) => s.id === instance.server_id)?.host
}

function domainUrl(instance: AppInstance) {
  return domainUrlForInstance(instance)
}

function domainHost(instance: AppInstance) {
  return domainHostForInstance(instance)
}

function lanUrl(instance: AppInstance) {
  return lanUrlForInstance(instance, serverHostFor(instance))
}

function lanLabel(instance: AppInstance) {
  return lanAddressLabelForInstance(instance, serverHostFor(instance))
}

function openUrl(instance: AppInstance) {
  return launchUrlForInstance(instance, serverHostFor(instance))
}

function hasBothEntries(instance: AppInstance) {
  return Boolean(domainUrl(instance) && lanUrl(instance))
}

function startEditAccessUrl(instance: AppInstance) {
  accessUrlDraft.value = instance.access_url || ''
  accessUrlError.value = ''
  editingAccessUrl.value = true
}

function cancelEditAccessUrl() {
  editingAccessUrl.value = false
  accessUrlError.value = ''
}

async function saveAccessUrl() {
  const current = selected.value
  if (!current || accessUrlBusy.value) return
  accessUrlBusy.value = true
  accessUrlError.value = ''
  try {
    const trimmed = accessUrlDraft.value.trim()
    const updated = await stackpilotApi.updateAppAccessUrl(current.id, {
      access_url: trimmed || null,
    })
    current.access_url = updated.access_url
    const inList = rows.value.find((r) => r.id === current.id)
    if (inList) inList.access_url = updated.access_url
    editingAccessUrl.value = false
    status.value = updated.access_url ? `${current.name} 域名入口已更新` : `${current.name} 域名入口已清除`
  } catch (err) {
    accessUrlError.value = formatError(err)
  } finally {
    accessUrlBusy.value = false
  }
}

function hasDirectEntry(instance: AppInstance): boolean {
  return Boolean(openUrl(instance)) || exposedPorts(instance).length > 0
}

function runtimeSummary(instance: AppInstance): string {
  const serverName = target.servers.find((server) => server.id === instance.server_id)?.name || `服务器 ${instance.server_id}`
  if (isSystemd(instance)) return `${serverName} · Systemd`
  if (isCompose(instance)) {
    const svcCount = instance.compose?.services?.length || instance.compose?.container_count || 1
    return `${serverName} · Compose · ${svcCount} 容器`
  }
  return `${serverName} · Docker`
}

async function onComposeInstalled(id: number, result: string, detail: string) {
  installingCompose.value = false
  status.value = result === 'running' ? 'Compose 应用已安装' : `Compose 应用未能启动：${detail}。实例已保留，可检查配置后重试。`
  await load()
  selected.value = rows.value.find((row) => row.id === id) || null
}

async function disconnect() {
  const instance = disconnecting.value
  if (!instance || disconnectBusy.value) return
  disconnectBusy.value = true
  error.value = ''
  try {
    await stackpilotApi.removeAppAssociation(instance.id)
    status.value = `${instance.name} 已取消关联`
    disconnecting.value = null
    selected.value = null
    await load()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    disconnectBusy.value = false
  }
}

async function load() {
  const version = ++loadVersion
  const currentScope = target.scope
  const hasDockerTarget = dockerTarget.value
  loading.value = true
  error.value = ''
  try {
    const [instances, projects, dockerContainers] = await Promise.all([
      stackpilotApi.appInstances({ skipGlobalError: true }),
      currentScope && hasDockerTarget ? stackpilotApi.composeProjects(currentScope, { skipGlobalError: true }) : Promise.resolve([]),
      currentScope && hasDockerTarget ? stackpilotApi.containers(false, currentScope) : Promise.resolve([]),
    ])
    if (version !== loadVersion) return
    rows.value = instances
    composeProjects.value = projects
    containers.value = dockerContainers
    if (!initialRouteHandled) {
      initialRouteHandled = true
      const instanceId = Number(route.query.instance)
      if (instanceId) selected.value = instances.find((item) => item.id === instanceId) || null
    }
  } catch (err) {
    if (version !== loadVersion) return
    error.value = formatError(err)
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

async function confirmAction() {
  if (!pending.value) return
  error.value = ''
  operationResult.value = null
  backupResult.value = null
  const current = pending.value
  try {
    const result = await stackpilotApi.updateAppInstance(
      current.id, updateVersion.value.trim(), isLocalInstance(current) ? undefined : updateRegistryDir.value.trim(),
    )
    operationResult.value = { action: 'update', instanceName: current.name, operation: result.operation }
    status.value = `${current.name} 已更新`
    pending.value = null
    selected.value = null
    updateVersion.value = ''
    await load()
  } catch (err) {
    error.value = formatError(err)
  }
}

function startUpdate(instance: AppInstance) {
  updateVersion.value = imageVersion(instance)
  updateRegistryDir.value = String(instance.config?.registry_config_dir || '')
  pending.value = instance
}

function onUninstalled(operation: OperationRecord, name: string) {
  operationResult.value = { action: 'uninstall', instanceName: name, operation }
  status.value = operation.status === 'success' ? `${name} 已卸载` : `${name} 已卸载，部分资源未能删除`
  selected.value = null
  void load()
}

function onBackupCreated(name: string, backup: BackupRecord) {
  error.value = ''
  status.value = `${name} 备份已创建`
  backupResult.value = { instanceName: name, backup }
  pendingBackup.value = null
}

function instanceNeedsAttention(instance: AppInstance) {
  return ['missing', 'failed'].includes(instance.status) || Boolean(instance.container && containerNeedsAttention(instance.container))
    || Boolean(instance.compose?.containers.some(containerNeedsAttention))
}

function instanceBadgeStatus(instance: AppInstance) {
  if (instance.container) return containerBadgeStatus(instance.container)
  if (instance.compose?.containers.some(containerNeedsAttention)) return 'failed'
  if (instance.status === 'partial') return 'warning'
  if (['exited', 'created', 'paused', 'restarting', 'removing', 'dead'].includes(instance.status)) return 'muted'
  return instance.status
}

function instanceStatusLabel(instance: AppInstance) {
  if (instance.container) return containerStatusLabel(instance.container)
  if (instance.compose?.containers.some(containerNeedsAttention)) return '健康检查失败'
  if (isCompose(instance) && instance.compose) return `${instance.compose.running_count} / ${instance.compose.container_count} 运行`
  if (['exited', 'created', 'paused', 'restarting', 'removing', 'dead'].includes(instance.status)) {
    return containerStatusLabel({ status: instance.status })
  }
  return undefined
}

watch(selected, (inst) => {
  editingAccessUrl.value = false
  accessUrlError.value = ''
  accessUrlDraft.value = inst?.access_url || ''
})
watch(() => target.scopeQuery, load, { immediate: true })
watch(
  () => route.query.instance,
  (value) => {
    const instanceId = Number(value)
    if (instanceId && rows.value.length) {
      selected.value = rows.value.find((item) => item.id === instanceId) || null
    }
  },
)
</script>

<template>
  <section class="page">
    <PageHeader title="应用实例" description="以卡片启动台或运维列表视图集中管理自托管应用、Web 入口、镜像版本与备份。">
      <button class="btn btn-primary" type="button" :disabled="loading || !dockerTarget" @click="installingCompose = true">
        <Plus :size="16" aria-hidden="true" />
        安装 Compose 应用
      </button>
      <ActionMenu label="关联资源">
        <button class="btn" type="button" :disabled="loading || !dockerTarget" @click="associating = true">
          <Layers :size="15" aria-hidden="true" />
          关联 Compose 项目
        </button>
        <button class="btn" type="button" :disabled="loading || !dockerTarget" @click="associatingContainer = true">
          <Box :size="15" aria-hidden="true" />
          关联 Docker 容器
        </button>
        <button class="btn" type="button" :disabled="loading || target.selectedServers.length !== 1" @click="associatingService = true">
          <Cog :size="15" aria-hidden="true" />
          关联系统服务
        </button>
      </ActionMenu>
      <button class="btn" type="button" :disabled="loading" @click="load">
        <RefreshCw :size="16" :class="{ 'is-spinning': loading }" aria-hidden="true" />
        刷新
      </button>
    </PageHeader>
    <div v-if="error && rows.length" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <section v-if="operationResult" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">{{ operationResult.action === 'update' ? '更新结果' : '卸载结果' }}</h2>
        <StatusBadge :status="operationResult.operation.status" />
      </div>
      <table v-if="operationResult.operation.steps?.length" class="table">
        <tbody>
          <tr v-for="step in operationResult.operation.steps" :key="step.label">
            <td>{{ step.label }}</td>
            <td>{{ step.detail || '—' }}</td>
            <td><StatusBadge :status="step.status" /></td>
          </tr>
        </tbody>
      </table>
    </section>
    <section v-if="backupResult" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">备份结果</h2>
        <StatusBadge :status="backupResult.backup.status" :label="backupResult.backup.status_label" />
      </div>
      <div class="detail-grid pad-0">
        <div><span class="meta-label">实例</span><strong>{{ backupResult.instanceName }}</strong></div>
        <div><span class="meta-label">大小</span><strong class="mono">{{ formatBytes(backupResult.backup.size) }}</strong></div>
        <div><span class="meta-label">输出位置</span><strong class="mono text-ellipsis">{{ backupResult.backup.path }}</strong></div>
        <div><span class="meta-label">下一步</span><RouterLink class="btn" to="/backups">查看备份</RouterLink></div>
      </div>
    </section>
    <StateBlock v-if="loading && !rows.length" title="正在读取应用实例" description="正在对照实例登记、Compose 项目和 Docker 容器状态。" />
    <StateBlock v-else-if="error && !rows.length" title="应用实例加载失败" :description="error" :icon="AlertTriangle">
      <button class="btn btn-primary" type="button" @click="load"><RefreshCw :size="16" aria-hidden="true" />重试</button>
      <RouterLink class="btn" to="/docker">Docker 概览</RouterLink>
    </StateBlock>
    <div v-if="rows.length" class="sp-pulse-ribbon">
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">已登记实例</span>
        <strong class="mono">{{ metrics.total }}</strong>
        <span class="sp-pulse-hint">全部纳管应用</span>
      </div>
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">运行中</span>
        <strong class="mono">{{ metrics.running }} <em>/ {{ metrics.total }}</em></strong>
        <span class="sp-pulse-hint is-ok">{{ Math.round((metrics.running / Math.max(1, metrics.total)) * 100) }}% 正常</span>
      </div>
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">可直达 Web</span>
        <strong class="mono">{{ rows.filter((r) => Boolean(openUrl(r))).length }}</strong>
        <span class="sp-pulse-hint">浏览器一键打开</span>
      </div>
      <div class="sp-pulse-item" :class="{ 'is-alert': metrics.missing > 0 }">
        <span class="sp-pulse-k">异常事项</span>
        <strong class="mono">{{ metrics.missing }}</strong>
        <span class="sp-pulse-hint" :class="metrics.missing ? 'is-err' : 'is-ok'">{{ metrics.missing ? '登记或容器需检查' : '状态健康' }}</span>
      </div>
    </div>
    <section v-if="unregisteredProjects.length" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">未登记应用项目</h2>
        <StatusBadge status="warning" label="需检查" />
      </div>
      <table class="table">
        <thead><tr><th>项目</th><th>服务</th><th>容器</th><th>运行中</th><th>状态</th></tr></thead>
        <tbody>
          <tr v-for="project in unregisteredProjects" :key="project.name">
            <td class="mono">{{ project.name }}</td>
            <td>{{ project.services.join('、') || '—' }}</td>
            <td class="mono">{{ project.container_count }}</td>
            <td class="mono">{{ project.running_count }}</td>
            <td><StatusBadge status="warning" label="未登记" /></td>
          </tr>
        </tbody>
      </table>
      <div class="alert alert-warning">
        <AlertTriangle :size="17" aria-hidden="true" />
        <span>发现尚未关联应用实例的 Compose 项目。</span>
      </div>
    </section>
    <section v-if="rows.length || (!loading && !error)" class="panel">
      <div v-if="rows.length" class="panel-header instances-toolbar-header">
        <div class="segmented" role="tablist" aria-label="按运行类型筛选">
          <button type="button" :class="{ active: runtimeFilter === 'all' }" @click="runtimeFilter = 'all'">全部 ({{ runtimeCounts.all }})</button>
          <button v-if="runtimeCounts.compose" type="button" :class="{ active: runtimeFilter === 'compose' }" @click="runtimeFilter = 'compose'">Compose ({{ runtimeCounts.compose }})</button>
          <button v-if="runtimeCounts.docker" type="button" :class="{ active: runtimeFilter === 'docker' }" @click="runtimeFilter = 'docker'">Docker ({{ runtimeCounts.docker }})</button>
          <button v-if="runtimeCounts.systemd" type="button" :class="{ active: runtimeFilter === 'systemd' }" @click="runtimeFilter = 'systemd'">系统服务 ({{ runtimeCounts.systemd }})</button>
        </div>
        <div class="instances-right-tools">
          <div class="search-input-wrap">
            <Search :size="15" class="search-input-icon" aria-hidden="true" />
            <input v-model="query" class="input search-input-field" placeholder="搜索名称、域名、端口或版本…" aria-label="搜索应用实例" />
          </div>
          <div class="segmented view-switcher" role="group" aria-label="视图模式">
            <button type="button" :class="{ active: viewMode === 'grid' }" title="卡片视图" aria-label="卡片视图" @click="setViewMode('grid')">
              <LayoutGrid :size="15" aria-hidden="true" />
            </button>
            <button type="button" :class="{ active: viewMode === 'list' }" title="列表视图" aria-label="列表视图" @click="setViewMode('list')">
              <List :size="15" aria-hidden="true" />
            </button>
          </div>
        </div>
      </div>

      <!-- Launchpad Card Grid Mode -->
      <div v-if="filteredRows.length && viewMode === 'grid'" class="instances-card-grid">
        <article
          v-for="row in filteredRows"
          :key="row.id"
          class="instance-card"
          :class="{ 'instance-card-warning': instanceNeedsAttention(row) }"
          @click="selected = row"
        >
          <div class="instance-card-head">
            <div class="instance-card-identity">
              <BrandLogo :app-key="logoKeyFor(row)" :app-name="row.name" size="small" />
              <div class="min-w-0">
                <strong class="instance-card-title text-ellipsis">{{ row.name }}</strong>
                <span class="instance-card-sub text-ellipsis">{{ runtimeSummary(row) }}</span>
              </div>
            </div>
            <StatusBadge :status="instanceBadgeStatus(row)" :label="instanceStatusLabel(row)" />
          </div>

          <div class="instance-card-specs">
            <div>
              <span class="meta-label">{{ domainHost(row) ? '域名 / 端口' : '端口' }}</span>
              <strong class="mono text-ellipsis" :class="{ muted: !hasDirectEntry(row) }" :title="domainUrl(row) || portSummary(row)">
                {{ domainHost(row) || portSummary(row) }}
              </strong>
            </div>
            <div>
              <span class="meta-label">版本</span>
              <strong class="mono text-ellipsis" :title="imageVersion(row)">{{ imageVersion(row) }}</strong>
            </div>
          </div>

          <div class="instance-card-footer" @click.stop>
            <a v-if="openUrl(row)" class="btn btn-accent-soft btn-small instance-card-launch" :href="openUrl(row)!" target="_blank" rel="noopener noreferrer">
              <ExternalLink :size="13" aria-hidden="true" />
              {{ domainHost(row) ? '域名打开' : '打开' }}
            </a>
            <button v-else class="btn btn-small instance-card-launch" type="button" @click="selected = row">
              详情
            </button>
            <a
              v-if="hasBothEntries(row)"
              class="btn btn-small mono"
              :href="lanUrl(row)!"
              target="_blank"
              rel="noopener noreferrer"
              :title="`内网访问 ${lanLabel(row)}`"
            >
              LAN {{ portSummary(row) }}
            </a>
            <button v-if="!isAssociated(row) && !isSystemd(row)" class="btn btn-small" type="button" @click="pendingBackup = row">
              <Archive :size="13" aria-hidden="true" />
              备份
            </button>
            <button class="btn btn-small" type="button" @click="selected = row">管理</button>
          </div>
        </article>
      </div>

      <!-- Dense Ops List Mode -->
      <div v-else-if="filteredRows.length && viewMode === 'list'" class="object-list">
        <article
          v-for="row in filteredRows"
          :key="row.id"
          class="object-row app-instance-row is-clickable"
          :class="{ 'object-row-warning': instanceNeedsAttention(row) }"
          @click="selected = row"
        >
          <div class="object-main">
            <BrandLogo :app-key="logoKeyFor(row)" :app-name="row.name" size="small" />
            <div class="stack-xs min-w-0">
              <div class="instance-title-line">
                <strong class="object-title">{{ row.name }}</strong>
                <StatusBadge :status="instanceBadgeStatus(row)" :label="instanceStatusLabel(row)" />
              </div>
              <span class="muted text-ellipsis instance-subline">{{ runtimeSummary(row) }}</span>
            </div>
          </div>
          <div class="object-meta">
            <span class="meta-label">{{ domainHost(row) ? '访问域名' : '暴露端口' }}</span>
            <strong class="mono text-ellipsis" :class="{ muted: !hasDirectEntry(row) }" :title="domainUrl(row) || portSummary(row)">
              {{ domainHost(row) || portSummary(row) }}
            </strong>
          </div>
          <div class="object-meta">
            <span class="meta-label">镜像版本</span>
            <strong class="mono text-ellipsis" :title="imageVersion(row)">{{ imageVersion(row) }}</strong>
          </div>
          <div class="object-meta">
            <span class="meta-label">登记时间</span>
            <strong class="mono">{{ formatDate(row.created_at) }}</strong>
          </div>
          <div class="object-actions" @click.stop>
            <a v-if="openUrl(row)" class="btn btn-small" :href="openUrl(row)!" target="_blank" rel="noopener noreferrer">
              <ExternalLink :size="14" aria-hidden="true" />
              {{ domainHost(row) ? '域名打开' : '打开' }}
            </a>
            <a
              v-if="hasBothEntries(row)"
              class="btn btn-small mono"
              :href="lanUrl(row)!"
              target="_blank"
              rel="noopener noreferrer"
              :title="`内网访问 ${lanLabel(row)}`"
            >
              LAN {{ portSummary(row) }}
            </a>
            <button v-if="!isAssociated(row) && !isSystemd(row)" class="btn btn-small" type="button" @click="pendingBackup = row">
              <Archive :size="14" aria-hidden="true" />
              备份
            </button>
            <button class="btn btn-small" type="button" @click="selected = row">管理</button>
          </div>
        </article>
      </div>
      <StateBlock v-else-if="rows.length" title="没有匹配的应用实例" description="尝试清空搜索词或切换运行类型筛选。">
        <button class="btn" type="button" @click="query = ''; runtimeFilter = 'all'">重置筛选</button>
      </StateBlock>
      <StateBlock v-if="!loading && !rows.length && !error" title="暂无应用实例" description="可以从应用市场安装应用，或关联已有项目、容器和系统服务。">
        <RouterLink class="btn btn-primary" to="/marketplace">前往应用市场</RouterLink>
      </StateBlock>
    </section>
    <DetailDrawer
      :open="Boolean(selected)"
      :title="selected?.name || '应用实例'"
      :description="selected ? (isSystemd(selected) ? String(selected.config.service_unit) : isCompose(selected) ? selected.compose_project : `${selected.compose_project} · ${selected.container_name || '未绑定容器'}`) : ''"
      @close="selected = null"
    >
      <template #meta>
        <StatusBadge v-if="selected" :status="instanceBadgeStatus(selected)" :label="instanceStatusLabel(selected)" />
        <span v-if="selected && exposedPorts(selected).length" class="chip mono">{{ portSummary(selected) }}</span>
        <span v-if="selected" class="chip">{{ isSystemd(selected) ? (isAssociated(selected) ? '系统服务 · 仅关联' : '系统服务 · 已托管') : isCompose(selected) ? (isAssociated(selected) ? 'Compose · 仅关联' : 'Compose · 已托管') : imageVersion(selected) }}</span>
      </template>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">实例概览</h3>
        <div class="detail-grid pad-0">
          <div class="instance-domain-cell">
            <div class="instance-domain-head">
              <span class="meta-label">域名入口</span>
              <button
                v-if="isAdmin && !editingAccessUrl"
                class="sp-micro-btn"
                type="button"
                @click="startEditAccessUrl(selected)"
              >
                编辑
              </button>
            </div>
            <template v-if="editingAccessUrl">
              <div class="instance-domain-edit">
                <input
                  v-model.trim="accessUrlDraft"
                  class="input mono"
                  placeholder="https://app.example.com（留空清除）"
                  aria-label="域名入口地址"
                  @keydown.enter.prevent="saveAccessUrl"
                />
                <div class="instance-domain-actions">
                  <button class="btn btn-primary btn-small" type="button" :disabled="accessUrlBusy" @click="saveAccessUrl">
                    {{ accessUrlBusy ? '保存中…' : '保存' }}
                  </button>
                  <button class="btn btn-small" type="button" :disabled="accessUrlBusy" @click="cancelEditAccessUrl">取消</button>
                </div>
              </div>
              <small v-if="accessUrlError" class="c-err">{{ accessUrlError }}</small>
            </template>
            <template v-else>
              <a
                v-if="domainUrl(selected)"
                class="sp-port-link mono text-ellipsis"
                :href="domainUrl(selected)!"
                target="_blank"
                rel="noopener noreferrer"
                :title="domainUrl(selected)!"
              >
                {{ domainUrl(selected) }}
                <ExternalLink :size="12" aria-hidden="true" />
              </a>
              <span v-else class="muted">未配置</span>
            </template>
          </div>
          <div>
            <span class="meta-label">内网地址</span>
            <a
              v-if="lanUrl(selected)"
              class="sp-lan-link mono text-ellipsis"
              :href="lanUrl(selected)!"
              target="_blank"
              rel="noopener noreferrer"
              :title="lanUrl(selected)!"
            >
              {{ lanLabel(selected) || lanUrl(selected) }}
              <ExternalLink :size="12" aria-hidden="true" />
            </a>
            <strong v-else class="mono text-ellipsis">{{ portSummary(selected) }}</strong>
          </div>
          <div><span class="meta-label">镜像版本</span><strong class="mono text-ellipsis">{{ imageVersion(selected) }}</strong></div>
          <div><span class="meta-label">实例标识</span><strong class="mono text-ellipsis">{{ selected.compose_project }}</strong></div>
          <div><span class="meta-label">目标节点</span><strong>{{ target.servers.find((server) => server.id === selected?.server_id)?.name || `服务器 ${selected.server_id}` }}</strong></div>
          <div v-if="isSystemd(selected)"><span class="meta-label">系统服务</span><strong class="mono">{{ selected.config.service_unit }}</strong></div>
          <div v-if="!isCompose(selected) && !isSystemd(selected)"><span class="meta-label">容器</span><strong>{{ selected.container_name || '未绑定' }}</strong></div>
          <div v-if="!isCompose(selected) && !isSystemd(selected)"><span class="meta-label">安装路径</span><strong class="mono text-ellipsis">{{ selected.install_path }}</strong></div>
          <div v-if="isCompose(selected)"><span class="meta-label">服务</span><strong>{{ selected.compose?.services.join('、') || '未发现服务' }}</strong></div>
          <div v-if="isCompose(selected)"><span class="meta-label">配置文件</span><strong class="mono text-ellipsis">{{ selected.compose?.config_files?.[0]?.host_path || '未发现配置文件' }}</strong></div>
        </div>
      </div>
      <div v-if="selected?.service_error" class="alert alert-warning">{{ selected.service_error }}</div>
      <div v-if="selected && !isCompose(selected) && !isSystemd(selected) && !isAssociated(selected)" class="drawer-section">
        <h3 class="drawer-section-title">生命周期</h3>
        <div class="scan-steps pad-0">
          <div class="scan-step scan-step-done"><span>访问</span><strong>{{ openUrl(selected) ? '可打开' : '未配置入口' }}</strong></div>
          <div class="scan-step scan-step-done"><span>备份</span><strong>可创建记录</strong></div>
          <div class="scan-step"><span>更新</span><strong>确认后执行</strong></div>
          <div class="scan-step"><span>卸载</span><strong>确认后执行</strong></div>
        </div>
      </div>
      <div v-if="selected && !isCompose(selected) && !isSystemd(selected) && !isAssociated(selected)" class="danger-panel">
        <strong>变更操作</strong>
        <span class="muted">配置、更新和卸载会影响应用容器。</span>
        <div class="action-cell">
          <button class="btn" @click="configuring = selected">配置</button>
          <button class="btn" @click="startUpdate(selected)"><RotateCw :size="16" aria-hidden="true" />更新</button>
          <button class="btn btn-ghost-danger danger-zone" @click="uninstalling = selected"><Trash2 :size="16" aria-hidden="true" />卸载</button>
        </div>
      </div>
      <div v-if="selected && isAssociated(selected) && isCompose(selected)" class="drawer-section">
        <div class="action-cell">
          <RouterLink v-if="isLocalInstance(selected)" class="btn" :to="{ name: 'ComposeConfig', params: { name: selected.compose_project } }" @click="selectInstanceTarget(selected)">查看 Compose 配置</RouterLink>
          <button class="btn btn-primary" @click="takingOverCompose = selected">接管项目</button>
          <button class="btn" @click="disconnecting = selected">取消关联</button>
        </div>
      </div>
      <div v-if="selected && isAssociated(selected) && !isCompose(selected) && !isSystemd(selected)" class="drawer-section">
        <div class="action-cell">
          <RouterLink v-if="selected.container?.id" class="btn" :to="`/docker/containers/${selected.container.id}`" @click="selectInstanceTarget(selected)">查看容器</RouterLink>
          <button class="btn btn-primary" @click="takingOverContainer = selected">接管容器</button>
          <button class="btn" @click="disconnecting = selected">取消关联</button>
        </div>
      </div>
      <div v-if="selected && isSystemd(selected)" class="drawer-section">
        <button class="btn btn-primary" @click="managingService = selected">管理系统服务</button>
      </div>
      <div v-if="selected && isManagedCompose(selected)" class="drawer-section">
        <button class="btn btn-primary" @click="selectInstanceTarget(selected); managingCompose = selected">管理 Compose 应用</button>
      </div>
      <template #footer>
        <a v-if="selected && openUrl(selected)" class="btn btn-primary" :href="openUrl(selected)!" target="_blank" rel="noopener noreferrer">
          <ExternalLink :size="16" aria-hidden="true" />
          {{ domainUrl(selected) ? '域名打开' : '打开 Web 页面' }}
        </a>
        <a v-if="selected && hasBothEntries(selected)" class="btn mono" :href="lanUrl(selected)!" target="_blank" rel="noopener noreferrer">
          <ExternalLink :size="15" aria-hidden="true" />
          LAN {{ lanLabel(selected) || portSummary(selected) }}
        </a>
        <button v-if="selected && !isAssociated(selected) && !isSystemd(selected)" class="btn" @click="pendingBackup = selected">
          <Archive :size="16" aria-hidden="true" />
          备份
        </button>
        <RouterLink v-if="selected?.container?.id" class="btn" :to="`/docker/containers/${selected.container.id}#logs`" @click="selectInstanceTarget(selected)">查看容器日志</RouterLink>
      </template>
    </DetailDrawer>
    <AppConfigurationDialog
      :instance="configuring"
      @close="configuring = null"
      @updated="configuring = null; selected = null; status = '实例配置已更新'; load()"
    />
    <AppUninstallDialog :instance="uninstalling" @close="uninstalling = null" @removed="onUninstalled" />
    <AssociateComposeDialog
      :open="associating"
      :projects="associableProjects"
      :target-scope="target.scope"
      @close="associating = false"
      @associated="associating = false; status = 'Compose 项目已关联'; load()"
    />
    <AssociateContainerDialog
      :open="associatingContainer" :containers="associableContainers" :target-scope="target.scope"
      @close="associatingContainer = false"
      @associated="associatingContainer = false; status = 'Docker 容器已关联'; load()"
    />
    <AssociateServiceDialog
      :open="associatingService" :target-scope="target.scope" :known-units="knownServiceUnits"
      @close="associatingService = false"
      @associated="associatingService = false; status = '系统服务已关联'; load()"
    />
    <ComposeInstallDialog :open="installingCompose" :target-scope="target.scope" @close="installingCompose = false" @installed="onComposeInstalled" />
    <ComposeTakeoverDialog
      :instance="takingOverCompose"
      @close="takingOverCompose = null"
      @taken-over="takingOverCompose = null; selected = null; status = 'Compose 项目已接管'; load()"
    />
    <ContainerTakeoverDialog
      :instance="takingOverContainer"
      @close="takingOverContainer = null"
      @taken-over="takingOverContainer = null; selected = null; status = 'Docker 容器已接管'; load()"
    />
    <SystemServiceDialog
      :instance="managingService" @close="managingService = null"
      @updated="(message) => { status = message; selected = null; load() }"
    />
    <ManagedComposeDialog
      :instance="managingCompose"
      @close="managingCompose = null"
      @updated="(message) => { status = message; selected = null; load() }"
      @edit-context="(instance) => { managingCompose = null; editingComposeContext = instance }"
      @edit-environment="(instance) => { managingCompose = null; editingComposeEnvironment = instance }"
    />
    <ComposeContextDialog
      :instance="editingComposeContext" @close="editingComposeContext = null"
      @updated="editingComposeContext = null; selected = null; status = 'Compose 执行配置已保存'; load()"
    />
    <ComposeEnvironmentDialog
      :instance="editingComposeEnvironment" @close="editingComposeEnvironment = null"
      @updated="editingComposeEnvironment = null; selected = null; status = '环境文件已保存，请确认并应用 Compose 配置'; load()"
    />
    <ActionConfirmDialog
      :open="Boolean(disconnecting)"
      title="取消关联"
      :message="disconnecting ? `取消与 ${disconnecting.name} 的关联，原有资源会保留。` : ''"
      confirm-label="取消关联"
      :busy="disconnectBusy"
      @close="disconnecting = null"
      @confirm="disconnect"
    />
    <ActionConfirmDialog
      :open="Boolean(pending)"
      title="更新应用"
      :message="pending ? `目标应用：${pending.name}；目标版本：${updateVersion || '未设置'}。更新需要重建容器，服务可能中断。建议先创建备份。` : ''"
      confirm-label="更新"
      :confirm-disabled="!updateVersion.trim()"
      @close="pending = null"
      @confirm="confirmAction"
    >
      <label v-if="pending" class="version-update-field">
        <span class="version-update-label">目标版本</span>
        <span class="version-update-current">当前 {{ imageVersion(pending) }}</span>
        <input v-model.trim="updateVersion" class="version-update-input" maxlength="80" pattern="[A-Za-z0-9_][A-Za-z0-9_.-]*" placeholder="例如 1.37.0 或 latest" />
      </label>
      <label v-if="pending && !isLocalInstance(pending)" class="field">
        <span>目标机 Docker 认证目录（可选）</span>
        <input v-model.trim="updateRegistryDir" class="input mono" maxlength="4096" placeholder="/home/user/.docker" />
        <small class="muted">留空使用匿名拉取；填写目录后将用于此次及后续更新。</small>
      </label>
    </ActionConfirmDialog>
    <AppBackupDialog :instance="pendingBackup" @close="pendingBackup = null" @created="onBackupCreated" />
  </section>
</template>
