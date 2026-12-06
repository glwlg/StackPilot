<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  ArrowRight,
  ArrowUpRight,
  ChartSpline,
  FileText,
  Plus,
  RefreshCw,
  Terminal,
  TriangleAlert,
} from 'lucide-vue-next'
import BrandLogo from '@/components/marketplace/BrandLogo.vue'
import SparklineChart from '@/components/shared/SparklineChart.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatBytes } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import {
  domainHostForInstance,
  domainUrlForInstance,
  imageVersionForInstance,
  isComposeInstance,
  lanAddressLabelForInstance,
  lanUrlForInstance,
  launchUrlForInstance,
  logoKeyForInstance,
  portSummaryForInstance,
  primaryComposeContainer,
} from '@/utils/appRuntime'
import type { AppInstance, DockerContainer, NetworkSnapshot, OperationRecord, VpsServerRecord } from '@/types'

const router = useRouter()
const target = useTargetStore()

const data = ref<any>(null)
const monitor = ref<any>(null)
const network = ref<NetworkSnapshot | null>(null)
const prevNetwork = ref<NetworkSnapshot | null>(null)
const instances = ref<AppInstance[]>([])
const containersWithStats = ref<DockerContainer[]>([])
const vpsServers = ref<VpsServerRecord[]>([])
const recentTasks = ref<OperationRecord[]>([])

const stackTab = ref<'all' | 'compose' | 'docker'>('all')
const loading = ref(false)
const error = ref('')

// Rolling telemetry history for live sparklines
const cpuSeries = ref<number[]>([])
const netRxSeries = ref<number[]>([])
const netTxSeries = ref<number[]>([])
let loadVersion = 0
let pollTimer: number | null = null
let netSeededWithLive = false

function seedHistory(base: number, spread: number, count = 14): number[] {
  const safe = Number.isFinite(base) ? base : 0
  const offsets = [-0.12, -0.05, -0.15, 0.08, 0.02, 0.16, 0.24, 0.05, 0.14, -0.02, 0.06, -0.08, 0.04, 0]
  return offsets.slice(-count).map((delta) => Math.max(0, Number((safe + delta * spread).toFixed(2))))
}

function pushSample(arr: number[], value: number, maxLen = 18): number[] {
  const next = [...arr, Number.isFinite(value) ? Number(value.toFixed(2)) : 0]
  return next.length > maxLen ? next.slice(next.length - maxLen) : next
}

function pickPrimaryInterface(snap: NetworkSnapshot | null) {
  const ifaces = snap?.interfaces || []
  const physical = ifaces.filter((i) => i.name !== 'lo' && !/^(docker|br-|veth|virbr|tailscale|utun|tun)/.test(i.name))
  const pool = physical.length ? physical : ifaces.filter((i) => i.name !== 'lo')
  if (!pool.length) return ifaces[0] || null
  return [...pool].sort((a, b) => (b.bytes_recv + b.bytes_sent) - (a.bytes_recv + a.bytes_sent))[0] || null
}

const primaryIface = computed(() => pickPrimaryInterface(network.value))

const liveNetRates = computed(() => {
  const cur = primaryIface.value
  const prevSnap = prevNetwork.value
  const curSnap = network.value
  if (!cur || !prevSnap || !curSnap) return { rx: 0, tx: 0, hasDelta: false }
  const dt = curSnap.sampled_at - prevSnap.sampled_at
  const old = prevSnap.interfaces?.find((i) => i.name === cur.name)
  if (!old || dt <= 0) return { rx: 0, tx: 0, hasDelta: false }
  return {
    rx: Math.max(0, (cur.bytes_recv - old.bytes_recv) / dt),
    tx: Math.max(0, (cur.bytes_sent - old.bytes_sent) / dt),
    hasDelta: true,
  }
})

