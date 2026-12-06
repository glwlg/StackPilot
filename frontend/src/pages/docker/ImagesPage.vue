<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Download, Image as ImageIcon, ListChecks, RefreshCw, Search, Trash2 } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import DataTable from '@/components/shared/DataTable.vue'
import EmptyState from '@/components/shared/EmptyState.vue'
import ErrorState from '@/components/shared/ErrorState.vue'
import LoadingState from '@/components/shared/LoadingState.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { DOCKER_WORKSPACE_TABS } from '@/data/workspaceTabs'
import { useRouteQueryState } from '@/composables/useRouteQueryState'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'

const target = useTargetStore()
const rows = ref<any[]>([])
const cleanupPlan = ref<any | null>(null)
const error = ref('')
const status = ref('')
const imageName = ref('')
const registryConfigDir = ref('')
const pendingDelete = ref<any | null>(null)
const pendingBatchDelete = ref(false)
const pendingPull = ref(false)
const submittingTask = ref(false)
const pulling = ref(false)
const loadingImages = ref(false)
const loadingPlan = ref(false)
const elapsedSeconds = ref(0)
const scanTimer = ref<number | null>(null)
const query = ref('')
const selectedImageIds = ref<string[]>([])

useRouteQueryState('q', query, { defaultValue: '' })

const loading = computed(() => loadingImages.value || loadingPlan.value)
const trimmedImageName = computed(() => imageName.value.trim())
const isRemoteTarget = computed(() => target.selectedServers.length === 1 && target.selectedServers[0]?.auth_type !== 'local-docker-socket')
const dockerActionBlocked = computed(() => Boolean(error.value) || loading.value)
const canPreparePull = computed(() => Boolean(trimmedImageName.value) && !dockerActionBlocked.value && !pulling.value)
const filteredRows = computed(() => {
  const needle = query.value.trim().toLowerCase()
  const matched = rows.value.filter((row) => {
    const text = [row.tags?.join(' ') || '', row.short_id || '', row.id || ''].join(' ').toLowerCase()
    return !needle || text.includes(needle)
  })
  return matched.slice(0, 160)
})
const cleanupCandidates = computed(() => (cleanupPlan.value?.candidates || []).slice(0, 80))
const reclaimableCandidates = computed(() => (cleanupPlan.value?.candidates || []).filter((item: any) => item.reclaimable))
const selectedImageItems = computed(() => {
  const selected = new Set(selectedImageIds.value)
  return reclaimableCandidates.value.filter((item: any) => selected.has(item.id))
})
const selectedImageBytes = computed(() => selectedImageItems.value.reduce((total: number, item: any) => total + Number(item.size || 0), 0))
const matchedCount = computed(() => {
  const needle = query.value.trim().toLowerCase()
  if (!needle) return rows.value.length
  return rows.value.filter((row) => [row.tags?.join(' ') || '', row.short_id || '', row.id || ''].join(' ').toLowerCase().includes(needle)).length
})
const pullSource = computed(() => {
  const image = trimmedImageName.value
  const firstSegment = image.split('/')[0] || ''
  if (!image.includes('/')) return 'Docker Hub 默认仓库'
  if (firstSegment.includes('.') || firstSegment.includes(':') || firstSegment === 'localhost') return firstSegment
  return 'Docker Hub 命名空间'
})
const imageDeleteConfirmReady = computed(() => {
  if (!pendingDelete.value || dockerActionBlocked.value || submittingTask.value) return false
  return true
})
const batchImageDeleteConfirmReady = computed(() =>
  Boolean(selectedImageItems.value.length) && !dockerActionBlocked.value && !submittingTask.value,
)

const pullConfirmMessage = computed(() =>
  trimmedImageName.value
    ? `镜像：${trimmedImageName.value}。来源：${pullSource.value}。拉取会占用网络带宽和目标磁盘空间，镜像层较大时可能持续数分钟。`
    : '',
)

function startTimer() {
  elapsedSeconds.value = 0
  if (scanTimer.value) window.clearInterval(scanTimer.value)
  scanTimer.value = window.setInterval(() => {
    elapsedSeconds.value += 1
  }, 1000)
}

function stopTimerIfDone() {
  if (!loadingImages.value && !loadingPlan.value && scanTimer.value) {
    window.clearInterval(scanTimer.value)
    scanTimer.value = null
  }
}

