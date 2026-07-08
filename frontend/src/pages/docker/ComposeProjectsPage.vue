<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Box, FilePenLine, Layers, Play, Power, RefreshCw, RotateCw, ScrollText, Search, Trash2 } from 'lucide-vue-next'
import ActionMenu from '@/components/shared/ActionMenu.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import ComposeLogDrawer from '@/components/docker/ComposeLogDrawer.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import DetailDrawer from '@/components/shared/DetailDrawer.vue'
import EmptyState from '@/components/shared/EmptyState.vue'
import LoadingState from '@/components/shared/LoadingState.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { useRouteQueryState } from '@/composables/useRouteQueryState'
import { notifySuccess } from '@/services/notifications'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'

const target = useTargetStore()
const rows = ref<any[]>([])
const loadFailed = ref(false)
const status = ref('')
const loading = ref(false)
const query = ref('')
const selectedProject = ref<any | null>(null)
const composeLogTarget = ref<{ project: any; service?: string; container?: string } | null>(null)
const actionBusy = ref(false)
const pendingDeleteProject = ref<any | null>(null)
const pendingRuntimeAction = ref<{ project: any; action: 'up' | 'down' | 'restart' } | null>(null)
const deleteDeploymentManifest = ref(false)
const deleteBusy = ref(false)

useRouteQueryState('q', query, { defaultValue: '' })

const metrics = computed(() => ({
  projects: rows.value.length,
  services: rows.value.reduce((total, row) => total + row.services.length, 0),
  containers: rows.value.reduce((total, row) => total + row.container_count, 0),
  running: rows.value.reduce((total, row) => total + row.running_count, 0),
}))

const attentionProjects = computed(() => sortedRows.value.filter(projectNeedsAttention).slice(0, 4))

const filteredRows = computed(() => {
  const needle = query.value.trim().toLowerCase()
  const source = sortedRows.value
  if (!needle) return source
  return source.filter((row) => [row.name, row.services.join(' ')].join(' ').toLowerCase().includes(needle))
})

const sortedRows = computed(() =>
  [...rows.value].sort(
    (a, b) =>
      Number(projectNeedsAttention(b)) - Number(projectNeedsAttention(a)) ||
      b.container_count - a.container_count ||
      String(a.name).localeCompare(String(b.name)),
  ),
)

function projectNeedsAttention(row: any) {
  return row.container_count > 0 && row.running_count !== row.container_count
}

function projectFullyRunning(row: any) {
  return row.container_count > 0 && row.running_count === row.container_count
}

function projectHasRunningContainers(row: any) {
  return row.running_count > 0
}

function projectStatus(row: any) {
  if (!row.container_count) return 'unchecked'
  if (projectNeedsAttention(row)) return 'warning'
  return 'running'
}

function projectStatusLabel(row: any) {
  if (!row.container_count) return '无容器'
  if (projectNeedsAttention(row)) return '需关注'
  return '全部运行'
}

function projectConfigLabel(row: any) {
  if (row.config_editable) return '可保存'
  if (row.config_available) return '只读'
  if (row.config_file_count) return row.config_files?.[0]?.status_label || '未挂载'
  return '未定位'
}

function projectConfigStatus(row: any) {
  if (row.config_editable) return 'available'
  if (row.config_available) return 'info'
  if (row.config_file_count) return row.config_files?.[0]?.status === 'missing' ? 'missing' : 'warning'
  return 'muted'
}

function composeFileStatus(file: any) {
  if (file.editable) return 'available'
  if (file.readable) return 'info'
  if (file.status === 'missing') return 'missing'
  return 'warning'
}

function configActionLabel(row: any) {
  if (!row.config_file_count) return ''
  return row.config_available ? '配置文件' : '查看路径'
}

function runRatio(row: any) {
  if (!row.container_count) return 0
  return Math.round((row.running_count / row.container_count) * 100)
}

function primaryRuntimeAction(row: any): 'up' | null {
  return projectFullyRunning(row) ? null : 'up'
}

function primaryRuntimeActionLabel(row: any) {
  if (!row.container_count || row.running_count === 0) return '启动'
  return '补齐运行'
}

function containersRouteForProject(row: any) {
  return { name: 'Containers', query: { compose: row.name } }
}

function configRouteForProject(row: any) {
  const firstFile = row.config_files?.[0]
  return firstFile?.host_path ? { name: 'ComposeConfig', params: { name: row.name }, query: { path: firstFile.host_path } } : { name: 'ComposeConfig', params: { name: row.name } }
}

