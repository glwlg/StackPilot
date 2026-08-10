<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { CirclePlus, Eye, Fingerprint, KeyRound, Pencil, RefreshCw, Search, ShieldAlert, Trash2, WandSparkles } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import ResourceBar from '@/components/shared/ResourceBar.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import DetailDrawer from '@/components/shared/DetailDrawer.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import VpsInventorySyncPanel from '@/components/vps/VpsInventorySyncPanel.vue'
import VpsOperationPanel from '@/components/vps/VpsOperationPanel.vue'
import VpsSubscriptionHealth from '@/components/vps/VpsSubscriptionHealth.vue'
import { useRouteQueryState } from '@/composables/useRouteQueryState'
import { formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { CredentialStatus, VpsInventoryDiff, VpsOperationRecord, VpsServerRecord } from '@/types'

const rows = ref<VpsServerRecord[]>([])
const selected = ref<VpsServerRecord | null>(null)
const editing = ref<VpsServerRecord | null>(null)
const deleting = ref<VpsServerRecord | null>(null)
const showForm = ref(false)
const loading = ref(false)
const refreshingAll = ref(false)
const inventoryLoading = ref(false)
const inventorySyncing = ref(false)
const checkingId = ref<number | null>(null)
const saving = ref(false)
const busyOperation = ref('')
const error = ref('')
const inventoryError = ref('')
const status = ref('')
const search = ref('')
const environment = ref('all')
const inventoryDiff = ref<VpsInventoryDiff | null>(null)
const operationRows = ref<VpsOperationRecord[]>([])
const credentialStatus = ref<CredentialStatus | null>(null)
const credentialLoading = ref(false)
const credentialConfirming = ref(false)

useRouteQueryState('q', search, { defaultValue: '' })
useRouteQueryState('env', environment, { defaultValue: 'all', allowedValues: ['all', 'prod', 'staging', 'dev'] })

const form = reactive({
  name: '',
  host: '',
  port: 22,
  ssh_user: 'root',
  auth_type: 'ssh-key',
  provider: '',
  region: '',
  environment: 'prod',
  subscription_domain: '',
  private_key: '',
  host_key_fingerprint: '',
  tags: '',
  notes: '',
})

const filteredRows = computed(() => {
  const q = search.value.trim().toLowerCase()
  return rows.value.filter((row) => {
    const matchesEnv = environment.value === 'all' || row.environment === environment.value
    if (!matchesEnv) return false
    if (!q) return true
    return [row.name, row.host, row.region, row.provider, row.subscription_domain, row.public_endpoint, row.tags.join(' ')]
      .filter(Boolean)
      .some((value) => String(value).toLowerCase().includes(q))
  })
})

const metrics = computed(() => {
  const online = rows.value.filter((row) => row.status === 'online' || row.ssh_status === 'available').length
  const healthy = rows.value.filter((row) => row.sing_box_status === 'running' && row.nginx_status === 'running').length
  const alerts = rows.value.filter((row) => isWarning(row)).length
  const inventoryIssues = (inventoryDiff.value?.summary.missing_in_stackpilot || 0) + (inventoryDiff.value?.summary.drift || 0)
  return { online, healthy, alerts, inventoryIssues }
})

const riskQueue = computed(() => {
  const items: string[] = []
  for (const row of rows.value) {
    if (row.ssh_status === 'unavailable' || row.status === 'offline') items.push(`${row.name} SSH 连接失败`)
    if (publicSubscription(row)?.status === 'failed') items.push(`${row.name} 公共订阅不可用`)
    if (publicSubscription(row)?.status === 'warning') items.push(`${row.name} 公共订阅有风险引用`)
    if (row.certificate_status === 'failed') items.push(`${row.name} 证书已过期`)
    if (row.subscription_status === 'warning' && !publicSubscription(row)) items.push(`${row.name} 订阅状态异常`)
  }
  const diff = inventoryDiff.value?.summary
  if (diff?.missing_in_stackpilot) items.push(`Sing-Box-Plus 清单有 ${diff.missing_in_stackpilot} 台待导入`)
  if (diff?.drift) items.push(`Sing-Box-Plus 清单有 ${diff.drift} 台字段不一致`)
  return items.slice(0, 5)
})

const controlSummary = computed(() => {
  if (!rows.value.length) {
    return { title: '尚未接入服务器', detail: '添加 Linux 服务器或同步清单后开始巡检。', tone: 'info' }
  }
  if (riskQueue.value.length) {
    return { title: `${riskQueue.value.length} 项待处理`, detail: riskQueue.value[0], tone: 'warning' }
  }
  return { title: '服务器可维护', detail: 'SSH、服务和公共订阅未发现阻断项。', tone: 'success' }
})

function publicSubscription(row: VpsServerRecord | null) {
  const detected = row?.install_config?.detected
  const value = detected && typeof detected === 'object' ? detected.public_subscription : null
  return value && typeof value === 'object' ? value as Record<string, any> : null
}

function countValue(value: unknown) {
  const count = Number(value)
  return Number.isFinite(count) && count >= 0 ? Math.trunc(count) : null
}

function loadToneClass(load15m?: string | null) {
  const value = Number(load15m)
  if (!Number.isFinite(value)) return ''
  if (value >= 2) return 'is-danger'
  if (value >= 1) return 'is-warning'
  return 'is-ok'
}

function isWarning(row: VpsServerRecord) {
  const publicStatus = publicSubscription(row)?.status
  return (
    row.status === 'offline' ||
    row.ssh_status === 'unavailable' ||
    row.certificate_status === 'failed' ||
    row.subscription_status === 'warning' ||
    publicStatus === 'failed' ||
    publicStatus === 'warning' ||
    (row.disk_percent != null && row.disk_percent >= 80)
  )
}

function statusLabel(row: VpsServerRecord) {
  if (row.status === 'online' || row.ssh_status === 'available') return '在线'
  if (row.status === 'offline' || row.ssh_status === 'unavailable') return '离线'
  return '未检查'
}

function sshLabel(row: VpsServerRecord) {
  if (row.ssh_status === 'available') return '端口可达'
  if (row.ssh_status === 'unavailable') return '连接失败'
  return '未检查'
}

function certificateLabel(row: VpsServerRecord) {
  if (row.certificate_days == null) return '未检查'
  if (row.certificate_days <= 0) return '已过期'
  if (row.certificate_days <= 14) return '即将过期'
  return '有效'
}

function subscriptionLabel(row: VpsServerRecord) {
  const publicResult = publicSubscription(row)
  const publicCount = publicResult ? countValue(publicResult.node_count) : null
  const total = countValue(row.subscription_total)
  const count = publicCount ?? total
  if (count == null || (!publicResult && count === 0 && subscriptionStatus(row) === 'unchecked')) return '--'
  return `${count} 节点`
}

function subscriptionStatus(row: VpsServerRecord) {
  return publicSubscription(row)?.status || row.subscription_status
}

function subscriptionStatusLabel(row: VpsServerRecord) {
  const status = subscriptionStatus(row)
  if (status === 'available') return '正常'
  if (status === 'warning') return '有风险'
  if (status === 'failed') return '失败'
  return '未检查'
}

function serviceLabel(status: string) {
  const labels: Record<string, string> = {
    running: '运行中',
    available: '可用',
    warning: '有风险',
    failed: '异常',
    unchecked: '未检查',
    unknown: '未检查',
    unavailable: '不可用',
    missing: '未安装',
    stopped: '已停止',
    disabled: '已停用',
  }
  return labels[status] || '未检查'
}

function credentialLabel(value?: string) {
  const labels: Record<string, string> = {
    available: '可用',
    pending_host_key: '待确认主机指纹',
    missing: '未配置',
    pending_verification: '待验证',
  }
  return labels[value || 'missing'] || '不可用'
}

function credentialBadgeStatus(value?: string) {
  if (value === 'available') return 'available'
  if (value === 'pending_host_key' || value === 'pending_verification') return 'waiting_confirmation'
  return value || 'missing'
}

function hostKeyBadgeStatus(value?: string) {
  if (value === 'trusted') return 'available'
  if (value === 'fingerprint_mismatch') return 'failed'
  if (value === 'pending_trust') return 'waiting_confirmation'
  return value || 'unknown'
}

function hostKeyStatusLabel(value?: string) {
  const labels: Record<string, string> = {
    trusted: '已确认',
    pending_trust: '待确认',
    pending_host_key: '待确认',
    fingerprint_mismatch: '指纹不一致',
    unknown: '未获取',
  }
  return labels[value || 'unknown'] || '待确认'
}

function hostKeyNeedsConfirmation() {
  return Boolean(credentialStatus.value?.host_key_fingerprint && credentialStatus.value.host_key_status !== 'trusted')
}

function tunnelLabel(row: VpsServerRecord) {
  if (row.tunnel_mode) return row.tunnel_mode
  if (row.rathole_endpoint) return row.rathole_endpoint
  return '--'
}

function detectedConfig(row: VpsServerRecord | null) {
  const detected = row?.install_config?.detected
  return detected && typeof detected === 'object' ? detected as Record<string, any> : {}
}

function detectedNodes(row: VpsServerRecord | null) {
  const nodes = detectedConfig(row).nodes
  return Array.isArray(nodes) ? nodes as Array<Record<string, any>> : []
}

function detectedProtocolText(row: VpsServerRecord | null) {
  const protocols = detectedConfig(row).protocols
  return Array.isArray(protocols) && protocols.length ? protocols.map(String).join(' / ') : ''
}

function nodeTypeTone(node: Record<string, any>) {
  const type = String(node.type || '').toLowerCase()
  if (type.includes('vless') || type.includes('trojan')) return 'cyan'
  if (type.includes('hysteria') || type.includes('tuic')) return 'violet'
  if (type.includes('shadow')) return 'amber'
  if (type.includes('vmess') || type.includes('anytls')) return 'blue'
  return 'neutral'
}

function nodeDisplayName(node: Record<string, any>) {
  return String(node.tag || node.type || '节点')
}

function nodeTypeLabel(node: Record<string, any>) {
  return String(node.type || '未知协议')
}

function nodePortLabel(node: Record<string, any>) {
  return node.port ? String(node.port) : '--'
}

function nodeSniLabel(node: Record<string, any>) {
  return String(node.sni || '未配置')
}

function resetForm() {
  editing.value = null
  Object.assign(form, {
    name: '',
    host: '',
    port: 22,
    ssh_user: 'root',
    auth_type: 'ssh-key',
    provider: '',
    region: '',
    environment: 'prod',
    subscription_domain: '',
    private_key: '',
    host_key_fingerprint: '',
    tags: '',
    notes: '',
  })
}

function openCreate() {
  resetForm()
  showForm.value = true
  error.value = ''
  status.value = ''
}

function openEdit(row: VpsServerRecord) {
  editing.value = row
  Object.assign(form, {
    name: row.name,
    host: row.host,
    port: row.port,
    ssh_user: row.ssh_user,
    auth_type: 'ssh-key',
    provider: row.provider || '',
    region: row.region || '',
    environment: row.environment,
    subscription_domain: row.subscription_domain || '',
    private_key: '',
    host_key_fingerprint: '',
    tags: row.tags.join(', '),
    notes: row.notes || '',
  })
  showForm.value = true
  error.value = ''
  status.value = ''
}

function payload() {
  const data: Record<string, any> = {
    name: form.name.trim(),
    host: form.host.trim(),
    port: Number(form.port) || 22,
    ssh_user: form.ssh_user.trim(),
    auth_type: 'ssh-key',
    provider: emptyToNull(form.provider),
    region: emptyToNull(form.region),
    environment: form.environment,
    subscription_domain: emptyToNull(form.subscription_domain),
    tags: form.tags.split(',').map((tag) => tag.trim()).filter(Boolean),
    notes: emptyToNull(form.notes),
  }
  if (form.private_key.trim()) data.private_key = form.private_key.trim()
  if (form.host_key_fingerprint.trim()) data.host_key_fingerprint = form.host_key_fingerprint.trim()
  return data
}

function emptyToNull(value: string) {
  const trimmed = value.trim()
  return trimmed ? trimmed : null
}

function selectRow(row: VpsServerRecord) {
  selected.value = row
}

async function load(clearStatus = true) {
  loading.value = true
  error.value = ''
  if (clearStatus) status.value = ''
  try {
    rows.value = await stackpilotApi.vpsServers()
    if (selected.value) selected.value = rows.value.find((row) => row.id === selected.value?.id) || null
    if (selected.value) await loadOperations(selected.value)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function loadInventoryDiff() {
  inventoryLoading.value = true
  inventoryError.value = ''
  try {
    inventoryDiff.value = await stackpilotApi.vpsInventoryDiff()
  } catch (err) {
    inventoryDiff.value = null
    inventoryError.value = formatError(err)
  } finally {
    inventoryLoading.value = false
  }
}

async function syncInventory() {
  inventorySyncing.value = true
  error.value = ''
  status.value = ''
  try {
    const result = await stackpilotApi.syncVpsInventory()
    inventoryDiff.value = result.diff
    status.value = `清单已同步：新增 ${result.created} 台，更新 ${result.updated} 台，补齐 ${result.exported || 0} 台`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    inventorySyncing.value = false
  }
}

async function loadOperations(row: VpsServerRecord) {
  operationRows.value = await stackpilotApi.vpsOperations(row.id)
}

async function loadCredentialStatus(row: VpsServerRecord) {
  credentialLoading.value = true
  try {
    credentialStatus.value = await stackpilotApi.credentialStatus(row.id)
  } catch (err) {
    credentialStatus.value = null
    error.value = formatError(err)
  } finally {
    credentialLoading.value = false
  }
}

async function save() {
  if (!form.name.trim() || !form.host.trim()) return
  saving.value = true
  error.value = ''
  status.value = ''
  try {
    let saved: VpsServerRecord
    if (editing.value) {
      saved = await stackpilotApi.updateVpsServer(editing.value.id, payload())
      status.value = form.private_key.trim() ? `${form.name.trim()} 已保存，待确认主机指纹` : `${form.name.trim()} 已更新`
    } else {
      saved = await stackpilotApi.createVpsServer(payload())
      status.value = form.private_key.trim() ? `${form.name.trim()} 已添加，待确认主机指纹` : `${form.name.trim()} 已添加`
    }
    showForm.value = false
    resetForm()
    await load(false)
    await check(saved)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    saving.value = false
  }
}

async function check(row: VpsServerRecord) {
  checkingId.value = row.id
  error.value = ''
  status.value = ''
  try {
    const result = await stackpilotApi.checkVpsServer(row.id)
    status.value = String(result.check.summary || `${row.name} 检查完成`)
    if (selected.value?.id === row.id) selected.value = result.server
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    checkingId.value = null
  }
}

async function refreshAll() {
  refreshingAll.value = true
  error.value = ''
  status.value = ''
  try {
    const results = await Promise.allSettled(rows.value.map((row) => stackpilotApi.checkVpsServer(row.id)))
    const failed = results.filter((result) => result.status === 'rejected')
    await load(false)
    if (failed.length) {
      error.value = `${rows.value.length - failed.length} 台已刷新，${failed.length} 台刷新失败`
    } else {
      status.value = `已刷新 ${rows.value.length} 台服务器的状态和资源使用情况`
    }
  } finally {
    refreshingAll.value = false
  }
}

async function runOperation(operationType: string, confirm: boolean) {
  if (!selected.value) return
  busyOperation.value = operationType
  error.value = ''
  status.value = ''
  try {
    const result = await stackpilotApi.createVpsOperation(selected.value.id, { operation_type: operationType, confirm })
    selected.value = result.server
    const index = rows.value.findIndex((row) => row.id === result.server.id)
    if (index >= 0) rows.value.splice(index, 1, result.server)
    status.value = `${result.operation.title}：${result.operation.status === 'success' ? '已完成' : result.operation.status === 'waiting_confirmation' ? '等待确认' : '已记录'}`
    await loadOperations(result.server)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busyOperation.value = ''
  }
}

async function confirmDelete() {
  if (!deleting.value) return
  error.value = ''
  status.value = ''
  try {
    const name = deleting.value.name
    await stackpilotApi.deleteVpsServer(deleting.value.id)
    deleting.value = null
    if (selected.value?.name === name) selected.value = null
    status.value = `${name} 已删除`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

async function confirmSelectedHostKey() {
  const row = selected.value
  const fingerprint = credentialStatus.value?.host_key_fingerprint
  if (!row || !fingerprint) return
  credentialConfirming.value = true
  error.value = ''
  status.value = ''
  try {
    credentialStatus.value = await stackpilotApi.confirmHostKey(row.id, { fingerprint })
    await stackpilotApi.probeCapabilities(row.id)
    status.value = `${row.name} 主机指纹已确认`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    credentialConfirming.value = false
  }
}

watch(selected, (row) => {
  credentialStatus.value = null
  if (row) {
    loadOperations(row).catch((err) => {
      error.value = formatError(err)
    })
    loadCredentialStatus(row)
  } else {
    operationRows.value = []
  }
})

onMounted(() => {
  load()
  loadInventoryDiff()
})
</script>

<template>
  <section class="page vps-servers-page">
    <PageHeader title="服务器资产" description="管理 Linux 服务器、SSH 状态、资源水位和能力域。">
      <div class="vps-header-tools">
        <div class="vps-header-filter-group">
          <div class="input-with-icon vps-header-search">
            <Search :size="16" />
            <input v-model="search" class="input" placeholder="搜索名称 / IP / 标签" />
          </div>
          <select v-model="environment" class="select vps-header-select">
            <option value="all">全部环境</option>
            <option value="prod">prod</option>
            <option value="staging">staging</option>
            <option value="dev">dev</option>
          </select>
        </div>
        <div class="vps-header-action-group">
          <button class="btn" type="button" :disabled="loading || refreshingAll" @click="refreshAll">
            <RefreshCw :size="17" />
            {{ refreshingAll ? '刷新中' : '刷新' }}
          </button>
          <RouterLink class="btn" to="/vps/access">
            <KeyRound :size="17" />
            一键接入
          </RouterLink>
          <RouterLink class="btn" to="/vps/install">
            <WandSparkles :size="17" />
            网络服务维护
          </RouterLink>
          <button class="btn btn-primary" type="button" @click="openCreate">
            <CirclePlus :size="17" />
            添加服务器
          </button>
        </div>
      </div>
    </PageHeader>

    <div v-if="error && !selected" class="alert alert-danger">{{ error }}</div>
    <div v-if="status && !selected" class="alert">{{ status }}</div>
    <StateBlock v-if="loading && !rows.length" title="正在读取服务器" description="正在加载服务器、能力状态和最近检查结果。" />

    <section class="panel vps-control-summary" :class="`vps-control-summary-${controlSummary.tone}`">
      <div class="vps-control-head">
        <ShieldAlert :size="24" />
        <div>
          <strong>{{ controlSummary.title }}</strong>
          <p>{{ controlSummary.detail }}</p>
        </div>
      </div>
      <div class="vps-signal-strip">
        <div>
          <span>在线服务器</span>
          <strong>{{ metrics.online }} / {{ rows.length }}</strong>
          <small>SSH 端口可达</small>
        </div>
        <div>
          <span>服务健康</span>
          <strong>{{ metrics.healthy }} / {{ rows.length }}</strong>
          <small>Sing-Box 与 Nginx</small>
        </div>
        <div>
          <span>待处理风险</span>
          <strong>{{ metrics.alerts }}</strong>
          <small>证书、订阅或资源</small>
        </div>
        <div>
          <span>清单差异</span>
          <strong>{{ metrics.inventoryIssues }}</strong>
          <small>导入与字段漂移</small>
        </div>
      </div>
      <div v-if="riskQueue.length" class="risk-chip-row">
        <span v-for="item in riskQueue" :key="item" class="badge badge-muted">{{ item }}</span>
      </div>
    </section>

    <VpsInventorySyncPanel
      :diff="inventoryDiff"
      :loading="inventoryLoading"
      :syncing="inventorySyncing"
      :error="inventoryError"
      @refresh="loadInventoryDiff"
      @sync="syncInventory"
    />

    <section class="panel vps-table-panel">
      <div class="panel-header">
        <h2 class="panel-title">服务器列表</h2>
        <span class="muted">{{ filteredRows.length }} / {{ rows.length }} 台</span>
      </div>
      <div v-if="filteredRows.length" class="table-shell vps-table-shell">
        <table class="table table-compact table-fixed vps-table">
          <colgroup>
            <col class="vps-col-server" />
            <col class="vps-col-connection" />
            <col class="vps-col-services" />
            <col class="vps-col-resources" />
            <col class="vps-col-subscription" />
            <col class="vps-col-entry" />
            <col class="vps-col-time" />
            <col class="vps-col-actions" />
          </colgroup>
          <thead>
            <tr>
              <th>服务器</th>
              <th>连接</th>
              <th>服务</th>
              <th>资源</th>
              <th>公共订阅</th>
              <th>入口</th>
              <th>最后检查</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in filteredRows" :key="row.id" :class="{ 'vps-row-warning': isWarning(row), 'vps-row-selected': selected?.id === row.id }">
              <td>
                <button class="vps-server-cell" type="button" @click="selectRow(row)">
                  <span class="vps-radio" />
                  <span class="min-w-0">
                    <strong>{{ row.name }}</strong>
                    <span class="mono">{{ row.host }}</span>
                    <span>{{ row.region || row.provider || '未标注区域' }} | {{ row.environment }}</span>
                  </span>
                </button>
              </td>
              <td>
                <div class="vps-cell-stack">
                  <StatusBadge :status="row.ssh_status" :label="sshLabel(row)" />
                  <span class="vps-cell-secondary">{{ row.ssh_latency_ms == null ? '--' : `${row.ssh_latency_ms} ms` }}</span>
                </div>
              </td>
              <td>
                <div class="vps-service-stack">
                  <div>
                    <span>Sing-Box</span>
                    <StatusBadge :status="row.sing_box_status" :label="serviceLabel(row.sing_box_status)" />
                    <small>{{ row.sing_box_version || '--' }}</small>
                  </div>
                  <div>
                    <span>Nginx</span>
                    <StatusBadge :status="row.nginx_status" :label="serviceLabel(row.nginx_status)" />
                    <small>{{ row.nginx_version || '--' }}</small>
                  </div>
                </div>
              </td>
              <td>
                <div class="vps-resource-stack">
                  <div class="vps-load-line" :class="loadToneClass(row.load_15m)">
                    <span>负载 15m</span>
                    <strong class="mono">{{ row.load_15m || '--' }}</strong>
                  </div>
                  <ResourceBar label="内存" :value="row.memory_percent" />
                  <ResourceBar label="磁盘" :value="row.disk_percent" />
                </div>
              </td>
              <td>
                <div class="vps-cell-stack">
                  <strong class="vps-cell-primary">{{ subscriptionLabel(row) }}</strong>
                  <StatusBadge :status="subscriptionStatus(row)" :label="subscriptionStatusLabel(row)" />
                </div>
              </td>
              <td>
                <div class="vps-cell-stack">
                  <StatusBadge :status="row.certificate_status" :label="certificateLabel(row)" />
                  <span class="vps-cell-secondary">{{ row.certificate_days == null ? '证书未检查' : `证书 ${row.certificate_days} 天` }}</span>
                  <span class="vps-cell-secondary">{{ tunnelLabel(row) }}</span>
                </div>
              </td>
              <td class="vps-time-cell">{{ formatDate(row.last_checked_at) }}</td>
              <td>
                <div class="action-cell vps-row-actions">
                  <button class="btn btn-small" type="button" :disabled="refreshingAll || checkingId === row.id" @click="check(row)">
                    <RefreshCw :size="14" />
                    {{ checkingId === row.id ? '刷新中' : '刷新' }}
                  </button>
                  <button class="btn btn-small" type="button" @click="selectRow(row)">
                    <Eye :size="14" />
                    详情
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="filteredRows.length" class="vps-mobile-list">
        <article v-for="row in filteredRows" :key="`mobile-${row.id}`" class="vps-mobile-card" :class="{ 'vps-mobile-card-warning': isWarning(row) }">
          <div class="vps-mobile-card-head">
            <button class="vps-server-cell" type="button" @click="selectRow(row)">
              <span class="vps-radio" />
              <span class="min-w-0">
                <strong>{{ row.name }}</strong>
                <span class="mono">{{ row.host }}</span>
                <span>{{ row.region || row.provider || '未标注区域' }} | {{ row.environment }}</span>
              </span>
            </button>
            <StatusBadge :status="row.ssh_status" :label="sshLabel(row)" />
          </div>
          <div class="vps-mobile-status-grid">
            <div>
              <span>服务</span>
              <strong>{{ serviceLabel(row.sing_box_status) }} / {{ serviceLabel(row.nginx_status) }}</strong>
            </div>
            <div>
              <span>公共订阅</span>
              <strong>{{ subscriptionLabel(row) }} · {{ subscriptionStatusLabel(row) }}</strong>
            </div>
            <div>
              <span>证书</span>
              <strong>{{ certificateLabel(row) }}</strong>
            </div>
            <div>
              <span>最近检查</span>
              <strong>{{ formatDate(row.last_checked_at) }}</strong>
            </div>
          </div>
          <div class="vps-mobile-resource-grid">
            <ResourceBar label="内存" :value="row.memory_percent" />
            <ResourceBar label="磁盘" :value="row.disk_percent" />
          </div>
          <div class="vps-mobile-actions">
            <button class="btn btn-small" type="button" :disabled="refreshingAll || checkingId === row.id" @click="check(row)">
              <RefreshCw :size="14" />
              {{ checkingId === row.id ? '刷新中' : '刷新' }}
            </button>
            <button class="btn btn-small" type="button" @click="selectRow(row)">
              <Eye :size="14" />
              详情
            </button>
          </div>
        </article>
      </div>
      <StateBlock v-if="!loading && !filteredRows.length && !error" title="暂无服务器" description="添加服务器后，可以跟踪 SSH、资源、服务、文件和网络服务状态。">
        <button class="btn btn-primary" type="button" @click="openCreate">添加服务器</button>
      </StateBlock>
    </section>

    <Teleport to="body">
      <div v-if="showForm" class="modal-mask" @click.self="showForm = false">
        <section class="modal vps-form-modal" role="dialog" aria-modal="true" :aria-label="editing ? '编辑服务器' : '添加服务器'">
          <h2>{{ editing ? '编辑服务器' : '添加服务器' }}</h2>
          <p>填写免密 SSH 连接信息和入口地址，运行状态由自动检测更新。</p>
          <div class="form-grid">
            <div class="field">
              <label>名称</label>
              <input v-model="form.name" class="input" placeholder="东京 VPS" />
            </div>
            <div class="field">
              <label>IP / 主机名</label>
              <input v-model="form.host" class="input" placeholder="103.12.***.21" />
            </div>
            <div class="field">
              <label>SSH 用户</label>
              <input v-model="form.ssh_user" class="input" placeholder="root" />
            </div>
            <div class="field">
              <label>SSH 端口</label>
              <input v-model.number="form.port" class="input" type="number" min="1" max="65535" />
            </div>
            <div class="field">
              <label>认证方式</label>
              <select v-model="form.auth_type" class="select">
                <option value="ssh-key">免密 SSH</option>
              </select>
            </div>
            <div class="field">
              <label>环境</label>
              <select v-model="form.environment" class="select">
                <option value="prod">prod</option>
                <option value="staging">staging</option>
                <option value="dev">dev</option>
              </select>
            </div>
            <div class="field">
              <label>区域</label>
              <input v-model="form.region" class="input" placeholder="日本东京" />
            </div>
            <div class="field">
              <label>供应商</label>
              <input v-model="form.provider" class="input" placeholder="Vultr / Oracle / 自建" />
            </div>
            <div class="field">
              <label>订阅域名</label>
              <input v-model="form.subscription_domain" class="input" placeholder="sub.example.com" />
            </div>
            <div class="field vps-form-field-wide">
              <label>SSH 私钥</label>
              <textarea v-model="form.private_key" class="input" rows="6" placeholder="粘贴 OpenSSH 私钥，留空则不更新" autocomplete="off" />
            </div>
            <div class="field vps-form-field-wide">
              <label>主机指纹</label>
              <input v-model="form.host_key_fingerprint" class="input" placeholder="SHA256:..." autocomplete="off" />
              <small class="field-hint">留空时自动读取，保存后在详情中确认。</small>
            </div>
            <div class="field">
              <label>标签</label>
              <input v-model="form.tags" class="input" placeholder="jp, prod" />
            </div>
            <div class="field">
              <label>备注</label>
              <textarea v-model="form.notes" class="input" rows="3" placeholder="用途、线路、限制或维护说明" />
            </div>
          </div>
          <div class="modal-actions">
            <button class="btn" type="button" @click="showForm = false">取消</button>
            <button class="btn btn-primary" type="button" :disabled="saving || !form.name.trim() || !form.host.trim()" @click="save">
              {{ saving ? '保存中' : '保存' }}
            </button>
          </div>
        </section>
      </div>
    </Teleport>

    <DetailDrawer
      :open="Boolean(selected)"
      :title="selected?.name || '服务器详情'"
      :description="selected ? `${selected.host}:${selected.port} · ${selected.environment}` : ''"
      size="wide"
      @close="selected = null"
    >
      <template #meta>
        <div v-if="selected" class="toolbar">
          <StatusBadge :status="selected.status" :label="statusLabel(selected)" />
          <StatusBadge :status="selected.ssh_status" :label="sshLabel(selected)" />
          <StatusBadge :status="subscriptionStatus(selected)" :label="subscriptionStatus(selected) === 'available' ? '订阅正常' : subscriptionStatus(selected) === 'warning' ? '订阅有风险' : subscriptionStatus(selected) === 'failed' ? '订阅失败' : '订阅未检查'" />
        </div>
      </template>
      <div v-if="selected && error" class="alert alert-danger vps-drawer-alert">{{ error }}</div>
      <div v-if="selected && status" class="alert vps-drawer-alert">{{ status }}</div>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">连接与入口</h3>
        <div class="detail-grid pad-0">
          <div><span class="meta-label">SSH</span><strong>{{ selected.ssh_user }}@{{ selected.host }}:{{ selected.port }}</strong></div>
          <div><span class="meta-label">认证</span><strong>免密 SSH</strong></div>
          <div><span class="meta-label">公开入口</span><strong>{{ selected.public_endpoint || '--' }}</strong></div>
          <div><span class="meta-label">订阅域名</span><strong>{{ selected.subscription_domain || '--' }}</strong></div>
          <div><span class="meta-label">订阅链接</span><strong class="vps-subscription-url-value">{{ selected.subscription_url_masked || selected.subscription_url || '--' }}</strong></div>
          <div><span class="meta-label">预期节点地址</span><strong>{{ selected.expected_node_host || '--' }}</strong></div>
          <div><span class="meta-label">SNI</span><strong>{{ selected.sni || '--' }}</strong></div>
          <div><span class="meta-label">Rathole</span><strong>{{ selected.rathole_endpoint || '--' }}</strong></div>
          <div><span class="meta-label">隧道</span><strong>{{ selected.tunnel_mode || '--' }}</strong></div>
        </div>
      </div>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">SSH 凭据</h3>
        <StateBlock v-if="credentialLoading" title="正在读取凭据" description="正在同步 SSH 凭据和主机指纹状态。" />
        <template v-else>
          <div class="detail-grid pad-0">
            <div><span class="meta-label">凭据状态</span><strong>{{ credentialLabel(credentialStatus?.status) }}</strong></div>
            <div><span class="meta-label">主机指纹状态</span><strong>{{ hostKeyStatusLabel(credentialStatus?.host_key_status) }}</strong></div>
            <div><span class="meta-label">私钥指纹</span><strong class="mono">{{ credentialStatus?.fingerprint || '--' }}</strong></div>
            <div><span class="meta-label">主机指纹</span><strong class="mono">{{ credentialStatus?.host_key_fingerprint || '--' }}</strong></div>
          </div>
          <div class="vps-host-key-status-row">
            <StatusBadge :status="credentialBadgeStatus(credentialStatus?.status)" :label="credentialLabel(credentialStatus?.status)" />
            <StatusBadge :status="hostKeyBadgeStatus(credentialStatus?.host_key_status)" :label="hostKeyStatusLabel(credentialStatus?.host_key_status)" />
            <button v-if="hostKeyNeedsConfirmation()" class="btn btn-small" type="button" :disabled="credentialConfirming" @click="confirmSelectedHostKey">
              <Fingerprint :size="14" />
              {{ credentialConfirming ? '确认中' : '确认主机指纹' }}
            </button>
          </div>
        </template>
      </div>
      <div v-if="selected" class="drawer-section">
        <VpsSubscriptionHealth :server="selected" />
      </div>
      <div v-if="selected && detectedNodes(selected).length" class="drawer-section">
        <h3 class="drawer-section-title">当前节点</h3>
        <div class="vps-node-summary">
          <div>
            <span>协议组合</span>
            <strong>{{ detectedProtocolText(selected) || '--' }}</strong>
          </div>
          <div>
            <span>节点数</span>
            <strong>{{ detectedNodes(selected).length }}</strong>
          </div>
        </div>
        <div class="vps-node-grid">
          <article v-for="node in detectedNodes(selected)" :key="`${node.tag}-${node.port}`" class="vps-node-card">
            <div class="vps-node-card-head">
              <span class="vps-node-type" :class="`vps-node-type-${nodeTypeTone(node)}`">{{ nodeTypeLabel(node) }}</span>
              <StatusBadge v-if="node.warp" status="available" label="WARP" />
            </div>
            <strong>{{ nodeDisplayName(node) }}</strong>
            <div class="vps-node-meta">
              <div>
                <span>端口</span>
                <b>{{ nodePortLabel(node) }}</b>
              </div>
              <div>
                <span>SNI</span>
                <b>{{ nodeSniLabel(node) }}</b>
              </div>
            </div>
          </article>
        </div>
      </div>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">运行状态</h3>
        <div class="detail-grid pad-0">
          <div><span class="meta-label">Sing-Box</span><strong>{{ selected.sing_box_version || serviceLabel(selected.sing_box_status) }}</strong></div>
          <div><span class="meta-label">Nginx</span><strong>{{ selected.nginx_version || serviceLabel(selected.nginx_status) }}</strong></div>
          <div><span class="meta-label">证书</span><strong>{{ certificateLabel(selected) }}</strong></div>
          <div><span class="meta-label">最近检查</span><strong>{{ formatDate(selected.last_checked_at) }}</strong></div>
        </div>
      </div>
      <div v-if="selected" class="drawer-section">
        <VpsOperationPanel :server="selected" :operations="operationRows" :busy-operation="busyOperation" @run="runOperation" />
      </div>
      <div v-if="selected?.notes" class="drawer-section">
        <h3 class="drawer-section-title">备注</h3>
        <p class="muted">{{ selected.notes }}</p>
      </div>
      <template #footer>
        <button v-if="selected" class="btn" type="button" :disabled="refreshingAll || checkingId === selected.id" @click="check(selected)">
          <RefreshCw :size="16" />
          {{ checkingId === selected.id ? '刷新中' : '刷新' }}
        </button>
        <RouterLink v-if="selected" class="btn btn-primary" :to="`/vps/install?server_id=${selected.id}`">
          <WandSparkles :size="16" />
          准备变更
        </RouterLink>
        <button v-if="selected" class="btn" type="button" @click="openEdit(selected)">
          <Pencil :size="16" />
          编辑
        </button>
        <button v-if="selected" class="btn btn-ghost-danger" type="button" @click="deleting = selected">
          <Trash2 :size="16" />
          删除
        </button>
      </template>
    </DetailDrawer>

    <ActionConfirmDialog
      :open="Boolean(deleting)"
      title="删除服务器"
      :message="deleting ? `目标服务器：${deleting.name}` : ''"
      confirm-label="删除"
      danger
      @close="deleting = null"
      @confirm="confirmDelete"
    />
  </section>
</template>