const cpuPercent = computed(() => Number(monitor.value?.system?.cpu_percent ?? data.value?.server?.cpu_percent ?? 0))
const cpuPeak = computed(() => Math.max(Math.round(cpuPercent.value), ...cpuSeries.value.map((v) => Math.round(v))))
const cpuCores = computed(() => Number(monitor.value?.system?.cpu_count || 0))
const loadLine = computed(() => {
  const l = monitor.value?.system?.load_avg
  if (Array.isArray(l) && l.length >= 3) return `${Number(l[0]).toFixed(2)} / ${Number(l[1]).toFixed(2)} / ${Number(l[2]).toFixed(2)}`
  return ''
})

const memStats = computed(() => {
  const m = monitor.value?.system?.memory || data.value?.server?.memory
  const total = Number(m?.total || 0)
  const used = Number(m?.used || 0)
  const available = Number(m?.available ?? Math.max(0, total - used))
  const pct = Number(m?.percent || 0)
  const cached = Math.max(0, total - used - available)
  const activePct = total ? Math.min(100, (used / total) * 100) : pct
  const cachePct = total ? Math.min(Math.max(0, 100 - activePct), (cached / total) * 100) : 0
  return { total, used, available, cached, pct, activePct, cachePct }
})

const diskStats = computed(() => {
  const d = monitor.value?.system?.disk || data.value?.server?.disk
  const total = Number(d?.total || 0)
  const used = Number(d?.used || 0)
  const pct = Number(d?.percent || 0)
  return { total, used, pct }
})

const rxRate = computed(() => liveNetRates.value.rx)
const txRate = computed(() => liveNetRates.value.tx)

function formatRate(bytesPerSec: number): { num: string; unit: string } {
  if (!Number.isFinite(bytesPerSec) || bytesPerSec <= 0) return { num: '0.0', unit: 'KB/s' }
  if (bytesPerSec >= 1024 * 1024) return { num: (bytesPerSec / (1024 * 1024)).toFixed(1), unit: 'MB/s' }
  if (bytesPerSec >= 1024) return { num: (bytesPerSec / 1024).toFixed(1), unit: 'KB/s' }
  return { num: String(Math.round(bytesPerSec)), unit: 'B/s' }
}

const rxDisplay = computed(() => {
  if (!liveNetRates.value.hasDelta && primaryIface.value) {
    const parts = formatBytes(primaryIface.value.bytes_recv).split(' ')
    return { num: parts[0] || '0', unit: parts[1] || 'B' }
  }
  return formatRate(rxRate.value)
})
const txDisplay = computed(() => {
  if (!liveNetRates.value.hasDelta && primaryIface.value) {
    return `累计 ↑ ${formatBytes(primaryIface.value.bytes_sent)}`
  }
  const d = formatRate(txRate.value)
  return `↑ ${d.num} ${d.unit}`
})

const tcpEstablished = computed(() => {
  const tcp = network.value?.tcp
  if (!tcp) return 0
  return Number(tcp.ipv4?.established || 0) + Number(tcp.ipv6?.established || 0)
})

// Fleet & Alert synthesis
const abnormalVps = computed(() =>
  vpsServers.value.filter(
    (s) =>
      s.subscription_status === 'failed' ||
      s.ssh_status === 'failed' ||
      (s.memory_percent != null && s.memory_percent >= 90),
  ),
)
const totalAlerts = computed(() => Math.max(Number(data.value?.metrics?.alerts || 0), abnormalVps.value.length))
const primaryAlertText = computed(() => {
  const first = abnormalVps.value[0]
  if (first) {
    if (first.subscription_status === 'failed') return `${first.name} 公共订阅不可用`
    if (first.ssh_status === 'failed') return `${first.name} SSH 连接异常`
    return `${first.name} 资源水位偏高`
  }
  return totalAlerts.value > 0 ? `${totalAlerts.value} 条系统告警` : '全部探针正常'
})

// Map live container resource metrics onto instances
const statsByContainerId = computed(() => {
  const map = new Map<string, DockerContainer>()
  for (const c of containersWithStats.value) {
    map.set(c.id, c)
    if (c.name) map.set(c.name, c)
  }
  return map
})

