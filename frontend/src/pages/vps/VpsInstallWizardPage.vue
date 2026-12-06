<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { ArrowLeft, ChevronDown, Fingerprint, RefreshCw } from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatDate } from '@/components/shared/Formatters'
import VpsHostKeyPanel from '@/components/vps/VpsHostKeyPanel.vue'
import VpsMaintenanceActions from '@/components/vps/VpsMaintenanceActions.vue'
import VpsMaintenanceHistory from '@/components/vps/VpsMaintenanceHistory.vue'
import VpsMaintenanceInstallConfig from '@/components/vps/VpsMaintenanceInstallConfig.vue'
import VpsServerPicker from '@/components/vps/VpsServerPicker.vue'
import VpsSubscriptionHealth from '@/components/vps/VpsSubscriptionHealth.vue'
import type { MaintenanceInstallConfig } from '@/components/vps/maintenanceTypes'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { VpsInstallPlan, VpsOperationRecord, VpsServerRecord } from '@/types'

const route = useRoute()
const router = useRouter()
const rows = ref<VpsServerRecord[]>([])
const selectedId = ref<number | null>(null)
const loading = ref(false)
const checking = ref(false)
const previewing = ref(false)
const installing = ref(false)
const busyOperation = ref('')
const riskConfirmed = ref(false)
const error = ref('')
const status = ref('')
const plan = ref<VpsInstallPlan | null>(null)
const operations = ref<VpsOperationRecord[]>([])
const installOpen = ref(false)
const hostKeyOpen = ref(false)
const subscriptionOpen = ref(false)
const configDirty = ref(false)
let applyingConfig = false
let operationLoadSequence = 0

const config = reactive<MaintenanceInstallConfig>({
  node_name: '', region_label: '', sni: '', protocols: ['VLESS'], warp_enabled: true,
  web_entry: 'built-in', subscription_domain: '', subscription_scheme: '', expected_node_host: '', template: 'balanced',
})
const removedProtocols = new Set(['shadowsocks', 'shadowsocks2022', 'ss', 'ss2022'])
const selected = computed(() => rows.value.find((row) => row.id === selectedId.value) || null)
const busy = computed(() => loading.value || checking.value || previewing.value || installing.value || Boolean(busyOperation.value))
const hostKeyIssue = computed(() => {
  const latest = operations.value[0]
  return Boolean(latest && latest.status === 'failed' && /主机指纹/.test(JSON.stringify(latest)))
})
const detectedNodeCount = computed(() => {
  const detected = selected.value?.install_config?.detected
  return detected && Array.isArray(detected.nodes) ? detected.nodes.length : 0
})
const publicSubscription = computed(() => {
  const detected = selected.value?.install_config?.detected
  const value = detected && typeof detected === 'object' ? detected.public_subscription : null
  return value && typeof value === 'object' ? value as Record<string, unknown> : null
})
const subscriptionStatus = computed(() => String(publicSubscription.value?.status || selected.value?.subscription_status || 'unchecked'))
const subscriptionLabel = computed(() => {
  const labels: Record<string, string> = { available: '正常', warning: '有风险', failed: '失败', unchecked: '未检查' }
  return labels[subscriptionStatus.value] || '未检查'
})
const subscriptionCount = computed(() => {
  const count = publicSubscription.value?.node_count ?? selected.value?.subscription_total
  if (count == null || (subscriptionStatus.value === 'unchecked' && Number(count) === 0)) return '节点数未检查'
  return `${count} 个节点`
})
const connectionLabel = computed(() => selected.value?.ssh_status === 'available' ? '端口可达' : selected.value?.ssh_status === 'unavailable' ? '连接失败' : '未检查')
const singBoxLabel = computed(() => {
  const value = selected.value?.sing_box_status
  if (value === 'running' || value === 'available') return '运行中'
  if (value === 'missing') return '未安装'
  if (value === 'stopped' || value === 'disabled') return '已停止'
  if (value === 'failed' || value === 'unavailable') return '异常'
  return '未检查'
})
const singBoxVersion = computed(() => selected.value?.sing_box_version?.replace(/^sing-box version\s+/i, '') || '版本未检查')

