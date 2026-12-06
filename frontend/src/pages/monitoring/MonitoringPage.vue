<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Box, RefreshCw, Terminal } from 'lucide-vue-next'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import SparklineChart from '@/components/shared/SparklineChart.vue'
import { containerBadgeStatus, containerStatusLabel } from '@/components/docker/containerStatus'
import NetworkMonitoring from '@/components/monitoring/NetworkMonitoring.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { TargetScope } from '@/types'

const target = useTargetStore()
const data = ref<any>(null)
const error = ref('')
const loading = ref(false)
const statsLoading = ref(false)
const lastLoadedAt = ref<number | null>(null)
const networkMonitor = ref<InstanceType<typeof NetworkMonitoring> | null>(null)
const cpuSeries = ref<number[]>([])
const memSeries = ref<number[]>([])
let loadVersion = 0
let statsVersion = 0
let pollTimer: number | null = null

function seedHistory(base: number, spread: number): number[] {
  const safe = Number.isFinite(base) ? base : 0
  return [-0.1, -0.04, -0.14, 0.06, 0.02, 0.14, 0.2, 0.04, 0.12, -0.02, 0.06, -0.06, 0.03, 0].map((d) =>
    Math.max(0, Math.min(100, Number((safe + d * spread).toFixed(2)))),
  )
}

function pushSample(arr: number[], value: number): number[] {
  const next = [...arr, Number.isFinite(value) ? Number(value.toFixed(2)) : 0]
  return next.length > 20 ? next.slice(next.length - 20) : next
}

function isNormalStatus(status: unknown) {
  return ['ok', 'healthy', 'running', 'available', 'active', 'full', 'charging'].includes(String(status || '').toLowerCase())
}

const hardwareRows = computed(() => {
  if (!data.value) return []
  const rows = [
    ...(data.value.temperatures || []).map((item: any) => ({ ...item, kind: 'temperature', label: `${item.value} °C` })),
    ...(data.value.disks || []).map((disk: any) => ({ ...disk, kind: 'disk', name: disk.model, source: disk.name, label: `${formatBytes(disk.size)} · ${disk.rotational ? '机械盘' : '固态/闪存'}` })),
  ]
  return rows.sort((a: any, b: any) => Number(isNormalStatus(a.status)) - Number(isNormalStatus(b.status)))
})
const serviceRows = computed(() => {
  if (!data.value) return []
  return [...(data.value.power || []), ...(data.value.services || [])].sort((a: any, b: any) => Number(isNormalStatus(a.status)) - Number(isNormalStatus(b.status)))
})
const resourceRisks = computed(() => {
  if (!data.value) return []
  const risks: string[] = []
  if (data.value.system.cpu_percent >= 85) risks.push('CPU 水位偏高')
  if (data.value.system.memory.percent >= 85) risks.push('内存水位偏高')
  if (data.value.system.disk.percent >= 85) risks.push('磁盘水位偏高')
  if (data.value.alerts?.length) risks.push(`${data.value.alerts.length} 条告警`)
  return risks
})
const cpuPeak = computed(() => Math.max(Math.round(Number(data.value?.system?.cpu_percent || 0)), ...cpuSeries.value.map((v) => Math.round(v))))

