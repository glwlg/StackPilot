<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Check, Copy, Eye, EyeOff, KeyRound, Monitor, Moon, Plus, RefreshCw, RotateCw, Sun, Trash2 } from 'lucide-vue-next'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { useColorScheme, type ColorSchemePreference } from '@/composables/useColorScheme'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'

interface McpTokenItem {
  id: number
  name: string
  masked_token: string
  is_active: boolean
  last_used_at: string | null
  created_at: string | null
  updated_at?: string | null
}

const { preference, systemScheme, setScheme } = useColorScheme()
const data = ref<any>(null)
const error = ref('')
const status = ref('')
const loading = ref(false)

// MCP token state
const mcpLoading = ref(false)
const mcpCreating = ref(false)
const mcpBusyId = ref<number | null>(null)
const mcpNewName = ref('')
const mcpEnvConfigured = ref(false)
const mcpEndpoints = ref({
  streamable_http: '/mcp',
  sse: '/mcp/sse',
  stdio_command: 'python -m app.mcp',
})
const mcpTokens = ref<McpTokenItem[]>([])
const revealedTokens = ref<Record<number, string>>({})
const activeSnippetTab = ref<'http' | 'sse' | 'stdio'>('http')
const copiedKey = ref('')
const pendingAction = ref<{ kind: 'rotate' | 'delete'; token: McpTokenItem } | null>(null)

const schemeOptions = computed<Array<{ value: ColorSchemePreference; label: string; desc: string; icon: typeof Monitor }>>(() => [
  {
    value: 'system',
    label: `跟随系统（当前${systemScheme.value === 'dark' ? '深色' : '浅色'}）`,
    desc: '自动匹配操作系统外观变化',
    icon: Monitor,
  },
  {
    value: 'light',
    label: '浅色模式',
    desc: '清透矿物白画布，适合白天高亮度环境',
    icon: Sun,
  },
  {
    value: 'dark',
    label: '深色模式',
    desc: '低眩光曜石深色画布，适合夜间值守运维',
    icon: Moon,
  },
])

const pathHealth = computed(() => {
  const paths = data.value?.paths || []
  const missing = paths.filter((item: any) => !item.exists).length
  const readonly = paths.filter((item: any) => item.exists && !item.writable).length
  return { missing, readonly, total: paths.length }
})

const currentOrigin = computed(() => {
  if (typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin
  }
  return data.value?.public_origin || 'http://127.0.0.1:8080'
})

const streamableHttpUrl = computed(() => `${currentOrigin.value}${mcpEndpoints.value.streamable_http}`)
const sseUrl = computed(() => `${currentOrigin.value}${mcpEndpoints.value.sse}`)

const previewTokenValue = computed<string>(() => {
  for (const item of mcpTokens.value) {
    const val = revealedTokens.value[item.id]
    if (val) return val
  }
  return '<YOUR_MCP_TOKEN>'
})

function buildSnippet(mode: 'http' | 'sse' | 'stdio', tokenValue: string) {
  if (mode === 'stdio') {
    const parts = mcpEndpoints.value.stdio_command.trim().split(/\s+/)
    const cmd = parts[0] || 'python'
    const args = parts.slice(1)
    return JSON.stringify(
      {
        mcpServers: {
          stackpilot: {
            command: cmd,
            args,
          },
        },
      },
      null,
      2,
    )
  }
  const url = mode === 'http' ? streamableHttpUrl.value : sseUrl.value
  return JSON.stringify(
    {
      mcpServers: {
        stackpilot: {
          type: mode === 'http' ? 'streamable-http' : 'sse',
          url,
          headers: {
            Authorization: `Bearer ${tokenValue}`,
          },
        },
      },
    },
    null,
    2,
  )
}

const activeSnippet = computed(() => buildSnippet(activeSnippetTab.value, previewTokenValue.value))

const diagnosticText = computed(() => {
  if (!data.value) return ''
  return [
    `environment=${data.value.environment}`,
    `public_origin=${data.value.public_origin}`,
    `sqlite_path=${data.value.sqlite_path}`,
    `data_dir=${data.value.data_dir}`,
    `managed_apps_dir=${data.value.managed_apps_dir}`,
    `server_files_root=${data.value.server_files_root}`,
    `backup_dir=${data.value.backup_dir}`,
  ].join('\n')
})

