<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  AlertTriangle,
  Box,
  Boxes,
  CheckCircle2,
  Container,
  FilePenLine,
  Layers,
  Play,
  Power,
  RefreshCw,
  RotateCw,
  ScrollText,
  Search,
  Trash2,
} from 'lucide-vue-next'
import ActionMenu from '@/components/shared/ActionMenu.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import BrandLogo from '@/components/marketplace/BrandLogo.vue'
import ComposeLogDrawer from '@/components/docker/ComposeLogDrawer.vue'
import ComposeDeleteDialog from '@/components/docker/ComposeDeleteDialog.vue'
import { containerBadgeStatus, containerStatusLabel, projectBadgeStatus, projectNeedsAttention, projectStatusLabel } from '@/components/docker/containerStatus'
import MetricCard from '@/components/shared/MetricCard.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import DetailDrawer from '@/components/shared/DetailDrawer.vue'
import EmptyState from '@/components/shared/EmptyState.vue'
import LoadingState from '@/components/shared/LoadingState.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { DOCKER_WORKSPACE_TABS } from '@/data/workspaceTabs'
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

useRouteQueryState('q', query, { defaultValue: '' })

const metrics = computed(() => ({
  projects: rows.value.length,
  services: rows.value.reduce((total, row) => total + row.services.length, 0),
  containers: rows.value.reduce((total, row) => total + row.container_count, 0),
  running: rows.value.reduce((total, row) => total + row.running_count, 0),
}))

const sortedRows = computed(() =>
  [...rows.value].sort(
    (a, b) =>
      Number(projectNeedsAttention(b)) - Number(projectNeedsAttention(a)) ||
      b.container_count - a.container_count ||
      String(a.name).localeCompare(String(b.name)),
  ),
)

const attentionProjectCount = computed(() => rows.value.filter(projectNeedsAttention).length)
const attentionProjects = computed(() => sortedRows.value.filter(projectNeedsAttention).slice(0, 4))

const filteredRows = computed(() => {
  const needle = query.value.trim().toLowerCase()
  const source = sortedRows.value
  if (!needle) return source
  return source.filter((row) => [row.name, row.services.join(' ')].join(' ').toLowerCase().includes(needle))
})

function projectFullyRunning(row: any) {
  return row.container_count > 0 && row.running_count === row.container_count
}

function projectHasRunningContainers(row: any) {
  return row.running_count > 0
}

