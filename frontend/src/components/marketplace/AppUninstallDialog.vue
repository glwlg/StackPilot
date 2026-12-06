<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppInstance, AppStoragePreview, ComposeStorageMount, OperationRecord } from '@/types'

const props = defineProps<{ instance: AppInstance | null }>()
const emit = defineEmits<{ close: []; removed: [operation: OperationRecord, name: string] }>()
const preview = ref<AppStoragePreview | null>(null)
const selectedVolumes = ref<string[]>([])
const selectedBinds = ref<string[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const failures = ref<Array<{ type: string; name: string; message: string }> | null>(null)
let requestVersion = 0

async function load() {
  const instance = props.instance
  const version = ++requestVersion
  preview.value = null
  selectedVolumes.value = []
  selectedBinds.value = []
  error.value = ''
  if (!instance) return
  loading.value = true
  try {
    const data = await stackpilotApi.appInstanceStorage(instance.id)
    if (version === requestVersion) preview.value = data
  } catch (err) {
    if (version === requestVersion) error.value = formatError(err)
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

function destinations(mounts: ComposeStorageMount[]) {
  return mounts.map((mount) => mount.destination).join('、')
}

async function remove() {
  const instance = props.instance
  const storage = preview.value
  if (!instance || !storage || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const { operation } = await stackpilotApi.uninstallAppInstance(instance.id, {
      container_id: storage.container_id,
      volumes: storage.volumes.filter((item) => selectedVolumes.value.includes(item.name)).map(({ name, fingerprint }) => ({ name, fingerprint })),
      binds: storage.binds.filter((item) => selectedBinds.value.includes(item.path)).map(({ path, fingerprint }) => ({ path, fingerprint })),
    })
    emit('removed', operation, instance.name)
    const errors = operation.result?.errors
    if (Array.isArray(errors) && errors.length) failures.value = errors
    else emit('close')
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busy.value = false
  }
}

watch(() => props.instance?.id, () => {
  failures.value = null
  void load()
}, { immediate: true })
</script>

<template>
  <ActionConfirmDialog
    :open="Boolean(instance)"
    title="卸载应用"
    :message="failures ? `${instance?.name} 已卸载，以下资源未能删除。` : `将卸载 ${instance?.name || ''} 并删除应用容器。`"
    confirm-label="卸载应用"
    :cancel-label="failures ? '关闭' : '取消'"
    :show-confirm="!failures"
    :busy="busy"
    :confirm-disabled="loading || !preview"
    busy-label="正在卸载"
    danger
    @close="!busy && emit('close')"
    @confirm="remove"
  >
    <div v-if="failures" class="alert alert-danger" role="alert">
      <ul><li v-for="item in failures" :key="`${item.type}:${item.name}`">{{ item.type }} {{ item.name }}：{{ item.message }}</li></ul>
    </div>
    <div v-else class="storage-dialog">
      <div>勾选的存储将永久删除，未勾选的存储会保留。</div>
      <div v-if="loading" class="muted">正在检查应用存储…</div>
      <div v-else-if="error && !preview" class="alert alert-danger" role="alert">
        <span>{{ error }}</span><button class="btn" type="button" @click="load">重试</button>
      </div>
      <template v-else-if="preview">
        <p v-if="!preview.container_count" class="muted">应用容器不存在，无法列出原容器的挂载路径。</p>
        <div class="storage-list">
          <section class="storage-group">
            <h3>数据卷 <span>{{ preview.volumes.length }}</span></h3>
            <div v-if="!preview.volumes.length" class="storage-empty">没有发现数据卷</div>
            <label v-for="volume in preview.volumes" :key="volume.name" class="storage-row">
              <input v-model="selectedVolumes" type="checkbox" :value="volume.name" :disabled="busy || !volume.removable" />
              <span><strong class="mono">{{ volume.name }}</strong>
                <small v-if="volume.mounts.length">容器路径：{{ destinations(volume.mounts) }}</small>
                <small v-if="volume.bind_device">绑定目录 {{ volume.bind_device }}；删除卷不会删除该目录。</small>
                <small v-if="volume.reason" class="storage-reason">{{ volume.reason }}{{ volume.shared_by.length ? `：${volume.shared_by.join('、')}` : '' }}</small>
              </span>
            </label>
          </section>
          <section class="storage-group">
            <h3>宿主机挂载路径 <span>{{ preview.binds.length }}</span></h3>
            <div v-if="!preview.binds.length" class="storage-empty">没有发现挂载路径</div>
            <label v-for="bind in preview.binds" :key="bind.path" class="storage-row">
              <input v-model="selectedBinds" type="checkbox" :value="bind.path" :disabled="busy || !bind.removable" />
              <span><strong class="mono">{{ bind.path }}</strong>
                <small>容器路径：{{ destinations(bind.mounts) }}</small>
                <small v-if="bind.reason" class="storage-reason">{{ bind.reason }}{{ bind.shared_by.length ? `：${bind.shared_by.join('、')}` : '' }}</small>
                <small v-if="bind.covered_by.length" class="storage-reason">以下容器挂载了此路径的上级目录：{{ bind.covered_by.join('、') }}</small>
              </span>
            </label>
          </section>
        </div>
        <div v-if="error" class="alert alert-danger" role="alert">
          <span>{{ error }}</span><button class="btn" type="button" @click="load">刷新存储</button>
        </div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.storage-dialog { display: grid; gap: 12px; font-size: 13px; }
.storage-dialog p { margin: 0; }
.storage-list { display: grid; gap: 12px; max-height: min(42vh, 400px); overflow: auto; }
.storage-group { border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
.storage-group h3 { display: flex; justify-content: space-between; margin: 0; padding: 9px 12px; background: var(--surface-soft); font-size: 13px; }
.storage-group h3 span, .storage-empty { color: var(--muted); }
.storage-empty { padding: 10px 12px; }
.storage-row { display: flex; align-items: flex-start; gap: 10px; padding: 10px 12px; border-top: 1px solid var(--line); }
.storage-row input { margin-top: 3px; }
.storage-row span { display: grid; min-width: 0; gap: 4px; overflow-wrap: anywhere; }
.storage-row small { color: var(--muted); }
.storage-row .storage-reason { color: #a04d0a; }
</style>
