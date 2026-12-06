<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Check, Moon, RefreshCw, Sun } from 'lucide-vue-next'
import OpenClashOverwriteScripts from '@/components/openclash/OpenClashOverwriteScripts.vue'
import { useColorScheme } from '@/composables/useColorScheme'
import { formatError } from '@/services/api'
import { notifyError } from '@/services/notifications'
import { stackpilotApi } from '@/services/stackpilot'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const { effectiveScheme } = useColorScheme()
const darkFilterEnabled = ref(true)
const applyDarkInvert = computed(() => effectiveScheme.value === 'dark' && darkFilterEnabled.value)
const frame = ref<HTMLIFrameElement | null>(null)
const frameUrl = ref('')
const error = ref('')
const loading = ref(false)
const applying = ref(false)
const service = ref<{ running: boolean; subscription_proxy: string; operation: { state: string; message: string } } | null>(null)
const serviceError = ref('')
const frameHeight = ref(700)
let ticket = ''
let connected = false
let timeout: number | undefined
let statusTimer: number | undefined
let gatewayOrigin = ''

async function connect() {
  error.value = ''
  if (auth.user?.role !== 'admin') {
    error.value = '需要管理员权限'
    return
  }
  loading.value = true
  try {
    await disconnect()
    frameUrl.value = ''
    const embed = await stackpilotApi.openclashEmbedTicket()
    const gateway = new URL(embed.gateway_origin)
    if (gateway.origin !== embed.gateway_origin || gateway.origin === window.location.origin ||
        (window.location.protocol === 'https:' && gateway.protocol !== 'https:')) {
      throw new Error('OpenClash 网关地址无效')
    }
    gatewayOrigin = gateway.origin
    ticket = embed.ticket
    frameUrl.value = `${gatewayOrigin}/bootstrap`
    window.clearTimeout(timeout)
    timeout = window.setTimeout(() => {
      if (loading.value) {
        loading.value = false
        error.value = '无法连接 OpenClash 服务'
      }
    }, 15000)
  } catch (err) {
    loading.value = false
    error.value = formatError(err)
  }
}

async function disconnect() {
  if (!connected) return
  const response = await fetch(`${gatewayOrigin}/logout`, { method: 'POST', credentials: 'include', keepalive: true })
  if (!response.ok) throw new Error('OpenClash 会话退出失败')
  connected = false
}

async function refreshStatus() {
  if (auth.user?.role !== 'admin') return
  try {
    service.value = await stackpilotApi.openclashStatus()
    serviceError.value = ''
  } catch (err) {
    service.value = null
    serviceError.value = formatError(err)
  }
}

async function applyConfig() {
  applying.value = true
  try {
    await stackpilotApi.openclashApply()
  } catch (err) {
    serviceError.value = formatError(err)
  } finally {
    applying.value = false
    await refreshStatus()
  }
}

function receiveMessage(event: MessageEvent) {
  if (event.origin !== gatewayOrigin || event.source !== frame.value?.contentWindow) return
  if (event.data?.type === 'stackpilot-openclash-ready' && ticket) {
    frame.value?.contentWindow?.postMessage({ type: 'stackpilot-openclash-ticket', ticket }, gatewayOrigin)
    ticket = ''
  } else if (event.data?.type === 'stackpilot-openclash-connected') {
    connected = true
    loading.value = false
    window.clearTimeout(timeout)
  } else if (event.data?.type === 'stackpilot-openclash-error') {
    error.value = String(event.data.message || 'OpenClash 连接失败')
    loading.value = false
    window.clearTimeout(timeout)
  } else if (event.data?.type === 'stackpilot-openclash-size') {
    const height = Number(event.data.height)
    if (Number.isFinite(height) && height >= 100 && height <= 100000) frameHeight.value = Math.max(500, height)
  }
}

onMounted(() => {
  window.addEventListener('message', receiveMessage)
  void connect()
  void refreshStatus()
  statusTimer = window.setInterval(refreshStatus, 5000)
})
onBeforeUnmount(() => {
  window.removeEventListener('message', receiveMessage)
  window.clearTimeout(timeout)
  window.clearInterval(statusTimer)
  void disconnect().catch((err) => notifyError(formatError(err)))
})
</script>

