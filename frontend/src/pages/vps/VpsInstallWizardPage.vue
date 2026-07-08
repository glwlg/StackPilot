<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { AlertTriangle, CheckCircle2, FolderOpen, Play, RefreshCw, Search, Server, ShieldCheck } from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import VpsOperationPanel from '@/components/vps/VpsOperationPanel.vue'
import VpsSubscriptionHealth from '@/components/vps/VpsSubscriptionHealth.vue'
import { useRouteQueryState } from '@/composables/useRouteQueryState'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { VpsInstallPlan, VpsOperationRecord, VpsServerRecord } from '@/types'

const route = useRoute()
const router = useRouter()
const rows = ref<VpsServerRecord[]>([])
const selectedId = ref<number | null>(null)
const loading = ref(false)
const saving = ref(false)
const checking = ref(false)
const busyOperation = ref('')
const riskConfirmed = ref(false)
const error = ref('')
const status = ref('')
const search = ref('')
const plan = ref<VpsInstallPlan | null>(null)
const currentOperation = ref<VpsOperationRecord | null>(null)
const operations = ref<VpsOperationRecord[]>([])
const protocolOptions = ['VLESS', 'Hysteria2', 'Shadowsocks 2022', 'Shadowsocks', 'TUIC', 'AnyTLS', 'VMess', 'Trojan']

useRouteQueryState('q', search, { defaultValue: '' })

const config = reactive({
  node_name: '',
  region_label: '',
  sni: '',
  protocols: ['VLESS'],
  warp_enabled: true,
  web_entry: 'built-in',
  subscription_domain: '',
  subscription_scheme: '',
  expected_node_host: '',
  template: 'balanced',
})

const selected = computed(() => rows.value.find((row) => row.id === selectedId.value) || null)
const selectedDetected = computed(() => {
  const detected = selected.value?.install_config?.detected
  return detected && typeof detected === 'object' ? detected as Record<string, any> : {}
})
const selectedNodes = computed(() => {
  const nodes = selectedDetected.value.nodes
  return Array.isArray(nodes) ? nodes as Array<Record<string, any>> : []
})
const filteredRows = computed(() => {
  const q = search.value.trim().toLowerCase()
  if (!q) return rows.value
  return rows.value.filter((row) => [row.name, row.host, row.region, row.provider, row.tags.join(' ')]
    .filter(Boolean)
    .some((value) => String(value).toLowerCase().includes(q)))
})

const configured = computed(() => {
  const values = [
    config.node_name,
    config.region_label,
    config.sni,
    config.protocols.length,
    config.warp_enabled,
    config.web_entry,
    config.subscription_domain,
  ]
  return values.filter((value) => value !== '' && value !== false && value != null).length
})

const riskLevel = computed(() => plan.value?.risk_level || (selected.value?.ssh_status === 'available' ? 'medium' : 'high'))
const riskLabel = computed(() => {
  if (riskLevel.value === 'high') return '高风险'
  if (riskLevel.value === 'medium') return '中等风险'
  return '低风险'
})
const riskNote = computed(() => {
  if (currentOperation.value?.status === 'planned') return '任务已创建，等待执行窗口'
  if (currentOperation.value?.status === 'waiting_confirmation') return '任务等待风险确认'
  if (plan.value) {
    return plan.value.risk_items.length ? `检测到 ${plan.value.risk_items.length} 项需确认` : '未发现阻断项'
  }
  if (selected.value?.ssh_status !== 'available') return 'SSH 端口待验证'
  return '安装会改动远端服务'
})

const connectionStateLabel = computed(() => {
  if (selected.value?.ssh_status === 'available') return 'SSH 可达'
  if (selected.value?.ssh_status === 'unavailable') return '连接失败'
  return '未验证'
})

const connectionStateDetail = computed(() => {
  if (!selected.value) return '选择服务器后检测'
  return selected.value.ssh_latency_ms == null ? '等待检测结果' : `${selected.value.ssh_latency_ms} ms`
})

const targetSummary = computed(() => {
  if (!selected.value) return '选择一台 VPS 后继续配置方案'
  return `${selected.value.host} · ${selected.value.region || selected.value.environment}`
})

const wizardSteps = computed(() => [
  { index: 1, title: '选择服务器', status: selected.value ? 'done' : 'pending' },
  { index: 2, title: '自动检测', status: selected.value?.ssh_status === 'available' ? 'done' : 'pending' },
  { index: 3, title: '确认风险', status: riskConfirmed.value ? 'done' : 'active' },
  { index: 4, title: '创建任务', status: currentOperation.value ? 'done' : 'pending' },
  { index: 5, title: '查看结果', status: currentOperation.value ? 'active' : 'pending' },
])