async function load(clearStatus = true) {
  error.value = ''
  if (clearStatus) status.value = ''
  loadingImages.value = true
  loadingPlan.value = true
  startTimer()
  if (!target.scope) {
    loadingImages.value = false
    loadingPlan.value = false
    stopTimerIfDone()
    return
  }
  stackpilotApi.images(target.scope)
    .then((imageRows) => {
      rows.value = imageRows
    })
    .catch((err) => {
      error.value = formatError(err)
    })
    .finally(() => {
      loadingImages.value = false
      stopTimerIfDone()
    })
  stackpilotApi.imageCleanupPlan(target.scope)
    .then((plan) => {
      cleanupPlan.value = plan
    })
    .catch((err) => {
      error.value = formatError(err)
    })
    .finally(() => {
      loadingPlan.value = false
      stopTimerIfDone()
    })
}

function imageLabel(item: any) {
  return item.tags?.join('、') || item.short_id || item.id
}

function shortImageId(item: any) {
  return String(item.short_id || item.id || '').replace(/^sha256:/, '').slice(0, 12)
}

function selectedImageSet() {
  return new Set(selectedImageIds.value)
}

function toggleImageSelection(item: any) {
  if (!item.reclaimable) return
  const selected = selectedImageSet()
  if (selected.has(item.id)) selected.delete(item.id)
  else selected.add(item.id)
  selectedImageIds.value = Array.from(selected)
}

function selectVisibleImages() {
  const selected = selectedImageSet()
  for (const item of cleanupCandidates.value) {
    if (item.reclaimable) selected.add(item.id)
  }
  selectedImageIds.value = Array.from(selected)
}

function selectAllReclaimableImages() {
  selectedImageIds.value = reclaimableCandidates.value.map((item: any) => item.id)
}

function clearImageSelection() {
  selectedImageIds.value = []
}

function closeBatchDeleteDialog() {
  if (submittingTask.value) return
  pendingBatchDelete.value = false
}

async function confirmPull() {
  if (!canPreparePull.value) return
  error.value = ''
  status.value = ''
  pulling.value = true
  try {
    const image = trimmedImageName.value
    await stackpilotApi.pullImage(image, target.scope, isRemoteTarget.value ? registryConfigDir.value.trim() : '')
    imageName.value = ''
    pendingPull.value = false
    await load(false)
    status.value = `镜像已拉取：${image}`
  } catch (err) {
    error.value = formatError(err)
  } finally {
    pulling.value = false
  }
}

async function confirmDelete() {
  if (!pendingDelete.value || !imageDeleteConfirmReady.value) return
  error.value = ''
  status.value = ''
  submittingTask.value = true
  try {
    const imageId = pendingDelete.value.id
    const image = imageLabel(pendingDelete.value)
    await stackpilotApi.removeImage(imageId, false, target.scope)
    pendingDelete.value = null
    selectedImageIds.value = selectedImageIds.value.filter((id) => id !== imageId)
    await load(false)
    status.value = `镜像已删除：${image}`
  } catch (err) {
    error.value = formatError(err)
  } finally {
    submittingTask.value = false
  }
}

async function confirmBatchDelete() {
  const targets = [...selectedImageItems.value]
  if (!targets.length || !batchImageDeleteConfirmReady.value) return
  error.value = ''
  status.value = ''
  submittingTask.value = true
  try {
    const result = await stackpilotApi.removeImages(targets.map((item: any) => item.id), false, target.scope)
    selectedImageIds.value = []
    pendingBatchDelete.value = false
    await load(false)
    status.value = `已删除 ${result.removed_count ?? targets.length} 个镜像`
    if (result.failed_count) {
      error.value = (result.errors || []).map((item: any) => item.message).join('；') || `有 ${result.failed_count} 个镜像未删除`
    }
  } catch (err) {
    error.value = formatError(err)
  } finally {
    submittingTask.value = false
  }
}

function openDeleteDialog(item: any) {
  pendingDelete.value = item
}

function closeDeleteDialog() {
  if (submittingTask.value) return
  pendingDelete.value = null
}

onMounted(load)
watch(() => target.scopeQuery, () => load())
onBeforeUnmount(() => {
  if (scanTimer.value) window.clearInterval(scanTimer.value)
})
</script>

