<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Database, RefreshCw, Trash2 } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import DetailDrawer from '@/components/shared/DetailDrawer.vue'
import VolumeCard from '@/components/docker/VolumeCard.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { DOCKER_WORKSPACE_TABS } from '@/data/workspaceTabs'
import { formatBytes } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { DockerVolume } from '@/types'

const target = useTargetStore()
const rows = ref<DockerVolume[]>([])
const error = ref('')
const status = ref('')
const pendingDelete = ref<DockerVolume | null>(null)
const pendingBatchDelete = ref(false)
const submittingTask = ref(false)
const selected = ref<DockerVolume | null>(null)
const loading = ref(false)
const selectedVolumeNames = ref<string[]>([])

const removableVolumes = computed(() => rows.value.filter((row) => !row.in_use))
const dockerActionBlocked = computed(() => Boolean(error.value) || loading.value)
const selectedVolumeRows = computed(() => {
  const selectedNames = new Set(selectedVolumeNames.value)
  return removableVolumes.value.filter((row) => selectedNames.has(row.name))
})
const selectedVolumeBytes = computed(() =>
  selectedVolumeRows.value.reduce((total, row) => total + Number(row.size || 0), 0),
)
const deleteConfirmReady = computed(() => Boolean(pendingDelete.value) && !dockerActionBlocked.value && !submittingTask.value)
const batchDeleteConfirmReady = computed(() => Boolean(selectedVolumeRows.value.length) && !dockerActionBlocked.value && !submittingTask.value)

