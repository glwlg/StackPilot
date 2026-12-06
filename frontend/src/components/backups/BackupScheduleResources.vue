<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppBackupResource, AppBackupResources, AppBackupSelection } from '@/types'

const props = defineProps<{ instanceId: number | null; modelValue: AppBackupSelection | null }>()
const emit = defineEmits<{ 'update:modelValue': [value: AppBackupSelection | null] }>()
const scope = ref<AppBackupResources | null>(null)
const selected = ref<string[]>([])
const loading = ref(false)
const error = ref('')
let loadVersion = 0

function identifier(item: AppBackupResource) { return item.name || item.path || '' }
function key(item: AppBackupResource) { return `${item.kind}:${identifier(item)}` }
const choices = computed(() => (scope.value?.resources || []).filter((item) => selected.value.includes(key(item))))

watch(() => props.instanceId, async (id) => {
  const current = ++loadVersion
  scope.value = null
  selected.value = []
  error.value = ''
  emit('update:modelValue', null)
  if (!id) return
  loading.value = true
  try {
    const result = await stackpilotApi.appBackupResources(id)
    if (current === loadVersion) scope.value = result
  } catch (err) {
    if (current === loadVersion) error.value = formatError(err)
  } finally {
    if (current === loadVersion) loading.value = false
  }
}, { immediate: true })

watch(choices, (items) => {
  if (!scope.value || !items.length) {
    emit('update:modelValue', null)
    return
  }
  emit('update:modelValue', {
    container_id: scope.value.container_id,
    resources: items.map((item) => ({ kind: item.kind, identifier: identifier(item), fingerprint: item.fingerprint })),
  })
})
</script>

<template>
  <div class="schedule-resources">
    <strong>备份范围</strong>
    <div v-if="loading" class="muted">正在检查数据卷和挂载目录…</div>
    <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
    <template v-if="scope">
      <div v-if="!scope.resources.length" class="muted">此实例没有数据卷或挂载目录。</div>
      <label v-for="item in scope.resources" :key="key(item)" class="schedule-resource">
        <input v-model="selected" type="checkbox" :value="key(item)" :disabled="!item.selectable" />
        <span>
          <strong>{{ item.kind === 'volume' ? '数据卷' : '宿主目录' }} · {{ identifier(item) }}</strong>
          <span v-for="mount in item.mounts" :key="`${mount.container}:${mount.destination}`" class="muted schedule-detail">{{ mount.container }} → {{ mount.destination }}</span>
          <span v-if="!item.selectable" class="muted schedule-detail">{{ item.reason }}</span>
        </span>
      </label>
      <div class="alert alert-warning">备份包含所选文件，跳过符号链接和空目录，恢复时不调整权限。远程目录中的多重硬链接文件无法备份。运行中的数据库文件备份不保证事务一致性；备份文件未加密，可能包含敏感数据。</div>
    </template>
  </div>
</template>

<style scoped>
.schedule-resources { display: grid; gap: 10px; margin-top: 16px; }
.schedule-resource { display: flex; align-items: start; gap: 10px; padding: 10px; border: 1px solid var(--border); border-radius: 8px; overflow-wrap: anywhere; }
.schedule-detail { display: block; margin-top: 4px; }
</style>