function markCopied(key: string, message: string) {
  copiedKey.value = key
  status.value = message
  window.setTimeout(() => {
    if (copiedKey.value === key) copiedKey.value = ''
  }, 1800)
}

async function copyText(value: string, key: string, message: string) {
  try {
    await navigator.clipboard.writeText(value)
    markCopied(key, message)
  } catch (err) {
    error.value = formatError(err)
  }
}

async function loadMcpTokens() {
  mcpLoading.value = true
  try {
    const res = await stackpilotApi.mcpTokens()
    mcpEnvConfigured.value = Boolean(res.env_token_configured)
    if (res.endpoints) mcpEndpoints.value = res.endpoints
    mcpTokens.value = res.tokens || []
  } catch (err) {
    error.value = formatError(err)
  } finally {
    mcpLoading.value = false
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [settingsRes] = await Promise.all([stackpilotApi.settings(), loadMcpTokens()])
    data.value = settingsRes
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function createToken() {
  mcpCreating.value = true
  error.value = ''
  status.value = ''
  try {
    const created = await stackpilotApi.createMcpToken({ name: mcpNewName.value.trim() || '外部 Agent MCP 令牌' })
    mcpNewName.value = ''
    revealedTokens.value = { ...revealedTokens.value, [created.id]: created.token }
    await loadMcpTokens()
    status.value = `已生成 MCP 令牌「${created.name}」，当前已展开可直接复制`
  } catch (err) {
    error.value = formatError(err)
  } finally {
    mcpCreating.value = false
  }
}

async function toggleReveal(item: McpTokenItem) {
  if (revealedTokens.value[item.id]) {
    const next = { ...revealedTokens.value }
    delete next[item.id]
    revealedTokens.value = next
    return
  }
  mcpBusyId.value = item.id
  error.value = ''
  try {
    const res = await stackpilotApi.revealMcpToken(item.id)
    revealedTokens.value = { ...revealedTokens.value, [item.id]: res.token }
  } catch (err) {
    error.value = formatError(err)
  } finally {
    mcpBusyId.value = null
  }
}

async function copyTokenValue(item: McpTokenItem) {
  let raw = revealedTokens.value[item.id]
  if (!raw) {
    mcpBusyId.value = item.id
    error.value = ''
    try {
      const res = await stackpilotApi.revealMcpToken(item.id)
      raw = res.token
    } catch (err) {
      error.value = formatError(err)
      return
    } finally {
      mcpBusyId.value = null
    }
  }
  await copyText(raw, `token:${item.id}`, `已复制令牌「${item.name}」`)
}

async function copyClientSnippet(withRealToken = false) {
  let tokenValue = previewTokenValue.value
  if (withRealToken && activeSnippetTab.value !== 'stdio' && tokenValue === '<YOUR_MCP_TOKEN>' && mcpTokens.value.length) {
    const first = mcpTokens.value[0]
    if (first) {
      mcpBusyId.value = first.id
      try {
        const res = await stackpilotApi.revealMcpToken(first.id)
        tokenValue = res.token
      } catch (err) {
        error.value = formatError(err)
        return
      } finally {
        mcpBusyId.value = null
      }
    }
  }
  await copyText(
    buildSnippet(activeSnippetTab.value, tokenValue),
    withRealToken ? 'snippet-live' : 'snippet',
    withRealToken ? '已复制带真实令牌的 MCP 客户端配置' : '已复制 MCP 客户端配置',
  )
}

async function confirmPendingAction() {
  if (!pendingAction.value) return
  const { kind, token } = pendingAction.value
  mcpBusyId.value = token.id
  error.value = ''
  status.value = ''
  try {
    if (kind === 'rotate') {
      const rotated = await stackpilotApi.rotateMcpToken(token.id)
      revealedTokens.value = { ...revealedTokens.value, [token.id]: rotated.token }
      await loadMcpTokens()
      status.value = `令牌「${token.name}」已轮换，旧令牌立即失效`
    } else {
      await stackpilotApi.deleteMcpToken(token.id)
      const next = { ...revealedTokens.value }
      delete next[token.id]
      revealedTokens.value = next
      await loadMcpTokens()
      status.value = `令牌「${token.name}」已吊销删除`
    }
    pendingAction.value = null
  } catch (err) {
    error.value = formatError(err)
  } finally {
    mcpBusyId.value = null
  }
}

async function copy(value: string) {
  await copyText(value, `path:${value}`, '路径已复制')
}

async function copyDiagnostics() {
  await copyText(diagnosticText.value, 'diag', '诊断信息已复制')
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="设置" description="配置界面外观、管理 MCP 访问令牌，并查看运行配置与持久化路径。">
      <button class="btn" :disabled="loading" @click="load"><RefreshCw :size="16" aria-hidden="true" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>

    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">界面外观</h2>
        <span class="muted">跨标签页自动同步，刷新无闪烁</span>
      </div>
      <div class="panel-body">
        <div class="theme-choice-grid" role="radiogroup" aria-label="主题外观模式">
          <button
            v-for="opt in schemeOptions"
            :key="opt.value"
            type="button"
            role="radio"
            class="theme-choice-card"
            :class="{ 'is-selected': preference === opt.value }"
            :aria-checked="preference === opt.value"
            @click="setScheme(opt.value)"
          >
            <span class="theme-choice-icon" aria-hidden="true">
              <component :is="opt.icon" :size="18" />
            </span>
            <span class="theme-choice-copy">
              <strong>{{ opt.label }}</strong>
              <span>{{ opt.desc }}</span>
            </span>
          </button>
        </div>
      </div>
    </section>

    <section class="panel sp-mcp-panel">
      <div class="panel-header">
        <div class="toolbar">
          <h2 class="panel-title"><KeyRound :size="15" aria-hidden="true" />MCP 服务接入与访问令牌</h2>
          <StatusBadge status="running" label="18 个工具已就绪" />
          <StatusBadge v-if="mcpEnvConfigured" status="info" label="已配置环境变量令牌" />
        </div>
        <span class="muted">持久化加密存储在数据库，永久有效直至手动轮换或吊销</span>
      </div>

      <div class="panel-body sp-mcp-body">
        <div class="sp-mcp-endpoints">
          <div class="sp-mcp-ep-card">
            <div class="sp-mcp-ep-head">
              <span>Streamable HTTP（推荐）</span>
              <button
                class="btn btn-small"
                type="button"
                @click="copyText(streamableHttpUrl, 'ep-http', '已复制 Streamable HTTP 地址')"
              >
                <Check v-if="copiedKey === 'ep-http'" :size="13" aria-hidden="true" />
                <Copy v-else :size="13" aria-hidden="true" />
                复制
              </button>
            </div>
            <code class="mono sp-mcp-ep-val">{{ streamableHttpUrl }}</code>
          </div>
          <div class="sp-mcp-ep-card">
            <div class="sp-mcp-ep-head">
              <span>SSE 远程接入</span>
              <button
                class="btn btn-small"
                type="button"
                @click="copyText(sseUrl, 'ep-sse', '已复制 SSE 地址')"
              >
                <Check v-if="copiedKey === 'ep-sse'" :size="13" aria-hidden="true" />
                <Copy v-else :size="13" aria-hidden="true" />
                复制
              </button>
            </div>
            <code class="mono sp-mcp-ep-val">{{ sseUrl }}</code>
          </div>
          <div class="sp-mcp-ep-card">
            <div class="sp-mcp-ep-head">
              <span>本地 stdio 命令</span>
              <button
                class="btn btn-small"
                type="button"
                @click="copyText(mcpEndpoints.stdio_command, 'ep-stdio', '已复制 stdio 启动命令')"
              >
                <Check v-if="copiedKey === 'ep-stdio'" :size="13" aria-hidden="true" />
                <Copy v-else :size="13" aria-hidden="true" />
                复制
              </button>
            </div>
            <code class="mono sp-mcp-ep-val">{{ mcpEndpoints.stdio_command }}</code>
          </div>
        </div>

        <form class="sp-mcp-create-bar" @submit.prevent="createToken">
          <input
            v-model="mcpNewName"
            class="input sp-mcp-name-input"
            type="text"
            maxlength="120"
            placeholder="令牌备注，例如：Claude / Cursor / Codex / 个人 Agent"
            aria-label="MCP 令牌名称"
          />
          <button class="btn btn-primary btn-small" type="submit" :disabled="mcpCreating">
            <Plus :size="14" aria-hidden="true" />
            {{ mcpCreating ? '生成中…' : '生成新令牌' }}
          </button>
        </form>

        <div v-if="mcpTokens.length" class="table-shell sp-mcp-table">
          <table class="table table-compact">
            <thead>
              <tr>
                <th>名称</th>
                <th>Bearer Token</th>
                <th>创建时间</th>
                <th>最近使用</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in mcpTokens" :key="item.id">
                <td class="cell-strong">{{ item.name }}</td>
                <td>
                  <code class="mono sp-mcp-token-val">{{ revealedTokens[item.id] || item.masked_token }}</code>
                </td>
                <td class="mono muted nowrap-cell">{{ item.created_at ? formatDate(item.created_at) : '—' }}</td>
                <td class="mono muted nowrap-cell">{{ item.last_used_at ? formatDate(item.last_used_at) : '尚未使用' }}</td>
                <td>
                  <div class="toolbar nowrap-actions">
                    <button
                      class="btn btn-small"
                      type="button"
                      :disabled="mcpBusyId === item.id"
                      :title="revealedTokens[item.id] ? '隐藏完整令牌' : '显示完整令牌'"
                      @click="toggleReveal(item)"
                    >
                      <EyeOff v-if="revealedTokens[item.id]" :size="13" aria-hidden="true" />
                      <Eye v-else :size="13" aria-hidden="true" />
                      {{ revealedTokens[item.id] ? '隐藏' : '查看' }}
                    </button>
                    <button
                      class="btn btn-small btn-accent-soft"
                      type="button"
                      :disabled="mcpBusyId === item.id"
                      @click="copyTokenValue(item)"
                    >
                      <Check v-if="copiedKey === `token:${item.id}`" :size="13" aria-hidden="true" />
                      <Copy v-else :size="13" aria-hidden="true" />
                      复制
                    </button>
                    <button
                      class="btn btn-small"
                      type="button"
                      :disabled="mcpBusyId === item.id"
                      @click="pendingAction = { kind: 'rotate', token: item }"
                    >
                      <RotateCw :size="13" aria-hidden="true" />
                      轮换
                    </button>
                    <button
                      class="btn btn-small btn-ghost-danger"
                      type="button"
                      :disabled="mcpBusyId === item.id"
                      @click="pendingAction = { kind: 'delete', token: item }"
                    >
                      <Trash2 :size="13" aria-hidden="true" />
                      删除
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else-if="!mcpLoading" class="sp-mcp-empty">
          尚未创建专用 MCP 访问令牌。点击上方「生成新令牌」即可创建长期有效的 `sp_mcp_...` 令牌供外部 Agent 接入。
        </div>

        <div class="sp-mcp-snippet-box">
          <div class="sp-mcp-snippet-head">
            <div class="segmented" role="tablist" aria-label="MCP 客户端配置格式">
              <button type="button" :class="{ active: activeSnippetTab === 'http' }" @click="activeSnippetTab = 'http'">Streamable HTTP</button>
              <button type="button" :class="{ active: activeSnippetTab === 'sse' }" @click="activeSnippetTab = 'sse'">SSE</button>
              <button type="button" :class="{ active: activeSnippetTab === 'stdio' }" @click="activeSnippetTab = 'stdio'">本地 stdio</button>
            </div>
            <div class="toolbar">
              <button
                v-if="activeSnippetTab !== 'stdio' && mcpTokens.length"
                class="btn btn-small btn-accent-soft"
                type="button"
                @click="copyClientSnippet(true)"
              >
                <Check v-if="copiedKey === 'snippet-live'" :size="13" aria-hidden="true" />
                <Copy v-else :size="13" aria-hidden="true" />
                复制配置（含令牌）
              </button>
              <button class="btn btn-small" type="button" @click="copyClientSnippet(false)">
                <Check v-if="copiedKey === 'snippet'" :size="13" aria-hidden="true" />
                <Copy v-else :size="13" aria-hidden="true" />
                复制 JSON
              </button>
            </div>
          </div>
          <pre class="sp-mcp-code mono"><code>{{ activeSnippet }}</code></pre>
        </div>
      </div>
    </section>

    <StateBlock v-if="loading && !data" title="正在读取设置" description="正在检查运行配置和关键路径状态。" />
    <section v-if="data" class="panel panel-flat health-panel" :class="{ 'health-panel-warning': pathHealth.missing || pathHealth.readonly }">
      <div class="health-copy">
        <StatusBadge :status="pathHealth.missing ? 'failed' : pathHealth.readonly ? 'warning' : 'running'" :label="pathHealth.missing ? '路径缺失' : pathHealth.readonly ? '部分只读' : '路径正常'" />
        <div>
          <h2>{{ pathHealth.missing || pathHealth.readonly ? '配置路径需要关注' : '运行配置正常' }}</h2>
          <p>{{ pathHealth.total }} 个关键路径，{{ pathHealth.missing }} 个缺失，{{ pathHealth.readonly }} 个只读。</p>
        </div>
      </div>
      <div class="health-actions">
        <button class="btn" @click="copyDiagnostics"><Copy :size="16" aria-hidden="true" />复制诊断信息</button>
        <button class="btn" @click="copy(data.sqlite_path)"><Copy :size="16" aria-hidden="true" />复制 SQLite 路径</button>
      </div>
    </section>
    <section v-if="data" class="panel">
      <div class="panel-header"><h2 class="panel-title">运行配置</h2></div>
      <div class="table-shell">
        <table class="table table-compact">
          <tbody>
            <tr><th>环境</th><td>{{ data.environment }}</td></tr>
            <tr><th>访问地址</th><td>{{ data.public_origin }}</td></tr>
            <tr><th>数据库</th><td><span class="mono text-ellipsis">{{ data.database_url }}</span></td></tr>
            <tr><th>SQLite 文件</th><td><span class="mono text-ellipsis">{{ data.sqlite_path }}</span></td></tr>
            <tr><th>数据目录</th><td><span class="mono text-ellipsis">{{ data.data_dir }}</span></td></tr>
            <tr><th>应用目录</th><td><span class="mono text-ellipsis">{{ data.managed_apps_dir }}</span></td></tr>
            <tr><th>服务器文件根目录</th><td><span class="mono text-ellipsis">{{ data.server_files_root }}</span></td></tr>
            <tr><th>备份目录</th><td><span class="mono text-ellipsis">{{ data.backup_dir }}</span></td></tr>
          </tbody>
        </table>
      </div>
    </section>
    <section v-if="data" class="panel">
      <div class="panel-header"><h2 class="panel-title">路径状态</h2></div>
      <div class="table-shell">
        <table class="table table-compact">
          <thead><tr><th>对象</th><th>状态</th><th>类型</th><th>大小</th><th>路径</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="item in data.paths || []" :key="item.label">
              <td>{{ item.label }}</td>
              <td><StatusBadge :status="item.status" :label="item.exists ? item.writable ? '可写' : '只读' : '缺失'" /></td>
              <td>{{ item.type === 'file' ? '文件' : item.type === 'directory' ? '目录' : '不存在' }}</td>
              <td class="mono">{{ item.size ? formatBytes(item.size) : '—' }}</td>
              <td><span class="mono text-ellipsis">{{ item.path }}</span></td>
              <td><button class="btn btn-small" @click="copy(item.path)"><Copy :size="14" aria-hidden="true" />复制</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <ActionConfirmDialog
      :open="Boolean(pendingAction)"
      :title="pendingAction?.kind === 'rotate' ? '轮换 MCP 令牌' : '吊销并删除 MCP 令牌'"
      :message="
        pendingAction?.kind === 'rotate'
          ? `确认轮换「${pendingAction.token.name}」？旧令牌将立即失效，已接入的外部 Agent 需更新为新令牌。`
          : pendingAction
            ? `确认删除「${pendingAction.token.name}」？使用该令牌的外部 Agent 将立即失去访问权限。`
            : ''
      "
      :confirm-label="pendingAction?.kind === 'rotate' ? '确认轮换' : '确认删除'"
      :danger="pendingAction?.kind === 'delete'"
      @close="pendingAction = null"
      @confirm="confirmPendingAction"
    />
  </section>
</template>
