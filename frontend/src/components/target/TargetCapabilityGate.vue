<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { AlertTriangle, RefreshCw, ServerCog } from 'lucide-vue-next'
import StateBlock from '@/components/shared/StateBlock.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'

const props = withDefaults(
  defineProps<{
    capability?: string
    single?: boolean
    title?: string
    actionLabel?: string
  }>(),
  {
    capability: '',
    single: false,
    title: '',
    actionLabel: '重新探测',
  },
)

const store = useTargetStore()
const probing = ref(false)
const probeError = ref('')
const capabilityLabels: Record<string, string> = {
  ssh: 'SSH 连接',
  sudo: 'sudo 权限',
  systemd: 'systemd 服务',
  files: '文件管理',
  metrics: '监控指标',
  docker: 'Docker 管理',
  network_service: '网络服务维护',
}
const statusLabels: Record<string, string> = {
  available: '可用',
  ready: '可用',
  unavailable: '不可用',
  unknown: '未探测',
  failed: '失败',
}
const hasTarget = computed(() => Boolean(store.scope))
const singleBlocked = computed(() => props.single && store.isMultiTarget)
const capabilityBlocked = computed(() => Boolean(props.capability) && !store.hasCapability(props.capability))
const blocked = computed(() => !hasTarget.value || singleBlocked.value || capabilityBlocked.value)
const missingServers = computed(() => store.context?.missing_capabilities || [])
const capabilityLabel = computed(() => capabilityLabels[props.capability] || '所需能力')
const titleText = computed(() => {
  if (!hasTarget.value) return '请选择目标服务器'
  if (singleBlocked.value) return '请选择单台服务器'
  if (props.title) return props.title
  return `当前目标缺少${capabilityLabel.value}`
})
const descriptionText = computed(() => {
  if (!hasTarget.value) return '选择目标后可以查看状态、执行检查和进入对应功能。'
  if (singleBlocked.value) return '该功能需要明确的一台服务器，多目标操作请进入批量任务。'
  if (probeError.value) return probeError.value
  if (missingServers.value.length) return `${missingServers.value.map((server) => server.name).join('、')} 尚未通过${capabilityLabel.value}探测。`
  return `请重新探测${capabilityLabel.value}。`
})

function capabilityStatus(serverId: number) {
  return store.capabilityFor(serverId, props.capability)?.status || 'unknown'
}

function capabilityStatusLabel(status: string) {
  return statusLabels[status] || status
}

async function refresh() {
  await store.refreshContext(props.capability || undefined)
}

async function probe() {
  probeError.value = ''
  if (!store.scope || store.scope.type !== 'server' || !store.scope.server_id) {
    await refresh()
    return
  }
  probing.value = true
  try {
    await stackpilotApi.probeCapabilities(store.scope.server_id)
    await store.loadServers()
  } catch (err) {
    probeError.value = formatError(err)
  } finally {
    probing.value = false
    await refresh()
  }
}

watch(() => [store.scopeQuery, props.capability], refresh, { immediate: true })
onMounted(refresh)
</script>

<template>
  <slot v-if="!blocked" />
  <section v-else class="panel target-gate">
    <StateBlock :title="titleText" :description="descriptionText" :icon="AlertTriangle" tone="warning">
      <div class="toolbar">
        <RouterLink class="btn" to="/vps"><ServerCog :size="16" />服务器资产</RouterLink>
        <button v-if="hasTarget" class="btn" type="button" :disabled="probing" @click="probe"><RefreshCw :size="16" />{{ probing ? '探测中' : actionLabel }}</button>
      </div>
    </StateBlock>
    <div v-if="store.selectedServers.length" class="target-gate-list">
      <article v-for="server in store.selectedServers" :key="server.id" class="target-gate-row">
        <div>
          <strong>{{ server.name }}</strong>
          <span>{{ server.host }}</span>
          <span>{{ capabilityLabel }}</span>
        </div>
        <StatusBadge :status="capabilityStatus(server.id)" :label="capabilityStatusLabel(capabilityStatus(server.id))" />
      </article>
    </div>
  </section>
</template>
