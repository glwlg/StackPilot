<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import { Plug, PlugZap, RefreshCw, Trash2 } from 'lucide-vue-next'
import '@xterm/xterm/css/xterm.css'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { containerBadgeStatus, containerStatusLabel } from '@/components/docker/containerStatus'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useAuthStore } from '@/stores/auth'
import { useTargetStore } from '@/stores/target'
import type { DockerContainer } from '@/types'

type ConnectionState = 'idle' | 'connecting' | 'connected' | 'disconnecting' | 'closed' | 'failed'
type TerminalDisposable = { dispose: () => void }
type TerminalMessage =
  | { type: 'status'; status: 'connecting' | 'connected'; container_name?: string; shell?: string }
  | { type: 'output'; data: string }
  | { type: 'error'; message: string }
  | { type: 'closed'; exit_code?: number | null }

const route = useRoute()
const auth = useAuthStore()
const target = useTargetStore()
const detail = ref<DockerContainer | null>(null)
const workdir = ref('')
const user = ref('')
const error = ref('')
const loading = ref(true)
const connectionState = ref<ConnectionState>('idle')
const terminalHost = ref<HTMLElement | null>(null)
const socket = ref<WebSocket | null>(null)
const terminal = ref<Terminal | null>(null)
const shell = ref('')
let fitAddon: FitAddon | null = null
let manualDisconnect = false
const terminalDisposables: TerminalDisposable[] = []

const isConnected = computed(() => connectionState.value === 'connected')
const isBusy = computed(() => connectionState.value === 'connecting' || connectionState.value === 'disconnecting')
const statusLabel = computed(() => {
  const labels: Record<ConnectionState, string> = {
    idle: '未连接',
    connecting: '连接中',
    connected: '已连接',
    disconnecting: '断开中',
    closed: '已断开',
    failed: '连接失败',
  }
  return labels[connectionState.value]
})
const statusKind = computed(() => {
  if (connectionState.value === 'connected') return 'available'
  if (connectionState.value === 'connecting' || connectionState.value === 'disconnecting') return 'checking'
  if (connectionState.value === 'failed') return 'danger'
  return 'info'
})
const connectionOptionsSummary = computed(() => {
  const currentWorkdir = workdir.value.trim() || '默认目录'
  const currentUser = user.value.trim() || '默认用户'
  return `${currentWorkdir} · ${currentUser}`
})
const shellLabel = computed(() => shell.value || 'zsh / bash / sh')
const connectBlockedReason = computed(() => {
  if (loading.value) return '正在加载容器详情。'
  if (error.value) return '需要先恢复容器详情。'
  if (!detail.value) return '需要先加载容器。'
  if (auth.user?.role !== 'admin') return '需要管理员权限。'
  if (!target.scope) return '请选择单台 Docker 目标服务器。'
  if (detail.value.status !== 'running') return '容器当前不是运行状态。'
  if (isBusy.value || isConnected.value) return '终端会话已打开。'
  return ''
})
const canConnect = computed(() => !connectBlockedReason.value)

async function load() {
  error.value = ''
  loading.value = true
  try {
    detail.value = await stackpilotApi.container(String(route.params.id), target.scope)
  } catch (err) {
    detail.value = null
    error.value = formatError(err)
  } finally {
    loading.value = false
    await nextTick()
    ensureTerminal()
  }
}

async function connectTerminal() {
  if (!canConnect.value) {
    writeLine(connectBlockedReason.value)
    return
  }
  const token = localStorage.getItem('stackpilot_token') || ''
  if (!token) {
    error.value = '请先登录。'
    writeLine(error.value)
    connectionState.value = 'failed'
    return
  }
  ensureTerminal()
  fitTerminal()
  resetTerminal()
  manualDisconnect = false
  connectionState.value = 'connecting'
  shell.value = ''
  writeLine('正在连接容器 shell...')
  const ws = new WebSocket(buildTerminalUrl(token))
  socket.value = ws
  ws.onmessage = (event) => handleSocketMessage(event)
  ws.onerror = () => {
    if (connectionState.value !== 'disconnecting') {
      connectionState.value = 'failed'
      writeLine('终端连接失败，请刷新容器状态后重试。')
    }
  }
  ws.onclose = () => {
    socket.value = null
    if (manualDisconnect) {
      connectionState.value = 'closed'
      shell.value = ''
      writeLine('终端已断开。')
      return
    }
    if (connectionState.value === 'connecting' || connectionState.value === 'connected') {
      connectionState.value = 'closed'
      shell.value = ''
      writeLine('终端会话已关闭。')
    }
  }
}

