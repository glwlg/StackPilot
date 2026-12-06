<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { SystemServiceDiscovery, TargetScope } from '@/types'

const props = defineProps<{ open: boolean; targetScope: TargetScope | null; knownUnits: string[] }>()
const emit = defineEmits<{ close: []; associated: [] }>()
const services = ref<SystemServiceDiscovery[]>([])
const query = ref('')
const unit = ref('')
const name = ref('')
const loading = ref(false)
const busy = ref(false)
const error = ref('')
let requestVersion = 0

const matches = computed(() => {
  const needle = query.value.trim().toLowerCase()
  return services.value.filter((item) => !props.knownUnits.includes(item.unit)
    && (!needle || item.unit.toLowerCase().includes(needle) || item.description.toLowerCase().includes(needle)))
})
const selected = computed(() => services.value.find((item) => item.unit === unit.value))
const stateNames: Record<string, string> = { active: '运行中', inactive: '已停止', failed: '失败', unknown: '未加载', activating: '启动中', deactivating: '停止中' }

watch(() => props.open, async (open) => {
  const version = ++requestVersion
  services.value = []
  unit.value = ''
  name.value = ''
  query.value = ''
  error.value = ''
  if (!open || !props.targetScope) return
  loading.value = true
  try {
    const rows = await stackpilotApi.discoverSystemServices(props.targetScope)
    if (version === requestVersion) services.value = rows
  } catch (err) {
    if (version === requestVersion) error.value = formatError(err)
  } finally {
    if (version === requestVersion) loading.value = false
  }
})
watch(unit, () => { name.value = selected.value?.description || selected.value?.unit || '' })

async function associate() {
  if (!props.targetScope || !selected.value || !name.value.trim() || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await stackpilotApi.associateSystemService({ target_scope: props.targetScope, unit: selected.value.unit, name: name.value.trim() })
    emit('associated')
  } catch (err) { error.value = formatError(err) }
  finally { busy.value = false }
}
</script>

<template>
  <ActionConfirmDialog
    :open="open" title="关联系统服务" message="选择目标服务器上的服务。"
    confirm-label="关联服务" :busy="busy" :confirm-disabled="loading || !selected || !name.trim()"
    @close="emit('close')" @confirm="associate"
  >
    <div class="service-form">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="loading" class="muted">正在读取系统服务…</div>
      <template v-else>
        <label class="field">搜索服务<input v-model="query" class="input" placeholder="服务名称或描述" /></label>
        <label class="field">系统服务
          <select v-model="unit" class="select">
            <option value="">请选择</option>
            <option v-for="item in matches" :key="item.unit" :value="item.unit">{{ item.unit }} · {{ stateNames[item.active] || item.active }} · {{ item.description }}</option>
          </select>
        </label>
        <div v-if="!matches.length" class="muted">没有匹配的可关联服务。</div>
        <label v-if="selected" class="field">实例名称<input v-model="name" class="input" maxlength="160" /></label>
        <div v-if="selected" class="muted">{{ selected.unit }} · {{ selected.unit_file_state }}</div>
        <div class="alert">关联后可查看状态和日志；接管需要单独确认。</div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.service-form { display: grid; gap: 12px; }
</style>
