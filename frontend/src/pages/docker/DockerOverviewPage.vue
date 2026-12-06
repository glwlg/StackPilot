<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ArrowUpRight, Container, HardDrive, Image, Layers, Network, RefreshCw, Server } from 'lucide-vue-next'
import { projectBadgeStatus, projectNeedsAttention, projectStatusLabel } from '@/components/docker/containerStatus'
import BrandLogo from '@/components/marketplace/BrandLogo.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { DOCKER_WORKSPACE_TABS } from '@/data/workspaceTabs'
import { stackpilotApi } from '@/services/stackpilot'
import { formatError } from '@/services/api'
import { formatDate } from '@/components/shared/Formatters'
import { useTargetStore } from '@/stores/target'

const target = useTargetStore()
const summary = ref<any>(null)
const projects = ref<any[]>([])
const error = ref('')
const loading = ref(false)
const lastLoadedAt = ref<number | null>(null)

const stoppedContainers = computed(() => {
  if (!summary.value) return 0
  return Math.max(0, Number(summary.value.containers || 0) - Number(summary.value.containers_running || 0))
})

const activeProjects = computed(() =>
  [...projects.value].sort(
    (a, b) =>
      Number(b.running_count > 0) - Number(a.running_count > 0) ||
      b.running_count - a.running_count ||
      b.container_count - a.container_count ||
      String(a.name).localeCompare(String(b.name)),
  ),
)

function runRatio(project: any) {
  if (!project.container_count) return 0
  return Math.round((project.running_count / project.container_count) * 100)
}

