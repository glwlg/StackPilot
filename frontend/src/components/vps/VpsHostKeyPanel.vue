<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Fingerprint, RefreshCw } from 'lucide-vue-next'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import VpsPublicKeyPanel from '@/components/vps/VpsPublicKeyPanel.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { CredentialStatus, HostKeyProbe, VpsServerRecord } from '@/types'

const props = defineProps<{ server: VpsServerRecord; issue?: boolean }>()
const emit = defineEmits<{ confirmed: [] }>()
const credential = ref<CredentialStatus | null>(null)
const loading = ref(false)
const probing = ref(false)
const confirming = ref(false)
const probe = ref<HostKeyProbe | null>(null)
const acknowledged = ref(false)
const error = ref('')
const success = ref(false)
let generation = 0

const statusLabel = computed(() => {
  if (loading.value) return '读取中'
  if (!credential.value?.configured) return '未配置 SSH 凭据'
  if (props.issue && !success.value) return '校验失败，请重新检测'
  const labels: Record<string, string> = { trusted: '已确认', pending_trust: '待确认', fingerprint_mismatch: '指纹不一致' }
  return labels[credential.value.host_key_status] || '待检测'
})
const trusted = computed(() => credential.value?.host_key_status === 'trusted' && (!props.issue || success.value))

async function load() {
  const current = ++generation
  credential.value = null
  probe.value = null
  acknowledged.value = false
  error.value = ''
  success.value = false
  probing.value = false
  confirming.value = false
  loading.value = true
  try {
    const result = await stackpilotApi.credentialStatus(props.server.id)
    if (current === generation) credential.value = result
  } catch (err) {
    if (current === generation) error.value = formatError(err)
  } finally {
    if (current === generation) loading.value = false
  }
}

async function detect() {
  const current = generation
  probing.value = true
  error.value = ''
  success.value = false
  acknowledged.value = false
  probe.value = null
  try {
    const result = await stackpilotApi.probeHostKey(props.server.id)
    if (current === generation) probe.value = result
  } catch (err) {
    if (current === generation) error.value = formatError(err)
  } finally {
    if (current === generation) probing.value = false
  }
}

async function confirm() {
  if (!probe.value || !acknowledged.value) return
  const current = generation
  confirming.value = true
  error.value = ''
  try {
    const result = await stackpilotApi.confirmHostKey(props.server.id, {
      fingerprint: probe.value.fingerprint,
      previous_fingerprint: probe.value.previous_fingerprint,
    })
    if (current !== generation) return
    credential.value = result
    probe.value = null
    success.value = true
    emit('confirmed')
  } catch (err) {
    if (current === generation) error.value = formatError(err)
  } finally {
    if (current === generation) confirming.value = false
  }
}

watch(() => [props.server.id, props.server.host, props.server.port], load, { immediate: true })
onBeforeUnmount(() => { generation++ })
</script>

<template>
  <section class="vps-host-key-panel">
    <div class="host-key-heading">
      <strong><Fingerprint :size="17" />SSH 主机指纹</strong>
      <StatusBadge :status="trusted ? 'available' : 'waiting_confirmation'" :label="statusLabel" />
      <button class="btn btn-small" type="button" :disabled="loading || probing || confirming || credential?.configured === false" @click="detect">
        <RefreshCw :size="14" />{{ probing ? '检测中' : '重新检测主机指纹' }}
      </button>
    </div>
    <p class="host-key-value mono">{{ credential?.host_key_fingerprint || '尚未保存主机指纹' }}</p>
    <p v-if="credential?.fingerprint" class="host-key-value mono">私钥指纹：{{ credential.fingerprint }}</p>
    <p v-if="!loading && credential?.configured === false">请先在服务器资产中配置 SSH 私钥。</p>
    <p v-else-if="success" class="host-key-success" role="status">主机指纹已确认，可重新执行检测或维护任务。</p>
    <p v-else>服务器重装或 SSH 主机密钥变更后，请重新检测并核对指纹，再确认更新。</p>
    <div v-if="error && !probe" class="alert alert-danger" role="alert">{{ error }}</div>
    <VpsPublicKeyPanel :server-id="server.id" :configured="Boolean(credential?.configured)" :loading="loading" />

    <ActionConfirmDialog
      :open="Boolean(probe)"
      :title="probe?.changed ? '确认更新 SSH 主机指纹' : '确认 SSH 主机指纹'"
      :message="`${server.name}（${server.host}:${server.port}）。请通过服务器控制台或可信渠道核对当前指纹；非预期变更可能意味着连接到了错误的服务器。`"
      :confirm-label="probe?.changed ? '信任新指纹并更新' : '信任此指纹'"
      :danger="probe?.changed"
      :busy="confirming"
      busy-label="正在校验并保存"
      :confirm-disabled="!acknowledged"
      @close="probe = null; error = ''"
      @confirm="confirm"
    >
      <div v-if="probe" class="host-key-comparison">
        <div><span>已保存指纹</span><strong class="mono">{{ probe.previous_fingerprint || '尚未保存' }}</strong></div>
        <div><span>当前服务器指纹</span><strong class="mono">{{ probe.fingerprint }}</strong></div>
        <p v-if="probe.changed" class="host-key-warning">新旧指纹不一致。确认后，后续 SSH 连接将校验新指纹。</p>
        <p v-else-if="probe.previous_fingerprint">当前指纹与已保存指纹一致。</p>
        <label class="host-key-ack"><input v-model="acknowledged" type="checkbox" :disabled="confirming" />我已核对指纹，确认这是目标服务器</label>
        <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      </div>
    </ActionConfirmDialog>
  </section>
</template>

<style scoped>
.vps-host-key-panel { display: grid; gap: 10px; min-width: 0; }
.host-key-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.host-key-heading > strong { display: flex; align-items: center; gap: 6px; }
.host-key-value, .host-key-comparison strong { overflow-wrap: anywhere; }
.vps-host-key-panel p { margin: 0; font-size: 13px; color: var(--text-secondary); }
.host-key-comparison { display: grid; gap: 16px; padding: 8px 0; }
.host-key-comparison > div { display: grid; gap: 6px; }
.host-key-comparison span { font-size: 12px; color: var(--text-secondary); }
.host-key-comparison strong { font-size: 13px; }
.host-key-ack { display: flex; align-items: flex-start; gap: 8px; font-size: 13px; }
.vps-host-key-panel .host-key-warning { color: var(--danger, #dc2626); }
.vps-host-key-panel .host-key-success { color: var(--success, #16a34a); }
</style>