const displaySteps = computed(() => {
  if (currentOperation.value?.steps?.length) {
    return currentOperation.value.steps.map((step, index) => ({
      key: `${index}-${step.label}`,
      label: step.label,
      detail: step.detail || '',
      status: step.status,
      confidence: null as number | null,
    }))
  }
  return (plan.value?.steps || []).map((step, index) => ({
    key: `${index}-${step.name}`,
    label: step.name,
    detail: step.detail,
    status: step.status,
    confidence: step.confidence,
  }))
})

function applyServerConfig(row: VpsServerRecord | null) {
  if (!row) return
  const saved = row.install_config || {}
  const detected = saved.detected && typeof saved.detected === 'object' ? saved.detected as Record<string, any> : {}
  const detectedProtocols = Array.isArray(detected.protocols) && detected.protocols.length ? detected.protocols.map(String) : null
  config.node_name = String(saved.node_name || row.name.replace(/\s+/g, '-'))
  config.region_label = String(saved.region_label || row.region || '')
  config.sni = String(row.sni || detected.sni || saved.sni || '')
  config.protocols = detectedProtocols || (Array.isArray(saved.protocols) && saved.protocols.length ? saved.protocols.map(String) : ['VLESS'])
  config.warp_enabled = typeof saved.warp_enabled === 'boolean' ? saved.warp_enabled : true
  config.web_entry = String(saved.web_entry || 'built-in')
  config.subscription_domain = String(row.subscription_domain || detected.subscription_domain || saved.subscription_domain || '')
  config.subscription_scheme = String(row.subscription_scheme || detected.subscription_scheme || saved.subscription_scheme || '')
  config.expected_node_host = String(row.expected_node_host || detected.expected_node_host || saved.expected_node_host || row.host || '')
  config.template = String(saved.template || 'balanced')
}

function selectServer(row: VpsServerRecord) {
  selectedId.value = row.id
  plan.value = null
  currentOperation.value = null
  riskConfirmed.value = false
  applyServerConfig(row)
  router.replace({ path: '/vps/install', query: { ...route.query, server_id: row.id } })
}

function toggleProtocol(protocol: string) {
  if (config.protocols.includes(protocol)) {
    if (config.protocols.length > 1) config.protocols = config.protocols.filter((item) => item !== protocol)
    return
  }
  config.protocols = [...config.protocols, protocol]
}

