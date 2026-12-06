<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { RefreshCw } from 'lucide-vue-next'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { NetworkSnapshot, TcpNetworkCounters } from '@/types'

const target = useTargetStore()
const sample = ref<NetworkSnapshot | null>(null)
const previous = ref<NetworkSnapshot | null>(null)
const showVirtualIfaces = ref(false)
const error = ref('')
const loading = ref(false)
let generation = 0
let requestGeneration: number | null = null
let timer: number | undefined

type ProtocolCounts = { ipv4: object | null; ipv6: object | null }

function protocolLabel(protocol: ProtocolCounts | undefined) {
  if (!protocol) return '等待采集'
  if (protocol.ipv4 && protocol.ipv6) return 'IPv4 + IPv6'
  if (protocol.ipv4) return '仅 IPv4 · IPv6 不可用'
  if (protocol.ipv6) return '仅 IPv6 · IPv4 不可用'
  return 'IPv4 和 IPv6 不可用'
}

function tcpCount(key: keyof TcpNetworkCounters) {
  const tcp = sample.value?.tcp
  if (!tcp || (!tcp.ipv4 && !tcp.ipv6)) return '--'
  if (!tcp.ipv4) return tcp.ipv6![key].toLocaleString()
  if (!tcp.ipv6) return tcp.ipv4[key].toLocaleString()
  return (tcp.ipv4[key] + tcp.ipv6[key]).toLocaleString()
}

const udpCount = computed(() => {
  const udp = sample.value?.udp
  if (!udp || (!udp.ipv4 && !udp.ipv6)) return '--'
  if (!udp.ipv4) return udp.ipv6!.sockets.toLocaleString()
  if (!udp.ipv6) return udp.ipv4.sockets.toLocaleString()
  return (udp.ipv4.sockets + udp.ipv6.sockets).toLocaleString()
})

const hasPreviousInterfaces = computed(() => Boolean(previous.value?.interfaces && sample.value?.interfaces))
const interfaces = computed(() => {
  if (!sample.value?.interfaces) return []
  const oldInterfaces = new Map(previous.value?.interfaces?.map((item) => [item.name, item]) || [])
  const seconds = previous.value ? sample.value.sampled_at - previous.value.sampled_at : 0
  return sample.value.interfaces.map((item) => {
    const old = oldInterfaces.get(item.name)
    const rate = (current: number, last: number | undefined) =>
      !error.value && seconds > 0 && last != null && current >= last ? (current - last) / seconds : null
    return {
      ...item,
      recvRate: rate(item.bytes_recv, old?.bytes_recv),
      sentRate: rate(item.bytes_sent, old?.bytes_sent),
    }
  })
})

const isVirtualBridge = (name: string) => /^(br-|veth|virbr)/.test(name)
const hiddenVirtualCount = computed(() => interfaces.value.filter((item) => isVirtualBridge(item.name)).length)
const visibleInterfaces = computed(() => {
  if (showVirtualIfaces.value) return interfaces.value
  const filtered = interfaces.value.filter((item) => !isVirtualBridge(item.name))
  return filtered.length ? filtered : interfaces.value
})

function formatRate(value: number | null) {
  return value == null ? '--' : `${formatBytes(value)}/s`
}

async function refresh() {
  if (!target.scope || requestGeneration === generation) return
  const currentGeneration = generation
  const scope = target.scope
  requestGeneration = currentGeneration
  loading.value = true
  try {
    const next = await stackpilotApi.networkMonitoring(scope)
    if (currentGeneration !== generation) return
    previous.value = sample.value
    sample.value = next
    error.value = ''
  } catch (err) {
    if (currentGeneration === generation) error.value = formatError(err)
  } finally {
    if (requestGeneration === currentGeneration) requestGeneration = null
    if (currentGeneration === generation) loading.value = false
  }
}

function resetTarget() {
  generation += 1
  requestGeneration = null
  sample.value = null
  previous.value = null
  error.value = ''
  loading.value = false
  void refresh()
}

function resume() {
  if (document.hidden) return
  previous.value = null
  sample.value = null
  void refresh()
}

watch(() => target.scopeQuery, resetTarget, { immediate: true })
onMounted(() => {
  timer = window.setInterval(() => {
    if (!document.hidden) void refresh()
  }, 5000)
  document.addEventListener('visibilitychange', resume)
})
onUnmounted(() => {
  generation += 1
  window.clearInterval(timer)
  document.removeEventListener('visibilitychange', resume)
})