async function load(clearStatus = true) {
  loading.value = true
  error.value = ''
  if (clearStatus) status.value = ''
  try {
    if (!target.scope) return
    rows.value = await stackpilotApi.volumes(target.scope)
  } catch (err) {
    rows.value = []
    selected.value = null
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function confirmDelete() {
  if (!pendingDelete.value || !deleteConfirmReady.value) return
  error.value = ''
  status.value = ''
  submittingTask.value = true
  try {
    const volumeName = pendingDelete.value.name
    await stackpilotApi.removeVolume(volumeName, false, target.scope)
    selected.value = null
    pendingDelete.value = null
    selectedVolumeNames.value = selectedVolumeNames.value.filter((name) => name !== volumeName)
    await load(false)
    status.value = `数据卷已删除：${volumeName}`
  } catch (err) {
    error.value = formatError(err)
  } finally {
    submittingTask.value = false
  }
}

function closeBatchDeleteDialog() {
  if (submittingTask.value) return
  pendingBatchDelete.value = false
}

async function confirmBatchDelete() {
  const targets = [...selectedVolumeRows.value]
  if (!targets.length || !batchDeleteConfirmReady.value) return
  error.value = ''
  status.value = ''
  submittingTask.value = true
  try {
    const result = await stackpilotApi.removeVolumes(targets.map((row) => row.name), false, target.scope)
    selectedVolumeNames.value = []
    pendingBatchDelete.value = false
    selected.value = null
    await load(false)
    status.value = `已删除 ${result.removed_count ?? targets.length} 个数据卷`
    if (result.failed_count) {
      error.value = (result.errors || []).map((item: any) => item.message).join('；') || `有 ${result.failed_count} 个数据卷未删除`
    }
  } catch (err) {
    error.value = formatError(err)
  } finally {
    submittingTask.value = false
  }
}

function selectedVolumeSet() {
  return new Set(selectedVolumeNames.value)
}

function toggleVolumeSelection(row: DockerVolume) {
  if (row.in_use || dockerActionBlocked.value) return
  const selectedNames = selectedVolumeSet()
  if (selectedNames.has(row.name)) selectedNames.delete(row.name)
  else selectedNames.add(row.name)
  selectedVolumeNames.value = Array.from(selectedNames)
}

function selectAllRemovableVolumes() {
  if (dockerActionBlocked.value) return
  selectedVolumeNames.value = removableVolumes.value.map((row) => row.name)
}

function clearVolumeSelection() {
  selectedVolumeNames.value = []
}

function volumeOwner(row: DockerVolume) {
  const project = row.labels?.['com.docker.compose.project']
  if (project) return `Compose：${project}`
  if (row.labels?.['com.docker.volume.name']) return 'Docker 管理卷'
  return '未标记归属'
}

function volumeRisk(row: DockerVolume) {
  if (row.in_use) return '正在被容器使用，不能删除。'
  return '当前没有容器挂载，删除前仍需确认它不是待恢复或待重新挂载的数据目录。'
}

function deleteMessage(row: DockerVolume | null) {
  if (!row) return ''
  return `将删除数据卷：${row.name}。${volumeRisk(row)}`
}

function openDeleteDialog(row: DockerVolume) {
  pendingDelete.value = row
}

function closeDeleteDialog() {
  if (submittingTask.value) return
  pendingDelete.value = null
}

function openBatchDeleteDialog() {
  pendingBatchDelete.value = true
}

onMounted(load)
watch(() => target.scopeQuery, () => load())
</script>

<template>
  <section class="page">
    <PageHeader title="数据卷" description="查看 Docker 数据卷、驱动和挂载位置。">
      <button class="btn" :disabled="loading" @click="load()"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <WorkspaceTabs :items="DOCKER_WORKSPACE_TABS" aria-label="Docker 工作区" />
    <div v-if="error" class="alert alert-danger">{{ error }} 恢复 Docker 连接后可继续管理数据卷。</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <TargetCapabilityGate capability="docker" single>
    <section class="panel">
      <div v-if="rows.length" class="panel-header">
        <h2 class="panel-title">数据卷清理</h2>
        <div class="toolbar">
          <span class="muted">未挂载 {{ removableVolumes.length }} 个 · 已选 {{ selectedVolumeRows.length }} 个 · {{ formatBytes(selectedVolumeBytes) }}</span>
          <button class="btn" type="button" :disabled="dockerActionBlocked" @click="selectAllRemovableVolumes">选择全部未挂载</button>
          <button class="btn" type="button" :disabled="!selectedVolumeRows.length" @click="clearVolumeSelection">清空</button>
          <button class="btn btn-ghost-danger" type="button" :disabled="!selectedVolumeRows.length || submittingTask || dockerActionBlocked" @click="openBatchDeleteDialog">
            <Trash2 :size="16" />
            批量删除
          </button>
        </div>
      </div>
      <StateBlock v-if="loading && !rows.length" title="正在读取数据卷" description="正在扫描 Docker 数据卷、挂载容器和宿主路径。" />
      <div v-if="rows.length" class="volume-grid">
        <VolumeCard
          v-for="row in rows"
          :key="row.name"
          :row="row"
          :selected="selectedVolumeNames.includes(row.name)"
          :owner="volumeOwner(row)"
          :actions-disabled="dockerActionBlocked"
          @toggle="toggleVolumeSelection"
          @inspect="selected = $event"
          @remove="openDeleteDialog"
        />
      </div>
      <StateBlock v-if="!loading && !rows.length && !error" title="未发现数据卷" description="当前 Docker 没有数据卷。安装应用或创建持久化容器后会显示在这里。" :icon="Database" />
    </section>
    <DetailDrawer
      :open="Boolean(selected)"
      :title="selected?.name || '数据卷影响'"
      :description="selected ? volumeRisk(selected) : ''"
      @close="selected = null"
    >
      <template #meta>
        <StatusBadge v-if="selected" :status="selected.in_use ? 'running' : 'unmounted'" :label="selected.in_use ? '使用中' : '当前未挂载'" />
        <span v-if="selected" class="chip">{{ volumeOwner(selected) }}</span>
        <span v-if="selected" class="chip">{{ selected.driver }}</span>
      </template>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">挂载与归属</h3>
        <div class="detail-grid pad-0">
          <div><span class="meta-label">名称</span><strong class="mono text-ellipsis">{{ selected.name }}</strong></div>
          <div><span class="meta-label">挂载状态</span><strong>{{ selected.in_use ? '正在被容器使用' : '当前未挂载容器' }}</strong></div>
          <div><span class="meta-label">挂载点</span><strong class="mono text-ellipsis">{{ selected.mountpoint }}</strong></div>
          <div><span class="meta-label">容量</span><strong>{{ selected.size === null || selected.size === undefined ? '--' : formatBytes(selected.size) }}</strong></div>
        </div>
      </div>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">关联容器</h3>
        <div v-if="selected.containers.length" class="chip-list">
          <span v-for="container in selected.containers" :key="`${selected.name}:detail:${container.id}`" class="chip">{{ container.name }} / {{ container.destination }}</span>
        </div>
        <div v-else class="alert alert-warning">当前没有容器挂载此数据卷。删除前请确认它不是待恢复或待重新挂载的数据目录。</div>
      </div>
      <div v-if="selected" class="danger-panel">
        <strong>删除风险</strong>
        <span class="muted">{{ volumeRisk(selected) }}</span>
        <button class="btn btn-ghost-danger" :disabled="selected.in_use || dockerActionBlocked" @click="openDeleteDialog(selected)">
          <Trash2 :size="16" />
          删除数据卷
        </button>
      </div>
    </DetailDrawer>
    <ActionConfirmDialog
      :open="Boolean(pendingDelete)"
      title="删除数据卷"
      :message="deleteMessage(pendingDelete)"
      confirm-label="删除"
      busy-label="正在删除"
      danger
      :busy="submittingTask"
      :confirm-disabled="!deleteConfirmReady"
      @close="closeDeleteDialog"
      @confirm="confirmDelete"
    />
    <ActionConfirmDialog
      :open="pendingBatchDelete"
      title="批量删除数据卷"
      :message="`将删除 ${selectedVolumeRows.length} 个当前未挂载的数据卷，预计释放 ${formatBytes(selectedVolumeBytes)}。未挂载不代表数据可丢弃，请确认这些数据卷不再用于恢复、迁移或重新挂载。`"
      confirm-label="删除"
      busy-label="正在删除"
      danger
      :busy="submittingTask"
      :confirm-disabled="!batchDeleteConfirmReady"
      @close="closeBatchDeleteDialog"
      @confirm="confirmBatchDelete"
    >
      <div class="confirm-fields">
        <div class="confirm-volume-list">
          <span v-for="row in selectedVolumeRows.slice(0, 8)" :key="`confirm:${row.name}`" class="chip mono">{{ row.name }}</span>
          <span v-if="selectedVolumeRows.length > 8" class="chip">+{{ selectedVolumeRows.length - 8 }} 个</span>
        </div>
      </div>
    </ActionConfirmDialog>
    </TargetCapabilityGate>
  </section>
</template>