function attentionContainersRoute() {
  return { name: 'Containers', query: { status: 'abnormal' } }
}

function nextStepLabel(row: any) {
  if (projectNeedsAttention(row)) return '处理异常容器'
  return '查看项目日志或配置'
}

function composeActionLabel(action: 'up' | 'down' | 'restart') {
  return {
    up: '启动项目',
    down: '停止项目',
    restart: '重启项目',
  }[action]
}

function composeActionImpact(project: any, action: 'up' | 'down' | 'restart') {
  const serviceText = `${project.services.length} 个服务`
  const containerText = `${project.running_count}/${project.container_count} 个容器运行中`
  const actionText = action === 'up' ? '启动缺失或已停止的服务' : action === 'down' ? '停止项目下正在运行的容器' : '重启项目下正在运行的容器'
  return `项目：${project.name}。范围：${serviceText}，${containerText}。影响：${actionText}。`
}

function openRuntimeAction(project: any, action: 'up' | 'down' | 'restart') {
  pendingRuntimeAction.value = { project, action }
}

function closeRuntimeAction() {
  if (actionBusy.value) return
  pendingRuntimeAction.value = null
}

function deleteProjectMessage(project: any | null) {
  if (!project) return ''
  const containerText = `${project.container_count} 个容器`
  const serviceText = `${project.services.length} 个服务`
  return `将从目录移除 ${project.name}，并清理该项目下的 ${serviceText}、${containerText}。不会删除数据卷和挂载目录。`
}

function openDeleteProject(project: any) {
  pendingDeleteProject.value = project
  deleteDeploymentManifest.value = false
}

function closeDeleteProject() {
  if (deleteBusy.value) return
  pendingDeleteProject.value = null
  deleteDeploymentManifest.value = false
}

function openComposeLogs(project: any, filter: { service?: string; container?: string } = {}) {
  composeLogTarget.value = { project, ...filter }
  selectedProject.value = null
}

function closeComposeLogs() {
  composeLogTarget.value = null
}

function containerStatus(row: any) {
  if (row.health === 'unhealthy') return 'failed'
  if (row.status === 'running') return 'running'
  if (row.status === 'exited') return 'warning'
  return row.status || 'unchecked'
}

function containerStatusLabel(row: any) {
  if (row.health === 'unhealthy') return '健康异常'
  if (row.status === 'running') return '运行中'
  if (row.status === 'exited') return '已退出'
  return row.status || '未知'
}

async function runComposeAction(project: any, action: 'up' | 'down' | 'restart') {
  if (actionBusy.value) return
  actionBusy.value = true
  status.value = `${composeActionLabel(action)}：${project.name}`
  try {
    await stackpilotApi.composeProjectAction(project.name, action, undefined, target.scope)
    selectedProject.value = null
    notifySuccess(`${composeActionLabel(action)}已执行：${project.name}`)
    await load(false)
  } catch {
    // Mutation errors are displayed by the global notification layer.
  } finally {
    actionBusy.value = false
    status.value = ''
  }
}

async function confirmComposeAction() {
  if (!pendingRuntimeAction.value) return
  const { project, action } = pendingRuntimeAction.value
  await runComposeAction(project, action)
  pendingRuntimeAction.value = null
}

async function deleteComposeProject() {
  if (!pendingDeleteProject.value || deleteBusy.value) return
  const projectName = pendingDeleteProject.value.name
  deleteBusy.value = true
  status.value = `删除项目：${projectName}`
  try {
    const result = await stackpilotApi.removeComposeProject(projectName, { delete_manifest: deleteDeploymentManifest.value }, target.scope)
    selectedProject.value = null
    pendingDeleteProject.value = null
    deleteDeploymentManifest.value = false
    const manifestText = result.manifest_deleted ? '部署清单已删除' : '部署清单已保留'
    notifySuccess(`已删除项目：${projectName}，${manifestText}`)
    await load(false)
  } catch {
    // Mutation errors are displayed by the global notification layer.
  } finally {
    deleteBusy.value = false
    status.value = ''
  }
}

