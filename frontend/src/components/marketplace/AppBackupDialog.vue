<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppBackupResource, AppBackupResources, AppInstance, BackupRecord } from '@/types'

const props = defineProps<{ instance: AppInstance | null }>()
const emit = defineEmits<{ close: []; created: [name: string, backup: BackupRecord] }>()
const scope = ref<AppBackupResources | null>(null)
const selected = ref<string[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
let loadVersion = 0

function identifier(item: AppBackupResource) {
  return item.name || item.path || ''
}
function selectionKey(item: AppBackupResource) {
  return `${item.kind}:${identifier(item)}`
}
const choices = computed(() => (scope.value?.resources || []).filter((item) => selected.value.includes(selectionKey(item))))

watch(() => props.instance?.id, async () => {
  const current = ++loadVersion
  scope.value = null
  selected.value = []
  error.value = ''
  if (!props.instance) return
  loading.value = true
  try {
    const result = await stackpilotApi.appBackupResources(props.instance.id)
    if (current === loadVersion) scope.value = result
  } catch (err) {
    if (current === loadVersion) error.value = formatError(err)
  } finally {
    if (current === loadVersion) loading.value = false
  }
}, { immediate: true })

async function createBackup() {
  const instance = props.instance
  if (!instance || !scope.value || !choices.value.length || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const backup = await stackpilotApi.backupAppInstance(instance.id, {
      container_id: scope.value.container_id,
      resources: choices.value.map((item) => ({ kind: item.kind, identifier: identifier(item), fingerprint: item.fingerprint })),
    })
    emit('created', instance.name, backup)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ActionConfirmDialog
    :open="Boolean(instance)"
    title="创建应用备份"
    :message="instance ? `实例：${instance.name}` : ''"
    confirm-label="创建备份"
    busy-label="正在备份"
    :busy="busy"
    :confirm-disabled="loading || !choices.length"
    @close="emit('close')"
    @confirm="createBackup"
  >
    <div class="backup-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="loading" class="muted">正在检查数据卷和挂载目录…</div>
      <template v-else-if="scope">
        <div v-if="!scope.resources.length" class="muted">此实例没有数据卷或挂载目录。</div>
        <label v-for="item in scope.resources" :key="selectionKey(item)" class="backup-resource">
          <input v-model="selected" type="checkbox" :value="selectionKey(item)" :disabled="!item.selectable || busy" />
          <span>
            <strong>{{ item.kind === 'volume' ? '数据卷' : '宿主目录' }} · {{ identifier(item) }}</strong>
            <span v-for="mount in item.mounts" :key="`${mount.container}:${mount.destination}`" class="muted backup-detail">{{ mount.container }} → {{ mount.destination }}</span>
            <span v-if="!item.selectable" class="muted backup-detail">{{ item.reason }}</span>
          </span>
        </label>
        <div class="alert alert-warning">备份包含所选文件，跳过符号链接和空目录，恢复时不调整权限。远程目录中的多重硬链接文件无法备份。数据库运行时的文件备份不保证事务一致性；备份文件未加密，可能包含敏感数据。</div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.backup-content { display: grid; gap: 12px; max-height: 60vh; overflow: auto; }
.backup-resource { display: flex; align-items: start; gap: 10px; padding: 10px; border: 1px solid var(--border); border-radius: 8px; overflow-wrap: anywhere; }
.backup-detail { display: block; margin-top: 4px; }
</style>