async function load() {
  loading.value = true
  error.value = ''
  if (!target.scope) {
    summary.value = null
    projects.value = []
    loading.value = false
    return
  }
  try {
    const [summaryData, projectData] = await Promise.all([
      stackpilotApi.dockerSummary(target.scope),
      stackpilotApi.composeProjects(target.scope),
    ])
    summary.value = summaryData
    projects.value = projectData
    lastLoadedAt.value = Date.now()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => target.scopeQuery, load)
</script>

<template>
  <section class="page">
    <PageHeader title="Docker 概览" description="统一掌控 Docker Engine 拓扑、运行容器、Compose 编排栈与持久化资源。">
      <span v-if="lastLoadedAt" class="header-meta-stamp mono">更新于 {{ formatDate(lastLoadedAt) }}</span>
      <button class="btn" type="button" @click="load" :disabled="loading">
        <RefreshCw :size="16" :class="{ 'is-spinning': loading }" aria-hidden="true" />
        刷新
      </button>
    </PageHeader>
    <WorkspaceTabs :items="DOCKER_WORKSPACE_TABS" aria-label="Docker 工作区" />

    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <TargetCapabilityGate capability="docker" single>
      <StateBlock v-if="loading && !summary" title="正在读取 Docker 状态" description="正在连接目标 Docker Engine 并扫描资源。" />
      <StateBlock v-if="!loading && !summary && !error" title="暂无 Docker 数据" description="当前没有可展示的 Docker Engine 信息。">
        <button class="btn" @click="load"><RefreshCw :size="16" aria-hidden="true" />刷新</button>
      </StateBlock>

      <template v-if="summary">
        <!-- Crisp Engine Spec Strip (no ugly dark slab, zero triple-duplicated counts) -->
        <section class="panel docker-engine-bar">
          <div class="docker-engine-identity">
            <StatusBadge status="running" label="Engine 已连接" />
            <strong>Docker {{ summary.server_version || '—' }}</strong>
            <span class="muted">{{ summary.operating_system || 'Linux' }} · {{ summary.architecture || 'x86_64' }}</span>
          </div>
          <span class="muted">
            {{ stoppedContainers ? `${stoppedContainers} 个容器已停止` : '全部容器处于运行态' }}
          </span>
        </section>

        <!-- Clickable Resource Pulse Row -->
        <div class="docker-kpi-row">
          <RouterLink class="pulse-tile" to="/docker/containers">
            <div class="pulse-tile-top">
              <span class="metric-icon tone-green"><Container :size="17" aria-hidden="true" /></span>
              <ArrowUpRight :size="15" class="pulse-tile-arrow" aria-hidden="true" />
            </div>
            <div class="pulse-tile-label">容器</div>
            <div class="pulse-tile-value">{{ summary.containers_running }} <span class="pulse-tile-denom">/ {{ summary.containers }}</span></div>
            <div class="pulse-tile-note">{{ stoppedContainers ? `${stoppedContainers} 个未运行` : '全部运行中' }}</div>
          </RouterLink>

          <RouterLink class="pulse-tile" to="/docker/compose">
            <div class="pulse-tile-top">
              <span class="metric-icon tone-blue"><Layers :size="17" aria-hidden="true" /></span>
              <ArrowUpRight :size="15" class="pulse-tile-arrow" aria-hidden="true" />
            </div>
            <div class="pulse-tile-label">Compose 栈</div>
            <div class="pulse-tile-value">{{ projects.length }}</div>
            <div class="pulse-tile-note">已归集编排项目</div>
          </RouterLink>

          <RouterLink class="pulse-tile" to="/docker/images">
            <div class="pulse-tile-top">
              <span class="metric-icon tone-black"><Image :size="17" aria-hidden="true" /></span>
              <ArrowUpRight :size="15" class="pulse-tile-arrow" aria-hidden="true" />
            </div>
            <div class="pulse-tile-label">镜像</div>
            <div class="pulse-tile-value">{{ summary.images }}</div>
            <div class="pulse-tile-note">镜像与空间清理</div>
          </RouterLink>

          <RouterLink class="pulse-tile" to="/docker/volumes">
            <div class="pulse-tile-top">
              <span class="metric-icon tone-black"><HardDrive :size="17" aria-hidden="true" /></span>
              <ArrowUpRight :size="15" class="pulse-tile-arrow" aria-hidden="true" />
            </div>
            <div class="pulse-tile-label">数据卷</div>
            <div class="pulse-tile-value">{{ summary.volumes }}</div>
            <div class="pulse-tile-note">持久化卷与挂载</div>
          </RouterLink>

          <RouterLink class="pulse-tile" to="/docker/networks">
            <div class="pulse-tile-top">
              <span class="metric-icon tone-black"><Network :size="17" aria-hidden="true" /></span>
              <ArrowUpRight :size="15" class="pulse-tile-arrow" aria-hidden="true" />
            </div>
            <div class="pulse-tile-label">网络</div>
            <div class="pulse-tile-value">{{ summary.networks }}</div>
            <div class="pulse-tile-note">网桥与容器连通</div>
          </RouterLink>
        </div>

        <section class="panel compose-catalog-panel">
          <div class="panel-header">
            <h2 class="panel-title">活跃 Compose 项目 <span class="panel-count mono">{{ projects.length }}</span></h2>
            <RouterLink class="btn btn-small" to="/docker/compose">
              <Layers :size="14" aria-hidden="true" />
              查看全部
            </RouterLink>
          </div>
          <StateBlock v-if="loading && !projects.length" title="正在扫描 Compose 项目" description="正在按 Docker Compose 标签归集容器。" />
          <StateBlock v-else-if="!projects.length" title="未发现 Compose 项目" description="当前 Docker 容器没有 Compose 项目标记，仍可在容器页查看原始容器。" :icon="Server">
            <RouterLink class="btn" to="/docker/containers">查看容器</RouterLink>
          </StateBlock>
          <div v-else class="compose-card-grid">
            <RouterLink
              v-for="project in activeProjects.slice(0, 9)"
              :key="project.name"
              class="compose-project-card"
              :class="{ 'compose-project-card-warning': projectNeedsAttention(project) }"
              :to="{ name: 'ComposeProjects', query: { q: project.name } }"
            >
              <div class="compose-card-head">
                <div class="compose-card-identity">
                  <BrandLogo :app-key="project.name" :app-name="project.name" size="tiny" />
                  <div class="min-w-0">
                    <strong class="compose-project-name mono">{{ project.name }}</strong>
                    <span class="compose-card-subline">{{ project.services.length }} 个服务</span>
                  </div>
                </div>
                <StatusBadge :status="projectBadgeStatus(project)" :label="projectStatusLabel(project)" />
              </div>
              <div class="compose-meter-row">
                <div class="compose-run-meter">
                  <span :style="{ width: `${runRatio(project)}%` }" />
                </div>
                <span class="compose-meter-ratio mono">{{ project.running_count }}/{{ project.container_count }}</span>
              </div>
              <div class="compose-service-inline">
                <span class="mono text-ellipsis">{{ project.services.slice(0, 4).join(' · ') || '未声明服务' }}</span>
              </div>
            </RouterLink>
          </div>
        </section>
      </template>
    </TargetCapabilityGate>
  </section>
</template>
