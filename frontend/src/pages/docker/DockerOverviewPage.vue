<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { AlertTriangle, Container, HardDrive, Image, Layers, Network, RefreshCw, Server } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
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
const dockerHealthTitle = computed(() => {
  if (!summary.value) return '等待 Docker 状态'
  if (stoppedContainers.value) return `${stoppedContainers.value} 个容器未运行`
  return 'Docker Engine 已连接'
})
const dockerHealthDescription = computed(() => {
  if (!summary.value) return '刷新后会显示容器、镜像、数据卷、网络和 Compose 状态。'
  if (stoppedContainers.value) return '优先进入容器页查看退出容器、端口和资源状态。'
  return '容器、镜像、数据卷、网络和 Compose 项目可从这里进入管理。'
})
const objectCards = computed(() => {
  if (!summary.value) return []
  return [
    {
      to: '/docker/containers',
      label: '容器',
      value: `${summary.value.containers_running} / ${summary.value.containers}`,
      detail: stoppedContainers.value ? `${stoppedContainers.value} 个未运行` : '运行状态正常',
      icon: Container,
      status: stoppedContainers.value ? 'warning' : 'running',
    },
    { to: '/docker/images', label: '镜像', value: summary.value.images, detail: '镜像与清理分析', icon: Image, status: 'info' },
    { to: '/docker/volumes', label: '数据卷', value: summary.value.volumes, detail: '挂载和风险影响', icon: HardDrive, status: 'info' },
    { to: '/docker/networks', label: '网络', value: summary.value.networks, detail: '连接容器和归属', icon: Network, status: 'info' },
    { to: '/docker/compose', label: 'Compose', value: projects.value.length, detail: '项目和服务归集', icon: Layers, status: 'info' },
  ]
})

function projectNeedsAttention(project: any) {
  return project.container_count > 0 && project.running_count !== project.container_count
}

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
    const [summaryData, projectData] = await Promise.all([stackpilotApi.dockerSummary(target.scope), stackpilotApi.composeProjects(target.scope)])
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
    <PageHeader title="Docker 概览" description="查看 Docker Engine、容器、镜像、网络和数据卷状态。">
      <span v-if="lastLoadedAt" class="muted">刷新 {{ formatDate(lastLoadedAt) }}</span>
      <button class="btn" type="button" @click="load" :disabled="loading">
        <RefreshCw :size="17" />
        刷新
      </button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <TargetCapabilityGate capability="docker" single>
    <StateBlock v-if="loading && !summary" title="正在读取 Docker 状态" description="正在连接目标 Docker Engine 并扫描资源。" />
    <StateBlock v-if="!loading && !summary && !error" title="暂无 Docker 数据" description="当前没有可展示的 Docker Engine 信息。">
      <button class="btn" @click="load"><RefreshCw :size="17" />刷新</button>
    </StateBlock>
    <section v-if="summary" class="docker-compose-hero">
      <div class="docker-hero-copy">
        <StatusBadge :status="stoppedContainers ? 'warning' : 'running'" :label="stoppedContainers ? '需要关注' : '运行正常'" />
        <h2>{{ dockerHealthTitle }}</h2>
        <p>{{ dockerHealthDescription }}</p>
        <div class="docker-hero-stats">
          <div><span>容器</span><strong>{{ summary.containers_running }}/{{ summary.containers }}</strong></div>
          <div><span>镜像</span><strong>{{ summary.images }}</strong></div>
          <div><span>数据卷</span><strong>{{ summary.volumes }}</strong></div>
          <div><span>网络</span><strong>{{ summary.networks }}</strong></div>
        </div>
      </div>
      <div class="docker-focus-panel">
        <div class="docker-focus-head">
          <strong>对象入口</strong>
          <span class="muted">Engine {{ summary.server_version || '--' }}</span>
        </div>
        <RouterLink v-for="item in objectCards" :key="item.to" class="docker-object-card" :to="item.to">
          <component :is="item.icon" :size="18" />
          <div class="min-w-0">
            <strong>{{ item.label }}</strong>
            <span>{{ item.detail }}</span>
          </div>
          <StatusBadge :status="item.status" :label="String(item.value)" />
        </RouterLink>
      </div>
    </section>
    <div v-if="summary" class="grid-two">
      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">Engine</h2>
          <StatusBadge status="running" label="已连接" />
        </div>
        <div class="detail-grid" style="padding-top: 16px">
          <div>
            <span class="meta-label">版本</span>
            <strong>{{ summary.server_version || '--' }}</strong>
          </div>
          <div>
            <span class="meta-label">系统</span>
            <strong>{{ summary.operating_system || '--' }}</strong>
          </div>
          <div>
            <span class="meta-label">架构</span>
            <strong>{{ summary.architecture || '--' }}</strong>
          </div>
        </div>
      </section>
      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">对象入口</h2>
        </div>
        <div class="panel-body">
          <div class="summary-strip" style="margin-bottom: 0">
            <RouterLink class="summary-item" to="/docker/containers"><span>容器</span><strong>{{ summary.containers_running }} 运行 / {{ summary.containers }} 总数</strong></RouterLink>
            <RouterLink class="summary-item" to="/docker/images"><span>镜像</span><strong>{{ summary.images }} 个镜像</strong></RouterLink>
            <RouterLink class="summary-item" to="/docker/volumes"><span>数据卷</span><strong>{{ summary.volumes }} 个数据卷</strong></RouterLink>
            <RouterLink class="summary-item" to="/docker/networks"><span>网络</span><strong>{{ summary.networks }} 个网络</strong></RouterLink>
          </div>
          <div v-if="stoppedContainers" class="alert alert-warning" style="margin-top: 14px">
            <AlertTriangle :size="17" />
            <span>{{ stoppedContainers }} 个容器未运行</span>
          </div>
        </div>
      </section>
    </div>
    <section v-if="summary" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">Compose 项目</h2>
        <RouterLink class="btn" to="/docker/compose">
          <Layers :size="17" />
          全部项目
        </RouterLink>
      </div>
      <StateBlock v-if="loading && !projects.length" title="正在扫描 Compose 项目" description="正在按 Docker Compose 标签归集容器。" />
      <StateBlock v-else-if="!projects.length" title="未发现 Compose 项目" description="当前 Docker 容器没有 Compose 项目标记，仍可在容器页查看原始容器。" :icon="Server">
        <RouterLink class="btn" to="/docker/containers">查看容器</RouterLink>
      </StateBlock>
      <div v-else class="compose-card-grid">
        <RouterLink
          v-for="project in projects.slice(0, 8)"
          :key="project.name"
          class="compose-project-card"
          :class="{ 'compose-project-card-warning': projectNeedsAttention(project) }"
          to="/docker/compose"
        >
          <div class="compose-card-head">
            <div class="min-w-0">
              <strong class="compose-project-name mono">{{ project.name }}</strong>
              <span>{{ project.services.join('、') || '未声明服务' }}</span>
            </div>
            <StatusBadge :status="projectNeedsAttention(project) ? 'warning' : 'running'" :label="projectNeedsAttention(project) ? '需关注' : '运行中'" />
          </div>
          <div class="compose-run-meter">
            <span :style="{ width: `${runRatio(project)}%` }" />
          </div>
          <div class="compose-card-stats">
            <div><span>容器</span><strong>{{ project.container_count }}</strong></div>
            <div><span>运行</span><strong>{{ project.running_count }}</strong></div>
            <div><span>服务</span><strong>{{ project.services.length }}</strong></div>
          </div>
        </RouterLink>
      </div>
    </section>
    </TargetCapabilityGate>
  </section>
</template>
