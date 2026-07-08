<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ArrowLeft, Fingerprint, KeyRound, Play, Server, ShieldCheck } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { OperationStep, VpsBootstrapResult } from '@/types'

const protocolOptions = ['VLESS', 'Hysteria2', 'Shadowsocks 2022', 'Shadowsocks', 'TUIC', 'AnyTLS', 'VMess', 'Trojan']

const loading = ref(false)
const error = ref('')
const status = ref('')
const result = ref<VpsBootstrapResult | null>(null)
const failureSteps = ref<OperationStep[]>([])
const runInstall = ref(false)
const confirmInstall = ref(false)
const confirmingHostKey = ref(false)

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
  return true
})

const displaySteps = computed(() => result.value?.steps || failureSteps.value)
const credentialStatus = computed(() => result.value?.credential_status || null)
const hostKeyNeedsConfirmation = computed(() => {
  const status = credentialStatus.value
  return Boolean(status?.host_key_fingerprint && status.host_key_status !== 'trusted')
})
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
  const expectedNodeHost = emptyToNull(form.expected_node_host) || subscriptionDomain || form.host.trim()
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
  if (!canSubmit.value) return
  loading.value = true
  error.value = ''
  status.value = ''
  result.value = null
  failureSteps.value = []
  try {
    const response = await stackpilotApi.bootstrapVps(bootstrapPayload())
    result.value = response
    form.password = ''
    const needsHostKey = Boolean(response.credential_status?.host_key_fingerprint && response.credential_status.host_key_status !== 'trusted')
    status.value = needsHostKey ? 'VPS 已接入，待确认主机指纹' : response.status === 'success' ? 'VPS 已接入' : 'VPS 已接入，安装等待确认'
  } catch (err: any) {
    error.value = formatError(err)
    const steps = err?.response?.data?.detail?.steps
    failureSteps.value = Array.isArray(steps) ? steps : []
  } finally {
    loading.value = false
  }
}

async function confirmHostKey() {
  const fingerprint = credentialStatus.value?.host_key_fingerprint
  const serverId = result.value?.server.id
  if (!fingerprint || !serverId) return
  confirmingHostKey.value = true
  error.value = ''
  try {
    const confirmed = await stackpilotApi.confirmHostKey(serverId, { fingerprint })
    await stackpilotApi.probeCapabilities(serverId)
    if (result.value) result.value.credential_status = confirmed
    status.value = `${result.value?.server.name || '服务器'} 主机指纹已确认`
  } catch (err) {
    error.value = formatError(err)
  } finally {
    confirmingHostKey.value = false
  }
}

watch(runInstall, (enabled) => {
  if (!enabled) confirmInstall.value = false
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
        <div class="vps-access-form">
          <div class="field">
            <label>名称</label>
            <input v-model="form.name" class="input" placeholder="东京 VPS" autocomplete="off" />
          </div>
          <div class="field">
            <label>IP / 主机名</label>
            <input v-model="form.host" class="input" placeholder="103.12.0.21" autocomplete="off" />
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
        </div>
      </section>

      <section class="panel vps-access-panel">
        <div class="panel-header">
          <h2 class="panel-title">节点配置</h2>
          <StatusBadge :status="installState.status" :label="installState.label" />
        </div>
        <div class="vps-install-switch-row">
          <button class="switch-button" type="button" :class="{ active: runInstall }" @click="runInstall = !runInstall">
            <span />
            {{ runInstall ? '安装已开启' : '只配置免密' }}
          </button>
          <label class="vps-access-confirm" :class="{ disabled: !runInstall }">
            <input v-model="confirmInstall" type="checkbox" :disabled="!runInstall" />
            <span>确认安装并写入远端服务配置</span>
          </label>
        </div>
        <div class="vps-access-form" :class="{ 'vps-access-form-disabled': !runInstall }">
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
              <button v-for="protocol in protocolOptions" :key="protocol" type="button" :disabled="!runInstall" :class="{ active: form.protocols.includes(protocol) }" @click="toggleProtocol(protocol)">
                {{ protocol }}
              </button>
            </div>
          </div>
          <div class="field vps-access-field-wide">
            <label>Web 入口</label>
            <div class="segmented segmented-entry">
              <button type="button" :disabled="!runInstall" :class="{ active: form.web_entry === 'disabled' }" @click="form.web_entry = 'disabled'">不使用</button>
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
              <option value="http">http</option>
              <option value="https">https</option>
            </select>
          </div>
        </div>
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
          <div v-if="credentialStatus?.host_key_fingerprint" class="vps-access-host-key">
            <div>
              <span>主机指纹</span>
              <strong class="mono">{{ credentialStatus.host_key_fingerprint }}</strong>
              <StatusBadge :status="hostKeyBadgeStatus(credentialStatus.host_key_status)" :label="hostKeyStatusLabel(credentialStatus.host_key_status)" />
            </div>
            <button v-if="hostKeyNeedsConfirmation" class="btn btn-small" type="button" :disabled="confirmingHostKey" @click="confirmHostKey">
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
            <RouterLink class="btn btn-primary" :to="`/vps/install?server_id=${result.server.id}`">
              <Play :size="16" />
              安装维护
            </RouterLink>
          </div>
        </div>
        <button class="btn btn-primary vps-access-submit" type="button" :disabled="loading || !canSubmit" @click="submit">
          <span v-if="loading" class="btn-spinner" />
          <KeyRound v-else :size="17" />
          {{ loading ? '接入中' : runInstall ? '接入并安装' : '配置免密接入' }}
        </button>
      </section>
    </div>
  </section>
</template>
