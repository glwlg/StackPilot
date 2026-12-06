<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import ConfirmDialog from '@/components/shared/ConfirmDialog.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import DerpChangeDialog from '@/components/derp/DerpChangeDialog.vue'
import DerpIsolation from '@/components/derp/DerpIsolation.vue'
import DerpKeyDiff from '@/components/derp/DerpKeyDiff.vue'
import DerpShell from '@/components/derp/DerpShell.vue'
import { changeKindLabel, changeStatusLabel, changeStatusTone, compareLabel, compareTone } from '@/components/derp/labels'
import { useDerp } from '@/composables/useDerp'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { DerpChange, DerpServerCandidate } from '@/types'

const { relay, error, notice, busy, isAdmin, fetchChanges, saveSource, dismissChange } = useDerp()
const changes = ref<DerpChange[]>([])
const servers = ref<DerpServerCandidate[]>([])
const pageLoading = ref(false)
const sourceKind = ref<'none' | 'local' | 'ssh_status' | 'api'>('none')
const sourceServerId = ref<number | ''>('')
const tailnet = ref('')
const apiKey = ref('')
const selected = ref<DerpChange | null>(null)
const confirmOpen = ref(false)
const dismissOpen = ref(false)

const ordered = computed(() => [...changes.value].sort((left, right) => Number(left.status !== 'pending') - Number(right.status !== 'pending') || right.id - left.id))
const sourceReady = computed(() => {
  if (sourceKind.value === 'ssh_status') return Boolean(sourceServerId.value)
  if (sourceKind.value === 'api') return Boolean(tailnet.value.trim()) && (Boolean(apiKey.value.trim()) || Boolean(relay.value?.tailscale_source.api_key_configured))
  return true
})

watch(
  () => relay.value?.id,
  () => {
    const source = relay.value?.tailscale_source
    const kind = source?.kind
    sourceKind.value = kind === 'ssh_status' || kind === 'api' || kind === 'local' ? kind : 'none'
    sourceServerId.value = source?.server_id || ''
    tailnet.value = source?.tailnet || ''
    apiKey.value = ''
    void load()
  },
  { immediate: true },
)

onMounted(async () => {
  try {
    servers.value = (await stackpilotApi.derpServers()).filter((item) => item.ssh_ready)
  } catch (err) {
    error.value = formatError(err)
  }
})

async function load() {
  if (!relay.value) {
    changes.value = []
    return
  }
  pageLoading.value = true
  try {
    changes.value = await fetchChanges()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    pageLoading.value = false
  }
}

async function save() {
  try {
    await saveSource({
      kind: sourceKind.value,
      server_id: sourceKind.value === 'ssh_status' ? Number(sourceServerId.value) : null,
      tailnet: sourceKind.value === 'api' ? tailnet.value.trim() : null,
      api_key: sourceKind.value === 'api' ? apiKey.value : null,
    })
    apiKey.value = ''
    notice.value = '设备数据源已保存'
    await load()
  } catch {
    // Shared alert shows the failure.
  }
}

function openConfirm(change: DerpChange) {
  selected.value = change
  error.value = ''
  confirmOpen.value = true
}

function openDismiss(change: DerpChange) {
  selected.value = change
  error.value = ''
  dismissOpen.value = true
}

async function doDismiss() {
  if (!selected.value) return
  try {
    await dismissChange(selected.value.id)
    notice.value = '已忽略，授权没有变化'
    dismissOpen.value = false
    await load()
  } catch {
    // Shared alert shows the failure.
  }
}
</script>

<template>
  <DerpShell title="公钥变更" description="公钥变化需要确认后才会更新授权。" @reload="load">
    <template v-if="relay">
      <div v-if="relay.compare_status === '无法核对' || relay.compare_status === 'pending'" class="alert alert-warning">
        <StatusBadge :status="compareTone(relay.compare_status)" :label="compareLabel(relay.compare_status)" />
        <span>{{ relay.compare_detail }}</span>
      </div>
      <div v-else-if="relay.compare_status === 'normal'" class="alert">
        <StatusBadge status="normal" label="已核对" />
        <span>{{ relay.compare_detail }}</span>
      </div>
      <p v-else class="muted">未接入设备数据源，不会发现公钥变更。</p>
      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">设备数据源</h2></div>
        <div class="panel-body stack-sm">
          <div class="form-grid">
            <div class="field">
              <label>来源</label>
              <select v-model="sourceKind" class="select" :disabled="!isAdmin || busy">
                <option value="none">不接入</option>
                <option value="local">本机 Tailscale</option>
                <option value="ssh_status">SSH 服务器上的 Tailscale</option>
                <option value="api">Tailscale API</option>
              </select>
            </div>
            <div v-if="sourceKind === 'ssh_status'" class="field">
              <label>服务器</label>
              <select v-model="sourceServerId" class="select" :disabled="!isAdmin || busy">
                <option value="">选择服务器</option>
                <option v-for="server in servers" :key="server.id" :value="server.id">{{ server.name }} · {{ server.host }}</option>
              </select>
            </div>
            <template v-if="sourceKind === 'api'">
              <div class="field">
                <label>Tailnet</label>
                <input v-model="tailnet" class="input" :disabled="!isAdmin || busy" />
              </div>
              <div class="field">
                <label>API 密钥</label>
                <input v-model="apiKey" class="input" type="password" autocomplete="off" :placeholder="relay.tailscale_source.api_key_configured ? '已保存，留空则不更换' : ''" :disabled="!isAdmin || busy" />
              </div>
            </template>
          </div>
          <p v-if="sourceKind === 'local'" class="muted">读取这台服务器上的 Tailscale 设备公钥。未授权的设备不会自动加入白名单。</p>
          <div v-if="isAdmin">
            <button class="btn btn-primary" type="button" :disabled="busy || !sourceReady" @click="save">保存</button>
          </div>
        </div>
      </section>
      <StateBlock v-if="pageLoading && !changes.length" title="正在读取待确认项" />
      <StateBlock v-else-if="!ordered.length" title="没有待确认的公钥变更" />
      <section v-else class="stack-sm">
        <article v-for="change in ordered" :key="change.id" class="panel">
          <div class="panel-header">
            <h2 class="panel-title">{{ change.title }}</h2>
            <StatusBadge :status="changeStatusTone(change.status)" :label="changeStatusLabel(change.status)" />
          </div>
          <div class="panel-body stack-sm">
            <p class="muted">{{ changeKindLabel(change.kind) }}</p>
            <DerpKeyDiff :before="change.before" :after="change.after" />
            <div v-if="isAdmin && change.status === 'pending'" class="derp-row-actions">
              <button class="btn btn-small" type="button" @click="openDismiss(change)">忽略</button>
              <button class="btn btn-small btn-primary" type="button" @click="openConfirm(change)">确认</button>
            </div>
          </div>
        </article>
      </section>
      <DerpIsolation />
      <DerpChangeDialog :open="confirmOpen" :change="selected" @close="confirmOpen = false" @done="load" />
      <ConfirmDialog
        :open="dismissOpen"
        title="忽略这项变更"
        message="忽略后不会修改授权，同一项也不会反复出现。"
        confirm-label="忽略"
        :busy="busy"
        @close="dismissOpen = false"
        @confirm="doDismiss"
      />
    </template>
  </DerpShell>
</template>

<style scoped>
.derp-row-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