function disconnectTerminal() {
  manualDisconnect = true
  connectionState.value = 'disconnecting'
  shell.value = ''
  const activeSocket = socket.value
  if (activeSocket && activeSocket.readyState === WebSocket.OPEN) {
    activeSocket.send(JSON.stringify({ type: 'close' }))
  }
  activeSocket?.close()
  socket.value = null
  connectionState.value = 'closed'
}

function clearTerminal() {
  terminal.value?.clear()
}

function ensureTerminal() {
  if (terminal.value || !terminalHost.value) return
  const instance = new Terminal({
    convertEol: true,
    cursorBlink: true,
    fontFamily: '"JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", monospace',
    fontSize: 13,
    lineHeight: 1.35,
    scrollback: 6000,
    theme: {
      background: '#111827',
      foreground: '#d1fae5',
      cursor: '#22d3ee',
      selectionBackground: '#1d4ed8',
      black: '#020617',
      blue: '#60a5fa',
      cyan: '#22d3ee',
      green: '#34d399',
      magenta: '#c084fc',
      red: '#f87171',
      white: '#e5e7eb',
      yellow: '#facc15',
    },
  })
  fitAddon = new FitAddon()
  instance.loadAddon(fitAddon)
  instance.open(terminalHost.value)
  terminalDisposables.push(
    instance.onData((data) => {
      const activeSocket = socket.value
      if (activeSocket?.readyState === WebSocket.OPEN && connectionState.value === 'connected') {
        activeSocket.send(JSON.stringify({ type: 'input', data }))
      }
    }),
    instance.onResize((size) => {
      const activeSocket = socket.value
      if (activeSocket?.readyState === WebSocket.OPEN) {
        activeSocket.send(JSON.stringify({ type: 'resize', cols: size.cols, rows: size.rows }))
      }
    }),
  )
  terminal.value = instance
  fitTerminal()
  writeLine('点击“连接终端”打开容器 shell。')
}

function resetTerminal() {
  terminal.value?.reset()
}

function fitTerminal() {
  void nextTick(() => {
    try {
      fitAddon?.fit()
    } catch {
      return
    }
  })
}

function focusTerminal() {
  terminal.value?.focus()
}

function handleSocketMessage(event: MessageEvent<string>) {
  let payload: TerminalMessage
  try {
    payload = JSON.parse(event.data) as TerminalMessage
  } catch {
    return
  }
  if (payload.type === 'status') {
    if (payload.status === 'connected') {
      connectionState.value = 'connected'
      shell.value = payload.shell || ''
      writeLine(`已连接 ${payload.container_name || detail.value?.name || '容器'} ${shell.value || 'shell'}`)
      focusTerminal()
    }
    return
  }
  if (payload.type === 'output') {
    terminal.value?.write(payload.data)
    return
  }
  if (payload.type === 'error') {
    error.value = payload.message
    connectionState.value = 'failed'
    shell.value = ''
    writeLine(payload.message)
    return
  }
  if (payload.type === 'closed') {
    connectionState.value = 'closed'
    shell.value = ''
    const codeText = typeof payload.exit_code === 'number' ? `，退出码 ${payload.exit_code}` : ''
    writeLine(`终端会话已结束${codeText}。`)
  }
}

function buildTerminalUrl(token: string) {
  const params = new URLSearchParams({
    token,
    cols: String(terminal.value?.cols || 120),
    rows: String(terminal.value?.rows || 30),
  })
  if (workdir.value.trim()) params.set('workdir', workdir.value.trim())
  if (user.value.trim()) params.set('user', user.value.trim())
  if (target.scopeQuery) params.set('target_scope', target.scopeQuery)
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const containerId = encodeURIComponent(String(route.params.id))
  return `${protocol}//${window.location.host}/api/docker/containers/${containerId}/terminal?${params.toString()}`
}