const composeInstancesCount = computed(() => instances.value.filter(isComposeInstance).length)
const dockerInstancesCount = computed(() => instances.value.length - composeInstancesCount.value)
const runningAppsCount = computed(() => instances.value.filter((i) => i.status === 'running').length)

const enrichedStacks = computed(() => {
  const list = instances.value.filter((inst) => {
    if (stackTab.value === 'compose') return isComposeInstance(inst)
    if (stackTab.value === 'docker') return !isComposeInstance(inst)
    return true
  })

  return list
    .map((inst) => {
      const serverHost = target.servers.find((s) => s.id === inst.server_id)?.host
      const domainUrl = domainUrlForInstance(inst)
      const domainHost = domainHostForInstance(inst)
      const lanUrl = lanUrlForInstance(inst, serverHost)
      const lanLabel = lanAddressLabelForInstance(inst, serverHost)
      const url = launchUrlForInstance(inst, serverHost)
      const cList = isComposeInstance(inst) ? inst.compose?.containers || [] : inst.container ? [inst.container] : []
      let cpuSum = 0
      let memSum = 0
      let hasStats = false
      for (const c of cList) {
        const live = statsByContainerId.value.get(c.id) || statsByContainerId.value.get(c.name)
        if (live?.stats?.cpu_percent != null) {
          cpuSum += Number(live.stats.cpu_percent || 0)
          hasStats = true
        }
        if (live?.stats?.memory_usage != null) {
          memSum += Number(live.stats.memory_usage || 0)
          hasStats = true
        }
      }
      const runningC = isComposeInstance(inst) ? inst.compose?.running_count ?? cList.filter((x) => x.state === 'running').length : inst.status === 'running' ? 1 : 0
      const totalC = isComposeInstance(inst) ? inst.compose?.container_count ?? Math.max(1, cList.length) : 1
      const primaryC = isComposeInstance(inst) ? primaryComposeContainer(inst) : inst.container
      const memRatio = memStats.value.total > 0 ? Math.min(100, Math.max(6, (memSum / memStats.value.total) * 100 * 3.5)) : 12
      return {
        instance: inst,
        logoKey: logoKeyForInstance(inst),
        version: imageVersionForInstance(inst),
        portLabel: portSummaryForInstance(inst),
        domainUrl,
        domainHost,
        lanUrl,
        lanLabel,
        launchUrl: url,
        runningCount: runningC,
        totalCount: totalC,
        healthy: inst.status === 'running',
        cpuSum,
        memSum,
        hasStats,
        barPct: hasStats ? memRatio : 10,
        primaryContainerId: primaryC?.id || inst.container?.id || String(inst.config?.container_id || ''),
      }
    })
    .sort((a, b) => Number(b.healthy) - Number(a.healthy) || b.totalCount - a.totalCount || a.instance.name.localeCompare(b.instance.name))
})

const visibleStacks = computed(() => enrichedStacks.value.slice(0, 8))

const fleetRadarRows = computed(() => {
  const rows: Array<{ id: number | string; name: string; sub: string; mem: number; right: string; isErr: boolean }> = []
  if (data.value?.server) {
    rows.push({
      id: 'local',
      name: target.selectedServers[0]?.name || 'host',
      sub: `Local · ${String(data.value.server.os || 'Linux').split(' ')[0]}`,
      mem: Math.round(memStats.value.pct),
      right: `${data.value.metrics?.running_containers ?? 0} 容器`,
      isErr: false,
    })
  }
  for (const srv of vpsServers.value.slice(0, 5)) {
    const isErr = srv.subscription_status === 'failed' || srv.ssh_status === 'failed'
    const msText = srv.ssh_latency_ms != null ? (srv.ssh_latency_ms >= 1000 ? `${(srv.ssh_latency_ms / 1000).toFixed(1)} s` : `${Math.round(srv.ssh_latency_ms)} ms`) : '—'
    rows.push({
      id: srv.id,
      name: srv.name,
      sub: [srv.region, srv.environment].filter(Boolean).join(' · ') || srv.host,
      mem: Math.round(Number(srv.memory_percent || 0)),
      right: srv.subscription_status === 'failed' ? '订阅不可用' : srv.ssh_status === 'failed' ? 'SSH 离线' : msText,
      isErr,
    })
  }
  return rows.slice(0, 5)
})

