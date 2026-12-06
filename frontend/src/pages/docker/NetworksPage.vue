<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Network, RefreshCw, Trash2 } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import DataTable from '@/components/shared/DataTable.vue'
import DetailDrawer from '@/components/shared/DetailDrawer.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { DOCKER_WORKSPACE_TABS } from '@/data/workspaceTabs'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { DockerNetwork } from '@/types'

const target = useTargetStore()
const rows = ref<DockerNetwork[]>([])
const error = ref('')
const status = ref('')
const pendingDelete = ref<DockerNetwork | null>(null)
const pendingBatchDelete = ref(false)
const selected = ref<DockerNetwork | null>(null)
const loading = ref(false)
const deleting = ref(false)
const selectedNetworkIds = ref<Set<string>>(new Set())

const removableRows = computed(() => rows.value.filter((row) => row.removable))
const selectedNetworkRows = computed(() => rows.value.filter((row) => selectedNetworkIds.value.has(row.id) && row.removable))
const allRemovableSelected = computed(() => removableRows.value.length > 0 && removableRows.value.every((row) => selectedNetworkIds.value.has(row.id)))

async function load(clearStatus = true) {
  loading.value = true
  error.value = ''
  if (clearStatus) status.value = ''
  try {
    if (!target.scope) return
    rows.value = await stackpilotApi.networks(target.scope)
    selectedNetworkIds.value = new Set([...selectedNetworkIds.value].filter((id) => rows.value.some((row) => row.id === id && row.removable)))
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function confirmDelete() {
  if (!pendingDelete.value) return
  const networkName = pendingDelete.value.name
  const networkId = pendingDelete.value.id
  error.value = ''
  status.value = ''
  deleting.value = true
  try {
    await stackpilotApi.removeNetwork(networkId, target.scope)
    selected.value = null
    pendingDelete.value = null
    selectedNetworkIds.value = new Set([...selectedNetworkIds.value].filter((id) => id !== networkId))
    status.value = `网络 ${networkName} 已删除`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    deleting.value = false
  }
}

async function confirmBatchDelete() {
  const targets = selectedNetworkRows.value
  if (!targets.length) return
  error.value = ''
  status.value = ''
  deleting.value = true
  try {
    const result = await stackpilotApi.removeNetworks(targets.map((row) => row.id), target.scope)
    pendingBatchDelete.value = false
    selectedNetworkIds.value = new Set()
    status.value = result.failed_count
      ? `已删除 ${result.removed_count} 个网络，${result.failed_count} 个失败`
      : `已删除 ${result.removed_count} 个网络`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    deleting.value = false
  }
}

function networkOwner(row: DockerNetwork) {
  const project = row.labels?.['com.docker.compose.project']
  if (project) return `Compose：${project}`
  if (['bridge', 'host', 'none'].includes(row.name)) return 'Docker 系统网络'
  if (row.name.startsWith('stackpilot-')) return 'StackPilot 管理网络'
  return '未标记归属'
}

function networkRisk(row: DockerNetwork) {
  if (!row.removable) return '系统网络或仍有关联资源，不能从这里删除。'
  if (row.containers > 0) return `当前有 ${row.containers} 个容器连接，删除会中断相关容器通信。`
  return '当前没有容器连接，删除前仍需确认它不是 Compose、应用或反向代理后续会复用的网络。'
}

function deleteMessage(row: DockerNetwork | null) {
  if (!row) return ''
  return `将删除网络 ${row.name}。${networkRisk(row)}`
}

function batchDeleteMessage() {
  return `将删除 ${selectedNetworkRows.value.length} 个当前未连接的网络。使用中的网络和 Docker 系统网络不会被选中。`
}

function openDeleteDialog(row: DockerNetwork) {
  pendingDelete.value = row
}

function closeDeleteDialog() {
  if (deleting.value) return
  pendingDelete.value = null
}

function closeBatchDeleteDialog() {
  if (deleting.value) return
  pendingBatchDelete.value = false
}

function toggleNetworkSelection(row: DockerNetwork) {
  if (!row.removable) return
  const next = new Set(selectedNetworkIds.value)
  if (next.has(row.id)) next.delete(row.id)
  else next.add(row.id)
  selectedNetworkIds.value = next
}

function toggleAllRemovable() {
  if (allRemovableSelected.value) {
    selectedNetworkIds.value = new Set()
    return
  }
  selectedNetworkIds.value = new Set(removableRows.value.map((row) => row.id))
}

onMounted(load)
watch(() => target.scopeQuery, () => load())
</script>

<template>
  <section class="page">
    <PageHeader title="网络" description="查看 Docker 网络、驱动和连接容器数量。">
      <button class="btn" :disabled="loading" @click="load()"><RefreshCw :size="16" aria-hidden="true" />刷新</button>
    </PageHeader>
    <WorkspaceTabs :items="DOCKER_WORKSPACE_TABS" aria-label="Docker 工作区" />
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <TargetCapabilityGate capability="docker" single>
    <section class="panel">
      <StateBlock v-if="loading && !rows.length" title="正在读取网络" description="正在扫描 Docker 网络和连接容器。" />
      <div v-if="rows.length" class="panel-header">
        <div class="toolbar">
          <h2 class="panel-title">网络列表</h2>
          <span class="muted">仅未连接且非系统网络可删除</span>
        </div>
        <div class="toolbar">
          <button class="btn btn-small" type="button" :disabled="!removableRows.length || deleting" @click="toggleAllRemovable">
            {{ allRemovableSelected ? '取消全选' : `全选可删除 (${removableRows.length})` }}
          </button>
          <span class="muted">已选 {{ selectedNetworkRows.length }} 个</span>
          <button class="btn btn-small btn-ghost-danger" type="button" :disabled="!selectedNetworkRows.length || deleting" @click="pendingBatchDelete = true">
            <Trash2 :size="14" />
            批量删除
          </button>
        </div>
      </div>
      <DataTable v-if="rows.length" :columns="['', '名称', '状态', '归属', '驱动', '连接容器', '操作']">
        <tr v-for="row in rows" :key="row.id">
          <td>
            <input
              type="checkbox"
              :aria-label="`选择网络 ${row.name}`"
              :checked="selectedNetworkIds.has(row.id)"
              :disabled="!row.removable || deleting"
              @change="toggleNetworkSelection(row)"
            />
          </td>
          <td><span class="mono cell-strong text-ellipsis network-name-cell" :title="row.name">{{ row.name }}</span></td>
          <td><StatusBadge :status="row.containers > 0 ? 'running' : 'disconnected'" :label="row.containers > 0 ? '使用中' : '当前未连接'" /></td>
          <td><span class="text-ellipsis network-owner-cell" :title="networkOwner(row)">{{ networkOwner(row) }}</span></td>
          <td class="mono nowrap-cell">{{ row.driver }} / {{ row.scope }}</td>
          <td>
            <div v-if="row.container_rows.length" class="chip-list network-chip-list">
              <RouterLink
                v-for="container in row.container_rows.slice(0, 3)"
                :key="`${row.id}:${container.id}`"
                class="chip mono"
                :to="`/docker/containers/${container.id}`"
              >
                {{ container.name || container.id.slice(0, 12) }}
              </RouterLink>
              <button
                v-if="row.container_rows.length > 3"
                class="chip chip-button mono"
                type="button"
                @click="selected = row"
              >
                +{{ row.container_rows.length - 3 }} 更多
              </button>
            </div>
            <span v-else class="muted">无当前连接</span>
          </td>
          <td>
            <div class="toolbar nowrap-actions">
              <button class="btn btn-small" type="button" @click="selected = row">查看影响</button>
              <button class="btn btn-small btn-ghost-danger" type="button" :disabled="!row.removable || deleting" @click="openDeleteDialog(row)">
                <Trash2 :size="14" />
                删除
              </button>
            </div>
          </td>
        </tr>
      </DataTable>
      <StateBlock v-if="!loading && !rows.length && !error" title="未发现网络" description="当前 Docker 没有可展示的网络。" :icon="Network" />
    </section>
    <DetailDrawer
      :open="Boolean(selected)"
      :title="selected?.name || '网络影响'"
      :description="selected ? networkRisk(selected) : ''"
      @close="selected = null"
    >
      <template #meta>
        <StatusBadge v-if="selected" :status="selected.containers > 0 ? 'running' : 'disconnected'" :label="selected.containers > 0 ? '使用中' : '当前未连接'" />
        <span v-if="selected" class="chip">{{ networkOwner(selected) }}</span>
        <span v-if="selected" class="chip mono">{{ selected.short_id }}</span>
      </template>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">网络状态</h3>
        <div class="detail-grid pad-0">
          <div><span class="meta-label">名称</span><strong class="mono text-ellipsis">{{ selected.name }}</strong></div>
          <div><span class="meta-label">连接状态</span><strong>{{ selected.containers > 0 ? `${selected.containers} 个容器连接` : '当前未连接容器' }}</strong></div>
          <div><span class="meta-label">驱动</span><strong>{{ selected.driver }}</strong></div>
          <div><span class="meta-label">范围</span><strong>{{ selected.scope }}</strong></div>
        </div>
      </div>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">关联容器</h3>
        <div v-if="selected.container_rows.length" class="chip-list">
          <RouterLink
            v-for="container in selected.container_rows"
            :key="`${selected.id}:detail:${container.id}`"
            class="chip"
            :to="`/docker/containers/${container.id}`"
          >
            {{ container.name || container.id.slice(0, 12) }}
          </RouterLink>
        </div>
        <div v-else class="alert alert-warning">当前没有容器连接此网络。删除前请确认它不是应用、Compose 或反向代理后续会复用的网络。</div>
      </div>
      <div v-if="selected" class="danger-panel">
        <strong>删除风险</strong>
        <span class="muted">{{ networkRisk(selected) }}</span>
        <button class="btn btn-ghost-danger" :disabled="!selected.removable || deleting" @click="openDeleteDialog(selected)">
          <Trash2 :size="16" />
          删除网络
        </button>
      </div>
    </DetailDrawer>
    <ActionConfirmDialog
      :open="Boolean(pendingDelete)"
      title="删除 Docker 网络"
      :message="deleteMessage(pendingDelete)"
      confirm-label="删除"
      busy-label="正在删除"
      danger
      :busy="deleting"
      @close="closeDeleteDialog"
      @confirm="confirmDelete"
    >
      <div v-if="pendingDelete" class="confirm-fields">
        <div class="confirm-detail-grid">
          <div>
            <span class="meta-label">网络</span>
            <strong class="mono">{{ pendingDelete.name }}</strong>
          </div>
          <div>
            <span class="meta-label">短 ID</span>
            <strong class="mono">{{ pendingDelete.short_id }}</strong>
          </div>
        </div>
      </div>
    </ActionConfirmDialog>
    <ActionConfirmDialog
      :open="pendingBatchDelete"
      title="批量删除 Docker 网络"
      :message="batchDeleteMessage()"
      confirm-label="删除"
      busy-label="正在删除"
      danger
      :busy="deleting"
      :confirm-disabled="!selectedNetworkRows.length"
      @close="closeBatchDeleteDialog"
      @confirm="confirmBatchDelete"
    >
      <div class="confirm-fields">
        <div class="confirm-volume-list">
          <span v-for="row in selectedNetworkRows.slice(0, 12)" :key="`delete:${row.id}`" class="chip mono">{{ row.name }}</span>
          <span v-if="selectedNetworkRows.length > 12" class="chip">+{{ selectedNetworkRows.length - 12 }} 个</span>
        </div>
      </div>
    </ActionConfirmDialog>
    </TargetCapabilityGate>
  </section>
</template>
