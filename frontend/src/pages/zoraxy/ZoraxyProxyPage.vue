<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  ArrowLeftRight,
  CheckCircle2,
  ExternalLink,
  Link2,
  Pencil,
  Plug,
  Plus,
  Power,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
} from 'lucide-vue-next'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useAuthStore } from '@/stores/auth'
import type {
  AppInstance,
  ZoraxyConnectionStatus,
  ZoraxyConnectionTestResult,
  ZoraxyRule,
  ZoraxySyncResponse,
} from '@/types'

const auth = useAuthStore()
const isAdmin = computed(() => auth.user?.role === 'admin')

const connection = ref<ZoraxyConnectionStatus | null>(null)
const rules = ref<ZoraxyRule[]>([])
const globalTls = ref(true)
const syncedAt = ref('')
const instances = ref<AppInstance[]>([])

const loading = ref(false)
const error = ref('')
const status = ref('')
const query = ref('')
const ruleFilter = ref<'all' | 'enabled' | 'disabled' | 'matched'>('all')

// Connection modal state
const showConnModal = ref(false)
const connBusy = ref(false)
const connTestBusy = ref(false)
const connError = ref('')
const connTestResult = ref<ZoraxyConnectionTestResult | null>(null)
const confirmDeleteConn = ref(false)
const connForm = ref({
  name: 'Zoraxy',
  base_url: '',
  username: '',
  password: '',
  public_scheme: 'https' as 'http' | 'https',
  verify_tls: false,
  test_connection: true,
})

// Rule modal state
const showRuleModal = ref(false)
const ruleMode = ref<'create' | 'edit'>('create')
const editingDomain = ref('')
const ruleBusy = ref(false)
const ruleError = ref('')
const ruleForm = ref({
  domain: '',
  upstream: '',
  enabled: true,
  require_tls: false,
  skip_cert_validation: false,
  bypass_global_tls: false,
  websocket_enabled: true,
  skip_ws_origin_check: true,
  tagsText: '',
  app_instance_id: null as number | null,
})

// Toggle & Delete rule state
const togglingDomain = ref('')
const deletingRule = ref<ZoraxyRule | null>(null)
const deleteRuleBusy = ref(false)

// Sync preview/apply modal state
const showSyncModal = ref(false)
const syncBusy = ref(false)
const syncError = ref('')
const syncOverwrite = ref(false)
const syncResult = ref<ZoraxySyncResponse | null>(null)

const enabledCount = computed(() => rules.value.filter((r) => r.enabled).length)
const matchedCount = computed(() => rules.value.filter((r) => Boolean(r.matched_instance_id)).length)

const filterCounts = computed(() => ({
  all: rules.value.length,
  enabled: enabledCount.value,
  disabled: rules.value.length - enabledCount.value,
  matched: matchedCount.value,
}))

const filteredRules = computed(() => {
  const needle = query.value.trim().toLowerCase()
  return rules.value.filter((rule) => {
    if (ruleFilter.value === 'enabled' && !rule.enabled) return false
    if (ruleFilter.value === 'disabled' && rule.enabled) return false
    if (ruleFilter.value === 'matched' && !rule.matched_instance_id) return false
    if (!needle) return true
    const haystack = [
      rule.domain,
      ...rule.aliases,
      rule.upstream,
      ...rule.upstreams.map((u) => u.origin),
      rule.matched_instance_name || '',
      ...rule.tags,
    ]
      .join(' ')
      .toLowerCase()
    return haystack.includes(needle)
  })
})