defineExpose({ refresh })
</script>

<template>
  <section class="panel network-monitor">
    <div class="panel-header">
      <h2 class="panel-title">网络状态</h2>
      <div class="network-header-actions">
        <span class="muted">{{ sample ? `采集 ${formatDate(sample.sampled_at)} · 5 秒刷新` : '5 秒刷新' }}</span>
        <button class="btn btn-small" type="button" :disabled="loading" @click="refresh"><RefreshCw :size="14" />刷新</button>
      </div>
    </div>
    <div v-if="error" class="network-error alert alert-danger">网络指标采集失败：{{ error }}</div>
    <StateBlock v-if="loading && !sample" title="正在采集网络状态" description="正在读取连接和网卡流量。" />
    <div v-if="sample" class="panel-body">
      <div class="network-metrics">
        <div class="network-metric">
          <span>TCP 已建立</span><strong>{{ tcpCount('established') }}</strong><small>{{ protocolLabel(sample.tcp) }}</small>
        </div>
        <div class="network-metric">
          <span>TCP 监听</span><strong>{{ tcpCount('listening') }}</strong><small>{{ protocolLabel(sample.tcp) }}</small>
        </div>
        <div class="network-metric">
          <span>TCP TIME_WAIT</span><strong>{{ tcpCount('time_wait') }}</strong><small>{{ protocolLabel(sample.tcp) }}</small>
        </div>
        <div class="network-metric">
          <span>TCP CLOSE_WAIT</span><strong>{{ tcpCount('close_wait') }}</strong><small>{{ protocolLabel(sample.tcp) }}</small>
        </div>
        <div class="network-metric">
          <span>UDP 套接字</span><strong>{{ udpCount }}</strong><small>{{ protocolLabel(sample.udp) }}</small>
        </div>
      </div>
      <p class="network-note">连接数和网卡流量为当前系统网络命名空间的数据，不包含其他网络命名空间中的容器连接。</p>
    </div>
    <template v-if="sample">
      <div class="network-table-header">
        <h3>网卡流量</h3>
        <div class="network-header-actions">
          <button
            v-if="hiddenVirtualCount > 0"
            class="btn btn-small"
            type="button"
            @click="showVirtualIfaces = !showVirtualIfaces"
          >
            {{ showVirtualIfaces ? '隐藏虚拟网桥' : `显示虚拟网桥 (+${hiddenVirtualCount})` }}
          </button>
          <span v-if="sample.interfaces?.length" class="muted">{{ hasPreviousInterfaces ? '速率按两次采集的增量计算' : '等待下一次 5s 采样计算实时速率' }}</span>
        </div>
      </div>
      <div v-if="visibleInterfaces.length" class="table-shell network-table">
        <table class="table table-compact">
          <thead><tr><th>网卡</th><th>接收速率</th><th>发送速率</th><th>累计接收</th><th>累计发送</th><th>丢包（收 / 发）</th></tr></thead>
          <tbody>
            <tr v-for="item in visibleInterfaces" :key="item.name">
              <td class="mono">{{ item.name }}</td>
              <td>{{ formatRate(item.recvRate) }}</td>
              <td>{{ formatRate(item.sentRate) }}</td>
              <td>{{ formatBytes(item.bytes_recv) }}</td>
              <td>{{ formatBytes(item.bytes_sent) }}</td>
              <td>{{ item.drops_recv.toLocaleString() }} / {{ item.drops_sent.toLocaleString() }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <StateBlock v-else :title="sample.interfaces ? '暂无网卡数据' : '网卡数据不可用'" :description="sample.interfaces ? '当前网络命名空间中没有可展示的网卡。' : '无法读取当前系统的网卡统计信息。'" />
    </template>
  </section>
</template>

<style scoped>
.network-header-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.network-error {
  margin: 14px 16px 0;
}

.network-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}

.network-metric {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 5px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface-soft);
}

.network-metric span,
.network-metric small,
.network-note {
  color: var(--muted);
  font-size: 12px;
}

.network-metric strong {
  font-size: 22px;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}

.network-note {
  margin: 12px 0 0;
  line-height: 1.5;
}

.network-table-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 16px;
  border-top: 1px solid var(--line);
}

.network-table-header h3 {
  margin: 0;
  font-size: 13px;
}

.network-table {
  max-height: 420px;
  overflow: auto;
}
</style>
