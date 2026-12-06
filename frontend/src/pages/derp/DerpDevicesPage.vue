<script setup lang="ts">
import { ref, watch } from 'vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import DerpDeviceDialog from '@/components/derp/DerpDeviceDialog.vue'
import DerpIsolation from '@/components/derp/DerpIsolation.vue'
import DerpReauthorizeDialog from '@/components/derp/DerpReauthorizeDialog.vue'
import DerpRevokeDialog from '@/components/derp/DerpRevokeDialog.vue'
import DerpShell from '@/components/derp/DerpShell.vue'
import { authorizationLabel, originLabel } from '@/components/derp/labels'
import { useDerp } from '@/composables/useDerp'
import { formatError } from '@/services/api'
import type { DerpDevice } from '@/types'

const { relay, error, isAdmin, fetchDevices } = useDerp()
const devices = ref<DerpDevice[]>([])
const pageLoading = ref(false)
const editorOpen = ref(false)
const revokeOpen = ref(false)
const reauthorizeOpen = ref(false)
const selected = ref<DerpDevice | null>(null)

async function load() {
  if (!relay.value) {
    devices.value = []
    return
  }
  pageLoading.value = true
  try {
    devices.value = await fetchDevices()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    pageLoading.value = false
  }
}

watch(() => relay.value?.id, () => void load(), { immediate: true })

function openAdd() {
  selected.value = null
  error.value = ''
  editorOpen.value = true
}

function openEdit(device: DerpDevice) {
  selected.value = device
  error.value = ''
  editorOpen.value = true
}

function openRevoke(device: DerpDevice) {
  selected.value = device
  error.value = ''
  revokeOpen.value = true
}

function openReauthorize(device: DerpDevice) {
  selected.value = device
  error.value = ''
  reauthorizeOpen.value = true
}

async function saved() {
  await load()
}
</script>

<template>
  <DerpShell title="设备白名单" description="已授权使用这台中继的设备。只保存公钥。" @reload="load">
    <template #actions>
      <button v-if="isAdmin" class="btn" type="button" @click="openAdd">添加设备</button>
    </template>
    <StateBlock v-if="pageLoading && !devices.length" title="正在读取白名单" />
    <StateBlock v-else-if="!devices.length" title="白名单里没有设备" />
    <section v-else class="panel">
      <div class="table-shell">
        <table class="table">
          <thead>
            <tr>
              <th>设备</th>
              <th>Tailscale IPv4</th>
              <th>Tailscale IPv6</th>
              <th>公钥指纹</th>
              <th>授权</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="device in devices" :key="device.id">
              <td>
                <strong>{{ device.name }}</strong>
                <div v-if="originLabel(device.origin)" class="muted">{{ originLabel(device.origin) }}</div>
              </td>
              <td class="mono">{{ device.ipv4 || '--' }}</td>
              <td class="mono">{{ device.ipv6 || '--' }}</td>
              <td class="mono">{{ device.fingerprint }}</td>
              <td><StatusBadge :status="device.authorization" :label="authorizationLabel(device.authorization)" /></td>
              <td>
                <div v-if="isAdmin && device.authorization === 'authorized'" class="derp-row-actions">
                  <button class="btn btn-small" type="button" @click="openEdit(device)">更新</button>
                  <button class="btn btn-small btn-ghost-danger" type="button" @click="openRevoke(device)">撤销授权</button>
                </div>
                <div v-else-if="isAdmin" class="derp-row-actions">
                  <button class="btn btn-small btn-primary" type="button" @click="openReauthorize(device)">重新授权</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
    <DerpIsolation />
    <DerpDeviceDialog :open="editorOpen" :device="selected" @close="editorOpen = false" @done="saved" />
    <DerpRevokeDialog :open="revokeOpen" :device="selected" @close="revokeOpen = false" @done="saved" />
    <DerpReauthorizeDialog :open="reauthorizeOpen" :device="selected" @close="reauthorizeOpen = false" @done="saved" />
  </DerpShell>
</template>

<style scoped>
.derp-row-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
