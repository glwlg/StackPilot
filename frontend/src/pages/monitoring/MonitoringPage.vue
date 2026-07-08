<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Cpu, HardDrive, MemoryStick, Network, RefreshCw, Server } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import MetricCard from '@/components/shared/MetricCard.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import ResourceBar from '@/components/shared/ResourceBar.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'

const target = useTargetStore()
const data = ref<any>(null)
const error = ref('')
const loading = ref(false)
const statsLoading = ref(false)
const lastLoadedAt = ref<number | null>(null)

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
const healthText = computed(() => {
  if (!data.value) return '等待采集'
  if (resourceRisks.value.length) return resourceRisks.value.join('，')
  return '资源水位正常'
})

async function load() {
  loading.value = true
  error.value = ''
  if (!target.scope) {
    data.value = null
    loading.value = false
    return
  }
  try {
    data.value = await stackpilotApi.monitoring(false, target.scope)
    lastLoadedAt.value = Date.now()
    void refreshContainerStats()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function refreshContainerStats() {
  statsLoading.value = true
  try {
    if (!target.scope) return
    data.value = await stackpilotApi.monitoring(true, target.scope)
    lastLoadedAt.value = Date.now()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    statsLoading.value = false
  }
}

onMounted(load)
watch(() => target.scopeQuery, load)
</script>

<template>
  <section class="page">
    <PageHeader title="监控" description="查看系统资源、Docker 资源排行和当前告警。">
      <span v-if="lastLoadedAt" class="muted">采集 {{ formatDate(lastLoadedAt) }}</span>
      <span v-if="statsLoading" class="muted">容器统计更新中</span>
      <button class="btn" :disabled="loading" @click="load"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <TargetCapabilityGate capability="metrics">
    <StateBlock v-if="loading && !data" title="正在采集服务器状态" description="正在读取系统资源、Docker 容器和当前告警。" />
    <StateBlock v-if="!loading && !data && !error" title="暂无监控数据" description="当前没有可展示的资源采集结果。">
      <button class="btn" @click="load"><RefreshCw :size="17" />刷新</button>
    </StateBlock>
    <div v-if="data" class="metric-grid">
      <MetricCard label="CPU" :value="`${data.system.cpu_percent}%`" :icon="Cpu" note="当前使用率" />
      <MetricCard label="内存" :value="`${data.system.memory.percent}%`" :icon="MemoryStick" tone="black" :note="`${formatBytes(data.system.memory.used)} / ${formatBytes(data.system.memory.total)}`" />
      <MetricCard label="磁盘" :value="`${data.system.disk.percent}%`" :icon="HardDrive" tone="orange" :note="`${formatBytes(data.system.disk.used)} / ${formatBytes(data.system.disk.total)}`" />
      <MetricCard label="网络" :value="formatBytes(data.system.network.bytes_recv)" :icon="Network" note="累计接收" />
      <MetricCard label="Docker" :value="`${data.docker.containers_running} / ${data.docker.containers}`" :icon="Server" note="运行容器" />
    </div>
    <section v-if="data" class="panel panel-flat health-panel" :class="{ 'health-panel-warning': resourceRisks.length }">
      <div class="health-copy">
        <StatusBadge :status="resourceRisks.length ? 'warning' : 'running'" :label="resourceRisks.length ? '需要关注' : '运行正常'" />
        <div>
          <h2>{{ healthText }}</h2>
          <p>优先查看告警、资源排行和异常硬件状态。</p>
        </div>
      </div>
      <div class="health-actions">
        <RouterLink class="btn" to="/system/terminal">系统终端</RouterLink>
        <RouterLink class="btn" to="/docker/containers">查看容器</RouterLink>
      </div>
    </section>
    <div v-if="data" class="grid-two">
      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">资源水位</h2></div>
        <div class="panel-body stack-sm">
          <ResourceBar label="CPU" :value="data.system.cpu_percent" :detail="`负载 ${data.system.load?.join(' / ') || '--'}`" />
          <ResourceBar label="内存" :value="data.system.memory.percent" :detail="`${formatBytes(data.system.memory.used)} / ${formatBytes(data.system.memory.total)}`" />
          <ResourceBar label="磁盘" :value="data.system.disk.percent" :detail="`${formatBytes(data.system.disk.used)} / ${formatBytes(data.system.disk.total)}`" />
        </div>
      </section>
      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">硬件状态</h2><span class="muted">异常优先</span></div>
        <div v-if="hardwareRows.length" class="table-shell">
          <table class="table table-compact">
            <thead><tr><th>对象</th><th>来源</th><th>状态</th><th>读数</th></tr></thead>
            <tbody>
              <tr v-for="item in hardwareRows.slice(0, 10)" :key="`${item.kind}:${item.source}:${item.name}`">
                <td>{{ item.name }}</td>
                <td><span class="mono text-ellipsis">{{ item.source }}</span></td>
                <td><StatusBadge :status="item.status" /></td>
                <td>{{ item.label }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <StateBlock v-if="!data.temperatures.length && !data.disks.length" title="未采集到硬件状态" description="当前环境没有暴露温度、电源或块设备健康信息。" />
      </section>
    </div>
    <div v-if="data" class="grid-two">
      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">电源与系统服务</h2><span class="muted">异常优先</span></div>
        <div v-if="serviceRows.length" class="table-shell">
          <table class="table table-compact">
            <thead><tr><th>对象</th><th>状态</th><th>详情</th></tr></thead>
            <tbody>
              <tr v-for="item in serviceRows.slice(0, 10)" :key="`${item.name}:${item.status}`">
                <td>{{ item.name }}</td>
                <td><StatusBadge :status="String(item.status).toLowerCase() === 'charging' || String(item.status).toLowerCase() === 'full' ? 'ok' : item.status" :label="item.status === 'missing' ? '未运行' : item.status" /></td>
                <td>{{ item.capacity != null ? `${item.capacity}%` : item.count != null ? `${item.count} 个进程` : item.type }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <StateBlock v-if="!data.power.length && !data.services.length" title="未采集到服务状态" description="当前环境没有暴露主机服务进程信息。" />
      </section>
      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">告警</h2></div>
        <StateBlock v-if="!data.alerts.length" title="暂无告警" description="当前未发现退出容器或失败健康检查。" />
        <div v-else class="table-shell">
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
      </section>
    </div>
    <section v-if="data" class="panel">
      <div class="panel-header"><h2 class="panel-title">进程资源排行</h2></div>
      <div class="table-shell">
        <table class="table table-compact">
          <thead><tr><th>PID</th><th>进程</th><th>用户</th><th>状态</th><th>CPU</th><th>内存</th></tr></thead>
          <tbody>
            <tr v-for="item in data.top_processes" :key="item.pid">
              <td class="mono">{{ item.pid }}</td>
              <td>{{ item.name }}</td>
              <td>{{ item.user }}</td>
              <td>{{ item.status }}</td>
              <td>{{ item.cpu_percent }}%</td>
              <td>{{ item.memory_percent }}%</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <div v-if="data" class="grid-two">
      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">容器资源排行</h2></div>
        <div v-if="data.top_containers.length" class="table-shell">
          <table class="table table-compact">
            <thead><tr><th>容器</th><th>状态</th><th>CPU</th><th>内存</th></tr></thead>
            <tbody>
              <tr v-for="item in data.top_containers" :key="item.id">
                <td><span class="text-ellipsis">{{ item.name }}</span></td>
                <td><StatusBadge :status="item.status" /></td>
                <td>{{ item.stats.cpu_percent ?? '--' }}%</td>
                <td>{{ item.stats.memory_percent ?? '--' }}% · {{ formatBytes(item.stats.memory_usage) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <StateBlock v-if="!data.top_containers.length" title="暂无容器资源数据" description="当前没有可排序的容器资源采集结果。" />
      </section>
    </div>
    </TargetCapabilityGate>
  </section>
</template>