<template>
  <section class="page">
    <PageHeader title="镜像" description="查看 Docker 镜像标签、大小、空间清理与镜像拉取。">
      <button class="btn" :disabled="loading" @click="() => load()"><RefreshCw :size="16" />刷新</button>
    </PageHeader>
    <WorkspaceTabs :items="DOCKER_WORKSPACE_TABS" aria-label="Docker 工作区" />
    <section class="panel images-pull-bar">
      <div class="images-pull-copy">
        <strong>拉取远程镜像</strong>
        <span class="muted">支持 Docker Hub、GHCR 或自建仓库标签</span>
      </div>
      <div class="toolbar">
        <input v-model="imageName" class="input w-280" placeholder="镜像名，例如 nginx:latest" />
        <button class="btn btn-primary btn-small" :disabled="!canPreparePull" @click="pendingPull = true"><Download :size="15" />拉取镜像</button>
      </div>
    </section>
    <ErrorState v-if="error" title="镜像扫描失败" :message="error">
      <button class="btn" type="button" @click="() => load()">重试</button>
      <span class="muted">恢复 Docker 连接后可执行镜像拉取和删除。</span>
    </ErrorState>
    <div v-if="status" class="alert">{{ status }}</div>
    <TargetCapabilityGate capability="docker" single>
    <section v-if="loading" class="panel panel-flat">
      <LoadingState
        title="正在扫描镜像"
        description="镜像清单和清理分析会分别返回，已读取的结果会先显示。"
        :stage="loadingImages ? '读取镜像清单' : loadingPlan ? '分析清理候选' : '整理结果'"
        :elapsed-seconds="elapsedSeconds"
        :current="rows.length || undefined"
      >
        <div class="scan-steps pad-y-12">
          <div class="scan-step" :class="{ 'scan-step-active': loadingImages, 'scan-step-done': !loadingImages && rows.length }">
            <span>镜像清单</span>
            <strong>{{ loadingImages ? '读取中' : rows.length ? `${rows.length} 个镜像` : '未完成' }}</strong>
          </div>
          <div class="scan-step" :class="{ 'scan-step-active': loadingPlan, 'scan-step-done': cleanupPlan }">
            <span>清理分析</span>
            <strong>{{ loadingPlan ? '分析中' : cleanupPlan ? `可释放 ${formatBytes(cleanupPlan.total_reclaimable || 0)}` : '未完成' }}</strong>
          </div>
        </div>
      </LoadingState>
    </section>
    <section v-if="cleanupPlan" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">清理计划</h2>
        <div class="toolbar">
          <span class="muted">可释放 {{ formatBytes(cleanupPlan.total_reclaimable || 0) }} · 已选 {{ selectedImageItems.length }} / {{ reclaimableCandidates.length }}</span>
          <button class="btn" type="button" @click="selectVisibleImages">选择本页</button>
          <button class="btn" type="button" @click="selectAllReclaimableImages">选择全部可清理</button>
          <button class="btn" type="button" :disabled="!selectedImageItems.length" @click="clearImageSelection">清空</button>
          <button class="btn btn-ghost-danger" type="button" :disabled="!selectedImageItems.length || submittingTask || dockerActionBlocked" @click="pendingBatchDelete = true">
            <Trash2 :size="16" />
            批量删除
          </button>
        </div>
      </div>
      <EmptyState v-if="!cleanupPlan.candidates?.length" title="暂无可清理镜像" description="当前没有发现可安全释放空间的镜像。" />
      <DataTable v-else :columns="['选择', '镜像', '大小', '原因', '操作']">
          <tr v-for="item in cleanupCandidates" :key="item.id">
            <td>
              <input
                type="checkbox"
                :disabled="!item.reclaimable"
                :aria-label="`选择清理候选镜像 ${imageLabel(item)}`"
                :checked="selectedImageIds.includes(item.id)"
                @change="toggleImageSelection(item)"
              />
            </td>
            <td><span class="mono text-ellipsis">{{ item.tags.join('、') || item.short_id }}</span></td>
            <td>{{ formatBytes(item.size) }}</td>
            <td>{{ item.reasons.join('、') }}</td>
            <td>
              <button v-if="item.reclaimable" class="btn btn-ghost-danger" :disabled="dockerActionBlocked || submittingTask" @click="openDeleteDialog(item)">
                <Trash2 :size="16" />
                删除
              </button>
              <span v-else class="muted"><ListChecks :size="16" /> 使用中</span>
            </td>
          </tr>
      </DataTable>
    </section>
    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">镜像清单</h2>
        <div class="toolbar">
          <span v-if="rows.length" class="muted">显示 {{ filteredRows.length }} / {{ matchedCount }}</span>
          <div class="search-input-wrap">
            <Search :size="15" class="search-input-icon" aria-hidden="true" />
            <input v-model="query" class="input search-input-field" placeholder="搜索标签或镜像 ID…" aria-label="搜索镜像" />
          </div>
        </div>
      </div>
      <DataTable v-if="rows.length" :columns="['镜像', 'ID', '大小', '创建时间', '操作']">
          <tr v-for="row in filteredRows" :key="row.id">
            <td><span class="mono text-ellipsis">{{ row.tags.join('、') || '<none>' }}</span></td>
            <td class="mono">{{ row.short_id }}</td>
            <td>{{ formatBytes(row.size) }}</td>
            <td>{{ formatDate(row.created) }}</td>
            <td><span class="muted">清理候选中处理</span></td>
          </tr>
      </DataTable>
      <EmptyState v-if="rows.length && !filteredRows.length" title="没有匹配的镜像" description="调整搜索关键词后再试。" />
      <EmptyState v-if="!loading && !rows.length && !error" title="未发现镜像" description="Docker 当前没有可展示的镜像。可以拉取镜像或通过应用市场安装应用。" :icon="ImageIcon">
        <RouterLink class="btn" to="/marketplace">应用市场</RouterLink>
      </EmptyState>
    </section>
    <ActionConfirmDialog
      :open="pendingPull"
      title="拉取镜像"
      :message="pullConfirmMessage"
      confirm-label="拉取"
      busy-label="正在拉取"
      :busy="pulling"
      :confirm-disabled="!canPreparePull"
      @close="pendingPull = false"
      @confirm="confirmPull"
    >
      <div v-if="isRemoteTarget" class="field">
        <label>目标机 Docker 认证目录（可选）</label>
        <input v-model="registryConfigDir" class="input mono" placeholder="/home/user/.docker" :disabled="pulling" />
        <small class="muted">私有仓库填写目标机上包含 config.json 的目录。</small>
      </div>
    </ActionConfirmDialog>
    <ActionConfirmDialog
      :open="Boolean(pendingDelete)"
      title="删除镜像"
      :message="pendingDelete ? `将删除镜像：${imageLabel(pendingDelete)}。删除后依赖该镜像的新容器需要重新拉取。` : ''"
      confirm-label="删除"
      busy-label="正在删除"
      danger
      :busy="submittingTask"
      :confirm-disabled="!imageDeleteConfirmReady"
      @close="closeDeleteDialog"
      @confirm="confirmDelete"
    >
      <div v-if="pendingDelete" class="confirm-fields">
        <div class="confirm-detail-grid">
          <div>
            <span class="meta-label">镜像</span>
            <strong class="mono">{{ imageLabel(pendingDelete) }}</strong>
          </div>
          <div>
            <span class="meta-label">短 ID</span>
            <strong class="mono">{{ shortImageId(pendingDelete) }}</strong>
          </div>
        </div>
      </div>
    </ActionConfirmDialog>
    <ActionConfirmDialog
      :open="pendingBatchDelete"
      title="批量删除镜像"
      :message="`将删除 ${selectedImageItems.length} 个未使用镜像，预计释放 ${formatBytes(selectedImageBytes)}。使用中的镜像不会被纳入本次选择。`"
      confirm-label="删除"
      busy-label="正在删除"
      danger
      :busy="submittingTask"
      :confirm-disabled="!batchImageDeleteConfirmReady"
      @close="closeBatchDeleteDialog"
      @confirm="confirmBatchDelete"
    >
      <div class="confirm-fields">
        <div class="confirm-volume-list">
          <span v-for="item in selectedImageItems.slice(0, 8)" :key="`confirm:${item.id}`" class="chip mono">{{ imageLabel(item) }}</span>
          <span v-if="selectedImageItems.length > 8" class="chip">+{{ selectedImageItems.length - 8 }} 个</span>
        </div>
      </div>
    </ActionConfirmDialog>
    </TargetCapabilityGate>
  </section>
</template>
