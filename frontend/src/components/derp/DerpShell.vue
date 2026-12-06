<script setup lang="ts">
import { onMounted, ref } from 'vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import DerpTakeoverDialog from '@/components/derp/DerpTakeoverDialog.vue'
import { DERP_WORKSPACE_TABS } from '@/data/workspaceTabs'
import { useDerp } from '@/composables/useDerp'

defineProps<{
  title: string
  description?: string
}>()

const emit = defineEmits<{ reload: [] }>()
const { relays, relay, relayId, loading, busy, error, notice, isAdmin, loadRelays, selectRelay, refreshRelay } = useDerp()
const takeoverOpen = ref(false)

onMounted(() => {
  void loadRelays()
})

function onSelect(event: Event) {
  const value = Number((event.target as HTMLSelectElement).value)
  if (value) selectRelay(value)
}

function openTakeover() {
  error.value = ''
  takeoverOpen.value = true
}

async function reread() {
  try {
    await refreshRelay()
    notice.value = '已重新读取服务器上的配置'
    emit('reload')
  } catch {
    // The alert above the page keeps the failure.
  }
}

function taken() {
  takeoverOpen.value = false
  emit('reload')
}
</script>

<template>
  <section class="page">
    <PageHeader :title="title" :description="description">
      <div class="derp-header-tools">
        <select v-if="relays.length" class="select derp-relay-select" :value="relayId || ''" aria-label="当前中继" @change="onSelect">
          <option v-for="item in relays" :key="item.id" :value="item.id">{{ item.name }} · {{ item.public_host }}</option>
        </select>
        <button v-if="relay && isAdmin" class="btn btn-small" type="button" :disabled="busy" @click="reread">重新读取</button>
        <button v-if="isAdmin" class="btn btn-primary btn-small" type="button" @click="openTakeover">{{ relays.length ? '增加中继' : '接管中继' }}</button>
        <slot name="actions" />
      </div>
    </PageHeader>

    <WorkspaceTabs v-if="relay" :items="DERP_WORKSPACE_TABS" aria-label="DERP 中继工作区" />
    <p v-if="relay && !isAdmin" class="muted derp-admin-note">需要管理员权限才能修改授权。</p>
    <div v-if="notice" class="alert">{{ notice }}</div>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <StateBlock v-if="loading && !relay" title="正在读取中继" />
    <StateBlock v-else-if="!relay" title="还没有接管中继" description="接管会读取服务器上的现有授权。">
      <button v-if="isAdmin" class="btn btn-primary" type="button" @click="openTakeover">接管中继</button>
    </StateBlock>
    <slot v-else />
    <DerpTakeoverDialog :open="takeoverOpen" @close="takeoverOpen = false" @done="taken" />
  </section>
</template>

<style scoped>
.derp-header-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.derp-relay-select {
  width: auto;
  min-width: 210px;
  max-width: 280px;
  min-height: 32px;
  padding: 4px 10px;
  font-size: 13px;
}
.derp-admin-note {
  margin: -6px 0 14px;
}
</style>
