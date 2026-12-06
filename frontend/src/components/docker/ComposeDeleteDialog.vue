<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { notifySuccess } from '@/services/notifications'
import { stackpilotApi } from '@/services/stackpilot'
import type { ComposeDeleteResult, ComposeStorageMount, ComposeStoragePreview, TargetScope } from '@/types'

const props = defineProps<{
  project: { name: string; services: string[]; container_count: number } | null
  targetScope: TargetScope | null
}>()
const emit = defineEmits<{ close: []; deleted: [] }>()

const preview = ref<ComposeStoragePreview | null>(null)
const selectedVolumes = ref<string[]>([])
const selectedBinds = ref<string[]>([])
const deleteManifest = ref(false)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const result = ref<ComposeDeleteResult | null>(null)
let requestVersion = 0

const message = computed(() => {
  if (result.value) return `项目 ${props.project?.name} 已删除，以下资源未能删除。`
  if (!props.project) return ''
  return `将删除项目 ${props.project.name} 的 ${props.project.services.length} 个服务和 ${props.project.container_count} 个容器。`
})

function mountDetails(mounts: ComposeStorageMount[]) {
  return mounts.map((mount) => `${mount.container}：${mount.destination}`).join('；')
}

async function loadStorage() {
  if (!props.project || !props.targetScope) return
  const version = ++requestVersion
  preview.value = null
  selectedVolumes.value = []
  selectedBinds.value = []
  error.value = ''
  loading.value = true
  try {
    const data = await stackpilotApi.composeProjectStorage(props.project.name, props.targetScope)
    if (version === requestVersion) preview.value = data
  } catch (err) {
    if (version === requestVersion) error.value = formatError(err)
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

function close() {
  if (!busy.value) emit('close')
}

async function remove() {
  if (!props.project || !preview.value || busy.value) return
  const name = props.project.name
  busy.value = true
  error.value = ''
  try {
    const response = await stackpilotApi.removeComposeProject(name, {
      delete_manifest: deleteManifest.value,
      volumes: preview.value.volumes.filter((item) => selectedVolumes.value.includes(item.name)).map(({ name, fingerprint }) => ({ name, fingerprint })),
      binds: preview.value.binds.filter((item) => selectedBinds.value.includes(item.path)).map(({ path, fingerprint }) => ({ path, fingerprint })),
    }, props.targetScope)
    emit('deleted')
    if (response.errors.length || response.manifest_errors.length) {
      result.value = response
    } else {
      const dataCount = response.volumes_deleted.length + response.binds_deleted.length
      notifySuccess(`已删除项目 ${name}${dataCount ? `，删除 ${dataCount} 项存储` : ''}`)
      emit('close')
    }
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busy.value = false
  }
}

watch(
  () => [props.project?.name, JSON.stringify(props.targetScope)] as const,
  () => {
    requestVersion++
    preview.value = null
    selectedVolumes.value = []
    selectedBinds.value = []
    deleteManifest.value = false
    result.value = null
    error.value = ''
    if (props.project) void loadStorage()
  },
  { immediate: true },
)
</script>

<template>
  <ActionConfirmDialog
    :open="Boolean(project)"
    title="删除 Compose 项目"
    :message="message"
    confirm-label="删除项目"
    :cancel-label="result ? '关闭' : '取消'"
    :show-confirm="!result"
    busy-label="正在删除"
    danger
    :busy="busy"
    :confirm-disabled="loading || !preview"
    @close="close"
    @confirm="remove"
  >
    <div v-if="result" class="compose-delete-result alert alert-danger" role="alert">
      <ul>
        <li v-for="item in result.errors" :key="`${item.type}:${item.name}`">{{ item.type }} {{ item.name }}：{{ item.message }}</li>
        <li v-for="item in result.manifest_errors" :key="item">部署清单 {{ item }}</li>
      </ul>
    </div>
    <div v-else class="compose-delete-content">
      <label class="compose-delete-manifest">
        <input v-model="deleteManifest" type="checkbox" :disabled="busy" />
        <span>同时删除部署清单文件</span>
      </label>
      <div class="compose-delete-storage-heading">
        <strong>数据卷和挂载路径</strong>
        <span>勾选的项目将永久删除，未勾选的项目会保留。</span>
      </div>
      <div v-if="loading" class="compose-delete-empty">正在检查项目存储…</div>
      <div v-else-if="error && !preview" class="alert alert-danger" role="alert">
        <span>{{ error }}</span>
        <button class="btn" type="button" @click="loadStorage">重试</button>
      </div>
      <template v-else-if="preview">
        <p v-if="!preview.container_count" class="compose-delete-note">当前没有项目容器，已移除容器的挂载目录无法列出。</p>
        <div class="compose-delete-storage-list">
          <section class="compose-delete-group">
            <h3>数据卷 <span>{{ preview.volumes.length }}</span></h3>
            <div v-if="!preview.volumes.length" class="compose-delete-empty">没有发现数据卷</div>
            <label v-for="volume in preview.volumes" :key="volume.name" class="compose-delete-row" :class="{ 'is-disabled': !volume.removable }">
              <input v-model="selectedVolumes" type="checkbox" :value="volume.name" :disabled="busy || !volume.removable" />
              <span class="compose-delete-row-content">
                <strong class="mono">{{ volume.name }}</strong>
                <span v-if="volume.mounts.length">{{ mountDetails(volume.mounts) }}</span>
                <span v-if="volume.bind_device">绑定目录 {{ volume.bind_device }}；删除卷不会删除该目录。</span>
                <span v-if="volume.reason" class="compose-delete-reason">{{ volume.reason }}{{ volume.shared_by.length ? `：${volume.shared_by.join('、')}` : '' }}</span>
              </span>
            </label>
          </section>
          <section class="compose-delete-group">
            <h3>宿主机挂载路径 <span>{{ preview.binds.length }}</span></h3>
            <div v-if="!preview.binds.length" class="compose-delete-empty">没有发现挂载路径</div>
            <label v-for="bind in preview.binds" :key="bind.path" class="compose-delete-row" :class="{ 'is-disabled': !bind.removable }">
              <input v-model="selectedBinds" type="checkbox" :value="bind.path" :disabled="busy || !bind.removable" />
              <span class="compose-delete-row-content">
                <strong class="mono">{{ bind.path }}</strong>
                <span>{{ bind.kind === 'file' ? '文件' : bind.kind === 'directory' ? '目录' : '挂载路径' }} · {{ mountDetails(bind.mounts) }}</span>
                <span v-if="bind.reason" class="compose-delete-reason">{{ bind.reason }}{{ bind.shared_by.length ? `：${bind.shared_by.join('、')}` : '' }}</span>
                <span v-if="bind.covered_by.length" class="compose-delete-reason">以下容器挂载了此路径的上级目录：{{ bind.covered_by.join('、') }}</span>
              </span>
            </label>
          </section>
        </div>
        <div v-if="error" class="alert alert-danger" role="alert">
          <span>{{ error }}</span>
          <button class="btn" type="button" @click="loadStorage">刷新存储</button>
        </div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.compose-delete-content { display: grid; gap: 14px; margin-bottom: 18px; }
.compose-delete-manifest { display: flex; align-items: center; gap: 9px; font-weight: 600; }
.compose-delete-storage-heading { display: grid; gap: 4px; }
.compose-delete-storage-heading span, .compose-delete-note { color: var(--muted); font-size: 12px; }
.compose-delete-content .compose-delete-note { margin: 0; }
.compose-delete-storage-list { display: grid; gap: 12px; max-height: min(42vh, 400px); overflow-y: auto; padding-right: 2px; }
.compose-delete-group { border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
.compose-delete-group h3 { display: flex; justify-content: space-between; margin: 0; padding: 9px 12px; background: var(--surface-soft); font-size: 13px; }
.compose-delete-group h3 span { color: var(--muted); font-weight: 500; }
.compose-delete-row { display: flex; align-items: flex-start; gap: 10px; padding: 10px 12px; border-top: 1px solid var(--line); cursor: pointer; }
.compose-delete-row input { flex: 0 0 auto; margin-top: 3px; }
.compose-delete-row.is-disabled { cursor: default; }
.compose-delete-row-content { display: grid; min-width: 0; gap: 4px; font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
.compose-delete-row-content strong { color: var(--text); font-size: 13px; }
.compose-delete-row-content .compose-delete-reason { color: #a04d0a; }
.compose-delete-empty { padding: 10px 12px; color: var(--muted); font-size: 13px; }
.compose-delete-content .alert { align-items: center; justify-content: space-between; margin: 0; }
.compose-delete-result ul { margin: 0; padding-left: 18px; overflow-wrap: anywhere; }
</style>