async function load(clearStatus = true) {
  loading.value = true
  loadFailed.value = false
  if (clearStatus) status.value = ''
  try {
    if (!target.scope) return
    rows.value = await stackpilotApi.composeProjects(target.scope)
  } catch {
    rows.value = []
    selectedProject.value = null
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => target.scopeQuery, () => load())
</script>

<template>
  <section class="page">
    <PageHeader title="Compose 项目" description="按 Compose 项目查看服务和容器运行情况。">
      <button class="btn" :disabled="loading" @click="load()"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="status" class="alert">{{ status }}</div>
    <TargetCapabilityGate capability="docker" single>
    <section v-if="rows.length" class="docker-compose-hero">
      <div class="docker-hero-copy">
        <StatusBadge :status="attentionProjects.length ? 'warning' : 'running'" :label="attentionProjects.length ? '需要关注' : '运行稳定'" />
        <h2>{{ metrics.projects }} 个 Compose 项目</h2>
        <p>按项目聚合服务、容器和运行比例，异常项目会优先置顶。</p>
        <div class="docker-hero-stats">
          <div><span>服务</span><strong>{{ metrics.services }}</strong></div>
          <div><span>容器</span><strong>{{ metrics.containers }}</strong></div>
          <div><span>运行中</span><strong>{{ metrics.running }}</strong></div>
          <div><span>需关注</span><strong>{{ attentionProjects.length }}</strong></div>
        </div>
      </div>
      <div class="docker-focus-panel">
        <div class="docker-focus-head">
          <strong>{{ attentionProjects.length ? '优先处理项目' : '运行面稳定' }}</strong>
          <RouterLink class="btn" :to="attentionProjects.length ? attentionContainersRoute() : { name: 'Containers' }">查看容器</RouterLink>
        </div>
        <div v-if="attentionProjects.length" class="stack-sm">
          <button
            v-for="project in attentionProjects"
            :key="project.name"
            class="docker-focus-item"
            type="button"
            @click="selectedProject = project"
          >
            <span class="mono text-ellipsis">{{ project.name }}</span>
            <StatusBadge status="warning" :label="`${project.running_count}/${project.container_count} 运行`" />
          </button>
        </div>
        <div v-else class="docker-focus-empty">
          <Box :size="26" />
          <span>所有 Compose 项目容器都在运行。</span>
        </div>
      </div>
    </section>
    <section class="panel compose-catalog-panel">
      <LoadingState v-if="loading && !rows.length" title="正在扫描 Compose 项目" description="正在按 Docker Compose 标签归集服务和容器。" stage="Compose labels" />
      <template v-if="rows.length">
        <div class="panel-header">
          <h2 class="panel-title">项目目录</h2>
          <div class="toolbar">
            <Search :size="16" class="muted" />
            <input v-model="query" class="input" style="width: 260px" placeholder="搜索项目或服务" />
          </div>
        </div>
        <div v-if="filteredRows.length" class="compose-card-grid">
          <article
            v-for="row in filteredRows"
            :key="row.name"
            class="compose-project-card"
            :class="{ 'compose-project-card-warning': projectNeedsAttention(row) }"
          >
            <div class="compose-card-head">
              <div class="min-w-0">
                <strong class="compose-project-name mono">{{ row.name }}</strong>
                <span>{{ row.services.length }} 个服务 · {{ row.container_count }} 个容器</span>
              </div>
              <StatusBadge :status="projectStatus(row)" :label="projectStatusLabel(row)" />
            </div>
            <div class="compose-run-meter">
              <span :style="{ width: `${runRatio(row)}%` }" />
            </div>
            <div class="compose-card-summary">
              <span>{{ row.running_count }} / {{ row.container_count }} 运行</span>
              <span>{{ row.services.length }} 个服务</span>
              <span>配置 {{ projectConfigLabel(row) }}</span>
            </div>
            <div class="chip-list compose-service-list">
              <span v-for="service in row.services.slice(0, 4)" :key="`${row.name}:${service}`" class="chip">{{ service }}</span>
              <span v-if="row.services.length > 4" class="chip">+{{ row.services.length - 4 }}</span>
              <span v-if="!row.services.length" class="muted">未声明服务</span>
            </div>
            <div class="compose-card-action-bar">
              <button
                v-if="primaryRuntimeAction(row)"
                class="btn btn-primary compose-main-action"
                type="button"
                :disabled="actionBusy"
                @click="openRuntimeAction(row, 'up')"
              >
                <Play :size="16" />{{ primaryRuntimeActionLabel(row) }}
              </button>
              <button v-else class="btn btn-primary compose-main-action" type="button" @click="selectedProject = row"><Layers :size="16" />项目详情</button>
              <button class="btn compose-secondary-action" type="button" @click="openComposeLogs(row)"><ScrollText :size="16" />日志</button>
              <ActionMenu label="更多">
                <RouterLink v-if="row.config_file_count" class="btn" :to="configRouteForProject(row)"><FilePenLine :size="16" />{{ configActionLabel(row) }}</RouterLink>
                <RouterLink class="btn" :to="containersRouteForProject(row)"><Box :size="16" />在容器管理中打开</RouterLink>
                <button v-if="projectHasRunningContainers(row)" class="btn" type="button" :disabled="actionBusy" @click="openRuntimeAction(row, 'restart')"><RotateCw :size="16" />重启</button>
                <button v-if="projectHasRunningContainers(row)" class="btn btn-ghost-danger" type="button" :disabled="actionBusy" @click="openRuntimeAction(row, 'down')"><Power :size="16" />停止</button>
                <button v-if="primaryRuntimeAction(row)" class="btn" type="button" @click="selectedProject = row">详情</button>
                <button class="btn btn-ghost-danger" type="button" :disabled="deleteBusy" @click="openDeleteProject(row)"><Trash2 :size="16" />删除</button>
              </ActionMenu>
            </div>
          </article>
        </div>
        <EmptyState v-else title="没有匹配的项目" description="调整项目或服务关键词后再试。" />
      </template>
      <EmptyState v-if="!loading && !rows.length && !loadFailed" title="未发现 Compose 项目" description="当前没有带 Compose 项目标记的容器。可以先从容器页查看原始容器。" :icon="Layers">
        <RouterLink class="btn" to="/docker/containers">查看容器</RouterLink>
      </EmptyState>
      <EmptyState v-if="!loading && loadFailed" title="项目未加载" description="刷新后重试。">
        <button class="btn" type="button" @click="load()">刷新</button>
      </EmptyState>
    </section>
    <DetailDrawer
      :open="Boolean(selectedProject)"
      :title="selectedProject?.name || 'Compose 项目'"
      :description="selectedProject ? `服务 ${selectedProject.services.length} 个，容器 ${selectedProject.container_count} 个` : ''"
      @close="selectedProject = null"
    >
      <template #meta>
        <StatusBadge v-if="selectedProject" :status="selectedProject.running_count === selectedProject.container_count ? 'running' : 'warning'" :label="selectedProject.running_count === selectedProject.container_count ? '全部运行' : '需关注'" />
        <span v-if="selectedProject" class="chip">{{ selectedProject.running_count }} / {{ selectedProject.container_count }} 运行</span>
      </template>
      <div v-if="selectedProject" class="drawer-section">
        <h3 class="drawer-section-title">服务</h3>
        <div class="chip-list">
          <button v-for="service in selectedProject.services" :key="service" class="chip chip-button" type="button" @click="openComposeLogs(selectedProject, { service })">
            {{ service }}
          </button>
          <span v-if="!selectedProject.services.length" class="muted">未声明服务</span>
        </div>
      </div>
      <div v-if="selectedProject?.containers?.length" class="drawer-section">
        <h3 class="drawer-section-title">容器</h3>
        <div class="compose-container-list">
          <article v-for="container in selectedProject.containers" :key="container.id" class="compose-container-row">
            <div class="min-w-0">
              <strong class="text-ellipsis">{{ container.name }}</strong>
              <span class="muted">{{ container.compose_service ? `服务 ${container.compose_service}` : '独立容器' }}</span>
            </div>
            <StatusBadge :status="containerStatus(container)" :label="containerStatusLabel(container)" />
            <button class="btn" type="button" @click="openComposeLogs(selectedProject, { container: container.id })"><ScrollText :size="16" />日志</button>
            <RouterLink class="btn" :to="`/docker/containers/${container.id}`">详情</RouterLink>
          </article>
        </div>
      </div>
      <div v-if="selectedProject" class="drawer-section">
        <h3 class="drawer-section-title">项目状态</h3>
        <div class="detail-grid" style="padding: 0">
          <div><span class="meta-label">容器</span><strong>{{ selectedProject.container_count }}</strong></div>
          <div><span class="meta-label">运行中</span><strong>{{ selectedProject.running_count }}</strong></div>
          <div><span class="meta-label">配置</span><strong>{{ projectConfigLabel(selectedProject) }}</strong></div>
          <div><span class="meta-label">下一步</span><strong>{{ nextStepLabel(selectedProject) }}</strong></div>
        </div>
      </div>
      <div v-if="selectedProject" class="drawer-section">
        <h3 class="drawer-section-title">运行操作</h3>
        <div class="compose-project-action-grid">
          <button v-if="primaryRuntimeAction(selectedProject)" class="btn btn-primary" type="button" :disabled="actionBusy" @click="openRuntimeAction(selectedProject, 'up')"><Play :size="16" />{{ primaryRuntimeActionLabel(selectedProject) }}</button>
          <button v-if="projectHasRunningContainers(selectedProject)" class="btn" type="button" :disabled="actionBusy" @click="openRuntimeAction(selectedProject, 'restart')"><RotateCw :size="16" />重启</button>
          <button v-if="projectHasRunningContainers(selectedProject)" class="btn btn-ghost-danger" type="button" :disabled="actionBusy" @click="openRuntimeAction(selectedProject, 'down')"><Power :size="16" />停止</button>
        </div>
      </div>
      <div v-if="selectedProject?.config_files?.length" class="drawer-section">
        <h3 class="drawer-section-title">配置文件</h3>
        <div class="stack-sm">
          <RouterLink
            v-for="file in selectedProject.config_files"
            :key="file.host_path"
            class="docker-focus-item compose-config-link"
            :title="file.host_path"
            :to="{ name: 'ComposeConfig', params: { name: selectedProject.name }, query: { path: file.host_path } }"
          >
            <span class="mono compose-config-path">{{ file.host_path }}</span>
            <StatusBadge :status="composeFileStatus(file)" :label="file.status_label" />
          </RouterLink>
        </div>
      </div>
      <template #footer>
        <RouterLink v-if="selectedProject?.config_file_count" class="btn" :to="configRouteForProject(selectedProject)"><FilePenLine :size="16" />{{ configActionLabel(selectedProject) }}</RouterLink>
        <button v-if="selectedProject" class="btn" type="button" @click="openComposeLogs(selectedProject)"><ScrollText :size="16" />项目日志</button>
        <RouterLink v-if="selectedProject" class="btn" :to="containersRouteForProject(selectedProject)">在容器管理中打开</RouterLink>
        <button v-if="selectedProject" class="btn btn-ghost-danger" type="button" :disabled="deleteBusy" @click="openDeleteProject(selectedProject)"><Trash2 :size="16" />删除</button>
      </template>
    </DetailDrawer>
    <ActionConfirmDialog
      :open="Boolean(pendingRuntimeAction)"
      :title="pendingRuntimeAction ? composeActionLabel(pendingRuntimeAction.action) : '运行操作'"
      :message="pendingRuntimeAction ? composeActionImpact(pendingRuntimeAction.project, pendingRuntimeAction.action) : ''"
      :confirm-label="pendingRuntimeAction ? composeActionLabel(pendingRuntimeAction.action) : '确认'"
      :busy-label="pendingRuntimeAction ? `正在${composeActionLabel(pendingRuntimeAction.action)}` : '处理中'"
      :danger="pendingRuntimeAction?.action !== 'up'"
      :busy="actionBusy"
      :confirm-disabled="actionBusy"
      @close="closeRuntimeAction"
      @confirm="confirmComposeAction"
    />
    <ActionConfirmDialog
      :open="Boolean(pendingDeleteProject)"
      title="删除 Compose 项目"
      :message="deleteProjectMessage(pendingDeleteProject)"
      confirm-label="删除项目"
      busy-label="正在删除"
      danger
      :busy="deleteBusy"
      @close="closeDeleteProject"
      @confirm="deleteComposeProject"
    >
      <div v-if="pendingDeleteProject" class="confirm-fields">
        <label class="toolbar" style="margin-top: 12px">
          <input v-model="deleteDeploymentManifest" type="checkbox" />
          <span>同时删除部署清单文件</span>
        </label>
        <p class="muted" style="margin-top: 8px">数据卷和挂载目录不会被删除。</p>
      </div>
    </ActionConfirmDialog>
    <ComposeLogDrawer
      :open="Boolean(composeLogTarget)"
      :project="composeLogTarget?.project || null"
      :target-scope="target.scope"
      :initial-service="composeLogTarget?.service"
      :initial-container="composeLogTarget?.container"
      @close="closeComposeLogs"
    />
    </TargetCapabilityGate>
  </section>
</template>