function applyServerConfig(row: VpsServerRecord) {
  applyingConfig = true
  const saved = row.install_config || {}
  const detected = saved.detected && typeof saved.detected === 'object' ? saved.detected as Record<string, unknown> : {}
  const detectedProtocols = Array.isArray(detected.protocols) && detected.protocols.length ? detected.protocols.map(String) : null
  config.node_name = String(saved.node_name || row.name.replace(/\s+/g, '-'))
  config.region_label = String(saved.region_label || row.region || '')
  config.sni = String(row.sni || detected.sni || saved.sni || '')
  const protocols = detectedProtocols || (Array.isArray(saved.protocols) && saved.protocols.length ? saved.protocols.map(String) : ['VLESS'])
  config.protocols = protocols.filter((protocol) => !removedProtocols.has(protocol.toLowerCase().replace(/[^a-z0-9]/g, '')))
  config.warp_enabled = typeof saved.warp_enabled === 'boolean' ? saved.warp_enabled : true
  config.web_entry = String(saved.web_entry || 'built-in')
  config.subscription_domain = String(row.subscription_domain || detected.subscription_domain || saved.subscription_domain || '')
  config.subscription_scheme = String(row.subscription_scheme || detected.subscription_scheme || saved.subscription_scheme || '')
  config.expected_node_host = String(row.expected_node_host || detected.expected_node_host || saved.expected_node_host || row.host || '')
  if (config.protocols.length === 1 && config.protocols[0] === 'VLESS King' && config.expected_node_host === row.host) {
    config.expected_node_host = config.subscription_domain
  }
  config.template = String(saved.template || 'balanced')
  applyingConfig = false
  configDirty.value = false
  plan.value = null
  riskConfirmed.value = false
}

watch(config, () => {
  if (applyingConfig) return
  configDirty.value = true
  plan.value = null
  riskConfirmed.value = false
}, { deep: true, flush: 'sync' })

watch(
  () => ({ kingOnly: config.protocols.length === 1 && config.protocols[0] === 'VLESS King', domain: config.subscription_domain }),
  (next, previous) => {
    if (applyingConfig) return
    const expected = config.expected_node_host.trim()
    if (next.kingOnly && (!expected || expected === selected.value?.host || (previous?.kingOnly && expected === previous.domain.trim()))) {
      config.expected_node_host = next.domain.trim()
    } else if (!next.kingOnly && previous?.kingOnly && expected === previous.domain.trim()) {
      config.expected_node_host = selected.value?.host || ''
    }
  },
  { flush: 'sync' },
)

async function loadOperations(row: VpsServerRecord) {
  const sequence = ++operationLoadSequence
  const result = await stackpilotApi.vpsOperations(row.id)
  if (sequence === operationLoadSequence && selectedId.value === row.id) operations.value = result
}