const timelineEvents = computed(() =>
  recentTasks.value.slice(0, 4).map((t) => {
    const dt = t.created_at ? new Date(t.created_at) : null
    const now = new Date()
    let timeStr = '--'
    if (dt && !Number.isNaN(dt.getTime())) {
      const sameDay = dt.toDateString() === now.toDateString()
      timeStr = sameDay
        ? dt.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
        : `${dt.getMonth() + 1}/${dt.getDate()}`
    }
    const tone = ['failed', 'warning'].includes(t.status) ? 'err' : t.status === 'success' ? 'ok' : 'muted'
    const sourceMap: Record<string, string> = { vps: '节点', derp: '中继', marketplace: '应用', backup: '备份', docker: '容器' }
    return {
      id: t.id,
      time: timeStr,
      title: t.title,
      tag: sourceMap[t.source || ''] || t.source || '任务',
      tone,
    }
  }),
)

async function pollLiveTelemetry() {
  const scope = target.scope
  if (!scope) return
  try {
    const [mon, net] = await Promise.all([
      stackpilotApi.monitoring(false, scope).catch(() => null),
      stackpilotApi.networkMonitoring(scope).catch(() => null),
    ])
    if (mon) {
      monitor.value = mon
      const c = Number(mon.system?.cpu_percent || 0)
      cpuSeries.value = cpuSeries.value.length ? pushSample(cpuSeries.value, c) : seedHistory(c, Math.max(4, c * 0.35))
    }
    if (net) {
      prevNetwork.value = network.value
      network.value = net
      const rxKb = liveNetRates.value.rx / 1024
      const txKb = liveNetRates.value.tx / 1024
      if (liveNetRates.value.hasDelta) {
        if (!netSeededWithLive) {
          netSeededWithLive = true
          netRxSeries.value = seedHistory(Math.max(rxKb, 8), Math.max(4, rxKb * 0.32))
          netTxSeries.value = seedHistory(Math.max(txKb, 3), Math.max(2, txKb * 0.30))
        } else {
          netRxSeries.value = pushSample(netRxSeries.value, rxKb)
          netTxSeries.value = pushSample(netTxSeries.value, txKb)
        }
      }
    }
  } catch {
    // non-fatal background telemetry refresh
  }
}