<template>
  <div class="openclash-page">
    <header class="openclash-header">
      <div class="openclash-header-info">
        <h1>OpenClash</h1>
        <span v-if="service" class="openclash-status" :class="{ stopped: !service.running }">
          <span aria-hidden="true"></span>Mihomo {{ service.running ? '运行中' : '已停止' }}
        </span>
        <span v-if="service" class="openclash-route">订阅出口：{{ service.subscription_proxy }}</span>
        <OpenClashOverwriteScripts v-if="auth.user?.role === 'admin'" />
      </div>
      <div class="openclash-header-actions">
        <button
          v-if="effectiveScheme === 'dark'"
          class="oc-button"
          type="button"
          :title="darkFilterEnabled ? '切换回 OpenClash 原始亮色视图' : '开启深色自适应护眼滤镜'"
          @click="darkFilterEnabled = !darkFilterEnabled"
        >
          <Sun v-if="darkFilterEnabled" :size="14" aria-hidden="true" />
          <Moon v-else :size="14" aria-hidden="true" />
          {{ darkFilterEnabled ? '原始亮色' : '深色适配' }}
        </button>
        <button class="oc-button" type="button" :disabled="loading" @click="connect">
          <RefreshCw :size="14" aria-hidden="true" />重新连接
        </button>
        <button class="oc-button oc-button-primary" type="button" :disabled="applying || !service" @click="applyConfig">
          <Check :size="14" aria-hidden="true" />{{ applying ? '正在应用…' : '应用配置' }}
        </button>
      </div>
    </header>
    <div v-if="service?.operation.message || serviceError || loading || error" class="openclash-feedback" aria-live="polite">
      <p v-if="service?.operation.message" class="openclash-op-note">{{ service.operation.message }}</p>
      <p v-if="serviceError" class="alert alert-danger">{{ serviceError }}</p>
      <p v-if="loading" class="openclash-op-note">正在连接 OpenClash…</p>
      <p v-if="error" class="alert alert-danger">{{ error }}</p>
    </div>
    <div class="openclash-frame-shell">
      <iframe
        v-if="frameUrl"
        ref="frame"
        :src="frameUrl"
        title="OpenClash"
        sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-downloads"
        class="openclash-frame"
        :class="{ 'is-dark-adapted': applyDarkInvert }"
        :style="{ height: `${frameHeight}px` }"
      />
    </div>
  </div>
</template>

<style scoped>
.openclash-page { min-width: 0; }
.openclash-header { display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 16px 24px; border-bottom: 1px solid var(--line); background: var(--surface-solid); }
.openclash-header-info, .openclash-header-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; min-width: 0; }
.openclash-header-info h1 { margin: 0; color: var(--text); font-size: 21px; font-weight: 600; letter-spacing: -.02em; }
.openclash-status, .openclash-route { display: inline-flex; align-items: center; gap: 6px; padding: 4px 9px; border: 1px solid color-mix(in oklab, var(--success) 30%, transparent); border-radius: 999px; background: var(--success-soft); color: var(--success-text); font-size: 12px; font-weight: 600; }
.openclash-status > span { width: 6px; height: 6px; border-radius: 50%; background: var(--success); }
.openclash-status.stopped { border-color: var(--line); background: var(--surface-soft); color: var(--muted); }
.openclash-status.stopped > span { background: var(--muted); }
.openclash-route { border-color: var(--line); background: var(--surface-subtle); color: var(--text-secondary); font-weight: 500; }
.openclash-header-actions { flex: 0 0 auto; gap: 8px; }
.oc-button { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 34px; padding: 6px 12px; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface-solid); color: var(--text); font-size: 13px; font-weight: 500; white-space: nowrap; }
.oc-button:hover { border-color: var(--line-strong); background: var(--surface-soft); }
.oc-button-primary { border-color: var(--primary); background: var(--primary); color: var(--on-primary); }
.oc-button-primary:hover { border-color: var(--primary-strong); background: var(--primary-strong); }
.openclash-feedback { display: grid; gap: 6px; padding: 10px 24px 0; color: var(--muted); }
.openclash-feedback p { margin: 0; font-size: 12.5px; }
.openclash-op-note { color: var(--muted); }
.openclash-frame-shell { padding: 12px 24px 24px; }
.openclash-frame {
  display: block;
  width: 100%;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface-solid);
  overflow: hidden;
  transition: filter 0.2s var(--ease);
}
.openclash-frame.is-dark-adapted {
  filter: invert(0.915) hue-rotate(180deg) contrast(0.95) brightness(0.96);
}
@media (max-width: 850px) {
  .openclash-header { flex-wrap: wrap; padding: 14px 16px; }
  .openclash-header-actions { width: 100%; }
  .openclash-feedback { padding: 10px 16px 0; }
  .openclash-frame-shell { padding: 10px 16px 16px; }
}
</style>
