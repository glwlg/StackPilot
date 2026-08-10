<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Check, ChevronDown, RefreshCw, Server, ServerCog } from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import { parseTargetQuery, useTargetStore } from '@/stores/target'
import { targetScopeParam } from '@/services/stackpilot'
import type { TargetScope } from '@/types'

const store = useTargetStore()
const route = useRoute()
const router = useRouter()
const open = ref(false)
const mode = ref<'server' | 'manual' | 'all-online'>('server')
const selectedServerId = ref<number | null>(null)
const manualIds = ref<number[]>([])

const onlineCount = computed(() => store.servers.filter((server) => server.status === 'online' || server.ssh_status === 'available').length)
const selectedIds = computed(() => new Set(store.selectedServers.map((server) => server.id)))

function applyScope(next: TargetScope | null) {
  store.setScope(next)
  const query = { ...route.query }
  const value = targetScopeParam(next)
  if (value) query.target = value
  else delete query.target
  router.replace({ query })
  open.value = false
}

function applyServer() {
  if (!selectedServerId.value) return
  applyScope({ type: 'server', server_id: selectedServerId.value })
}

function applyManual() {
  if (!manualIds.value.length) return
  applyScope({ type: 'manual', server_ids: manualIds.value })
}

function applyAllOnline() {
  applyScope({ type: 'all-online' })
}

function toggleManual(id: number) {
  manualIds.value = manualIds.value.includes(id) ? manualIds.value.filter((item) => item !== id) : [...manualIds.value, id]
}

function syncControlsFromScope() {
  const scope = store.scope
  if (!scope) return
  if (scope.type === 'server') {
    mode.value = 'server'
    selectedServerId.value = scope.server_id || null
  } else if (scope.type === 'manual') {
    mode.value = 'manual'
    manualIds.value = [...(scope.server_ids || [])]
  } else if (scope.type === 'all-online') {
    mode.value = 'all-online'
  }
}

watch(
  () => route.query.target,
  (value) => {
    if (!value && store.scope) {
      router.replace({ query: { ...route.query, target: store.scopeQuery } })
      return
    }
    const parsed = parseTargetQuery(value)
    if (targetScopeParam(parsed) !== store.scopeQuery) store.setScope(parsed)
    syncControlsFromScope()
  },
  { immediate: true },
)

watch(() => store.scopeQuery, syncControlsFromScope)

onMounted(async () => {
  await store.loadServers()
  if (!store.scope && route.query.target) store.setScope(parseTargetQuery(route.query.target))
  if (!route.query.target && store.scopeQuery) {
    await router.replace({ query: { ...route.query, target: store.scopeQuery } })
  }
  syncControlsFromScope()
})
</script>

<template>
  <div class="target-selector">
    <button class="target-trigger" type="button" @click="open = !open">
      <ServerCog :size="17" />
      <span>{{ store.targetLabel }}</span>
      <ChevronDown :size="16" />
    </button>
    <div v-if="open" class="target-popover">
      <div class="target-popover-head">
        <strong>目标范围</strong>
        <button class="btn btn-small" type="button" @click="store.loadServers"><RefreshCw :size="14" />刷新</button>
      </div>
      <div v-if="store.error" class="alert alert-danger">{{ store.error }}</div>
      <div class="segmented">
        <button type="button" :class="{ active: mode === 'server' }" @click="mode = 'server'">单台</button>
        <button type="button" :class="{ active: mode === 'manual' }" @click="mode = 'manual'">多选</button>
        <button type="button" :class="{ active: mode === 'all-online' }" @click="mode = 'all-online'">在线</button>
      </div>

      <div v-if="mode === 'server'" class="target-list">
        <button
          v-for="server in store.servers"
          :key="server.id"
          class="target-option"
          :class="{ active: selectedServerId === server.id || selectedIds.has(server.id) }"
          type="button"
          @click="selectedServerId = server.id; applyServer()"
        >
          <Server :size="16" />
          <span>
            <strong>{{ server.name }}</strong>
            <small>{{ server.host }}</small>
          </span>
          <Check v-if="selectedServerId === server.id || selectedIds.has(server.id)" :size="15" />
        </button>
      </div>

      <div v-if="mode === 'manual'" class="target-list">
        <button v-for="server in store.servers" :key="server.id" class="target-option" type="button" @click="toggleManual(server.id)">
          <input type="checkbox" :checked="manualIds.includes(server.id)" readonly />
          <span>
            <strong>{{ server.name }}</strong>
            <small>{{ server.host }}</small>
          </span>
        </button>
        <button class="btn btn-primary" type="button" :disabled="!manualIds.length" @click="applyManual">使用选中目标</button>
      </div>

      <div v-if="mode === 'all-online'" class="target-list">
        <div class="target-summary">
          <strong>{{ onlineCount }} 台在线服务器</strong>
          <span>低风险读取和批量检查会按在线目标执行。</span>
        </div>
        <button class="btn btn-primary" type="button" :disabled="!onlineCount" @click="applyAllOnline">使用全部在线</button>
      </div>
    </div>
  </div>
</template>