function projectConfigLabel(row: any) {
  if (row.config_editable) return '配置可编辑'
  if (row.config_available) return '配置只读'
  if (row.config_file_count) return `配置${row.config_files?.[0]?.status_label || '未挂载'}`
  return '配置未定位'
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
  return row.app_management === 'managed' || projectFullyRunning(row) ? null : 'up'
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

function openDeleteProject(project: any) {
  pendingDeleteProject.value = project
}

function closeDeleteProject() {
  pendingDeleteProject.value = null
}

function openComposeLogs(project: any, filter: { service?: string; container?: string } = {}) {
  composeLogTarget.value = { project, ...filter }
  selectedProject.value = null
}

function closeComposeLogs() {
  composeLogTarget.value = null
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

async function afterComposeDelete() {
  selectedProject.value = null
  await load(false)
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
    <PageHeader title="Compose 项目" description="按 Docker Compose 项目统一查看服务拓扑、容器健康度、日志与宿主机配置。">
      <RouterLink class="btn" :to="attentionProjects.length ? attentionContainersRoute() : { name: 'Containers' }">
        <Box :size="16" aria-hidden="true" />
        查看容器
      </RouterLink>
      <button class="btn" type="button" :disabled="loading" @click="load()">
        <RefreshCw :size="16" :class="{ 'is-spinning': loading }" aria-hidden="true" />
        刷新
      </button>
    </PageHeader>
    <WorkspaceTabs :items="DOCKER_WORKSPACE_TABS" aria-label="Docker 工作区" />
    <div v-if="status" class="alert">{{ status }}</div>
    <TargetCapabilityGate capability="docker" single>
      <div v-if="rows.length" class="metric-grid metric-grid-compact">
        <MetricCard label="Compose 项目" :value="metrics.projects" :icon="Layers" tone="blue" note="已发现编排栈" />
        <MetricCard label="服务定义" :value="metrics.services" :icon="Boxes" tone="black" note="声明服务总数" />
        <MetricCard
          label="运行容器"
          :value="`${metrics.running} / ${metrics.containers}`"
          :icon="Container"
          tone="green"
          :note="metrics.containers ? `${Math.round((metrics.running / metrics.containers) * 100)}% 运行中` : '暂无容器'"
        />
        <MetricCard
          label="健康检查"
          :value="attentionProjectCount ? `${attentionProjectCount} 项异常` : '全部正常'"
          :icon="attentionProjectCount ? AlertTriangle : CheckCircle2"
          :tone="attentionProjectCount ? 'orange' : 'green'"
          :note="attentionProjectCount ? '存在异常容器需处理' : '无健康告警'"
        />
      </div>

      <section v-if="attentionProjects.length" class="panel health-panel health-panel-warning">
        <div class="health-copy">
          <StatusBadge status="warning" label="需优先处理" />
          <div>
            <h2>{{ attentionProjectCount }} 个 Compose 项目存在健康异常</h2>
            <p>点击项目名称可快速打开详情并检查异常容器日志。</p>
          </div>
        </div>
        <div class="compose-attention-links">
          <button
            v-for="project in attentionProjects"
            :key="project.name"
            class="btn btn-small"
            type="button"
            @click="selectedProject = project"
          >
            <span class="mono">{{ project.name }}</span>
          </button>
        </div>
      </section>

      <section class="panel compose-catalog-panel">
        <LoadingState v-if="loading && !rows.length" title="正在扫描 Compose 项目" description="正在按 Docker Compose 标签归集服务和容器。" stage="Compose labels" />
        <template v-if="rows.length">
          <div class="panel-header">
            <h2 class="panel-title">项目目录 <span class="panel-count mono">{{ filteredRows.length }}</span></h2>
            <div class="search-input-wrap">
              <Search :size="15" class="search-input-icon" aria-hidden="true" />
              <input v-model="query" class="input search-input-field" placeholder="搜索项目或服务名…" aria-label="搜索 Compose 项目" />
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
                <div class="compose-card-identity">
                  <BrandLogo :app-key="row.name" :app-name="row.name" size="tiny" />
                  <div class="min-w-0">
                    <strong class="compose-project-name mono" :title="row.name">{{ row.name }}</strong>
                    <span class="compose-card-subline">{{ row.services.length }} 个服务 · {{ projectConfigLabel(row) }}</span>
                  </div>
                </div>
                <StatusBadge :status="projectBadgeStatus(row)" :label="projectStatusLabel(row)" />
              </div>

              <div class="compose-meter-row">
                <div class="compose-run-meter">
                  <span :style="{ width: `${runRatio(row)}%` }" />
                </div>
                <span class="compose-meter-ratio mono">{{ row.running_count }}/{{ row.container_count }}</span>
              </div>

              <div class="compose-service-inline">
                <span v-if="row.services.length" class="mono text-ellipsis" :title="row.services.join(', ')">
                  {{ row.services.slice(0, 4).join(' · ') }}<template v-if="row.services.length > 4"> +{{ row.services.length - 4 }}</template>
                </span>
                <span v-else class="muted">未声明服务</span>
              </div>

              <div class="compose-card-action-bar">
                <button
                  v-if="primaryRuntimeAction(row)"
                  class="btn btn-primary btn-small compose-main-action"
                  type="button"
                  :disabled="actionBusy"
                  @click="openRuntimeAction(row, 'up')"
                >
                  <Play :size="14" aria-hidden="true" />{{ primaryRuntimeActionLabel(row) }}
                </button>
                <button v-else class="btn btn-small compose-main-action" type="button" @click="selectedProject = row">
                  <Layers :size="14" aria-hidden="true" />详情
                </button>
                <button class="btn btn-small compose-secondary-action" type="button" @click="openComposeLogs(row)">
                  <ScrollText :size="14" aria-hidden="true" />日志
                </button>
                <ActionMenu label="更多">
                  <RouterLink v-if="row.config_file_count" class="btn" :to="configRouteForProject(row)"><FilePenLine :size="15" aria-hidden="true" />{{ configActionLabel(row) }}</RouterLink>
                  <RouterLink v-if="row.associated_instance_id" class="btn" :to="{ name: 'AppInstances', query: { instance: row.associated_instance_id } }">查看关联应用</RouterLink>
                  <RouterLink class="btn" :to="containersRouteForProject(row)"><Box :size="15" aria-hidden="true" />在容器管理中打开</RouterLink>
                  <button v-if="row.app_management !== 'managed' && projectHasRunningContainers(row)" class="btn" type="button" :disabled="actionBusy" @click="openRuntimeAction(row, 'restart')"><RotateCw :size="15" aria-hidden="true" />重启</button>
                  <button v-if="row.app_management !== 'managed' && projectHasRunningContainers(row)" class="btn btn-ghost-danger" type="button" :disabled="actionBusy" @click="openRuntimeAction(row, 'down')"><Power :size="15" aria-hidden="true" />停止</button>
                  <button v-if="primaryRuntimeAction(row)" class="btn" type="button" @click="selectedProject = row">详情</button>
                  <button v-if="row.app_management !== 'managed'" class="btn btn-ghost-danger" type="button" @click="openDeleteProject(row)"><Trash2 :size="15" aria-hidden="true" />删除</button>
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
          <StatusBadge v-if="selectedProject" :status="projectBadgeStatus(selectedProject)" :label="projectStatusLabel(selectedProject)" />
          <span v-if="selectedProject" class="chip mono">{{ selectedProject.running_count }} / {{ selectedProject.container_count }} 运行</span>
        </template>
        <div v-if="selectedProject" class="drawer-section">
          <h3 class="drawer-section-title">服务（点击查看日志）</h3>
          <div class="chip-list">
            <button v-for="service in selectedProject.services" :key="service" class="chip chip-button mono" type="button" @click="openComposeLogs(selectedProject, { service })">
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
              <StatusBadge :status="containerBadgeStatus(container)" :label="containerStatusLabel(container)" />
              <button class="btn btn-small" type="button" @click="openComposeLogs(selectedProject, { container: container.id })"><ScrollText :size="14" aria-hidden="true" />日志</button>
              <RouterLink class="btn btn-small" :to="`/docker/containers/${container.id}`">详情</RouterLink>
            </article>
          </div>
        </div>
        <div v-if="selectedProject" class="drawer-section">
          <h3 class="drawer-section-title">项目状态</h3>
          <div class="detail-grid pad-0">
            <div><span class="meta-label">容器</span><strong class="mono">{{ selectedProject.container_count }}</strong></div>
            <div><span class="meta-label">运行中</span><strong class="mono">{{ selectedProject.running_count }}</strong></div>
            <div><span class="meta-label">配置</span><strong>{{ projectConfigLabel(selectedProject) }}</strong></div>
            <div><span class="meta-label">下一步</span><strong>{{ nextStepLabel(selectedProject) }}</strong></div>
          </div>
        </div>
        <div v-if="selectedProject && selectedProject.app_management !== 'managed'" class="drawer-section">
          <h3 class="drawer-section-title">运行操作</h3>
          <div class="compose-project-action-grid">
            <button v-if="primaryRuntimeAction(selectedProject)" class="btn btn-primary" type="button" :disabled="actionBusy" @click="openRuntimeAction(selectedProject, 'up')"><Play :size="16" aria-hidden="true" />{{ primaryRuntimeActionLabel(selectedProject) }}</button>
            <button v-if="projectHasRunningContainers(selectedProject)" class="btn" type="button" :disabled="actionBusy" @click="openRuntimeAction(selectedProject, 'restart')"><RotateCw :size="16" aria-hidden="true" />重启</button>
            <button v-if="projectHasRunningContainers(selectedProject)" class="btn btn-ghost-danger" type="button" :disabled="actionBusy" @click="openRuntimeAction(selectedProject, 'down')"><Power :size="16" aria-hidden="true" />停止</button>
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
          <RouterLink v-if="selectedProject?.associated_instance_id" class="btn" :to="{ name: 'AppInstances', query: { instance: selectedProject.associated_instance_id } }">查看关联应用</RouterLink>
          <RouterLink v-if="selectedProject?.config_file_count" class="btn" :to="configRouteForProject(selectedProject)"><FilePenLine :size="16" aria-hidden="true" />{{ configActionLabel(selectedProject) }}</RouterLink>
          <button v-if="selectedProject" class="btn" type="button" @click="openComposeLogs(selectedProject)"><ScrollText :size="16" aria-hidden="true" />项目日志</button>
          <RouterLink v-if="selectedProject" class="btn" :to="containersRouteForProject(selectedProject)">在容器管理中打开</RouterLink>
          <button v-if="selectedProject && selectedProject.app_management !== 'managed'" class="btn btn-ghost-danger" type="button" @click="openDeleteProject(selectedProject)"><Trash2 :size="16" aria-hidden="true" />删除</button>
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
      <ComposeDeleteDialog :project="pendingDeleteProject" :target-scope="target.scope" @close="closeDeleteProject" @deleted="afterComposeDelete" />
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
