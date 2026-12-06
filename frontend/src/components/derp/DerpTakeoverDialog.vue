<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { CredentialStatus, DerpServerCandidate } from '@/types'
import { useDerp } from '@/composables/useDerp'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: []; done: [] }>()
const { busy, error, notice, takeover, relays } = useDerp()

const servers = ref<DerpServerCandidate[]>([])
const serversError = ref('')
const loadingServers = ref(false)
const selectedId = ref<number | null>(null)
const credential = ref<CredentialStatus | null>(null)
const credentialError = ref('')
const checkingCredential = ref(false)
const region = ref('')
const publicHost = ref('')
const derpPort = ref('')
const stunPort = ref('')
const derperUnit = ref('derper.service')
const admissionUnit = ref('derper-admission.service')
const whitelistPath = ref('/etc/derper-admission/allowed-keys.json')

const selected = computed(() => servers.value.find((item) => item.id === selectedId.value) || null)
const takenServerIds = computed(() => new Set(relays.value.map((item) => item.server_id)))
const availableServers = computed(() => servers.value.filter((item) => item.ssh_ready && !takenServerIds.value.has(item.id)))
const credentialReady = computed(() => {
  const status = credential.value
  return Boolean(status?.configured && ['available', 'pending_host_key'].includes(status.status))
})
const canSubmit = computed(() => {
  if (!selected.value?.ssh_ready || takenServerIds.value.has(selected.value.id) || !credentialReady.value || checkingCredential.value || busy.value) return false
  const derp = Number(derpPort.value)
  const stun = Number(stunPort.value)
  return Boolean(publicHost.value.trim()) && derp >= 1 && derp <= 65535 && stun >= 1 && stun <= 65535
})

watch(
  () => props.open,
  (open) => {
    if (!open) return
    error.value = ''
    region.value = ''
    void loadServers()
  },
)

function applyServer(server: DerpServerCandidate) {
  if (server.preset) {
    publicHost.value = server.preset.public_host
    derpPort.value = String(server.preset.derp_port)
    stunPort.value = String(server.preset.stun_port)
    derperUnit.value = server.preset.derper_unit
    admissionUnit.value = server.preset.admission_unit
    whitelistPath.value = server.preset.whitelist_path
    return
  }
  publicHost.value = server.host
  derpPort.value = ''
  stunPort.value = ''
  derperUnit.value = 'derper.service'
  admissionUnit.value = 'derper-admission.service'
  whitelistPath.value = '/etc/derper-admission/allowed-keys.json'
}

async function inspect(server: DerpServerCandidate) {
  credential.value = null
  credentialError.value = ''
  if (!server.ssh_ready) return
  checkingCredential.value = true
  try {
    credential.value = await stackpilotApi.credentialStatus(server.id)
  } catch (err) {
    credentialError.value = formatError(err)
  } finally {
    checkingCredential.value = false
  }
}

async function loadServers() {
  loadingServers.value = true
  serversError.value = ''
  try {
    servers.value = await stackpilotApi.derpServers()
    const preferred = availableServers.value.find((item) => item.rainyun) || availableServers.value[0]
    selectedId.value = preferred?.id ?? null
    if (preferred) {
      applyServer(preferred)
      await inspect(preferred)
    }
  } catch (err) {
    serversError.value = formatError(err)
  } finally {
    loadingServers.value = false
  }
}

function taken(server: DerpServerCandidate) {
  return takenServerIds.value.has(server.id)
}

async function choose(server: DerpServerCandidate) {
  if (!server.ssh_ready || taken(server) || busy.value) return
  selectedId.value = server.id
  applyServer(server)
  await inspect(server)
}

async function submit() {
  if (!selected.value || !canSubmit.value) return
  const regionText = region.value.trim()
  const regionId = regionText ? Number(regionText) : undefined
  if (regionText && (!regionId || regionId < 1 || regionId > 65535)) {
    error.value = '区域编号无效'
    return
  }
  try {
    const next = await takeover({
      server_id: selected.value.id,
      name: selected.value.rainyun ? `${selected.value.name} DERP` : undefined,
      public_host: publicHost.value.trim(),
      derp_port: Number(derpPort.value),
      stun_port: Number(stunPort.value),
      derp_region_id: regionId,
      derper_unit: derperUnit.value.trim(),
      admission_unit: admissionUnit.value.trim(),
      whitelist_path: whitelistPath.value.trim(),
    })
    if (next) notice.value = `已读取 ${next.baseline_device_count} 台设备的现有授权`
    emit('done')
    emit('close')
  } catch {
    // Failure stays in the dialog.
  }
}