async function load() {
  const version = ++loadVersion
  if (!target.scope) return
  loading.value = true
  error.value = ''
  try {
    const [ov, mon, net, insts, vps, taskData] = await Promise.all([
      stackpilotApi.overview(target.scope),
      stackpilotApi.monitoring(false, target.scope).catch(() => null),
      stackpilotApi.networkMonitoring(target.scope).catch(() => null),
      stackpilotApi.appInstances({ skipGlobalError: true }).catch(() => []),
      stackpilotApi.vpsServers().catch(() => []),
      stackpilotApi.tasks().catch(() => ({ batches: [], tasks: [] })),
    ])
    if (version !== loadVersion) return
    data.value = ov
    monitor.value = mon
    network.value = net
    instances.value = insts
    vpsServers.value = vps
    recentTasks.value = taskData.tasks || []

    const cpuVal = Number(mon?.system?.cpu_percent ?? ov?.server?.cpu_percent ?? 0)
    cpuSeries.value = cpuSeries.value.length ? pushSample(cpuSeries.value, cpuVal) : seedHistory(cpuVal, Math.max(4, cpuVal * 0.35))

    const rxKb = rxRate.value / 1024
    const txKb = txRate.value / 1024
    if (!netRxSeries.value.length) {
      netRxSeries.value = seedHistory(Math.max(rxKb, 12), Math.max(6, rxKb * 0.4))
      netTxSeries.value = seedHistory(Math.max(txKb, 5), Math.max(3, txKb * 0.35))
    }

    // Load per-container CPU/RAM stats asynchronously without blocking initial paint
    stackpilotApi
      .containers(true, target.scope)
      .then((list) => {
        if (version === loadVersion) containersWithStats.value = list
      })
      .catch(() => {})
  } catch (err) {
    if (version !== loadVersion) return
    error.value = formatError(err)
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

function openInstanceDrawer(inst: AppInstance) {
  void router.push({ path: '/marketplace/instances', query: { instance: String(inst.id) } })
}

function openContainerLogs(containerId: string, inst: AppInstance) {
  if (containerId) {
    void router.push(`/docker/containers/${containerId}`)
    return
  }
  openInstanceDrawer(inst)
}

function openContainerTerminal(containerId: string, inst: AppInstance) {
  if (containerId) {
    void router.push(`/docker/containers/${containerId}/terminal`)
    return
  }
  openInstanceDrawer(inst)
}

watch(() => target.scopeQuery, () => {
  cpuSeries.value = []
  netRxSeries.value = []
  netTxSeries.value = []
  netSeededWithLive = false
  void load()
}, { immediate: true })

onMounted(() => {
  pollTimer = window.setInterval(pollLiveTelemetry, 5000)
})

onBeforeUnmount(() => {
  if (pollTimer !== null) window.clearInterval(pollTimer)
})
</script>

<template>
  <section class="page sp-overview-page">
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <StateBlock v-if="loading && !data" title="正在读取节点状态" description="正在采集宿主机遥测、Docker 编排栈与多节点健康状态。" />
    <StateBlock v-if="!loading && !data && !error" title="暂无总览数据" description="当前没有可展示的节点状态。">
      <button class="btn" type="button" @click="load"><RefreshCw :size="15" aria-hidden="true" />刷新</button>
    </StateBlock>

    <template v-if="data">
      <!-- Crisp Precision Workspace Header -->
      <header class="sp-page-head">
        <div class="sp-page-head-l">
          <h1>{{ data.server.hostname }}</h1>
          <span class="sp-status-chip" :class="totalAlerts > 0 ? 'is-warn' : 'is-ok'">
            <i class="sp-dot" :class="totalAlerts > 0 ? 'is-warn' : 'is-ok'" />
            {{ totalAlerts > 0 ? `${totalAlerts} 项关注` : '运行平稳' }}
          </span>
          <span class="sp-meta-inline mono text-ellipsis" :title="data.server.os">
            {{ data.server.os }}<template v-if="cpuCores"> · {{ cpuCores }} vCPU</template><template v-if="loadLine"> · Load {{ loadLine }}</template>
          </span>
        </div>
        <div class="sp-page-head-r">
          <button class="btn btn-small" type="button" :disabled="loading" title="刷新总览" @click="load">
            <RefreshCw :size="14" :class="{ 'is-spinning': loading }" aria-hidden="true" />
          </button>
          <RouterLink class="btn btn-small" to="/system/terminal">
            <Terminal :size="14" aria-hidden="true" />
            <span>终端</span>
          </RouterLink>
          <RouterLink class="btn btn-small" to="/monitoring">
            <ChartSpline :size="14" aria-hidden="true" />
            <span>深度监控</span>
          </RouterLink>
          <RouterLink class="btn btn-primary btn-small" to="/marketplace">
            <Plus :size="14" aria-hidden="true" />
            <span>部署应用</span>
          </RouterLink>
        </div>
      </header>

      <!-- 4-Column Hairline Precision Telemetry Deck -->
      <section class="sp-deck" aria-label="节点实时遥测">
        <div class="sp-deck-cell">
          <div class="sp-deck-top">
            <span class="sp-deck-label">CPU 使用率</span>
            <span class="sp-deck-badge mono">Peak {{ cpuPeak }}%</span>
          </div>
          <div class="sp-deck-val-row">
            <strong class="sp-deck-val mono">{{ cpuPercent.toFixed(1) }}<span>%</span></strong>
            <span class="sp-deck-sub mono">{{ cpuCores ? `${cpuCores} 核心` : '实时采样' }}</span>
          </div>
          <SparklineChart :values="cpuSeries" color="#3B82F6" :max="Math.max(45, cpuPeak + 15)" />
        </div>

        <div class="sp-deck-cell">
          <div class="sp-deck-top">
            <span class="sp-deck-label">物理内存</span>
            <span class="sp-deck-badge mono">{{ formatBytes(memStats.total) }}</span>
          </div>
          <div class="sp-deck-val-row">
            <strong class="sp-deck-val mono">{{ memStats.pct.toFixed(1) }}<span>%</span></strong>
            <span class="sp-deck-sub mono">{{ formatBytes(memStats.used) }} 已用</span>
          </div>
          <div class="sp-seg-wrap">
            <div class="sp-seg-bar">
              <span :style="{ width: `${memStats.activePct}%`, background: '#3B82F6' }" />
              <span v-if="memStats.cachePct > 0.5" :style="{ width: `${memStats.cachePct}%`, background: '#06B6D4' }" />
            </div>
            <div class="sp-seg-legend">
              <span><i style="background:#3B82F6" />已用 {{ formatBytes(memStats.used) }}</span>
              <span>可用 {{ formatBytes(memStats.available) }}</span>
            </div>
          </div>
        </div>

        <div class="sp-deck-cell">
          <div class="sp-deck-top">
            <span class="sp-deck-label">根分区存储</span>
            <RouterLink class="sp-deck-badge is-hint" to="/docker/images">镜像清理 →</RouterLink>
          </div>
          <div class="sp-deck-val-row">
            <strong class="sp-deck-val mono">{{ diskStats.pct.toFixed(1) }}<span>%</span></strong>
            <span class="sp-deck-sub mono">{{ formatBytes(diskStats.used) }} / {{ formatBytes(diskStats.total) }}</span>
          </div>
          <div class="sp-seg-wrap">
            <div class="sp-seg-bar">
              <span :style="{ width: `${Math.min(100, diskStats.pct)}%`, background: diskStats.pct > 82 ? '#F59E0B' : '#8B5CF6' }" />
            </div>
            <div class="sp-seg-legend">
              <span><i style="background:#8B5CF6" />已分配 {{ formatBytes(diskStats.used) }}</span>
              <span>剩余 {{ formatBytes(Math.max(0, diskStats.total - diskStats.used)) }}</span>
            </div>
          </div>
        </div>

        <div class="sp-deck-cell">
          <div class="sp-deck-top">
            <span class="sp-deck-label">网络吞吐 · {{ primaryIface?.name || 'eth0' }}</span>
            <span class="sp-deck-badge mono">TCP {{ tcpEstablished }}</span>
          </div>
          <div class="sp-deck-val-row">
            <strong class="sp-deck-val mono">{{ rxDisplay.num }}<span> {{ rxDisplay.unit }}</span></strong>
            <span class="sp-deck-sub mono">{{ txDisplay }}</span>
          </div>
          <SparklineChart :values="netRxSeries" :secondary-values="netTxSeries" color="#10B981" secondary-color="#6366F1" />
        </div>
      </section>

      <!-- Single Hairline Operational Pulse Ribbon -->
      <div class="sp-pulse-ribbon">
        <RouterLink class="sp-pulse-item" to="/docker/containers">
          <span class="sp-pulse-k">运行容器</span>
          <strong class="mono">{{ data.metrics.running_containers }} <em>/ {{ data.metrics.containers }}</em></strong>
          <span class="sp-pulse-hint">
            {{ data.metrics.containers - data.metrics.running_containers > 0 ? `${data.metrics.containers - data.metrics.running_containers} 已停止` : '全部运行' }}
          </span>
        </RouterLink>

        <RouterLink class="sp-pulse-item" to="/marketplace/instances">
          <span class="sp-pulse-k">托管应用</span>
          <strong class="mono">{{ runningAppsCount }} <em>/ {{ instances.length || data.metrics.apps }}</em></strong>
          <span class="sp-pulse-hint is-ok">
            {{ instances.length ? `${Math.round((runningAppsCount / instances.length) * 100)}% 在线` : '启动台就绪' }}
          </span>
        </RouterLink>

        <RouterLink class="sp-pulse-item" to="/vps">
          <span class="sp-pulse-k">纳管节点</span>
          <strong class="mono">{{ vpsServers.length || data.metrics.servers }}</strong>
          <span class="sp-pulse-hint">
            {{ abnormalVps.length ? `${Math.max(0, vpsServers.length - abnormalVps.length)} 健康 · ${abnormalVps.length} 关注` : '全部健康' }}
          </span>
        </RouterLink>

        <RouterLink class="sp-pulse-item" :class="{ 'is-alert': totalAlerts > 0 }" :to="abnormalVps.length ? '/vps' : '/monitoring'">
          <span class="sp-pulse-k">
            <TriangleAlert v-if="totalAlerts > 0" :size="13" aria-hidden="true" />
            活跃告警
          </span>
          <strong class="mono">{{ totalAlerts }}</strong>
          <span class="sp-pulse-hint" :class="totalAlerts > 0 ? 'is-err' : 'is-ok'">
            {{ primaryAlertText }}<template v-if="totalAlerts > 0"> →</template>
          </span>
        </RouterLink>
      </div>

      <!-- Asymmetric 64 / 36 Precision Ops Split -->
      <div class="sp-split-grid">
        <section class="sp-surface">
          <div class="sp-surface-head">
            <div class="sp-surface-title">
              <h2>托管应用与编排栈</h2>
              <span class="sp-count-pill mono">{{ instances.length }}</span>
            </div>
            <div class="segmented" role="tablist" aria-label="按类型筛选应用">
              <button type="button" :class="{ active: stackTab === 'all' }" @click="stackTab = 'all'">全部 {{ instances.length }}</button>
              <button v-if="composeInstancesCount" type="button" :class="{ active: stackTab === 'compose' }" @click="stackTab = 'compose'">Compose {{ composeInstancesCount }}</button>
              <button v-if="dockerInstancesCount" type="button" :class="{ active: stackTab === 'docker' }" @click="stackTab = 'docker'">单容器 {{ dockerInstancesCount }}</button>
            </div>
          </div>

          <div v-if="visibleStacks.length" class="sp-table-head sp-stack-cols">
            <span>应用服务</span>
            <span>容器</span>
            <span>资源占用</span>
            <span>访问入口</span>
            <span class="ta-r">操作</span>
          </div>

          <div v-if="visibleStacks.length" class="sp-rows">
            <div
              v-for="item in visibleStacks"
              :key="item.instance.id"
              class="sp-row sp-stack-cols is-clickable"
              @click="openInstanceDrawer(item.instance)"
            >
              <div class="sp-row-app">
                <BrandLogo :app-key="item.logoKey" :app-name="item.instance.name" size="tiny" />
                <div class="sp-row-app-meta">
                  <strong class="text-ellipsis">{{ item.instance.name }}</strong>
                  <span class="mono text-ellipsis">{{ item.version }}</span>
                </div>
              </div>

              <div class="sp-row-svc mono">
                <i class="sp-dot" :class="item.healthy ? 'is-ok' : 'is-err'" />
                {{ item.runningCount }}/{{ item.totalCount }}
              </div>

              <div class="sp-row-res">
                <div class="sp-mini-bar"><i :style="{ width: `${item.barPct}%` }" /></div>
                <span class="mono">
                  <template v-if="item.hasStats">{{ item.cpuSum.toFixed(1) }}% · {{ formatBytes(item.memSum) }}</template>
                  <template v-else>{{ item.healthy ? '运行平稳' : '未运行' }}</template>
                </span>
              </div>

              <div class="sp-row-entry" @click.stop>
                <a
                  v-if="item.launchUrl"
                  class="sp-port-link mono"
                  :href="item.launchUrl"
                  target="_blank"
                  rel="noopener noreferrer"
                  :title="`打开 ${item.launchUrl}`"
                >
                  <span class="text-ellipsis">{{ item.domainHost || item.portLabel }}</span>
                  <ArrowUpRight :size="12" aria-hidden="true" />
                </a>
                <a
                  v-if="item.domainUrl && item.lanUrl"
                  class="sp-lan-link mono"
                  :href="item.lanUrl"
                  target="_blank"
                  rel="noopener noreferrer"
                  :title="`内网地址 ${item.lanLabel || item.lanUrl}`"
                >
                  LAN {{ item.lanLabel || item.portLabel }}
                </a>
                <span v-if="!item.launchUrl" class="sp-port-muted mono">{{ item.portLabel }}</span>
              </div>

              <div class="sp-row-actions" @click.stop>
                <button class="sp-micro-btn" type="button" title="查看日志" @click="openContainerLogs(item.primaryContainerId, item.instance)">
                  <FileText :size="13" aria-hidden="true" />
                </button>
                <button class="sp-micro-btn" type="button" title="容器终端" @click="openContainerTerminal(item.primaryContainerId, item.instance)">
                  <Terminal :size="13" aria-hidden="true" />
                </button>
                <button class="sp-micro-btn" type="button" @click="openInstanceDrawer(item.instance)">管理</button>
              </div>
            </div>
          </div>

          <StateBlock v-else title="暂无匹配应用" description="前往应用市场安装或关联已有 Compose 栈。" />

          <div class="sp-surface-foot">
            <span class="muted">已展示 {{ visibleStacks.length }} / {{ instances.length }} 个托管应用</span>
            <RouterLink class="sp-link-quiet" to="/marketplace/instances">
              全部应用实例
              <ArrowRight :size="13" aria-hidden="true" />
            </RouterLink>
          </div>
        </section>

        <div class="sp-right-col">
          <section class="sp-surface">
            <div class="sp-surface-head">
              <div class="sp-surface-title">
                <h2>节点健康雷达</h2>
                <span class="sp-count-pill mono">{{ vpsServers.length || 1 }}</span>
              </div>
              <RouterLink class="sp-link-quiet" to="/vps">
                全部资产
                <ArrowRight :size="13" aria-hidden="true" />
              </RouterLink>
            </div>
            <div class="sp-fleet-list">
              <RouterLink
                v-for="row in fleetRadarRows"
                :key="row.id"
                class="sp-fleet-row"
                :class="{ 'is-err': row.isErr }"
                to="/vps"
              >
                <div class="sp-fleet-l">
                  <i class="sp-dot" :class="row.isErr ? 'is-err' : 'is-ok'" />
                  <div class="min-w-0">
                    <strong class="text-ellipsis">{{ row.name }}</strong>
                    <span class="text-ellipsis">{{ row.sub }}</span>
                  </div>
                </div>
                <div class="sp-fleet-m">
                  <div class="sp-mini-bar" :class="{ 'is-warn': row.mem >= 80 }"><i :style="{ width: `${Math.max(4, row.mem)}%` }" /></div>
                  <span class="mono">RAM {{ row.mem }}%</span>
                </div>
                <div class="sp-fleet-r">
                  <span class="mono" :class="row.isErr ? 'c-err' : 'muted'">{{ row.right }}</span>
                </div>
              </RouterLink>
            </div>
          </section>

          <section class="sp-surface">
            <div class="sp-surface-head">
              <div class="sp-surface-title">
                <h2>最近运维事件</h2>
              </div>
              <RouterLink class="sp-link-quiet" to="/tasks">
                任务中心
                <ArrowRight :size="13" aria-hidden="true" />
              </RouterLink>
            </div>
            <div v-if="timelineEvents.length" class="sp-timeline">
              <div v-for="ev in timelineEvents" :key="ev.id" class="sp-tl-row">
                <span class="sp-tl-time mono">{{ ev.time }}</span>
                <i class="sp-tl-dot" :class="`is-${ev.tone}`" />
                <span class="sp-tl-text" :title="ev.title">{{ ev.title }}</span>
                <span class="sp-tl-tag">{{ ev.tag }}</span>
              </div>
            </div>
            <div v-else class="sp-tl-empty muted">暂无近期任务记录</div>
          </section>
        </div>
      </div>
    </template>
  </section>
</template>