function writeLine(text: string) {
  if (!text) return
  terminal.value?.writeln(`\x1b[36m${text}\x1b[0m`)
}

function handleWindowResize() {
  fitTerminal()
}

onMounted(async () => {
  await load()
  window.addEventListener('resize', handleWindowResize)
})

watch(() => target.scopeQuery, () => {
  if (isConnected.value || isBusy.value) disconnectTerminal()
  void load()
})

onBeforeUnmount(() => {
  manualDisconnect = true
  const activeSocket = socket.value
  if (activeSocket?.readyState === WebSocket.OPEN) activeSocket.send(JSON.stringify({ type: 'close' }))
  activeSocket?.close()
  terminalDisposables.splice(0).forEach((item) => item.dispose())
  terminal.value?.dispose()
  window.removeEventListener('resize', handleWindowResize)
})
</script>

<template>
  <section class="page terminal-page">
    <PageHeader :title="detail ? `${detail.name} 终端` : '容器终端'" description="连接容器 shell，实时查看输出并输入命令。">
      <button class="btn" type="button" @click="load"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>

    <div v-if="detail" class="metric-grid terminal-status-grid">
      <section class="metric-card"><div><div class="metric-label">状态</div><div class="metric-value"><StatusBadge :status="containerBadgeStatus(detail)" :label="containerStatusLabel(detail)" /></div></div></section>
      <section class="metric-card"><div><div class="metric-label">连接</div><div class="metric-value"><StatusBadge :status="statusKind" :label="statusLabel" /></div></div></section>
      <section class="metric-card"><div><div class="metric-label">Shell</div><div class="metric-value metric-value-sm">{{ shellLabel }}</div></div></section>
      <section class="metric-card"><div><div class="metric-label">容器</div><div class="metric-value metric-value-sm">{{ detail.short_id }}</div></div></section>
    </div>
    <div v-if="detail" class="terminal-status-summary">
      <StatusBadge :status="containerBadgeStatus(detail)" :label="containerStatusLabel(detail)" />
      <span>{{ statusLabel }}</span>
      <span class="mono">{{ shellLabel }}</span>
      <span class="mono text-ellipsis">{{ detail.short_id }}</span>
    </div>

    <section class="panel terminal-panel">
      <div class="panel-header">
        <h2 class="panel-title">终端会话</h2>
        <div class="toolbar">
          <StatusBadge :status="statusKind" :label="statusLabel" />
          <button v-if="!isConnected && !isBusy" class="btn btn-primary" type="button" :disabled="!canConnect" @click="connectTerminal">
            <PlugZap :size="16" />
            连接终端
          </button>
          <button v-else class="btn" type="button" :disabled="connectionState === 'disconnecting'" @click="disconnectTerminal">
            <Plug :size="16" />
            断开
          </button>
          <button class="btn" type="button" @click="clearTerminal"><Trash2 :size="16" />清屏</button>
        </div>
      </div>
      <div class="panel-body terminal-layout">
        <div class="terminal-options terminal-options-desktop">
          <div class="field">
            <label>工作目录</label>
            <input v-model="workdir" class="input" placeholder="/app" :disabled="isConnected || isBusy" />
          </div>
          <div class="field">
            <label>用户</label>
            <input v-model="user" class="input" placeholder="root" :disabled="isConnected || isBusy" />
          </div>
          <StatusBadge :status="canConnect ? 'available' : 'warning'" :label="canConnect ? '可连接' : connectBlockedReason" />
        </div>
        <div ref="terminalHost" class="terminal-xterm-host" @click="focusTerminal"></div>
        <details class="terminal-connection-options terminal-options-mobile">
          <summary>
            <span>连接选项</span>
            <span class="muted">{{ connectionOptionsSummary }}</span>
          </summary>
          <div class="terminal-options">
            <div class="field">
              <label>工作目录</label>
              <input v-model="workdir" class="input" placeholder="/app" :disabled="isConnected || isBusy" />
            </div>
            <div class="field">
              <label>用户</label>
              <input v-model="user" class="input" placeholder="root" :disabled="isConnected || isBusy" />
            </div>
            <StatusBadge :status="canConnect ? 'available' : 'warning'" :label="canConnect ? '可连接' : connectBlockedReason" />
          </div>
        </details>
      </div>
    </section>
  </section>
</template>