function close() {
  if (!busy.value) emit('close')
}
</script>

<template>
  <div v-if="open" class="modal-mask" @click.self="close" @keydown.esc="close">
    <section class="modal" role="dialog" aria-modal="true" :aria-label="relays.length ? '增加中继' : '接管中继'">
      <h2>{{ relays.length ? '增加中继' : '接管中继' }}</h2>
      <p>读取所选服务器上的现有授权，不会用空白配置覆盖。</p>
      <div v-if="serversError" class="alert alert-danger">{{ serversError }}</div>
      <div v-if="error" class="alert alert-danger">{{ error }}</div>
      <div v-if="!loadingServers && !serversError && servers.length === 0" class="alert alert-warning">
        还没有可接管的服务器。先到服务器资产添加中继服务器并配置 SSH，再回来接管。
        <RouterLink to="/vps">去服务器资产</RouterLink>
      </div>
      <p v-if="loadingServers" class="muted">正在读取服务器资产</p>
      <div v-if="!loadingServers && servers.length > 0 && availableServers.length === 0" class="alert alert-warning">
        这些服务器都已经接管。要再增加中继，先到服务器资产添加另一台。
        <RouterLink to="/vps">去服务器资产</RouterLink>
      </div>
      <div v-if="!loadingServers" class="server-choice">
        <button
          v-for="server in servers"
          :key="server.id"
          class="btn server-option"
          :class="{ 'btn-primary': server.id === selectedId }"
          type="button"
          :disabled="!server.ssh_ready || taken(server) || busy"
          @click="choose(server)"
        >
          <strong>{{ server.name }}</strong>
          <span>{{ server.host }}:{{ server.port }}</span>
          <span v-if="server.preset">DERP {{ server.preset.derp_port }} · STUN {{ server.preset.stun_port }}</span>
          <span v-if="taken(server)">已接管</span>
          <span v-else-if="!server.ssh_ready">本机不能作为中继服务器</span>
        </button>
      </div>
      <div v-if="selected" class="stack-sm takeover-fields">
        <div v-if="checkingCredential" class="muted">正在确认 SSH 凭据</div>
        <div v-else-if="credentialError" class="alert alert-danger">{{ credentialError }}</div>
        <div v-else-if="!credentialReady" class="alert alert-warning">
          这台服务器还没有可用的 SSH 凭据。到服务器资产配置后再接管。
          <RouterLink to="/vps">去服务器资产</RouterLink>
        </div>
        <div class="form-grid">
          <div class="field">
            <label>公网地址</label>
            <input v-model="publicHost" class="input" :readonly="Boolean(selected.preset)" />
          </div>
          <div class="field">
            <label>DERP 端口</label>
            <input v-model="derpPort" class="input" type="number" min="1" max="65535" :readonly="Boolean(selected.preset)" />
          </div>
          <div class="field">
            <label>STUN 端口</label>
            <input v-model="stunPort" class="input" type="number" min="1" max="65535" :readonly="Boolean(selected.preset)" />
          </div>
          <div class="field">
            <label>区域编号</label>
            <input v-model="region" class="input" type="number" min="1" max="65535" placeholder="选填" />
          </div>
          <div class="field">
            <label>DERP 服务</label>
            <input v-model="derperUnit" class="input" :readonly="Boolean(selected.preset)" />
          </div>
          <div class="field">
            <label>准入服务</label>
            <input v-model="admissionUnit" class="input" :readonly="Boolean(selected.preset)" />
          </div>
          <div class="field">
            <label>白名单文件</label>
            <input v-model="whitelistPath" class="input" :readonly="Boolean(selected.preset)" />
          </div>
        </div>
        <p v-if="selected.preset" class="muted">预期 {{ selected.preset.expected_device_count }} 台设备。只读取服务器上的现有授权。</p>
      </div>
      <div class="modal-actions">
        <button class="btn" type="button" :disabled="busy" @click="close">取消</button>
        <button class="btn btn-primary" type="button" :disabled="!canSubmit" @click="submit">
          {{ busy ? '正在读取' : relays.length ? '增加这台中继' : '读取现有授权' }}
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.server-choice {
  display: grid;
  gap: 8px;
  margin-bottom: 16px;
}
.server-option {
  justify-content: flex-start;
  height: auto;
  min-height: 36px;
  flex-wrap: wrap;
  white-space: normal;
  text-align: left;
}
.server-option span {
  color: inherit;
  font-weight: 400;
}
.takeover-fields {
  margin-bottom: 16px;
}
</style>