async function load() {
  loading.value = true
  error.value = ''
  status.value = ''
  try {
    rows.value = await stackpilotApi.vpsServers()
    const queryId = Number(route.query.server_id)
    const target = rows.value.find((row) => row.id === queryId) || rows.value[0] || null
    selectedId.value = target?.id || null
    applyServerConfig(target)
    if (target) await loadOperations(target)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function loadOperations(row: VpsServerRecord) {
  operations.value = await stackpilotApi.vpsOperations(row.id)
  currentOperation.value = operations.value[0] || null
}

async function checkSelected() {
  if (!selected.value) return
  checking.value = true
  error.value = ''
  status.value = ''
  try {
    const result = await stackpilotApi.checkVpsServer(selected.value.id)
    status.value = String(result.check.summary || '检查完成')
    const index = rows.value.findIndex((row) => row.id === result.server.id)
    if (index >= 0) rows.value.splice(index, 1, result.server)
    selectedId.value = result.server.id
    applyServerConfig(result.server)
    await loadOperations(result.server)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    checking.value = false
  }
}

async function prepareInstallTask() {
  if (!selected.value) return
  saving.value = true
  error.value = ''
  status.value = ''
  try {
    const payload = { ...config }
    plan.value = await stackpilotApi.createVpsInstallPlan({ server_id: selected.value.id, config: payload })
    const operationResult = await stackpilotApi.createVpsOperation(selected.value.id, {
      operation_type: 'install',
      confirm: riskConfirmed.value,
      config: payload,
    })
    currentOperation.value = operationResult.operation
    operations.value = [operationResult.operation, ...operations.value.filter((item) => item.id !== operationResult.operation.id)]
    const index = rows.value.findIndex((row) => row.id === operationResult.server.id)
    if (index >= 0) rows.value.splice(index, 1, operationResult.server)
    status.value = operationResult.operation.status === 'planned' ? '安装任务已创建' : '安装任务等待确认'
  } catch (err) {
    error.value = formatError(err)
  } finally {
    saving.value = false
  }
}

async function runMaintenance(operationType: string, confirm: boolean) {
  if (!selected.value) return
  busyOperation.value = operationType
  error.value = ''
  status.value = ''
  try {
    const result = await stackpilotApi.createVpsOperation(selected.value.id, { operation_type: operationType, confirm })
    currentOperation.value = result.operation
    operations.value = [result.operation, ...operations.value.filter((item) => item.id !== result.operation.id)]
    const index = rows.value.findIndex((row) => row.id === result.server.id)
    if (index >= 0) rows.value.splice(index, 1, result.server)
    status.value = `${result.operation.title}：${result.operation.status === 'success' ? '已完成' : result.operation.status === 'waiting_confirmation' ? '等待确认' : '已记录'}`
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busyOperation.value = ''
  }
}

watch(selected, (row) => {
  if (row) applyServerConfig(row)
})

onMounted(load)
</script>

<template>
  <section class="page install-wizard-page">
    <PageHeader title="网络服务维护" description="为目标服务器准备 Sing-Box-Plus 维护、验证、备份和安装任务。">
      <div class="vps-header-tools">
        <div class="vps-header-filter-group">
          <div class="input-with-icon vps-header-search">
            <Search :size="16" />
            <input v-model="search" class="input" placeholder="选择目标服务器" />
          </div>
        </div>
        <div class="vps-header-action-group">
          <button class="btn" type="button" :disabled="loading" @click="load">
            <RefreshCw :size="17" />
            刷新
          </button>
          <button class="btn" type="button" :disabled="!selected || checking" @click="checkSelected">
            <ShieldCheck :size="17" />
            {{ checking ? '检测中' : '自动检测' }}
          </button>
        </div>
      </div>
    </PageHeader>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <StateBlock v-if="loading && !rows.length" title="正在读取服务器" description="正在加载可维护服务器和最近检查结果。" />

    <section class="panel wizard-command-bar" :class="{ 'wizard-command-warning': riskLevel !== 'low' }">
      <div class="wizard-command-target">
        <div class="server-visual"><Server :size="28" /></div>
        <div class="min-w-0">
          <span>目标服务器</span>
          <strong>{{ selected?.name || '未选择' }}</strong>
          <p>{{ targetSummary }}</p>
        </div>
      </div>
      <div class="wizard-command-status">
        <div>
          <span>连接状态</span>
          <strong>{{ connectionStateLabel }}</strong>
          <small>{{ connectionStateDetail }}</small>
        </div>
        <div>
          <span>配置项</span>
          <strong>{{ plan?.configured ?? configured }} / 7</strong>
          <small>当前配置完整度</small>
        </div>
        <div>
          <span>风险等级</span>
          <strong>{{ riskLabel }}</strong>
          <small>{{ riskNote }}</small>
        </div>
      </div>
      <div class="wizard-command-actions">
        <label class="wizard-risk-toggle">
          <input v-model="riskConfirmed" type="checkbox" />
          <span>已确认远端变更风险</span>
        </label>
        <button class="btn btn-primary" type="button" :disabled="!selected || saving || !riskConfirmed" @click="prepareInstallTask">
          <Play :size="16" />
          {{ saving ? '创建中' : '创建安装任务' }}
        </button>
      </div>
    </section>

    <div class="wizard-layout">
      <aside class="panel wizard-stepper">
        <div v-for="step in wizardSteps" :key="step.index" class="wizard-step" :class="`wizard-step-${step.status}`">
          <span>{{ step.index }}</span>
          <div>
            <strong>{{ step.title }}</strong>
            <small>{{ step.status === 'done' ? '已完成' : step.status === 'active' ? '当前步骤' : '待处理' }}</small>
          </div>
        </div>
      </aside>

      <section class="panel wizard-config-panel">
        <div class="panel-header">
          <h2 class="panel-title">Sing-Box-Plus 配置</h2>
          <select class="select" style="max-width: 180px" v-model="config.template">
            <option value="balanced">推荐组合</option>
            <option value="compatibility">兼容优先</option>
            <option value="performance">性能优先</option>
          </select>
        </div>
        <div class="wizard-server-picker">
          <button
            v-for="row in filteredRows"
            :key="row.id"
            class="server-pick-card"
            :class="{ 'server-pick-card-active': selected?.id === row.id }"
            type="button"
            @click="selectServer(row)"
          >
            <span class="server-pick-icon"><Server :size="18" /></span>
            <span class="min-w-0">
              <strong>{{ row.name }}</strong>
              <small>{{ row.host }} · {{ row.environment }}</small>
            </span>
            <StatusBadge :status="row.ssh_status" :label="row.ssh_status === 'available' ? '可达' : row.ssh_status === 'unavailable' ? '失败' : '未查'" />
          </button>
        </div>

        <div v-if="selectedNodes.length" class="alert">
          <CheckCircle2 :size="17" />
          <span>已检测到 {{ selectedNodes.length }} 个节点：{{ selectedNodes.map((node) => `${node.type}-${node.tag}`).join('、') }}</span>
        </div>

        <div class="wizard-form">
          <div class="field">
            <label>节点名称</label>
            <input v-model="config.node_name" class="input" maxlength="32" placeholder="Tokyo-01" />
          </div>
          <div class="field">
            <label>区域标签</label>
            <input v-model="config.region_label" class="input" placeholder="JP · 日本东京" />
          </div>
          <div class="field">
            <label>SNI</label>
            <input v-model="config.sni" class="input" placeholder="www.bing.com" />
          </div>
          <div class="field">
            <label>订阅域名</label>
            <input v-model="config.subscription_domain" class="input" placeholder="sub.example.com" />
          </div>
          <div class="field">
            <label>订阅协议</label>
            <select v-model="config.subscription_scheme" class="select">
              <option value="">按远端配置</option>
              <option value="http">http</option>
              <option value="https">https</option>
            </select>
          </div>
          <div class="field">
            <label>预期节点地址</label>
            <input v-model="config.expected_node_host" class="input" placeholder="VPS IP 或节点域名" />
          </div>
          <div class="field wizard-field-wide">
            <label>协议组合</label>
            <div class="segmented segmented-protocols">
              <button v-for="protocol in protocolOptions" :key="protocol" type="button" :class="{ active: config.protocols.includes(protocol) }" @click="toggleProtocol(protocol)">
                {{ protocol }}
              </button>
            </div>
          </div>
          <div class="field">
            <label>WARP</label>
            <button class="switch-button" type="button" :class="{ active: config.warp_enabled }" @click="config.warp_enabled = !config.warp_enabled">
              <span />
              {{ config.warp_enabled ? '启用' : '停用' }}
            </button>
          </div>
          <div class="field wizard-field-wide">
            <label>Web 入口</label>
            <div class="segmented segmented-entry">
              <button type="button" :class="{ active: config.web_entry === 'disabled' }" @click="config.web_entry = 'disabled'">不使用</button>
              <button type="button" :class="{ active: config.web_entry === 'built-in' }" @click="config.web_entry = 'built-in'">内置面板</button>
              <button type="button" :class="{ active: config.web_entry === 'custom' }" @click="config.web_entry = 'custom'">自定义面板</button>
            </div>
          </div>
        </div>
      </section>
    </div>

    <section class="panel plan-panel">
      <div class="panel-header">
        <h2 class="panel-title">变更任务</h2>
        <RouterLink class="btn" to="/vps"><FolderOpen :size="16" />返回服务器资产</RouterLink>
      </div>
      <div v-if="plan?.risk_items.length" class="alert alert-warning plan-risk-alert">
        <AlertTriangle :size="17" />
        <span>{{ plan.risk_items.map((item) => item.message).join('；') }}</span>
      </div>
      <div v-else-if="plan" class="alert plan-risk-alert">
        <CheckCircle2 :size="17" />
        <span>变更计划已生成，未发现阻断项。</span>
      </div>
      <div class="plan-steps">
        <div v-for="(step, index) in displaySteps" :key="step.key" class="plan-step-card">
          <span class="plan-step-number">{{ index + 1 }}</span>
          <div>
            <strong>{{ step.label }}</strong>
            <p>{{ step.detail }}</p>
            <small v-if="step.confidence != null">置信度 {{ step.confidence }}%</small>
          </div>
          <StatusBadge :status="step.status" />
        </div>
        <StateBlock v-if="!plan && !currentOperation" title="尚未创建任务" description="选择服务器、完成检测并确认风险后，创建安装任务。" />
      </div>
    </section>

    <div class="grid-two">
      <section v-if="selected" class="panel">
        <div class="panel-header">
          <h2 class="panel-title">订阅验证</h2>
        </div>
        <div style="padding: 16px">
          <VpsSubscriptionHealth :server="selected" />
        </div>
      </section>
      <VpsOperationPanel :server="selected" :operations="operations" :busy-operation="busyOperation" @run="runMaintenance" />
    </div>
  </section>
</template>
