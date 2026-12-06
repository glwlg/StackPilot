<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ArrowRight, CirclePlus, Eye, KeyRound, Pencil, RefreshCw, Search, Terminal, Trash2, TriangleAlert, WandSparkles } from 'lucide-vue-next'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import DetailDrawer from '@/components/shared/DetailDrawer.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import VpsOperationPanel from '@/components/vps/VpsOperationPanel.vue'
import VpsSubscriptionHealth from '@/components/vps/VpsSubscriptionHealth.vue'
import VpsHostKeyPanel from '@/components/vps/VpsHostKeyPanel.vue'
import { nodeLabel, protocolLabel } from '@/components/vps/protocolLabels'
import { useRouteQueryState } from '@/composables/useRouteQueryState'
import { formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { VpsInventoryDiff, VpsOperationRecord, VpsServerRecord } from '@/types'

const rows = ref<VpsServerRecord[]>([])
const inspected = ref<VpsServerRecord | null>(null)
const selected = ref<VpsServerRecord | null>(null)
const onlyWarn = ref(false)
const editing = ref<VpsServerRecord | null>(null)
const deleting = ref<VpsServerRecord | null>(null)
const showForm = ref(false)
const loading = ref(false)
const refreshingAll = ref(false)
const checkingId = ref<number | null>(null)
const saving = ref(false)
const busyOperation = ref('')
const error = ref('')
const status = ref('')
const search = ref('')
const environment = ref('all')
const operationRows = ref<VpsOperationRecord[]>([])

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
    if (onlyWarn.value && !isWarning(row)) return false
    if (!q) return true
    return [row.name, row.host, row.region, row.provider, row.subscription_domain, row.public_endpoint, row.tags.join(' ')]
      .filter(Boolean)
      .some((value) => String(value).toLowerCase().includes(q))
  })
})

const envCounts = computed(() => ({
  all: rows.value.length,
  prod: rows.value.filter((r) => r.environment === 'prod').length,
  staging: rows.value.filter((r) => r.environment === 'staging').length,
  dev: rows.value.filter((r) => r.environment === 'dev').length,
  warn: rows.value.filter((r) => isWarning(r)).length,
}))

const activeInspector = computed(() => {
  if (inspected.value) {
    const fresh = rows.value.find((r) => r.id === inspected.value?.id)
    if (fresh) return fresh
  }
  return filteredRows.value.find((r) => isWarning(r)) || filteredRows.value[0] || null
})

const metrics = computed(() => {
  const online = rows.value.filter((row) => row.status === 'online' || row.ssh_status === 'available').length
  const healthy = rows.value.filter((row) => row.sing_box_status === 'running' && row.nginx_status === 'running').length
  const alerts = rows.value.filter((row) => isWarning(row)).length
  return { online, healthy, alerts }
})