function ruleAccessUrl(rule: ZoraxyRule): string {
  const scheme = rule.bypass_global_tls || !globalTls.value
    ? 'http'
    : connection.value?.public_scheme === 'http'
      ? 'http'
      : 'https'
  return `${scheme}://${rule.domain}`
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [conn, insts] = await Promise.all([
      stackpilotApi.zoraxyConnection({ skipGlobalError: true }),
      stackpilotApi.appInstances({ skipGlobalError: true }).catch(() => []),
    ])
    connection.value = conn
    instances.value = insts

    if (conn.configured) {
      try {
        const res = await stackpilotApi.zoraxyRules({ skipGlobalError: true })
        rules.value = res.rules
        globalTls.value = res.global_tls
        syncedAt.value = res.synced_at
      } catch (err) {
        rules.value = []
        error.value = formatError(err)
      }
    } else {
      rules.value = []
      syncedAt.value = ''
    }
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

function openConnectionModal() {
  connError.value = ''
  connTestResult.value = null
  const current = connection.value
  connForm.value = {
    name: current?.name || 'Zoraxy',
    base_url: current?.base_url || '',
    username: current?.username || '',
    password: '',
    public_scheme: current?.public_scheme === 'http' ? 'http' : 'https',
    verify_tls: Boolean(current?.verify_tls),
    test_connection: true,
  }
  showConnModal.value = true
}

async function runConnectionTest(fromModal = false) {
  if (!isAdmin.value) return
  connTestBusy.value = true
  connError.value = ''
  if (!fromModal) status.value = ''
  try {
    const payload = fromModal
      ? {
          base_url: connForm.value.base_url.trim() || undefined,
          username: connForm.value.username.trim() || undefined,
          password: connForm.value.password || undefined,
          verify_tls: connForm.value.verify_tls,
        }
      : {}
    const res = await stackpilotApi.testZoraxyConnection(payload)
    connTestResult.value = res
    if (!fromModal) {
      status.value = res.ok
        ? `Zoraxy 连接正常（${res.rule_count} 条规则，全局 TLS ${res.global_tls ? '已开启' : '未开启'}）`
        : `Zoraxy 连接测试失败：${res.message}`
      if (res.ok) await load()
    }
  } catch (err) {
    const msg = formatError(err)
    if (fromModal) connError.value = msg
    else error.value = msg
  } finally {
    connTestBusy.value = false
  }
}

async function saveConnection() {
  if (!isAdmin.value || connBusy.value) return
  connError.value = ''
  const baseUrl = connForm.value.base_url.trim()
  const username = connForm.value.username.trim()
  if (!baseUrl) {
    connError.value = '请填写 Zoraxy 服务地址'
    return
  }
  if (!username) {
    connError.value = '请填写 Zoraxy 用户名'
    return
  }
  if (!connection.value?.configured && !connForm.value.password) {
    connError.value = '首次配置连接时必须填写密码'
    return
  }
  connBusy.value = true
  try {
    const payload = {
      name: connForm.value.name.trim() || 'Zoraxy',
      base_url: baseUrl,
      username,
      password: connForm.value.password || undefined,
      public_scheme: connForm.value.public_scheme,
      verify_tls: connForm.value.verify_tls,
      test_connection: connForm.value.test_connection,
    }
    await stackpilotApi.saveZoraxyConnection(payload)
    connForm.value.password = ''
    showConnModal.value = false
    status.value = 'Zoraxy 连接配置已保存'
    await load()
  } catch (err) {
    connError.value = formatError(err)
  } finally {
    connBusy.value = false
  }
}

async function deleteConnection() {
  if (!isAdmin.value || connBusy.value) return
  connBusy.value = true
  connError.value = ''
  try {
    await stackpilotApi.deleteZoraxyConnection()
    confirmDeleteConn.value = false
    showConnModal.value = false
    status.value = 'Zoraxy 连接配置已删除'
    await load()
  } catch (err) {
    connError.value = formatError(err)
  } finally {
    connBusy.value = false
  }
}

function openCreateRuleModal() {
  ruleMode.value = 'create'
  editingDomain.value = ''
  ruleError.value = ''
  ruleForm.value = {
    domain: '',
    upstream: '',
    enabled: true,
    require_tls: false,
    skip_cert_validation: false,
    bypass_global_tls: false,
    websocket_enabled: true,
    skip_ws_origin_check: true,
    tagsText: '',
    app_instance_id: null,
  }
  showRuleModal.value = true
}

function openEditRuleModal(rule: ZoraxyRule) {
  ruleMode.value = 'edit'
  editingDomain.value = rule.domain
  ruleError.value = ''
  ruleForm.value = {
    domain: rule.domain,
    upstream: rule.upstream,
    enabled: rule.enabled,
    require_tls: rule.require_tls,
    skip_cert_validation: rule.skip_cert_validation,
    bypass_global_tls: rule.bypass_global_tls,
    websocket_enabled: rule.websocket_enabled,
    skip_ws_origin_check: rule.skip_ws_origin_check,
    tagsText: rule.tags.join(', '),
    app_instance_id: rule.matched_instance_id ?? null,
  }
  showRuleModal.value = true
}

async function saveRule() {
  if (!isAdmin.value || ruleBusy.value) return
  ruleError.value = ''
  const domain = ruleForm.value.domain.trim()
  const upstream = ruleForm.value.upstream.trim()
  if (!domain) {
    ruleError.value = '请填写反代域名'
    return
  }
  if (!upstream) {
    ruleError.value = '请填写上游目标（如 192.168.1.10:8080）'
    return
  }
  const tags = ruleForm.value.tagsText
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean)

  ruleBusy.value = true
  try {
    if (ruleMode.value === 'create') {
      await stackpilotApi.createZoraxyRule({
        domain,
        upstream,
        require_tls: ruleForm.value.require_tls,
        skip_cert_validation: ruleForm.value.skip_cert_validation,
        bypass_global_tls: ruleForm.value.bypass_global_tls,
        websocket_enabled: ruleForm.value.websocket_enabled,
        skip_ws_origin_check: ruleForm.value.skip_ws_origin_check,
        tags,
        app_instance_id: ruleForm.value.app_instance_id,
      })
      status.value = `已创建反向代理规则 ${domain}`
    } else {
      await stackpilotApi.updateZoraxyRule(editingDomain.value, {
        new_domain: domain !== editingDomain.value ? domain : undefined,
        upstream,
        enabled: ruleForm.value.enabled,
        require_tls: ruleForm.value.require_tls,
        skip_cert_validation: ruleForm.value.skip_cert_validation,
        bypass_global_tls: ruleForm.value.bypass_global_tls,
        websocket_enabled: ruleForm.value.websocket_enabled,
        skip_ws_origin_check: ruleForm.value.skip_ws_origin_check,
        tags,
        app_instance_id: ruleForm.value.app_instance_id,
      })
      status.value = `已更新反向代理规则 ${domain}`
    }
    showRuleModal.value = false
    await load()
  } catch (err) {
    ruleError.value = formatError(err)
  } finally {
    ruleBusy.value = false
  }
}

