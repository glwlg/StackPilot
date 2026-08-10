<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Activity, AlertTriangle, Boxes, Container, RefreshCw } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import MetricCard from '@/components/shared/MetricCard.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import ResourceBar from '@/components/shared/ResourceBar.vue'
import { stackpilotApi } from '@/services/stackpilot'
import { formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { useTargetStore } from '@/stores/target'

const target = useTargetStore()
const data = ref<any>(null)
const error = ref('')
const loading = ref(false)
const lastLoadedAt = ref<number | null>(null)

const hasAlerts = computed(() => Number(data.value?.metrics?.alerts || 0) > 0)

const healthTitle = computed(() => {
  if (!data.value) return ''
  if (hasAlerts.value) return `${data.value.metrics.alerts} 个事项需要处理`
  return '当前服务器状态正常'
})
const healthDescription = computed(() => {
  if (!data.value) return ''
  if (hasAlerts.value) return `发现 ${data.value.metrics.alerts} 条告警，优先检查退出容器和健康检查失败对象。`
  return '核心资源、容器和应用实例没有发现需要立即处理的问题。'
})

const commandLinks = computed(() => [
  {
    to: '/docker/containers',
    title: '容器巡检',
    detail: hasAlerts.value ? '优先查看退出和健康异常容器' : '查看运行状态、端口和资源占用',
    status: hasAlerts.value ? 'warning' : 'running',
    label: hasAlerts.value ? '需关注' : '正常',
  },
  {
    to: '/system/terminal',
    title: '系统终端',
    detail: '打开当前目标 shell 处理系统命令',
    status: 'info',
    label: '管理员',
  },
  {
    to: '/marketplace/instances',
    title: '应用入口',
    detail: `${data.value?.metrics.apps || 0} 个实例登记在 StackPilot`,
    status: data.value?.metrics.apps ? 'running' : 'unchecked',
    label: data.value?.metrics.apps ? '已登记' : '暂无实例',
  },
  {
    to: '/files',
    title: '服务器文件',
    detail: '浏览、上传和维护服务器文件',
    status: 'info',
    label: '可管理',
  },
])

async function load() {
  loading.value = true
  error.value = ''
  if (!target.scope) {
    data.value = null
    loading.value = false
    return
  }
  try {
    data.value = await stackpilotApi.overview(target.scope)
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
    <PageHeader title="总览" description="查看当前目标范围内的服务器、能力和任务状态。">
      <span v-if="lastLoadedAt" class="muted">采集 {{ formatDate(lastLoadedAt) }}</span>
      <button class="btn" type="button" @click="load" :disabled="loading">
        <RefreshCw :size="17" />
        刷新
      </button>
    </PageHeader>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div class="alert overview-target-alert">
      <strong>当前目标</strong>
      <span>{{ target.targetLabel }}</span>
    </div>
    <StateBlock v-if="loading && !data" title="正在读取总览" description="正在采集服务器、Docker 和应用实例状态。" />
    <StateBlock v-if="!loading && !data && !error" title="暂无总览数据" description="当前没有可展示的服务器状态。">
      <button class="btn" @click="load"><RefreshCw :size="17" />刷新</button>
    </StateBlock>

    <div v-if="data" class="metric-grid">
      <MetricCard
        label="告警"
        :value="data.metrics.alerts"
        :icon="AlertTriangle"
        :tone="hasAlerts ? 'orange' : 'black'"
        :note="hasAlerts ? '需要关注' : '暂无告警'"
      />
      <MetricCard label="运行容器" :value="`${data.metrics.running_containers} / ${data.metrics.containers}`" :icon="Container" />
      <MetricCard label="应用实例" :value="data.metrics.apps" :icon="Activity" note="StackPilot 管理" />
      <MetricCard label="服务器" :value="data.metrics.servers" :icon="Boxes" note="当前接入数量" />
    </div>

    <section v-if="data" class="panel panel-flat overview-command" :class="{ 'health-panel-warning': hasAlerts }">
      <div class="overview-command-main">
        <div class="health-copy">
          <StatusBadge :status="hasAlerts ? 'warning' : 'running'" :label="hasAlerts ? '需要关注' : '运行正常'" />
          <div>
            <h2>{{ healthTitle }}</h2>
            <p>{{ healthDescription }}</p>
          </div>
        </div>
        <div class="health-actions">
          <RouterLink v-if="hasAlerts" class="btn btn-primary" to="/monitoring">查看告警</RouterLink>
          <RouterLink class="btn" to="/chatops">对话运维</RouterLink>
          <RouterLink class="btn" to="/system/terminal">系统终端</RouterLink>
          <RouterLink class="btn" to="/docker/containers">查看容器</RouterLink>
        </div>
      </div>
      <div class="overview-command-rail">
        <RouterLink v-for="item in commandLinks" :key="item.to" class="overview-command-card" :to="item.to">
          <div>
            <strong>{{ item.title }}</strong>
            <span>{{ item.detail }}</span>
          </div>
          <StatusBadge :status="item.status" :label="item.label" />
        </RouterLink>
      </div>
    </section>

    <div v-if="data" class="grid-two">
      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">当前服务器</h2>
          <StatusBadge status="running" label="在线" />
        </div>
        <div class="panel-body stack-sm">
          <div class="overview-server-meta">
            <div>
              <span class="meta-label">主机</span>
              <strong class="text-break">{{ data.server.hostname }}</strong>
            </div>
            <div>
              <span class="meta-label">系统</span>
              <strong class="text-break">{{ data.server.os }}</strong>
            </div>
            <div>
              <span class="meta-label">CPU</span>
              <strong>{{ data.server.cpu_count }} 核</strong>
            </div>
          </div>
          <ResourceBar label="CPU" :value="data.server.cpu_percent" :detail="`${data.server.cpu_percent}% · ${data.server.cpu_count} 核`" />
          <ResourceBar label="内存" :value="data.server.memory.percent" :detail="`${data.server.memory.percent}%`" />
          <ResourceBar label="磁盘" :value="data.server.disk.percent" :detail="`${data.server.disk.percent}%`" />
        </div>
      </section>

      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">最近告警</h2>
          <RouterLink v-if="data.alerts.length" class="btn btn-small" to="/monitoring">全部</RouterLink>
        </div>
        <StateBlock v-if="!data.alerts.length" title="暂无告警" description="当前未发现需要关注的服务器或容器状态。" />
        <table v-else class="table">
          <tbody>
            <tr v-for="alert in data.alerts" :key="alert.title">
              <td class="cell-strong">{{ alert.title }}</td>
              <td class="muted">{{ alert.message }}</td>
              <td>
                <StatusBadge
                  :status="alert.level === 'critical' ? 'failed' : 'warning'"
                  :label="alert.level === 'critical' ? '严重' : '警告'"
                />
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>
  </section>
</template>