const riskQueue = computed(() => {
  const items: string[] = []
  for (const row of rows.value) {
    const subscription = publicSubscription(row)
    if (row.ssh_status === 'unavailable' || row.status === 'offline') items.push(`${row.name} SSH 连接失败`)
    if (subscription?.status === 'failed') items.push(`${row.name} 公共订阅不可用`)
    if (subscription?.status === 'warning') items.push(`${row.name} ${String(subscription.error || '公共订阅检查告警')}`)
    if (row.certificate_status === 'failed') items.push(`${row.name} 证书已过期`)
    if (row.subscription_status === 'warning' && !publicSubscription(row)) items.push(`${row.name} 订阅状态异常`)
  }
  return items.slice(0, 5)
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
    active: '运行中',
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

function versionLabel(version?: string | null) {
  const raw = String(version || '').trim()
  if (!raw) return '未安装'
  // Sanitize raw shell probe errors like "sh: 35: nginx: not found"
  if (/not found|command not found|no such file|sh:\s*\d+/i.test(raw)) return '未安装'
  return raw.replace(/^sing-box version\s+/i, '').replace(/^nginx\//i, '') || '--'
}

function formatLatency(ms?: number | null) {
  if (ms == null) return '--'
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)} s`
  return `${Math.round(ms)} ms`
}

function inspectRow(row: VpsServerRecord) {
  inspected.value = row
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
  return Array.isArray(protocols) && protocols.length ? protocols.map(protocolLabel).join(' / ') : ''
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
  return nodeLabel(node.tag || node.type || '节点')
}

function nodeTypeLabel(node: Record<string, any>) {
  return protocolLabel(node.tag === 'vless-reality-king' ? node.tag : node.type || '未知协议')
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

async function loadOperations(row: VpsServerRecord) {
  operationRows.value = await stackpilotApi.vpsOperations(row.id)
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
    status.value = `${result.operation.title}：${result.operation.status === 'success' ? '已完成' : result.operation.status === 'warning' ? '已完成，请查看状态' : result.operation.status === 'failed' ? '失败，请查看任务步骤' : result.operation.status === 'waiting_confirmation' ? '等待确认' : '已记录'}`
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

watch(selected, (row) => {
  if (row) {
    loadOperations(row).catch((err) => {
      error.value = formatError(err)
    })
  } else {
    operationRows.value = []
  }
})

onMounted(() => {
  load()
})
</script>

<template>
  <section class="page vps-servers-page">
    <header class="sp-page-head">
      <div class="sp-page-head-l">
        <h1>服务器资产</h1>
        <span class="sp-meta-inline mono">
          {{ rows.length }} 台节点 · {{ metrics.online }} 在线 · {{ metrics.alerts }} 项需关注
        </span>
      </div>
      <div class="sp-page-head-r">
        <button class="btn btn-small" type="button" :disabled="loading || refreshingAll" @click="refreshAll">
          <RefreshCw :size="14" :class="{ 'is-spinning': refreshingAll }" aria-hidden="true" />
          {{ refreshingAll ? '巡检中' : '全部巡检' }}
        </button>
        <RouterLink class="btn btn-small" to="/vps/access">
          <KeyRound :size="14" aria-hidden="true" />
          一键接入
        </RouterLink>
        <RouterLink class="btn btn-small" to="/vps/install">
          <WandSparkles :size="14" aria-hidden="true" />
          网络服务维护
        </RouterLink>
        <button class="btn btn-primary btn-small" type="button" @click="openCreate">
          <CirclePlus :size="14" aria-hidden="true" />
          添加服务器
        </button>
      </div>
    </header>

    <div v-if="error && !selected" class="alert alert-danger">{{ error }}</div>
    <div v-if="status && !selected" class="alert">{{ status }}</div>
    <StateBlock v-if="loading && !rows.length" title="正在读取服务器" description="正在加载服务器、能力状态和最近检查结果。" />

    <!-- Crisp Single-Line Alert Callout (zero duplicated warning text) -->
    <div v-if="riskQueue.length" class="sp-alert-bar">
      <div class="sp-alert-bar-l">
        <TriangleAlert :size="14" class="sp-alert-ico" aria-hidden="true" />
        <strong>{{ riskQueue.length }} 项待处理</strong>
        <span>{{ riskQueue.join(' · ') }}</span>
      </div>
      <button
        class="sp-alert-act"
        type="button"
        @click="onlyWarn = !onlyWarn"
      >
        {{ onlyWarn ? '显示全部' : '聚焦异常' }}
        <ArrowRight :size="13" aria-hidden="true" />
      </button>
    </div>

    <!-- Single-Row Filter Strip -->
    <div v-if="rows.length" class="sp-filter-strip">
      <div class="segmented" role="tablist" aria-label="环境筛选">
        <button type="button" :class="{ active: environment === 'all' && !onlyWarn }" @click="environment = 'all'; onlyWarn = false">全部 {{ envCounts.all }}</button>
        <button v-if="envCounts.prod" type="button" :class="{ active: environment === 'prod' && !onlyWarn }" @click="environment = 'prod'; onlyWarn = false">prod {{ envCounts.prod }}</button>
        <button v-if="envCounts.staging" type="button" :class="{ active: environment === 'staging' && !onlyWarn }" @click="environment = 'staging'; onlyWarn = false">staging {{ envCounts.staging }}</button>
        <button v-if="envCounts.dev" type="button" :class="{ active: environment === 'dev' && !onlyWarn }" @click="environment = 'dev'; onlyWarn = false">dev {{ envCounts.dev }}</button>
        <button v-if="envCounts.warn" type="button" class="is-err-tab" :class="{ active: onlyWarn }" @click="onlyWarn = !onlyWarn">异常 {{ envCounts.warn }}</button>
      </div>
      <div class="search-input-wrap">
        <Search :size="14" class="search-input-icon" aria-hidden="true" />
        <input v-model="search" class="input search-input-field" placeholder="按名称、IP 或区域筛选…" aria-label="搜索服务器" />
      </div>
    </div>

    <!-- Linear / OrbStack Precision Split: Fleet Table + Live Contextual Inspector -->
    <div v-if="rows.length" class="sp-fleet-split">
      <section class="sp-surface vps-fleet-surface">
        <div v-if="filteredRows.length" class="sp-table-head sp-vps-cols">
          <span>节点</span>
          <span>延迟</span>
          <span>服务状态</span>
          <span>内存 / 磁盘</span>
          <span>订阅</span>
          <span class="ta-r">证书</span>
        </div>

        <div v-if="filteredRows.length" class="sp-rows">
          <div
            v-for="row in filteredRows"
            :key="row.id"
            class="sp-row sp-vps-cols is-clickable"
            :class="{ 'is-selected': activeInspector?.id === row.id }"
            @click="inspectRow(row)"
          >
            <div class="sp-vps-id">
              <i class="sp-dot" :class="isWarning(row) ? 'is-err' : 'is-ok'" />
              <div class="min-w-0">
                <strong class="text-ellipsis">{{ row.name }}</strong>
                <span class="mono text-ellipsis">{{ row.host }} · {{ row.region || row.provider || row.environment }}</span>
              </div>
            </div>

            <div class="mono" :class="(row.ssh_latency_ms || 0) >= 5000 ? 'c-warn' : 'muted'">
              {{ formatLatency(row.ssh_latency_ms) }}
            </div>

            <div class="sp-vps-svcs">
              <span class="sp-svc-pill" :class="{ 'is-ok': row.sing_box_status === 'running' }" :title="row.sing_box_version || ''">
                SB {{ versionLabel(row.sing_box_version) }}
              </span>
              <span class="sp-svc-pill" :class="{ 'is-ok': row.nginx_status === 'running' }" :title="row.nginx_version || ''">
                NGX {{ versionLabel(row.nginx_version) }}
              </span>
            </div>

            <div class="sp-vps-bars">
              <div class="sp-vps-bar-row">
                <span class="mono">M {{ row.memory_percent != null ? `${Math.round(row.memory_percent)}%` : '--' }}</span>
                <div class="sp-mini-bar" :class="{ 'is-warn': (row.memory_percent || 0) >= 80 }">
                  <i :style="{ width: `${Math.min(100, Math.max(4, Number(row.memory_percent || 0)))}%` }" />
                </div>
              </div>
              <div class="sp-vps-bar-row">
                <span class="mono">D {{ row.disk_percent != null ? `${Math.round(row.disk_percent)}%` : '--' }}</span>
                <div class="sp-mini-bar" :class="{ 'is-warn': (row.disk_percent || 0) >= 80 }">
                  <i :style="{ width: `${Math.min(100, Math.max(4, Number(row.disk_percent || 0)))}%` }" />
                </div>
              </div>
            </div>

            <div>
              <span
                class="sp-sub-state"
                :class="{
                  'is-err': subscriptionStatus(row) === 'failed' || subscriptionStatus(row) === 'warning',
                  'is-ok': subscriptionStatus(row) === 'available',
                }"
              >
                {{ subscriptionLabel(row) === '--' ? subscriptionStatusLabel(row) : subscriptionLabel(row) }}
              </span>
            </div>

            <div class="ta-r mono muted">
              {{ row.certificate_days != null ? `${row.certificate_days}d` : '—' }}
            </div>
          </div>
        </div>

        <StateBlock v-else-if="!loading && !error" title="无匹配节点" description="调整筛选条件或添加新服务器。">
          <button class="btn btn-primary btn-small" type="button" @click="openCreate">添加服务器</button>
        </StateBlock>

        <div class="sp-surface-foot">
          <span class="muted mono">{{ filteredRows.length }} / {{ rows.length }} 台节点 · 点击行在右侧实时检视</span>
          <button v-if="activeInspector" class="sp-link-quiet" type="button" @click="selectRow(activeInspector)">
            打开完整详情抽屉
            <ArrowRight :size="13" aria-hidden="true" />
          </button>
        </div>
      </section>

      <!-- Live Contextual Node Inspector Panel -->
      <aside v-if="activeInspector" class="sp-surface sp-inspector">
        <div class="sp-inspector-head">
          <div class="min-w-0">
            <div class="sp-inspector-title-row">
              <i class="sp-dot" :class="isWarning(activeInspector) ? 'is-err' : 'is-ok'" />
              <h2 class="text-ellipsis">{{ activeInspector.name }}</h2>
              <span class="sp-tag-muted">{{ activeInspector.region || activeInspector.environment }}</span>
            </div>
            <div class="sp-inspector-ip mono">{{ activeInspector.host }}:{{ activeInspector.port }} · {{ activeInspector.ssh_user }}</div>
          </div>
          <RouterLink class="sp-micro-btn" :to="`/system/terminal?target=server:${activeInspector.id}`">
            <Terminal :size="13" aria-hidden="true" />
            SSH
          </RouterLink>
        </div>

        <div v-if="isWarning(activeInspector)" class="sp-inspector-sec">
          <div class="sp-inspector-label">实时诊断</div>
          <div class="sp-diag-box is-err">
            <strong>{{ subscriptionStatus(activeInspector) === 'failed' ? '公共订阅探测失败' : '节点存在需处理项' }}</strong>
            <p>
              SSH 延迟 {{ formatLatency(activeInspector.ssh_latency_ms) }}，内存水位 {{ activeInspector.memory_percent ?? '--' }}%，
              Sing-Box {{ serviceLabel(activeInspector.sing_box_status) }} · Nginx {{ serviceLabel(activeInspector.nginx_status) }}。
            </p>
          </div>
        </div>

        <div class="sp-inspector-sec">
          <div class="sp-inspector-label">资源水位</div>
          <div class="sp-kv-grid">
            <div class="sp-kv">
              <span>15m 负载</span>
              <strong class="mono">{{ activeInspector.load_15m || '--' }}</strong>
            </div>
            <div class="sp-kv">
              <span>内存占用</span>
              <strong class="mono" :class="(activeInspector.memory_percent || 0) >= 80 ? 'c-warn' : ''">{{ activeInspector.memory_percent != null ? `${activeInspector.memory_percent}%` : '--' }}</strong>
            </div>
            <div class="sp-kv">
              <span>磁盘占用</span>
              <strong class="mono">{{ activeInspector.disk_percent != null ? `${activeInspector.disk_percent}%` : '--' }}</strong>
            </div>
            <div class="sp-kv">
              <span>TLS 证书</span>
              <strong class="mono" :class="activeInspector.certificate_status === 'available' ? 'c-ok' : ''">{{ activeInspector.certificate_days != null ? `剩余 ${activeInspector.certificate_days} 天` : certificateLabel(activeInspector) }}</strong>
            </div>
          </div>
        </div>

        <div class="sp-inspector-sec">
          <div class="sp-inspector-label">组件与连接</div>
          <div class="sp-kv-rows">
            <div class="sp-kv-line"><span>Sing-Box</span><strong class="mono">{{ versionLabel(activeInspector.sing_box_version) }} · {{ serviceLabel(activeInspector.sing_box_status) }}</strong></div>
            <div class="sp-kv-line"><span>Nginx</span><strong class="mono">{{ versionLabel(activeInspector.nginx_version) }} · {{ serviceLabel(activeInspector.nginx_status) }}</strong></div>
            <div class="sp-kv-line"><span>公共订阅</span><strong class="mono">{{ subscriptionLabel(activeInspector) }} · {{ subscriptionStatusLabel(activeInspector) }}</strong></div>
            <div class="sp-kv-line"><span>最近检查</span><strong class="mono">{{ formatDate(activeInspector.last_checked_at) }}</strong></div>
          </div>
        </div>

        <div class="sp-inspector-foot">
          <button
            class="btn btn-primary btn-small"
            style="flex: 1; justify-content: center"
            type="button"
            :disabled="refreshingAll || checkingId === activeInspector.id"
            @click="check(activeInspector)"
          >
            <RefreshCw :size="13" :class="{ 'is-spinning': checkingId === activeInspector.id }" aria-hidden="true" />
            {{ checkingId === activeInspector.id ? '探测中' : '重新探测' }}
          </button>
          <button class="btn btn-small" type="button" @click="selectRow(activeInspector)">
            <Eye :size="13" aria-hidden="true" />
            完整详情
          </button>
          <RouterLink class="btn btn-small" :to="`/vps/install?server_id=${activeInspector.id}`">维护</RouterLink>
        </div>
      </aside>
    </div>

    <StateBlock v-else-if="!loading && !error" title="暂无服务器" description="添加服务器后，可以跟踪 SSH、资源、服务、文件和网络服务状态。">
      <button class="btn btn-primary" type="button" @click="openCreate">添加服务器</button>
    </StateBlock>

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
        </div>
      </div>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">SSH 凭据</h3>
        <VpsHostKeyPanel :server="selected" @confirmed="status = `${selected.name} 主机指纹已确认，请重新执行检测或维护任务。`" />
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
