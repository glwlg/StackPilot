<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import { Copy, Plug, PlugZap, RefreshCw, Trash2 } from 'lucide-vue-next'
import '@xterm/xterm/css/xterm.css'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { useAuthStore } from '@/stores/auth'
import { useTargetStore } from '@/stores/target'
import { targetScopeParam } from '@/services/stackpilot'

type ConnectionState = 'idle' | 'connecting' | 'connected' | 'disconnecting' | 'closed' | 'failed'
type TerminalDisposable = { dispose: () => void }
type TerminalMessage =
  | { type: 'status'; status: 'connecting' | 'connected'; shell?: string; cwd?: string; user?: string; pid?: number; target?: { id: number; name: string; host: string } }
  | { type: 'output'; data: string }
  | { type: 'error'; message: string }
  | { type: 'closed'; exit_code?: number | null }
  | { type: 'risk_confirmation_required'; message: string; command: string }

const auth = useAuthStore()
const target = useTargetStore()
const workdir = ref('')
const error = ref('')
const connectionState = ref<ConnectionState>('idle')
const terminalHost = ref<HTMLElement | null>(null)
const socket = ref<WebSocket | null>(null)
const terminal = ref<Terminal | null>(null)
const shell = ref('')
const cwd = ref('')
const executionUser = ref('')
const pid = ref<number | null>(null)
const copiedField = ref('')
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
const connectBlockedReason = computed(() => {
  if (auth.user?.role !== 'admin') return '需要管理员权限。'
  if (!target.scope) return '请选择目标服务器。'
  if (target.isMultiTarget) return '系统终端需要单台目标。'
  if (isBusy.value || isConnected.value) return '系统终端会话已打开。'
  return ''
})
const canConnect = computed(() => !connectBlockedReason.value)
const connectionOptionsSummary = computed(() => workdir.value.trim() || cwd.value || '服务工作目录')
const effectiveUserLabel = computed(() => executionUser.value || '连接后显示')
const shellLabel = computed(() => shell.value || 'zsh / bash / sh')
const permissionWarning = computed(() =>
  executionUser.value
    ? `当前会话以 ${executionUser.value} 执行。请确认目标路径和命令影响。`
    : '连接后会显示实际执行用户。高风险命令需要通过确认流程执行。',
)
const activeWorkdirLabel = computed(() => cwd.value || connectionOptionsSummary.value)

async function refreshTerminal() {
  error.value = ''
  await nextTick()
  ensureTerminal()
  fitTerminal()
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
  cwd.value = ''
  executionUser.value = ''
  pid.value = null
    writeLine('正在连接目标终端...')
  const ws = new WebSocket(buildTerminalUrl(token))
  socket.value = ws
  ws.onmessage = (event) => handleSocketMessage(event)
  ws.onerror = () => {
    if (connectionState.value !== 'disconnecting') {
      connectionState.value = 'failed'
      clearSessionMetrics()
      writeLine('目标终端连接失败，请刷新后重试。')
    }
  }
  ws.onclose = () => {
    socket.value = null
    if (manualDisconnect) {
      connectionState.value = 'closed'
      clearSessionMetrics()
      writeLine('目标终端已断开。')
      return
    }
    if (connectionState.value === 'connecting' || connectionState.value === 'connected') {
      connectionState.value = 'closed'
      clearSessionMetrics()
      writeLine('目标终端会话已关闭。')
    }
  }
}

function disconnectTerminal() {
  manualDisconnect = true
  connectionState.value = 'disconnecting'
  clearSessionMetrics()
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

function clearSessionMetrics() {
  shell.value = ''
  cwd.value = ''
  executionUser.value = ''
  pid.value = null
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
  writeLine('点击“连接终端”打开目标 shell。')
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
      cwd.value = payload.cwd || ''
      executionUser.value = payload.user || ''
      pid.value = typeof payload.pid === 'number' ? payload.pid : null
      writeLine(`已连接 ${payload.target?.name || target.targetLabel} · ${shell.value || 'shell'}`)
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
    clearSessionMetrics()
    writeLine(payload.message)
    return
  }
  if (payload.type === 'risk_confirmation_required') {
    error.value = payload.message
    writeLine(payload.message)
    return
  }
  if (payload.type === 'closed') {
    connectionState.value = 'closed'
    clearSessionMetrics()
    const codeText = typeof payload.exit_code === 'number' ? `，退出码 ${payload.exit_code}` : ''
    writeLine(`目标终端会话已结束${codeText}。`)
  }
}