async function selectServer(row: VpsServerRecord, updateRoute = true) {
  if (row.id === selectedId.value) return
  selectedId.value = row.id
  operations.value = []
  status.value = ''
  error.value = ''
  hostKeyOpen.value = false
  subscriptionOpen.value = false
  applyServerConfig(row)
  if (updateRoute) await router.replace({ path: '/vps/install', query: { ...route.query, server_id: row.id } })
  try { await loadOperations(row) } catch (err) { error.value = formatError(err) }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    rows.value = await stackpilotApi.vpsServers()
    const queryId = Number(route.query.server_id)
    const target = rows.value.find((row) => row.id === queryId) || rows.value.find((row) => row.id === selectedId.value) || rows.value[0] || null
    if (!target) {
      selectedId.value = null
      operations.value = []
      return
    }
    if (target.id !== selectedId.value || !configDirty.value) applyServerConfig(target)
    selectedId.value = target.id
    await loadOperations(target)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

function updateServer(server: VpsServerRecord) {
  const index = rows.value.findIndex((row) => row.id === server.id)
  if (index >= 0) rows.value.splice(index, 1, server)
}

async function checkSelected() {
  if (!selected.value || busy.value) return
  checking.value = true
  error.value = ''
  status.value = ''
  try {
    const result = await stackpilotApi.checkVpsServer(selected.value.id)
    updateServer(result.server)
    if (!configDirty.value) applyServerConfig(result.server)
    status.value = String(result.check.summary || '检查完成')
    await loadOperations(result.server)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    checking.value = false
  }
}

function configPayload() {
  return { ...config, protocols: [...config.protocols] }
}

async function previewInstallPlan() {
  if (!selected.value || !config.protocols.length || busy.value) return
  previewing.value = true
  error.value = ''
  status.value = ''
  plan.value = null
  riskConfirmed.value = false
  try {
    plan.value = await stackpilotApi.createVpsInstallPlan({ server_id: selected.value.id, config: configPayload() })
    updateServer(plan.value.server)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    previewing.value = false
  }
}

async function install() {
  if (!selected.value || !plan.value || !riskConfirmed.value || !config.protocols.length || busy.value) return
  installing.value = true
  error.value = ''
  status.value = ''
  try {
    const result = await stackpilotApi.createVpsOperation(selected.value.id, { operation_type: 'install', confirm: true, config: configPayload() })
    operations.value = [result.operation, ...operations.value.filter((item) => item.id !== result.operation.id)]
    updateServer(result.server)
    configDirty.value = false
    plan.value = null
    riskConfirmed.value = false
    status.value = result.operation.status === 'success' ? '安装已完成' : result.operation.status === 'failed' ? '安装失败，请查看任务步骤' : '安装任务已记录'
    if (result.operation.status === 'failed' && /主机指纹/.test(JSON.stringify(result.operation))) hostKeyOpen.value = true
  } catch (err) {
    error.value = formatError(err)
  } finally {
    installing.value = false
  }
}

async function runMaintenance(operationType: string, confirm: boolean, operationConfig?: Record<string, unknown>) {
  if (!selected.value || busy.value) return
  busyOperation.value = operationType
  error.value = ''
  status.value = ''
  try {
    const result = await stackpilotApi.createVpsOperation(selected.value.id, { operation_type: operationType, confirm, config: operationConfig })
    operations.value = [result.operation, ...operations.value.filter((item) => item.id !== result.operation.id)]
    updateServer(result.server)
    const labels: Record<string, string> = { success: '已完成', warning: '已完成，请查看状态', failed: '失败，请查看任务步骤', waiting_confirmation: '等待确认' }
    status.value = `${result.operation.title}：${labels[result.operation.status] || '已记录'}`
    if (result.operation.status === 'failed' && /主机指纹/.test(JSON.stringify(result.operation))) hostKeyOpen.value = true
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busyOperation.value = ''
  }
}

async function openSni() {
  installOpen.value = true
  await nextTick()
  document.getElementById('vps-reality-sni')?.focus()
}

watch(() => route.query.server_id, (id) => {
  const row = rows.value.find((item) => item.id === Number(id))
  if (row && row.id !== selectedId.value && !busy.value) void selectServer(row, false)
})
onMounted(load)
</script>

<template>
  <section class="page maintenance-page">
    <PageHeader title="网络服务维护" description="检查服务器状态，管理 Sing-Box 和订阅。">
      <RouterLink class="btn" to="/vps"><ArrowLeft :size="16" />服务器资产</RouterLink>
      <button class="btn" type="button" :disabled="busy" @click="load"><RefreshCw :size="16" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
    <div v-if="status" class="alert" role="status">{{ status }}</div>
    <StateBlock v-if="loading && !rows.length" title="正在读取服务器" description="正在加载服务器状态。" />
    <StateBlock v-else-if="!rows.length" title="暂无服务器" description="接入服务器后开始维护。">
      <RouterLink class="btn btn-primary" to="/vps/access">一键接入 VPS</RouterLink>
    </StateBlock>

    <template v-if="selected">
      <section class="panel maintenance-summary">
        <VpsServerPicker :rows="rows" :selected="selected" :disabled="busy" @select="selectServer($event)" />
        <div class="maintenance-summary-stat">
          <span>SSH 连接</span><StatusBadge :status="selected.ssh_status" :label="connectionLabel" />
          <small>{{ selected.ssh_latency_ms == null ? '延迟未检查' : `${selected.ssh_latency_ms} ms` }}</small>
        </div>
        <div class="maintenance-summary-stat">
          <span>Sing-Box</span><StatusBadge :status="selected.sing_box_status" :label="singBoxLabel" />
          <small class="maintenance-version">{{ singBoxVersion }}</small>
        </div>
        <div class="maintenance-summary-stat">
          <span>公共订阅</span><StatusBadge :status="subscriptionStatus" :label="subscriptionLabel" />
          <small>{{ subscriptionCount }}</small>
        </div>
        <div class="maintenance-summary-stat maintenance-last-check">
          <span>最近检查</span><strong>{{ formatDate(selected.last_checked_at) }}</strong>
        </div>
      </section>

      <VpsMaintenanceActions :server="selected" :busy-operation="busyOperation" :checking="checking" :saving="loading || previewing || installing" @check="checkSelected" @run="runMaintenance" @sni="openSni" />

      <div class="maintenance-details-grid">
        <details class="panel maintenance-detail maintenance-detail-wide" :open="installOpen" @toggle="installOpen = ($event.target as HTMLDetailsElement).open">
          <summary><span><ChevronDown :size="17" />安装配置</span><small>协议、入口与安装计划</small></summary>
          <VpsMaintenanceInstallConfig
            :server="selected" :config="config" :plan="plan" :risk-confirmed="riskConfirmed"
            :busy="busy" :sni-busy="busyOperation === 'update-sni'" :saving="previewing" :detected-node-count="detectedNodeCount"
            @update:risk-confirmed="riskConfirmed = $event" @preview="previewInstallPlan" @install="install"
            @update-sni="runMaintenance('update-sni', true, { sni: $event })"
          />
        </details>
        <details class="panel maintenance-detail" :open="hostKeyOpen" @toggle="hostKeyOpen = ($event.target as HTMLDetailsElement).open">
          <summary><span><Fingerprint :size="17" />SSH 凭据</span><small v-if="hostKeyIssue" class="maintenance-warning">待处理</small><small v-else>主机指纹与公钥</small></summary>
          <div class="maintenance-detail-content"><VpsHostKeyPanel :server="selected" :issue="hostKeyIssue" @confirmed="status = '主机指纹已确认，可重新执行维护任务。'" /></div>
        </details>
        <details class="panel maintenance-detail" :open="subscriptionOpen" @toggle="subscriptionOpen = ($event.target as HTMLDetailsElement).open">
          <summary><span><ChevronDown :size="17" />订阅验证</span><small>{{ subscriptionLabel }}</small></summary>
          <div class="maintenance-detail-content"><VpsSubscriptionHealth :server="selected" /></div>
        </details>
      </div>
      <VpsMaintenanceHistory :operations="operations" />
    </template>
  </section>
</template>

<style scoped>
.maintenance-page { display: flex; flex-direction: column; gap: 16px; }
.maintenance-summary { position: relative; z-index: 2; display: grid; grid-template-columns: minmax(240px, 1.35fr) repeat(3, minmax(120px, .75fr)) minmax(150px, .8fr); align-items: center; gap: 16px; padding: 16px 20px; overflow: visible; }
.maintenance-summary-stat { min-width: 0; display: grid; justify-items: start; gap: 6px; padding-left: 16px; border-left: 1px solid var(--line); }
.maintenance-summary-stat > span:first-child { color: var(--muted); font-size: 11px; font-weight: 700; }
.maintenance-summary-stat small, .maintenance-summary-stat strong { max-width: 100%; color: var(--muted); font-size: 12px; overflow-wrap: anywhere; }
.maintenance-summary-stat .maintenance-version { color: var(--text); font-weight: 600; font-variant-numeric: tabular-nums; }
.maintenance-details-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; align-items: start; }
.maintenance-detail-wide { grid-column: 1 / -1; }
.maintenance-detail > summary { display: flex; min-height: 56px; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 20px; cursor: pointer; list-style: none; }
.maintenance-detail > summary::-webkit-details-marker { display: none; }
.maintenance-detail > summary > span { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 700; }
.maintenance-detail > summary svg { color: var(--accent); }
.maintenance-detail > summary small { color: var(--muted); font-size: 11px; }
.maintenance-detail > summary .maintenance-warning { color: var(--amber); }
.maintenance-detail[open] > summary { border-bottom: 1px solid var(--line); }
.maintenance-detail-content { padding: 16px 20px; }
@media (max-width: 1200px) { .maintenance-summary { grid-template-columns: repeat(2, minmax(0, 1fr)); } .maintenance-summary-stat { border-left: 0; padding-left: 0; } }
@media (max-width: 700px) { .maintenance-details-grid { grid-template-columns: 1fr; } .maintenance-detail-wide { grid-column: auto; } }
@media (max-width: 480px) { .maintenance-summary { grid-template-columns: 1fr 1fr; } .maintenance-summary > :first-child { grid-column: 1 / -1; } .maintenance-last-check { grid-column: 1 / -1; } }
</style>