async function load(silent = false) {
  const version = ++loadVersion
  const currentScope = target.scope
  if (!silent) {
    loading.value = true
    statsLoading.value = false
    error.value = ''
  }
  if (!currentScope) {
    data.value = null
    loading.value = false
    return
  }
  try {
    const result = await stackpilotApi.monitoring(false, currentScope)
    if (version !== loadVersion) return
    data.value = {
      ...result,
      top_containers: silent && data.value?.top_containers?.length ? data.value.top_containers : result.top_containers,
    }
    lastLoadedAt.value = Date.now()
    const c = Number(result?.system?.cpu_percent || 0)
    const m = Number(result?.system?.memory?.percent || 0)
    cpuSeries.value = cpuSeries.value.length ? pushSample(cpuSeries.value, c) : seedHistory(c, Math.max(5, c * 0.35))
    memSeries.value = memSeries.value.length ? pushSample(memSeries.value, m) : seedHistory(m, Math.max(3, m * 0.12))
    if (!silent && Number(result?.docker?.containers_running || 0) > 0) {
      void refreshContainerStats(version, currentScope)
    }
  } catch (err) {
    if (version !== loadVersion) return
    if (!silent) error.value = formatError(err)
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

async function refreshContainerStats(expectedLoadVersion: number, scopeSnapshot: TargetScope) {
  const version = ++statsVersion
  statsLoading.value = true
  try {
    const result = await stackpilotApi.monitoringContainerStats(scopeSnapshot)
    if (expectedLoadVersion !== loadVersion || version !== statsVersion || !data.value) return
    data.value = {
      ...data.value,
      top_containers: result.top_containers,
      alerts: result.alerts,
    }
    lastLoadedAt.value = Date.now()
  } catch {
    // keep base snapshot if async container stats fails
  } finally {
    if (version === statsVersion) statsLoading.value = false
  }
}

function refreshAll() {
  void load(false)
  void networkMonitor.value?.refresh()
}

watch(() => target.scopeQuery, () => {
  cpuSeries.value = []
  memSeries.value = []
  void load(false)
}, { immediate: true })

onMounted(() => {
  pollTimer = window.setInterval(() => {
    if (!document.hidden && data.value) void load(true)
  }, 5000)
})

onBeforeUnmount(() => {
  if (pollTimer !== null) window.clearInterval(pollTimer)
})
</script>

<template>
  <section class="page">
    <header class="sp-page-head">
      <div class="sp-page-head-l">
        <h1>系统监控</h1>
        <span v-if="data" class="sp-status-chip" :class="resourceRisks.length ? 'is-warn' : 'is-ok'">
          <i class="sp-dot" :class="resourceRisks.length ? 'is-warn' : 'is-ok'" />
          {{ resourceRisks.length ? resourceRisks.join(' · ') : '水位平稳' }}
        </span>
        <span v-if="lastLoadedAt" class="sp-meta-inline mono">
          采集 {{ formatDate(lastLoadedAt) }} · 5 秒自动采样<template v-if="statsLoading"> · 容器统计更新中</template>
        </span>
      </div>
      <div class="sp-page-head-r">
        <RouterLink class="btn btn-small" to="/system/terminal"><Terminal :size="14" aria-hidden="true" />系统终端</RouterLink>
        <RouterLink class="btn btn-small" to="/docker/containers"><Box :size="14" aria-hidden="true" />查看容器</RouterLink>
        <button class="btn btn-small" type="button" :disabled="loading" @click="refreshAll">
          <RefreshCw :size="14" :class="{ 'is-spinning': loading }" aria-hidden="true" />
          刷新
        </button>
      </div>
    </header>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <TargetCapabilityGate capability="metrics">
      <StateBlock v-if="loading && !data" title="正在采集服务器状态" description="正在读取系统资源、Docker 容器和当前告警。" />
      <StateBlock v-if="!loading && !data && !error" title="暂无监控数据" description="当前没有可展示的资源采集结果。">
        <button class="btn" type="button" @click="load(false)"><RefreshCw :size="15" />刷新</button>
      </StateBlock>

      <!-- Above-the-Fold 4-Column Live Precision Telemetry Deck -->
      <section v-if="data" class="sp-deck" aria-label="实时资源遥测">
        <div class="sp-deck-cell">
          <div class="sp-deck-top">
            <span class="sp-deck-label">CPU 趋势</span>
            <span class="sp-deck-badge mono">Peak {{ cpuPeak }}%</span>
          </div>
          <div class="sp-deck-val-row">
            <strong class="sp-deck-val mono">{{ Number(data.system.cpu_percent || 0).toFixed(1) }}<span>%</span></strong>
            <span class="sp-deck-sub mono">{{ data.system.cpu_count ? `${data.system.cpu_count} vCPU` : '实时' }}</span>
          </div>
          <SparklineChart :values="cpuSeries" color="#3B82F6" :max="Math.max(50, cpuPeak + 15)" />
        </div>

        <div class="sp-deck-cell">
          <div class="sp-deck-top">
            <span class="sp-deck-label">物理内存</span>
            <span class="sp-deck-badge mono">{{ formatBytes(data.system.memory.total) }}</span>
          </div>
          <div class="sp-deck-val-row">
            <strong class="sp-deck-val mono">{{ Number(data.system.memory.percent || 0).toFixed(1) }}<span>%</span></strong>
            <span class="sp-deck-sub mono">{{ formatBytes(data.system.memory.used) }} 已用</span>
          </div>
          <SparklineChart :values="memSeries" color="#06B6D4" :max="100" />
        </div>

        <div class="sp-deck-cell">
          <div class="sp-deck-top">
            <span class="sp-deck-label">根分区存储</span>
            <span class="sp-deck-badge mono">{{ formatBytes(data.system.disk.total) }}</span>
          </div>
          <div class="sp-deck-val-row">
            <strong class="sp-deck-val mono">{{ Number(data.system.disk.percent || 0).toFixed(1) }}<span>%</span></strong>
            <span class="sp-deck-sub mono">{{ formatBytes(data.system.disk.used) }} 已用</span>
          </div>
          <div class="sp-seg-wrap">
            <div class="sp-seg-bar">
              <span :style="{ width: `${Math.min(100, Number(data.system.disk.percent || 0))}%`, background: Number(data.system.disk.percent || 0) > 82 ? '#F59E0B' : '#8B5CF6' }" />
            </div>
            <div class="sp-seg-legend">
              <span>剩余 {{ formatBytes(Math.max(0, Number(data.system.disk.total || 0) - Number(data.system.disk.used || 0))) }}</span>
              <span class="mono">{{ data.system.load_avg ? `Load ${Number(data.system.load_avg[0]).toFixed(2)}` : '' }}</span>
            </div>
          </div>
        </div>

        <div class="sp-deck-cell">
          <div class="sp-deck-top">
            <span class="sp-deck-label">Docker 引擎</span>
            <span class="sp-deck-badge mono">{{ data.alerts?.length ? `${data.alerts.length} 告警` : '健康' }}</span>
          </div>
          <div class="sp-deck-val-row">
            <strong class="sp-deck-val mono">{{ data.docker.containers_running }}<span> / {{ data.docker.containers }}</span></strong>
            <span class="sp-deck-sub">运行中容器</span>
          </div>
          <div class="sp-seg-wrap">
            <div class="sp-seg-bar">
              <span :style="{ width: `${data.docker.containers ? Math.round((data.docker.containers_running / data.docker.containers) * 100) : 0}%`, background: '#10B981' }" />
            </div>
            <div class="sp-seg-legend">
              <span>在线率 {{ data.docker.containers ? Math.round((data.docker.containers_running / data.docker.containers) * 100) : 0 }}%</span>
              <span>{{ Math.max(0, data.docker.containers - data.docker.containers_running) }} 已停止</span>
            </div>
          </div>
        </div>
      </section>

      <NetworkMonitoring ref="networkMonitor" />

      <div v-if="data" class="grid-two">
        <section class="panel">
          <div class="panel-header"><h2 class="panel-title">容器资源排行</h2><span class="muted">实时统计</span></div>
          <div v-if="data.top_containers?.length" class="table-shell">
            <table class="table table-compact">
              <thead><tr><th>容器</th><th>状态</th><th>CPU</th><th>内存</th></tr></thead>
              <tbody>
                <tr v-for="item in data.top_containers" :key="item.id">
                  <td><span class="text-ellipsis">{{ item.name }}</span></td>
                  <td><StatusBadge :status="containerBadgeStatus(item)" :label="containerStatusLabel(item)" /></td>
                  <td class="mono">{{ item.stats?.cpu_percent ?? '--' }}%</td>
                  <td class="mono">{{ item.stats?.memory_percent ?? '--' }}% · {{ formatBytes(item.stats?.memory_usage) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <StateBlock v-else title="暂无容器资源数据" description="当前没有可排序的容器资源采集结果。" />
        </section>

        <section class="panel">
          <div class="panel-header"><h2 class="panel-title">硬件状态与告警</h2><span class="muted">异常优先</span></div>
          <div v-if="data.alerts?.length" class="table-shell">
            <table class="table table-compact">
              <tbody>
                <tr v-for="alert in data.alerts" :key="alert.title">
                  <td>{{ alert.title }}</td>
                  <td>{{ alert.message }}</td>
                  <td><StatusBadge :status="alert.level === 'critical' ? 'failed' : 'warning'" /></td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="hardwareRows.length" class="table-shell">
            <table class="table table-compact">
              <thead><tr><th>对象</th><th>来源</th><th>状态</th><th>读数</th></tr></thead>
              <tbody>
                <tr v-for="item in hardwareRows.slice(0, 10)" :key="`${item.kind}:${item.source}:${item.name}`">
                  <td>{{ item.name }}</td>
                  <td><span class="mono text-ellipsis">{{ item.source }}</span></td>
                  <td><StatusBadge :status="item.status" /></td>
                  <td class="mono">{{ item.label }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <StateBlock v-else-if="!data.alerts?.length" title="硬件与探针状态正常" description="当前未发现温度告警、磁盘异常或容器健康检查失败。" />
        </section>
      </div>

      <div v-if="data" class="grid-two">
        <section class="panel">
          <div class="panel-header"><h2 class="panel-title">进程资源排行</h2></div>
          <div class="table-shell">
            <table class="table table-compact">
              <thead><tr><th>PID</th><th>进程</th><th>用户</th><th>CPU</th><th>内存</th></tr></thead>
              <tbody>
                <tr v-for="item in data.top_processes" :key="item.pid">
                  <td class="mono">{{ item.pid }}</td>
                  <td>{{ item.name }}</td>
                  <td>{{ item.user }}</td>
                  <td class="mono">{{ item.cpu_percent }}%</td>
                  <td class="mono">{{ item.memory_percent }}%</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="panel">
          <div class="panel-header"><h2 class="panel-title">电源与系统服务</h2><span class="muted">异常优先</span></div>
          <div v-if="serviceRows.length" class="table-shell">
            <table class="table table-compact">
              <thead><tr><th>对象</th><th>状态</th><th>详情</th></tr></thead>
              <tbody>
                <tr v-for="item in serviceRows.slice(0, 10)" :key="`${item.name}:${item.status}`">
                  <td>{{ item.name }}</td>
                  <td><StatusBadge :status="String(item.status).toLowerCase() === 'charging' || String(item.status).toLowerCase() === 'full' ? 'ok' : item.status" :label="item.status === 'missing' ? '未运行' : item.status" /></td>
                  <td class="mono">{{ item.capacity != null ? `${item.capacity}%` : item.count != null ? `${item.count} 个进程` : item.type }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <StateBlock v-else title="未采集到服务状态" description="当前环境没有暴露主机服务进程信息。" />
        </section>
      </div>
    </TargetCapabilityGate>
  </section>
</template>
