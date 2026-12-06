import { computed, ref } from 'vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useAuthStore } from '@/stores/auth'
import type {
  DerpAlert,
  DerpAudit,
  DerpChange,
  DerpDeployResult,
  DerpDevice,
  DerpDeviceInput,
  DerpRelay,
  DerpSourceInput,
  DerpTakeoverInput,
} from '@/types'

const relays = ref<DerpRelay[]>([])
const relayId = ref<number | null>(readStoredRelayId())
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')

function readStoredRelayId() {
  const value = Number(localStorage.getItem('stackpilot.derp.relay') || '')
  return Number.isInteger(value) && value > 0 ? value : null
}

function remember(id: number | null) {
  relayId.value = id
  if (id) localStorage.setItem('stackpilot.derp.relay', String(id))
  else localStorage.removeItem('stackpilot.derp.relay')
}

export function useDerp() {
  const auth = useAuthStore()
  const isAdmin = computed(() => auth.user?.role === 'admin')
  const relay = computed(() => relays.value.find((item) => item.id === relayId.value) || null)

  function replaceRelay(next: DerpRelay) {
    const index = relays.value.findIndex((item) => item.id === next.id)
    if (index >= 0) relays.value.splice(index, 1, next)
    else relays.value.push(next)
    remember(next.id)
  }

  function selectRelay(id: number) {
    if (id === relayId.value) return
    remember(id)
    error.value = ''
    notice.value = ''
  }

  async function loadRelays() {
    loading.value = true
    try {
      const rows = await stackpilotApi.derpRelays()
      relays.value = rows
      if (!rows.some((item) => item.id === relayId.value)) remember(rows[0]?.id ?? null)
    } catch (err) {
      error.value = formatError(err)
    } finally {
      loading.value = false
    }
  }

  async function run<T>(work: () => Promise<T>) {
    busy.value = true
    error.value = ''
    notice.value = ''
    try {
      return await work()
    } catch (err) {
      error.value = formatError(err)
      throw err
    } finally {
      busy.value = false
    }
  }

  function requireId() {
    if (!relayId.value) throw new Error('还没有中继')
    return relayId.value
  }

  async function refreshRelay() {
    const id = relayId.value
    if (!id) return null
    return run(async () => {
      const next = await stackpilotApi.derpRefresh(id)
      replaceRelay(next)
      return next
    })
  }

  async function takeover(payload: DerpTakeoverInput) {
    return run(async () => {
      const next = await stackpilotApi.derpTakeover(payload)
      replaceRelay(next)
      return next
    })
  }

  async function saveRegion(regionId: number) {
    const id = relayId.value
    if (!id) return null
    return run(async () => {
      const next = await stackpilotApi.derpUpdateRegion(id, regionId)
      replaceRelay(next)
      return next
    })
  }

  async function saveSource(payload: DerpSourceInput) {
    const id = relayId.value
    if (!id) return null
    return run(async () => {
      const next = await stackpilotApi.derpSaveSource(id, payload)
      replaceRelay(next)
      return next
    })
  }

  async function writeDevice(work: () => Promise<DerpDeployResult>) {
    return run(async () => {
      const result = await work()
      if (result.relay) replaceRelay(result.relay)
      return result
    })
  }

  function addDevice(payload: DerpDeviceInput) {
    const id = requireId()
    return writeDevice(() => stackpilotApi.derpAddDevice(id, payload))
  }

  function updateDevice(deviceId: number, payload: DerpDeviceInput) {
    const id = requireId()
    return writeDevice(() => stackpilotApi.derpUpdateDevice(id, deviceId, payload))
  }

  function revokeDevice(deviceId: number, payload: { confirm: boolean; disconnect_now: boolean }) {
    const id = requireId()
    return writeDevice(() => stackpilotApi.derpRevokeDevice(id, deviceId, payload))
  }

  function reauthorizeDevice(deviceId: number, payload: { confirm: boolean }) {
    const id = requireId()
    return writeDevice(() => stackpilotApi.derpReauthorizeDevice(id, deviceId, payload))
  }

  function confirmChange(changeId: number, payload: { confirm: boolean; disconnect_now: boolean }) {
    const id = requireId()
    return writeDevice(() => stackpilotApi.derpConfirmChange(id, changeId, payload))
  }

  async function dismissChange(changeId: number) {
    const id = requireId()
    return run(async () => {
      const change = await stackpilotApi.derpDismissChange(id, changeId)
      replaceRelay(await stackpilotApi.derpRelay(id))
      return change
    })
  }

  async function runRejectTest() {
    const id = relayId.value
    if (!id) return null
    return run(async () => {
      const result = await stackpilotApi.derpRejectTest(id)
      replaceRelay(result.relay)
      return result.result
    })
  }

  async function runRelayTest() {
    const id = relayId.value
    if (!id) return null
    return run(async () => {
      const result = await stackpilotApi.derpRelayTest(id)
      replaceRelay(result.relay)
      return result.result
    })
  }

  async function acknowledgeAlert(alertId: number) {
    const id = requireId()
    return run(async () => {
      const alert = await stackpilotApi.derpAcknowledgeAlert(id, alertId)
      replaceRelay(await stackpilotApi.derpRelay(id))
      return alert
    })
  }

  async function fetchDevices() {
    if (!relayId.value) return [] as DerpDevice[]
    return stackpilotApi.derpDevices(relayId.value)
  }

  async function fetchChanges() {
    if (!relayId.value) return [] as DerpChange[]
    return stackpilotApi.derpChanges(relayId.value)
  }

  async function fetchAlerts() {
    if (!relayId.value) return [] as DerpAlert[]
    return stackpilotApi.derpAlerts(relayId.value)
  }

  async function fetchAudits() {
    if (!relayId.value) return [] as DerpAudit[]
    return stackpilotApi.derpAudits(relayId.value)
  }

  async function fetchAdmissionLog() {
    if (!relayId.value) return ''
    return (await stackpilotApi.derpAdmissionLog(relayId.value)).log
  }

  return {
    relays,
    relay,
    relayId,
    loading,
    busy,
    error,
    notice,
    isAdmin,
    loadRelays,
    selectRelay,
    refreshRelay,
    takeover,
    saveRegion,
    saveSource,
    addDevice,
    updateDevice,
    revokeDevice,
    reauthorizeDevice,
    confirmChange,
    dismissChange,
    runRejectTest,
    runRelayTest,
    acknowledgeAlert,
    fetchDevices,
    fetchChanges,
    fetchAlerts,
    fetchAudits,
    fetchAdmissionLog,
  }
}
