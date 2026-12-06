<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ArrowLeft, Fingerprint, KeyRound, Play, Server, ShieldCheck } from 'lucide-vue-next'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { protocolOptions } from '@/components/vps/protocolLabels'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { OperationStep, VpsBootstrapResult } from '@/types'

const loading = ref(false)
const error = ref('')
const status = ref('')
const result = ref<VpsBootstrapResult | null>(null)
const failureSteps = ref<OperationStep[]>([])
const runInstall = ref(false)
const confirmInstall = ref(false)
const confirmingHostKey = ref(false)
const hostKeyDialogOpen = ref(false)
const hostKeyAcknowledged = ref(false)
const polling = ref(false)
const operationStorageKey = 'stackpilot_vps_bootstrap_operation'
let pollTimer: number | undefined
let disposed = false
let capabilitiesProbed = false

const form = reactive({
  name: '',
  host: '',
  port: 22,
  ssh_user: 'root',
  password: '',
  provider: '',
  region: '',
  environment: 'prod',
  tags: '',
  node_name: '',
  region_label: '',
  sni: 'www.tesla.com',
  protocols: ['VLESS'],
  warp_enabled: true,
  web_entry: 'disabled',
  subscription_domain: '',
  subscription_scheme: '',
  expected_node_host: '',
})

const canSubmit = computed(() => {
  if (!form.name.trim() || !form.host.trim() || !form.ssh_user.trim() || !form.password) return false
  if (Number(form.port) < 1 || Number(form.port) > 65535) return false
  if (runInstall.value && !confirmInstall.value) return false
  if (runInstall.value && form.protocols.includes('VLESS King') &&
      (form.web_entry === 'disabled' || !form.subscription_domain.trim() || form.subscription_scheme === 'http')) return false
  return true
})

const displaySteps = computed(() => result.value?.steps || failureSteps.value)
const credentialStatus = computed(() => result.value?.credential_status || null)
const hostKeyProbe = computed(() => result.value?.host_key_probe || null)
const hostKeyNeedsConfirmation = computed(() => {
  return Boolean(hostKeyProbe.value?.fingerprint && credentialStatus.value?.host_key_status !== 'trusted')
})
const flowLocked = computed(() => loading.value || confirmingHostKey.value || ['waiting_confirmation', 'running'].includes(result.value?.status || ''))
const target = computed(() => {
  if (!form.host.trim()) return '等待填写连接信息'
  return `${form.ssh_user || 'root'}@${form.host}:${Number(form.port) || 22}`
})
const installState = computed(() => {
  if (!runInstall.value) return { status: 'unchecked', label: '仅配置免密' }
  if (!confirmInstall.value) return { status: 'waiting_confirmation', label: '等待确认' }
  return { status: 'high', label: '将执行安装' }
})

function emptyToNull(value: string) {
  const trimmed = value.trim()
  return trimmed ? trimmed : null
}