async function toggleRule(rule: ZoraxyRule) {
  if (!isAdmin.value || togglingDomain.value) return
  togglingDomain.value = rule.domain
  error.value = ''
  try {
    const updated = await stackpilotApi.toggleZoraxyRule(rule.domain, !rule.enabled)
    const idx = rules.value.findIndex((r) => r.domain === rule.domain)
    if (idx !== -1) rules.value[idx] = updated
    status.value = `${rule.domain} 已${updated.enabled ? '启用' : '停用'}`
  } catch (err) {
    error.value = formatError(err)
  } finally {
    togglingDomain.value = ''
  }
}

async function confirmDeleteRule() {
  const targetRule = deletingRule.value
  if (!targetRule || !isAdmin.value || deleteRuleBusy.value) return
  deleteRuleBusy.value = true
  error.value = ''
  try {
    await stackpilotApi.deleteZoraxyRule(targetRule.domain)
    deletingRule.value = null
    status.value = `已删除反向代理规则 ${targetRule.domain}`
    await load()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    deleteRuleBusy.value = false
  }
}

async function openSyncModal() {
  syncError.value = ''
  syncResult.value = null
  showSyncModal.value = true
  await runSyncPreview(false)
}

async function runSyncPreview(applyMappings: boolean) {
  if (!isAdmin.value || syncBusy.value) return
  syncBusy.value = true
  syncError.value = ''
  try {
    const res = await stackpilotApi.syncZoraxyDomains({
      apply_mappings: applyMappings,
      overwrite: syncOverwrite.value,
    })
    syncResult.value = res
    if (applyMappings) {
      status.value = `已同步应用域名映射（匹配 ${res.matched_count} 项，更新 ${res.updated_count} 项）`
      await load()
    }
  } catch (err) {
    syncError.value = formatError(err)
  } finally {
    syncBusy.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="反向代理" description="通过 Zoraxy 管理域名反代规则、上游 TLS / WebSocket 选项，并与应用启动台域名入口同步。">
      <button v-if="isAdmin && connection?.configured" class="btn btn-primary" type="button" @click="openCreateRuleModal">
        <Plus :size="16" aria-hidden="true" />
        新建规则
      </button>
      <button v-if="isAdmin && connection?.configured" class="btn" type="button" @click="openSyncModal">
        <Link2 :size="15" aria-hidden="true" />
        同步应用域名
      </button>
      <button v-if="isAdmin" class="btn" type="button" @click="openConnectionModal">
        <Plug :size="15" aria-hidden="true" />
        连接配置
      </button>
      <button class="btn" type="button" :disabled="loading" @click="load">
        <RefreshCw :size="16" :class="{ 'is-spinning': loading }" aria-hidden="true" />
        刷新
      </button>
    </PageHeader>

    <div v-if="!isAdmin" class="alert alert-warning">
      当前账号为只读权限，仅管理员可修改 Zoraxy 连接或反代规则。
    </div>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>

    <div class="sp-pulse-ribbon">
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">Zoraxy 连接</span>
        <strong>
          <StatusBadge
            :status="connection?.configured ? (connection.status === 'connected' ? 'online' : connection.status === 'error' ? 'failed' : 'unchecked') : 'disconnected'"
            :label="connection?.configured ? (connection.status === 'connected' ? '已连接' : connection.status === 'error' ? '连接异常' : '未验证') : '未配置'"
          />
        </strong>
        <span class="sp-pulse-hint mono">{{ connection?.base_url || '待配置' }}</span>
      </div>
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">反代规则</span>
        <strong class="mono">{{ enabledCount }} <em>/ {{ rules.length }}</em></strong>
        <span class="sp-pulse-hint is-ok">{{ enabledCount }} 条运行中</span>
      </div>
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">全局 TLS</span>
        <strong class="mono">{{ globalTls ? 'HTTPS' : 'HTTP' }}</strong>
        <span class="sp-pulse-hint">{{ connection?.public_scheme === 'http' ? '默认 HTTP' : '默认 HTTPS' }}</span>
      </div>
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">应用绑定</span>
        <strong class="mono">{{ matchedCount }}</strong>
        <span class="sp-pulse-hint">{{ syncedAt ? `同步于 ${formatDate(syncedAt)}` : '待同步映射' }}</span>
      </div>
    </div>

    <StateBlock v-if="loading && !connection" title="正在读取 Zoraxy 反代状态" description="正在获取连接状态与当前反向代理规则列表。" />

    <StateBlock
      v-else-if="connection && !connection.configured"
      title="尚未配置 Zoraxy 连接"
      description="配置 Zoraxy 管理地址与管理员凭据后，即可直接查看、创建、编辑反代规则并自动映射启动台域名。"
      :icon="ArrowLeftRight"
    >
      <button v-if="isAdmin" class="btn btn-primary" type="button" @click="openConnectionModal">
        <Plug :size="15" aria-hidden="true" />
        配置 Zoraxy 连接
      </button>
    </StateBlock>

    <section v-else-if="connection?.configured" class="panel">
      <div class="panel-header instances-toolbar-header">
        <div class="segmented" role="tablist" aria-label="按规则状态筛选">
          <button type="button" :class="{ active: ruleFilter === 'all' }" @click="ruleFilter = 'all'">全部 ({{ filterCounts.all }})</button>
          <button type="button" :class="{ active: ruleFilter === 'enabled' }" @click="ruleFilter = 'enabled'">已启用 ({{ filterCounts.enabled }})</button>
          <button type="button" :class="{ active: ruleFilter === 'disabled' }" @click="ruleFilter = 'disabled'">已停用 ({{ filterCounts.disabled }})</button>
          <button type="button" :class="{ active: ruleFilter === 'matched' }" @click="ruleFilter = 'matched'">已绑定应用 ({{ filterCounts.matched }})</button>
        </div>
        <div class="instances-right-tools">
          <div class="search-input-wrap">
            <Search :size="15" class="search-input-icon" aria-hidden="true" />
            <input v-model="query" class="input search-input-field" placeholder="搜索域名、上游或应用…" aria-label="搜索反代规则" />
          </div>
          <button v-if="isAdmin" class="btn btn-small" type="button" :disabled="connTestBusy" @click="runConnectionTest(false)">
            <ShieldCheck :size="14" aria-hidden="true" />
            {{ connTestBusy ? '测试中…' : '测试连接' }}
          </button>
        </div>
      </div>

      <div v-if="filteredRules.length" class="table-shell">
        <table class="table">
          <thead>
            <tr>
              <th>域名</th>
              <th>上游目标</th>
              <th>TLS / WebSocket</th>
              <th>绑定应用</th>
              <th>状态</th>
              <th class="ta-r">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="rule in filteredRules" :key="rule.domain">
              <td>
                <div class="zoraxy-domain-cell">
                  <a
                    class="sp-port-link mono"
                    :href="ruleAccessUrl(rule)"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {{ rule.domain }}
                    <ExternalLink :size="12" aria-hidden="true" />
                  </a>
                  <div v-if="rule.aliases.length || rule.tags.length" class="zoraxy-subchips">
                    <span v-for="alias in rule.aliases" :key="alias" class="chip mono">{{ alias }}</span>
                    <span v-for="tag in rule.tags" :key="tag" class="chip">{{ tag }}</span>
                  </div>
                </div>
              </td>
              <td>
                <span class="mono">{{ rule.upstream || '—' }}</span>
                <span v-if="rule.upstreams.length > 1" class="chip mono">+{{ rule.upstreams.length - 1 }}</span>
              </td>
              <td>
                <div class="zoraxy-flag-chips">
                  <span class="chip mono">{{ rule.bypass_global_tls ? 'HTTP' : 'HTTPS' }}</span>
                  <span v-if="rule.require_tls" class="chip mono">上游TLS</span>
                  <span v-if="rule.skip_cert_validation" class="chip mono">跳过证书</span>
                  <span class="chip mono">{{ rule.websocket_enabled ? 'WS' : '无WS' }}</span>
                </div>
              </td>
              <td>
                <RouterLink
                  v-if="rule.matched_instance_id"
                  class="chip"
                  :to="{ path: '/marketplace/instances', query: { instance: String(rule.matched_instance_id) } }"
                >
                  {{ rule.matched_instance_name || `#${rule.matched_instance_id}` }}
                </RouterLink>
                <span v-else class="muted">—</span>
              </td>
              <td>
                <StatusBadge :status="rule.enabled ? 'enabled' : 'disabled'" />
              </td>
              <td class="ta-r">
                <div class="action-cell nowrap-actions" style="justify-content: flex-end">
                  <button
                    v-if="isAdmin"
                    class="btn btn-small"
                    type="button"
                    :disabled="togglingDomain === rule.domain"
                    @click="toggleRule(rule)"
                  >
                    <Power :size="13" aria-hidden="true" />
                    {{ rule.enabled ? '停用' : '启用' }}
                  </button>
                  <button v-if="isAdmin" class="btn btn-small" type="button" @click="openEditRuleModal(rule)">
                    <Pencil :size="13" aria-hidden="true" />
                    编辑
                  </button>
                  <button v-if="isAdmin" class="btn btn-small btn-ghost-danger" type="button" @click="deletingRule = rule">
                    <Trash2 :size="13" aria-hidden="true" />
                    删除
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <StateBlock
        v-else-if="rules.length"
        title="没有匹配的代理规则"
        description="尝试清空搜索词或切换状态筛选。"
      >
        <button class="btn" type="button" @click="query = ''; ruleFilter = 'all'">重置筛选</button>
      </StateBlock>

      <StateBlock
        v-else-if="!loading"
        title="暂无反代规则"
        description="点击右上角“新建规则”创建第一条 Zoraxy 域名反代规则。"
      >
        <button v-if="isAdmin" class="btn btn-primary" type="button" @click="openCreateRuleModal">
          <Plus :size="15" aria-hidden="true" />
          新建规则
        </button>
      </StateBlock>
    </section>

    <!-- Connection Configuration & Test Modal -->
    <div v-if="showConnModal" class="modal-mask" @click.self="!connBusy && (showConnModal = false)">
      <div class="modal zoraxy-modal" role="dialog" aria-modal="true" aria-label="Zoraxy 连接配置">
        <h2>Zoraxy 连接配置</h2>
        <p class="muted">密码使用 StackPilot HMAC-SHA256 加密落盘，接口永远不会回显已保存密码。</p>

        <div v-if="connError" class="alert alert-danger">{{ connError }}</div>
        <div v-if="connTestResult" class="alert" :class="connTestResult.ok ? '' : 'alert-danger'">
          <CheckCircle2 v-if="connTestResult.ok" :size="16" aria-hidden="true" />
          <span>
            {{ connTestResult.message }}
            <template v-if="connTestResult.ok">（{{ connTestResult.rule_count }} 条规则，全局 TLS {{ connTestResult.global_tls ? '已开启' : '未开启' }}）</template>
          </span>
        </div>

        <div class="zoraxy-form-grid">
          <label class="field">
            <span>连接名称</span>
            <input v-model.trim="connForm.name" class="input" placeholder="Zoraxy" />
          </label>
          <label class="field">
            <span>对外默认协议</span>
            <select v-model="connForm.public_scheme" class="select">
              <option value="https">https</option>
              <option value="http">http</option>
            </select>
          </label>
          <label class="field zoraxy-span-2">
            <span>Zoraxy 管理地址</span>
            <input v-model.trim="connForm.base_url" class="input mono" placeholder="http://127.0.0.1:18000" />
          </label>
          <label class="field">
            <span>用户名</span>
            <input v-model.trim="connForm.username" class="input" autocomplete="username" placeholder="admin" />
          </label>
          <label class="field">
            <span>登录密码</span>
            <input
              v-model="connForm.password"
              class="input"
              type="password"
              autocomplete="new-password"
              :placeholder="connection?.has_password ? '已保存密码（留空则保持不变）' : '请输入 Zoraxy 登录密码'"
            />
          </label>
        </div>

        <div class="zoraxy-checkbox-list">
          <label class="zoraxy-check">
            <input v-model="connForm.verify_tls" type="checkbox" />
            <span>校验 Zoraxy 管理端 TLS 证书（本地 HTTP 或自签名证书可关闭）</span>
          </label>
          <label class="zoraxy-check">
            <input v-model="connForm.test_connection" type="checkbox" />
            <span>保存配置时立即验证登录并同步规则</span>
          </label>
        </div>

        <div class="modal-actions zoraxy-modal-actions">
          <button
            v-if="connection?.configured"
            class="btn btn-ghost-danger"
            type="button"
            :disabled="connBusy"
            @click="confirmDeleteConn = true"
          >
            删除连接
          </button>
          <div class="zoraxy-modal-right">
            <button class="btn" type="button" :disabled="connTestBusy || connBusy" @click="runConnectionTest(true)">
              {{ connTestBusy ? '测试中…' : '测试连接' }}
            </button>
            <button class="btn" type="button" :disabled="connBusy" @click="showConnModal = false">取消</button>
            <button class="btn btn-primary" type="button" :disabled="connBusy" @click="saveConnection">
              {{ connBusy ? '保存中…' : '保存配置' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Create / Edit Rule Modal -->
    <div v-if="showRuleModal" class="modal-mask" @click.self="!ruleBusy && (showRuleModal = false)">
      <div class="modal zoraxy-modal" role="dialog" aria-modal="true" :aria-label="ruleMode === 'create' ? '新建反代规则' : '编辑反代规则'">
        <h2>{{ ruleMode === 'create' ? '新建反向代理规则' : `编辑规则 · ${editingDomain}` }}</h2>
        <p class="muted">配置域名、上游地址以及 TLS / WebSocket 转发策略，可选绑定到 StackPilot 应用启动台。</p>

        <div v-if="ruleError" class="alert alert-danger">{{ ruleError }}</div>

        <div class="zoraxy-form-grid">
          <label class="field">
            <span>访问域名</span>
            <input v-model.trim="ruleForm.domain" class="input mono" placeholder="app.example.com" />
          </label>
          <label class="field">
            <span>上游目标</span>
            <input v-model.trim="ruleForm.upstream" class="input mono" placeholder="192.168.1.10:8080" />
          </label>
          <label class="field zoraxy-span-2">
            <span>绑定应用实例（可选）</span>
            <select v-model="ruleForm.app_instance_id" class="select">
              <option :value="null">不绑定应用实例</option>
              <option v-for="inst in instances" :key="inst.id" :value="inst.id">
                {{ inst.name }}（{{ inst.compose_project }}）
              </option>
            </select>
          </label>
          <label class="field zoraxy-span-2">
            <span>标签（逗号分隔）</span>
            <input v-model="ruleForm.tagsText" class="input" placeholder="例如 homelab, internal" />
          </label>
        </div>

        <div class="zoraxy-checkbox-list">
          <label v-if="ruleMode === 'edit'" class="zoraxy-check">
            <input v-model="ruleForm.enabled" type="checkbox" />
            <span>启用此反代规则</span>
          </label>
          <label class="zoraxy-check">
            <input v-model="ruleForm.require_tls" type="checkbox" />
            <span>上游启用 HTTPS（RequireTLS）</span>
          </label>
          <label class="zoraxy-check">
            <input v-model="ruleForm.skip_cert_validation" type="checkbox" />
            <span>跳过上游证书校验（SkipCertValidations）</span>
          </label>
          <label class="zoraxy-check">
            <input v-model="ruleForm.bypass_global_tls" type="checkbox" />
            <span>绕过全局 TLS（仅 HTTP 访问）</span>
          </label>
          <label class="zoraxy-check">
            <input v-model="ruleForm.websocket_enabled" type="checkbox" />
            <span>启用 WebSocket 转发</span>
          </label>
          <label class="zoraxy-check">
            <input v-model="ruleForm.skip_ws_origin_check" type="checkbox" />
            <span>跳过 WebSocket Origin 校验</span>
          </label>
        </div>

        <div class="modal-actions">
          <button class="btn" type="button" :disabled="ruleBusy" @click="showRuleModal = false">取消</button>
          <button class="btn btn-primary" type="button" :disabled="ruleBusy" @click="saveRule">
            {{ ruleBusy ? '提交中…' : ruleMode === 'create' ? '创建规则' : '保存更改' }}
          </button>
        </div>
      </div>
    </div>

    <!-- Sync & App Domain Mapping Modal -->
    <div v-if="showSyncModal" class="modal-mask" @click.self="!syncBusy && (showSyncModal = false)">
      <div class="modal zoraxy-modal zoraxy-modal-wide" role="dialog" aria-modal="true" aria-label="同步应用域名映射">
        <h2>同步应用域名映射</h2>
        <p class="muted">根据当前 Zoraxy 启用的反代规则自动匹配 StackPilot 应用实例并更新启动台域名入口，保留原有内网地址。</p>

        <div v-if="syncError" class="alert alert-danger">{{ syncError }}</div>

        <div class="zoraxy-sync-controls">
          <label class="zoraxy-check">
            <input v-model="syncOverwrite" type="checkbox" @change="runSyncPreview(false)" />
            <span>覆盖已配置的域名入口（access_url）</span>
          </label>
          <button class="btn btn-small" type="button" :disabled="syncBusy" @click="runSyncPreview(false)">
            <RefreshCw :size="14" :class="{ 'is-spinning': syncBusy }" aria-hidden="true" />
            重新预览
          </button>
        </div>

        <div v-if="syncResult" class="zoraxy-sync-summary">
          <span class="chip mono">规则总数 {{ syncResult.total_rules }}</span>
          <span class="chip mono">匹配应用 {{ syncResult.matched_count }}</span>
          <span class="chip mono">已更新 {{ syncResult.updated_count }}</span>
        </div>

        <div v-if="syncResult?.mappings.length" class="table-shell zoraxy-sync-table">
          <table class="table table-compact">
            <thead>
              <tr>
                <th>应用</th>
                <th>域名入口</th>
                <th>内网地址</th>
                <th>匹配方式</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in syncResult.mappings" :key="`${item.instance_id}-${item.domain}`">
                <td><strong>{{ item.instance_name }}</strong></td>
                <td class="mono">{{ item.access_url }}</td>
                <td class="mono">{{ item.lan_url || '—' }}</td>
                <td class="mono muted">{{ item.matched_by }}</td>
                <td>
                  <StatusBadge :status="item.applied ? 'applied' : 'planned'" :label="item.applied ? '已应用' : '待应用'" />
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else-if="!syncBusy && syncResult" class="muted">未匹配到可更新的应用实例。</p>

        <div class="modal-actions">
          <button class="btn" type="button" :disabled="syncBusy" @click="showSyncModal = false">关闭</button>
          <button
            class="btn btn-primary"
            type="button"
            :disabled="syncBusy || !syncResult?.mappings.length"
            @click="runSyncPreview(true)"
          >
            {{ syncBusy ? '应用中…' : '应用域名映射到启动台' }}
          </button>
        </div>
      </div>
    </div>

    <ActionConfirmDialog
      :open="Boolean(deletingRule)"
      title="删除反代规则"
      :message="deletingRule ? `确认从 Zoraxy 删除域名 ${deletingRule.domain} 的反向代理规则？` : ''"
      confirm-label="删除"
      danger
      :busy="deleteRuleBusy"
      @close="deletingRule = null"
      @confirm="confirmDeleteRule"
    />

    <ActionConfirmDialog
      :open="confirmDeleteConn"
      title="删除 Zoraxy 连接"
      message="确认移除已保存的 Zoraxy 连接配置与凭据？此操作不会删除 Zoraxy 中的现有规则。"
      confirm-label="删除连接"
      danger
      :busy="connBusy"
      @close="confirmDeleteConn = false"
      @confirm="deleteConnection"
    />
  </section>
</template>