function buildTerminalUrl(token: string) {
  const params = new URLSearchParams({
    token,
    cols: String(terminal.value?.cols || 120),
    rows: String(terminal.value?.rows || 30),
  })
  if (workdir.value.trim()) params.set('workdir', workdir.value.trim())
  const targetScope = targetScopeParam(target.scope)
  if (targetScope) params.set('target_scope', targetScope)
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}/api/system/terminal?${params.toString()}`
}

function writeLine(text: string) {
  if (!text) return
  const instance = terminal.value
  if (!instance) return
  if (instance.buffer.active.cursorX > 0) {
    instance.write('\r\n')
  }
  instance.writeln(`\x1b[36m${text}\x1b[0m`)
}

async function copyValue(label: string, value: string) {
  if (!value) return
  try {
    await navigator.clipboard.writeText(value)
    copiedField.value = label
    window.setTimeout(() => {
      if (copiedField.value === label) copiedField.value = ''
    }, 1800)
  } catch {
    error.value = '复制失败，请手动选择文本。'
  }
}

function handleWindowResize() {
  fitTerminal()
}

onMounted(async () => {
  await refreshTerminal()
  window.addEventListener('resize', handleWindowResize)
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
    <PageHeader title="系统终端" description="连接当前目标服务器，执行交互式命令。">
      <button class="btn" type="button" @click="refreshTerminal"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div class="alert alert-warning">
      <strong>执行权限</strong>
      <span>{{ permissionWarning }}</span>
    </div>

    <div class="metric-grid terminal-status-grid">
      <section class="metric-card"><div><div class="metric-label">连接</div><div class="metric-value"><StatusBadge :status="statusKind" :label="statusLabel" /></div></div></section>
      <section class="metric-card"><div><div class="metric-label">执行用户</div><div class="metric-value terminal-metric-text mono">{{ effectiveUserLabel }}</div></div></section>
      <section class="metric-card"><div><div class="metric-label">Shell</div><div class="metric-value terminal-metric-text">{{ shellLabel }}</div></div></section>
      <section class="metric-card terminal-path-card">
        <div>
          <div class="metric-label">工作目录</div>
          <div class="terminal-path-row">
            <code class="terminal-path-text" :title="activeWorkdirLabel">{{ activeWorkdirLabel }}</code>
            <button class="btn btn-small" type="button" @click="copyValue('cwd', activeWorkdirLabel)">
              <Copy :size="14" />
              {{ copiedField === 'cwd' ? '已复制' : '复制' }}
            </button>
          </div>
        </div>
      </section>
      <section class="metric-card"><div><div class="metric-label">PID</div><div class="metric-value terminal-metric-text">{{ pid || '--' }}</div></div></section>
    </div>
    <div class="terminal-status-summary">
      <StatusBadge :status="statusKind" :label="statusLabel" />
      <span class="mono text-ellipsis">{{ effectiveUserLabel }}</span>
      <span class="mono text-ellipsis">{{ shellLabel }}</span>
      <span class="mono text-ellipsis">{{ activeWorkdirLabel }}</span>
    </div>

    <TargetCapabilityGate capability="ssh" single>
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
        <div class="terminal-options terminal-options-desktop system-terminal-options">
          <div class="field">
            <label>工作目录</label>
            <input v-model="workdir" class="input" placeholder="默认服务工作目录" :disabled="isConnected || isBusy" />
          </div>
          <StatusBadge :status="canConnect ? 'available' : 'warning'" :label="canConnect ? '可连接' : connectBlockedReason" />
        </div>
        <div ref="terminalHost" class="terminal-xterm-host" @click="focusTerminal"></div>
        <details class="terminal-connection-options terminal-options-mobile">
          <summary>
            <span>连接选项</span>
            <span class="muted">{{ connectionOptionsSummary }}</span>
          </summary>
          <div class="terminal-options system-terminal-options">
            <div class="field">
              <label>工作目录</label>
              <input v-model="workdir" class="input" placeholder="默认服务工作目录" :disabled="isConnected || isBusy" />
            </div>
            <StatusBadge :status="canConnect ? 'available' : 'warning'" :label="canConnect ? '可连接' : connectBlockedReason" />
          </div>
        </details>
      </div>
    </section>
    </TargetCapabilityGate>
  </section>
</template>