function toggleProtocol(protocol: string) {
  if (form.protocols.includes(protocol)) {
    if (form.protocols.length > 1) form.protocols = form.protocols.filter((item) => item !== protocol)
    return
  }
  if (protocol === 'VLESS King') {
    if (form.web_entry === 'disabled') form.web_entry = 'built-in'
    if (form.subscription_scheme === 'http') form.subscription_scheme = 'https'
  }
  form.protocols = [...form.protocols, protocol]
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

function bootstrapPayload() {
  const webEntry = runInstall.value ? form.web_entry : 'disabled'
  const subscriptionDomain = webEntry === 'disabled' ? '' : form.subscription_domain.trim()
  const kingOnly = form.protocols.length === 1 && form.protocols.includes('VLESS King')
  const expectedNodeHost = emptyToNull(form.expected_node_host) || (kingOnly ? subscriptionDomain : form.host.trim())
  return {
    name: form.name.trim(),
    host: form.host.trim(),
    port: Number(form.port) || 22,
    ssh_user: form.ssh_user.trim() || 'root',
    password: form.password,
    provider: emptyToNull(form.provider),
    region: emptyToNull(form.region),
    environment: form.environment,
    tags: form.tags.split(',').map((tag) => tag.trim()).filter(Boolean),
    run_install: runInstall.value,
    confirm_install: runInstall.value && confirmInstall.value,
    config: {
      node_name: emptyToNull(form.node_name) || form.name.trim(),
      region_label: emptyToNull(form.region_label) || form.name.trim(),
      sni: emptyToNull(form.sni) || 'www.tesla.com',
      protocols: form.protocols,
      warp_enabled: Boolean(form.warp_enabled),
      web_entry: webEntry,
      subscription_domain: subscriptionDomain,
      subscription_scheme: form.subscription_scheme,
      expected_node_host: expectedNodeHost,
      template: 'balanced',
    },
  }
}

async function submit() {
  if (!canSubmit.value || flowLocked.value) return
  loading.value = true
  error.value = ''
  status.value = ''
  result.value = null
  failureSteps.value = []
  capabilitiesProbed = false
  try {
    const response = await stackpilotApi.bootstrapVps(bootstrapPayload())
    form.password = ''
    applyProgress(response)
  } catch (err: any) {
    error.value = formatError(err)
    const steps = err?.response?.data?.detail?.steps
    failureSteps.value = Array.isArray(steps) ? steps : []
  } finally {
    loading.value = false
  }
}

function stopPolling() {
  if (pollTimer != null) window.clearTimeout(pollTimer)
  pollTimer = undefined
}

function applyProgress(response: VpsBootstrapResult) {
  result.value = response
  const requestedInstall = Boolean(response.operation.result?.run_install)
  if (response.status === 'waiting_confirmation') {
    sessionStorage.setItem(operationStorageKey, String(response.operation.id))
    status.value = response.credential_status?.host_key_status === 'trusted'
      ? '主机指纹已确认，安装等待风险确认'
      : 'VPS 已接入，请核对并确认主机指纹'
  } else if (response.status === 'running') {
    sessionStorage.setItem(operationStorageKey, String(response.operation.id))
    status.value = '主机指纹已确认，正在安装 Sing-Box-Plus'
  } else {
    sessionStorage.removeItem(operationStorageKey)
    status.value = response.status === 'success'
      ? requestedInstall ? 'VPS 已接入，安装和验证已完成' : 'VPS 已接入，主机指纹已确认'
      : '接入流程未完成，请查看执行步骤'
  }
}

async function refreshProgress() {
  const operationId = result.value?.operation.id
  if (!operationId || polling.value) return
  stopPolling()
  polling.value = true
  try {
    const response = await stackpilotApi.vpsBootstrapProgress(operationId)
    if (disposed) return
    applyProgress(response)
    if (response.status === 'running') {
      pollTimer = window.setTimeout(refreshProgress, 2000)
    } else if (response.status === 'success' && !capabilitiesProbed) {
      capabilitiesProbed = true
      await stackpilotApi.probeCapabilities(response.server.id)
    }
  } catch (err) {
    if (!disposed) error.value = formatError(err)
  } finally {
    polling.value = false
  }
}

async function confirmHostKey() {
  const fingerprint = hostKeyProbe.value?.fingerprint
  const operationId = result.value?.operation.id
  if (!fingerprint || !operationId || !hostKeyAcknowledged.value || confirmingHostKey.value) return
  confirmingHostKey.value = true
  error.value = ''
  try {
    const response = await stackpilotApi.confirmVpsBootstrapHostKey(operationId, fingerprint)
    applyProgress(response)
    hostKeyDialogOpen.value = false
    hostKeyAcknowledged.value = false
    if (response.status === 'running' || response.status === 'success') await refreshProgress()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    confirmingHostKey.value = false
  }
}

watch(runInstall, (enabled) => {
  if (!enabled) confirmInstall.value = false
})

onMounted(async () => {
  const operationId = Number(sessionStorage.getItem(operationStorageKey))
  if (!operationId) return
  loading.value = true
  try {
    const response = await stackpilotApi.vpsBootstrapProgress(operationId)
    form.name = response.server.name
    form.host = response.server.host
    form.port = response.server.port
    form.ssh_user = response.server.ssh_user
    form.provider = response.server.provider || ''
    form.region = response.server.region || ''
    form.environment = response.server.environment
    form.tags = response.server.tags.join(', ')
    const savedConfig = response.operation.result?.install_config || {}
    form.node_name = String(savedConfig.node_name || '')
    form.region_label = String(savedConfig.region_label || '')
    form.sni = String(savedConfig.sni || '')
    form.protocols = Array.isArray(savedConfig.protocols) ? savedConfig.protocols.map(String) : []
    form.warp_enabled = Boolean(savedConfig.warp_enabled)
    form.web_entry = String(savedConfig.web_entry || 'disabled')
    form.subscription_domain = String(savedConfig.subscription_domain || '')
    form.subscription_scheme = String(savedConfig.subscription_scheme || '')
    form.expected_node_host = String(savedConfig.expected_node_host || '')
    runInstall.value = Boolean(response.operation.result?.run_install)
    confirmInstall.value = Boolean(response.operation.result?.confirm_install)
    applyProgress(response)
    if (response.status === 'running' || response.status === 'success') await refreshProgress()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
})

onBeforeUnmount(() => {
  disposed = true
  stopPolling()
})
</script>

<template>
  <section class="page vps-access-page">
    <PageHeader title="一键接入 VPS" description="输入 SSH 密码配置免密接入，可选安装 Sing-Box-Plus。">
      <RouterLink class="btn" to="/vps">
        <ArrowLeft :size="17" />
        返回服务器资产
      </RouterLink>
    </PageHeader>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>

    <div class="vps-access-grid">
      <section class="panel vps-access-panel">
        <div class="panel-header">
          <h2 class="panel-title">连接信息</h2>
          <StatusBadge status="ssh-key" label="免密 SSH" />
        </div>
        <fieldset class="vps-access-form" :disabled="flowLocked">
          <div class="field">
            <label>名称</label>
            <input v-model="form.name" class="input" placeholder="东京 VPS" autocomplete="off" />
          </div>
          <div class="field">
            <label>IP / 主机名</label>
            <input v-model="form.host" class="input" placeholder="203.0.113.10" autocomplete="off" />
          </div>
          <div class="field">
            <label>SSH 用户</label>
            <input v-model="form.ssh_user" class="input" placeholder="root" autocomplete="username" />
          </div>
          <div class="field">
            <label>SSH 端口</label>
            <input v-model.number="form.port" class="input" type="number" min="1" max="65535" />
          </div>
          <div class="field vps-access-field-wide">
            <label>一次性密码</label>
            <input v-model="form.password" class="input" type="password" placeholder="输入 SSH 密码" autocomplete="new-password" />
            <small class="field-hint">仅用于本次接入，不会保存。</small>
          </div>
          <div class="field">
            <label>供应商</label>
            <input v-model="form.provider" class="input" placeholder="Vultr / Oracle / 自建" />
          </div>
          <div class="field">
            <label>区域</label>
            <input v-model="form.region" class="input" placeholder="日本东京" />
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
            <label>标签</label>
            <input v-model="form.tags" class="input" placeholder="jp, prod" />
          </div>
        </fieldset>
      </section>

      <section class="panel vps-access-panel">
        <div class="panel-header">
          <h2 class="panel-title">节点配置</h2>
          <StatusBadge :status="installState.status" :label="installState.label" />
        </div>
        <div class="vps-install-switch-row">
          <button class="switch-button" type="button" :class="{ active: runInstall }" :disabled="flowLocked" @click="runInstall = !runInstall">
            <span />
            {{ runInstall ? '安装已开启' : '只配置免密' }}
          </button>
          <label class="vps-access-confirm" :class="{ disabled: !runInstall }">
            <input v-model="confirmInstall" type="checkbox" :disabled="!runInstall || flowLocked" />
            <span>确认安装并写入远端服务配置</span>
          </label>
        </div>
        <fieldset class="vps-access-form" :class="{ 'vps-access-form-disabled': !runInstall }" :disabled="flowLocked">
          <div class="field">
            <label>节点名称</label>
            <input v-model="form.node_name" class="input" :disabled="!runInstall" placeholder="Tokyo-01" />
          </div>
          <div class="field">
            <label>区域标签</label>
            <input v-model="form.region_label" class="input" :disabled="!runInstall" placeholder="JP · 日本东京" />
          </div>
          <div class="field">
            <label>SNI</label>
            <input v-model="form.sni" class="input" :disabled="!runInstall" placeholder="www.tesla.com" />
          </div>
          <div class="field">
            <label>WARP</label>
            <button class="switch-button" type="button" :class="{ active: form.warp_enabled }" :disabled="!runInstall" @click="form.warp_enabled = !form.warp_enabled">
              <span />
              {{ form.warp_enabled ? '启用' : '停用' }}
            </button>
          </div>
          <div class="field vps-access-field-wide">
            <label>协议组合</label>
            <div class="segmented segmented-protocols">
              <button v-for="protocol in protocolOptions" :key="protocol.value" type="button" :disabled="!runInstall" :class="{ active: form.protocols.includes(protocol.value) }" :aria-pressed="form.protocols.includes(protocol.value)" @click="toggleProtocol(protocol.value)">
                {{ protocol.label }}
              </button>
            </div>
            <p v-if="form.protocols.includes('VLESS King')" class="field-hint">VR 443：VLESS + Reality + Vision，使用订阅域名与 TCP 443；需直连本机并开放 80/443 端口。</p>
          </div>
          <div class="field vps-access-field-wide">
            <label>Web 入口</label>
            <div class="segmented segmented-entry">
              <button type="button" :disabled="!runInstall || form.protocols.includes('VLESS King')" :class="{ active: form.web_entry === 'disabled' }" @click="form.web_entry = 'disabled'">不使用</button>
              <button type="button" :disabled="!runInstall" :class="{ active: form.web_entry === 'built-in' }" @click="form.web_entry = 'built-in'">内置面板</button>
              <button type="button" :disabled="!runInstall" :class="{ active: form.web_entry === 'custom' }" @click="form.web_entry = 'custom'">自定义面板</button>
            </div>
          </div>
          <div class="field">
            <label>订阅域名</label>
            <input v-model="form.subscription_domain" class="input" :disabled="!runInstall || form.web_entry === 'disabled'" placeholder="sub.example.com" />
          </div>
          <div class="field">
            <label>订阅协议</label>
            <select v-model="form.subscription_scheme" class="select" :disabled="!runInstall || form.web_entry === 'disabled'">
              <option value="">按远端配置</option>
              <option value="http" :disabled="form.protocols.includes('VLESS King')">http</option>
              <option value="https">https</option>
            </select>
          </div>
        </fieldset>
      </section>

      <section class="panel vps-access-result-panel">
        <div class="panel-header">
          <h2 class="panel-title">执行结果</h2>
          <StatusBadge :status="result?.status || (loading ? 'checking' : 'pending')" />
        </div>
        <div class="vps-access-target">
          <span class="server-visual"><Server :size="24" /></span>
          <div class="min-w-0">
            <strong>{{ target }}</strong>
            <p>{{ runInstall ? '免密接入后安装节点' : '仅配置免密接入' }}</p>
          </div>
        </div>
        <div v-if="displaySteps.length" class="vps-bootstrap-steps">
          <div v-for="(step, index) in displaySteps" :key="`${index}-${step.label}`" class="vps-bootstrap-step">
            <span>{{ index + 1 }}</span>
            <div>
              <strong>{{ step.label }}</strong>
              <p>{{ step.detail || '--' }}</p>
            </div>
            <StatusBadge :status="step.status" />
          </div>
        </div>
        <StateBlock v-else title="等待接入" description="提交后显示接入步骤和下一步动作。">
          <StatusBadge status="pending" label="未开始" />
        </StateBlock>
        <div v-if="result" class="vps-access-next">
          <div>
            <span>SSH Key</span>
            <strong>{{ result.key.fingerprint }}</strong>
          </div>
          <div v-if="hostKeyProbe?.fingerprint" class="vps-access-host-key">
            <div>
              <span>主机指纹</span>
              <strong class="mono">{{ hostKeyProbe.fingerprint }}</strong>
              <StatusBadge :status="hostKeyBadgeStatus(credentialStatus?.host_key_status)" :label="hostKeyStatusLabel(credentialStatus?.host_key_status)" />
            </div>
            <button v-if="hostKeyNeedsConfirmation" class="btn btn-small" type="button" :disabled="confirmingHostKey" @click="hostKeyDialogOpen = true">
              <Fingerprint :size="14" />
              {{ confirmingHostKey ? '确认中' : '确认主机指纹' }}
            </button>
          </div>
          <div>
            <span>VPS 记录</span>
            <strong>{{ result.created ? '已创建' : '已更新' }} · {{ result.server.name }}</strong>
          </div>
          <div class="vps-access-next-actions">
            <RouterLink class="btn" to="/vps">
              <ShieldCheck :size="16" />
              查看服务器
            </RouterLink>
            <button v-if="result.status === 'running'" class="btn" type="button" :disabled="polling" @click="refreshProgress">
              {{ polling ? '读取中' : '刷新进度' }}
            </button>
            <RouterLink v-if="!flowLocked" class="btn btn-primary" :to="`/vps/install?server_id=${result.server.id}`">
              <Play :size="16" />
              安装维护
            </RouterLink>
          </div>
        </div>
        <button class="btn btn-primary vps-access-submit" type="button" :disabled="flowLocked || !canSubmit" @click="submit">
          <span v-if="loading" class="btn-spinner" />
          <KeyRound v-else :size="17" />
          {{ loading ? '接入中' : result?.status === 'running' ? '安装进行中' : runInstall ? '接入并安装' : '配置免密接入' }}
        </button>
      </section>
    </div>
    <ActionConfirmDialog
      :open="hostKeyDialogOpen"
      :title="hostKeyProbe?.changed ? '确认更新 SSH 主机指纹' : '确认 SSH 主机指纹'"
      :message="runInstall ? '请通过服务器控制台或可信渠道核对指纹。确认后将继续安装。' : '请通过服务器控制台或可信渠道核对指纹。'"
      confirm-label="确认并继续"
      busy-label="确认中"
      :danger="hostKeyProbe?.changed"
      :busy="confirmingHostKey"
      :confirm-disabled="!hostKeyAcknowledged"
      @close="hostKeyDialogOpen = false; hostKeyAcknowledged = false"
      @confirm="confirmHostKey"
    >
      <div class="bootstrap-host-key-comparison">
        <div v-if="hostKeyProbe?.changed"><span>已保存指纹</span><strong class="mono">{{ hostKeyProbe.previous_fingerprint }}</strong></div>
        <div><span>当前服务器指纹</span><strong class="mono">{{ hostKeyProbe?.fingerprint }}</strong></div>
        <p v-if="hostKeyProbe?.changed" class="bootstrap-host-key-warning">新旧指纹不一致，请确认服务器身份。</p>
        <label><input v-model="hostKeyAcknowledged" type="checkbox" :disabled="confirmingHostKey" />我已核对指纹，确认这是目标服务器</label>
        <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      </div>
    </ActionConfirmDialog>
  </section>
</template>

<style scoped>
fieldset.vps-access-form { min-width: 0; margin: 0; border: 0; }
.bootstrap-host-key-comparison { display: grid; gap: 12px; margin-top: 16px; }
.bootstrap-host-key-comparison > div:not(.alert) { display: grid; gap: 4px; }
.bootstrap-host-key-comparison span { color: var(--muted); font-size: 12px; }
.bootstrap-host-key-comparison strong { overflow-wrap: anywhere; }
.bootstrap-host-key-comparison label { display: flex; align-items: center; gap: 8px; }
.bootstrap-host-key-warning { margin: 0; color: var(--amber); }
</style>
