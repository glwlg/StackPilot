<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { Archive, Copy, Download, File, Folder, FolderPlus, KeyRound, RefreshCw, Save, Search, Star, Trash2, Upload } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { useRouteQueryState } from '@/composables/useRouteQueryState'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { stackpilotApi } from '@/services/stackpilot'
import { formatError } from '@/services/api'
import { useTargetStore } from '@/stores/target'

const target = useTargetStore()

const listing = ref<any>(null)
const currentPath = ref('')
const selectedEntry = ref<any | null>(null)
const selectedPath = ref('')
const content = ref('')
const status = ref('')
const error = ref('')
const newDirName = ref('')
const renameName = ref('')
const transferDestination = ref('')
const searchQuery = ref('')
const searchResults = ref<any[]>([])
const favorites = ref<any[]>([])
const largeResults = ref<any[]>([])
const permissions = ref<any | null>(null)
const uploadInput = ref<HTMLInputElement | null>(null)
const pendingAction = ref<'delete' | 'rename' | 'move' | 'copy' | 'archive' | 'extract' | 'chmod' | null>(null)
const modeInput = ref('0644')
const loading = ref(false)

useRouteQueryState('q', searchQuery, { defaultValue: '' })

const pathParts = computed(() => (currentPath.value ? currentPath.value.split('/').filter(Boolean) : []))
const serverRoot = computed(() => listing.value?.root || '/')
const currentDisplayPath = computed(() => `/${currentPath.value || ''}`)

function joinPath(base: string, name: string) {
  return [base, name].filter(Boolean).join('/')
}

async function load(path = currentPath.value) {
  loading.value = true
  error.value = ''
  if (!target.scope) {
    listing.value = null
    loading.value = false
    return
  }
  try {
    listing.value = await stackpilotApi.files(path, target.scope)
    favorites.value = await stackpilotApi.fileFavorites()
    currentPath.value = listing.value.path || ''
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function openEntry(entry: any) {
  selectEntry(entry)
  if (entry.type === 'directory') {
    selectedPath.value = ''
    content.value = ''
    await load(entry.path)
    return
  }
  error.value = ''
  status.value = ''
  try {
    const data = await stackpilotApi.readFile(entry.path, target.scope)
    selectedPath.value = data.path
    content.value = data.content
  } catch (err) {
    selectedPath.value = ''
    content.value = ''
    error.value = formatError(err)
  }
}

function selectEntry(entry: any) {
  selectedEntry.value = entry
  renameName.value = entry.name
  modeInput.value = entry.mode ? `0${Number(entry.mode).toString(8)}` : '0644'
  loadPermissions(entry.path)
}

async function loadPermissions(path: string) {
  error.value = ''
  try {
    permissions.value = await stackpilotApi.filePermissions(path, target.scope)
    modeInput.value = `0${Number(permissions.value.mode).toString(8)}`
  } catch (err) {
    permissions.value = null
    error.value = formatError(err)
  }
}

async function save() {
  if (!selectedPath.value) return
  error.value = ''
  status.value = ''
  try {
    await stackpilotApi.writeFile({ path: selectedPath.value, content: content.value }, target.scope)
    status.value = '已保存'
    await load()
  } catch (err) {
    error.value = formatError(err)
  }
}

async function createDirectory() {
  if (!newDirName.value.trim()) return
  error.value = ''
  status.value = ''
  try {
    await stackpilotApi.createDirectory(joinPath(currentPath.value, newDirName.value.trim()), target.scope)
    status.value = '目录已创建'
    newDirName.value = ''
    await load()
  } catch (err) {
    error.value = formatError(err)
  }
}

async function uploadSelected(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  error.value = ''
  status.value = ''
  try {
    await stackpilotApi.uploadFile(currentPath.value, file, target.scope)
    status.value = '文件已上传'
    input.value = ''
    await load()
  } catch (err) {
    error.value = formatError(err)
  }
}

async function runSearch() {
  if (!searchQuery.value.trim()) return
  error.value = ''
  try {
    const result = await stackpilotApi.searchFiles(searchQuery.value.trim(), currentPath.value, 100, target.scope)
    searchResults.value = result.matches || []
  } catch (err) {
    error.value = formatError(err)
  }
}

async function confirmAction() {
  if (!pendingAction.value || !selectedEntry.value) return
  error.value = ''
  status.value = ''
  try {
    if (pendingAction.value === 'delete') await stackpilotApi.deleteFile(selectedEntry.value.path, target.scope)
    if (pendingAction.value === 'rename') await stackpilotApi.renameFile(selectedEntry.value.path, renameName.value, target.scope)
    if (pendingAction.value === 'move') await stackpilotApi.moveFile(selectedEntry.value.path, transferDestination.value, target.scope)
    if (pendingAction.value === 'copy') await stackpilotApi.copyFile(selectedEntry.value.path, transferDestination.value, target.scope)
    if (pendingAction.value === 'archive') await stackpilotApi.archiveFile(selectedEntry.value.path, target.scope)
    if (pendingAction.value === 'extract') await stackpilotApi.extractFile(selectedEntry.value.path, target.scope)
    if (pendingAction.value === 'chmod') await stackpilotApi.chmodFile(selectedEntry.value.path, modeInput.value, target.scope)
    status.value = '操作已完成'
    pendingAction.value = null
    selectedEntry.value = null
    await load()
  } catch (err) {
    error.value = formatError(err)
  }
}

async function addFavorite() {
  error.value = ''
  try {
    await stackpilotApi.addFileFavorite(currentPath.value || '', currentPath.value ? currentPath.value.split('/').pop() || currentPath.value : '服务器根目录')
    favorites.value = await stackpilotApi.fileFavorites()
  } catch (err) {
    error.value = formatError(err)
  }
}

async function removeFavorite(id: number) {
  error.value = ''
  try {
    await stackpilotApi.deleteFileFavorite(id)
    favorites.value = await stackpilotApi.fileFavorites()
  } catch (err) {
    error.value = formatError(err)
  }
}

async function scanLargeFiles() {
  error.value = ''
  try {
    const result = await stackpilotApi.largeFiles(currentPath.value, 10 * 1024 * 1024, 50, target.scope)
    largeResults.value = result.matches || []
  } catch (err) {
    error.value = formatError(err)
  }
}

async function downloadEntry(entry = selectedEntry.value) {
  if (!entry || entry.type !== 'file') return
  error.value = ''
  status.value = ''
  try {
    await stackpilotApi.downloadFile(entry.path, target.scope)
  } catch (err) {
    error.value = formatError(err)
  }
}

function parentPath() {
  if (!currentPath.value) return ''
  return currentPath.value.split('/').slice(0, -1).join('/')
}

watch(searchQuery, (value) => {
  if (!value.trim()) searchResults.value = []
})

onMounted(async () => {
  await load('')
  if (searchQuery.value.trim()) await runSearch()
})

watch(() => target.scopeQuery, () => load(''))
</script>

<template>
  <section class="page">
    <PageHeader title="文件" description="浏览、上传、下载和管理服务器文件。">
      <button class="btn" @click="load(parentPath())">上级目录</button>
      <button class="btn" :disabled="loading" @click="load()"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <TargetCapabilityGate capability="files" single>
    <section class="panel">
      <div class="panel-header">
        <div class="crumbs file-crumbs">
          <button class="crumb crumb-btn" type="button" @click="load('')">/</button>
          <button
            v-for="(part, idx) in pathParts"
            :key="`${part}:${idx}`"
            class="crumb crumb-btn"
            type="button"
            @click="load(pathParts.slice(0, idx + 1).join('/'))"
          >
            {{ part }}
          </button>
        </div>
        <span class="muted mono">根目录 {{ serverRoot }}</span>
      </div>
      <div class="panel-body file-toolbar-row">
        <div class="toolbar">
          <input v-model="newDirName" class="input max-w-220" placeholder="新建目录名称" />
          <button class="btn btn-small" type="button" @click="createDirectory"><FolderPlus :size="15" aria-hidden="true" />新建</button>
          <input ref="uploadInput" type="file" class="hidden-input" @change="uploadSelected" />
          <button class="btn btn-small" type="button" @click="uploadInput?.click()"><Upload :size="15" aria-hidden="true" />上传</button>
        </div>
        <div class="toolbar">
          <div class="search-input-wrap max-w-240">
            <Search :size="14" class="search-input-icon" aria-hidden="true" />
            <input v-model="searchQuery" class="input search-input-field" placeholder="搜索文件名…" @keyup.enter="runSearch" />
          </div>
          <button class="btn btn-small" type="button" @click="runSearch">搜索</button>
          <button class="btn btn-small" type="button" @click="scanLargeFiles">大文件</button>
          <button class="btn btn-small" type="button" @click="addFavorite"><Star :size="14" aria-hidden="true" />收藏</button>
        </div>
      </div>
    </section>

    <section v-if="favorites.length" class="panel">
      <div class="panel-header"><h2 class="panel-title">常用目录</h2></div>
      <div class="table-shell">
        <table class="table table-compact">
          <tbody>
            <tr v-for="favorite in favorites" :key="favorite.id">
              <td>{{ favorite.name }}</td>
              <td><span class="mono text-ellipsis">{{ favorite.path || '/' }}</span></td>
              <td>
                <div class="toolbar">
                  <button class="btn" @click="load(favorite.path)">打开</button>
                  <button class="btn btn-ghost-danger" @click="removeFavorite(favorite.id)">移除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <div class="grid-two">
      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">目录 /{{ currentPath }}</h2>
          <span class="muted">{{ listing?.entries?.length || 0 }} 项</span>
        </div>
        <StateBlock v-if="loading && !listing" title="正在读取目录" description="正在扫描当前服务器目录。" />
        <div v-if="listing?.entries?.length" class="table-shell file-table-shell">
          <table class="table table-compact">
            <thead><tr><th>名称</th><th>大小</th><th>更新时间</th><th>操作</th></tr></thead>
            <tbody>
              <tr v-for="entry in listing?.entries || []" :key="entry.path" :class="{ 'is-selected-row': selectedEntry?.path === entry.path }">
                <td @click="openEntry(entry)" class="cursor-pointer">
                  <span class="file-name-cell">
                    <Folder v-if="entry.type === 'directory'" :size="15" class="file-dir-icon" aria-hidden="true" />
                    <File v-else :size="15" class="muted" aria-hidden="true" />
                    <span class="text-ellipsis">{{ entry.name }}</span>
                  </span>
                </td>
                <td class="mono muted">{{ entry.type === 'directory' ? '目录' : formatBytes(entry.size) }}</td>
                <td class="mono muted nowrap">{{ formatDate(entry.updated_at) }}</td>
                <td>
                  <div class="toolbar nowrap">
                    <button class="btn btn-small" type="button" @click="openEntry(entry)">{{ entry.type === 'directory' ? '打开' : '查看' }}</button>
                    <button class="btn btn-small" type="button" @click="selectEntry(entry)">详情</button>
                    <button v-if="entry.type === 'file'" class="btn btn-small" type="button" title="下载" @click="downloadEntry(entry)"><Download :size="14" aria-hidden="true" /></button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <StateBlock v-if="listing && !listing.entries.length" title="目录为空" :description="`当前路径 ${currentDisplayPath} 没有文件或子目录。可以上传文件或新建目录。`" :icon="Folder" />
      </section>

      <section class="panel file-detail-panel" :class="{ 'panel-muted': !selectedEntry }">
        <div class="panel-header">
          <h2 class="panel-title">{{ selectedPath || selectedEntry?.path || '文件详情' }}</h2>
          <div class="toolbar">
            <button v-if="selectedEntry?.type === 'file'" class="btn" @click="downloadEntry()"><Download :size="17" />下载</button>
            <button v-if="selectedPath" class="btn btn-primary" @click="save"><Save :size="17" />保存</button>
          </div>
        </div>
        <div class="panel-body">
          <StateBlock v-if="!selectedEntry" title="选择文件或目录" description="选择列表中的对象后，可以查看内容、权限和可用操作。" :icon="File" />
          <div v-if="selectedEntry" class="toolbar mb-12">
            <button class="btn" @click="pendingAction = 'rename'">重命名</button>
            <button class="btn" @click="pendingAction = 'copy'"><Copy :size="16" />复制</button>
            <button class="btn" @click="pendingAction = 'move'">移动</button>
            <button class="btn" @click="pendingAction = 'chmod'"><KeyRound :size="16" />权限</button>
            <button class="btn" @click="pendingAction = 'archive'"><Archive :size="16" />压缩</button>
            <button v-if="selectedEntry.type === 'file' && selectedEntry.name.endsWith('.zip')" class="btn" @click="pendingAction = 'extract'">解压</button>
            <button class="btn btn-ghost-danger danger-zone" @click="pendingAction = 'delete'"><Trash2 :size="16" />删除</button>
          </div>
          <div v-if="permissions && selectedEntry" class="alert mb-12">
            <strong>权限</strong>
            <span class="mono">{{ permissions.mode_text }} / 0{{ Number(permissions.mode).toString(8) }}</span>
          </div>
          <textarea v-if="selectedPath" v-model="content" class="textarea mono" placeholder="选择一个文本文件"></textarea>
          <StateBlock v-else-if="selectedEntry" title="对象信息" description="目录和二进制文件显示权限与对象操作。文本文件打开后可编辑保存。" />
        </div>
      </section>
    </div>

    <section v-if="searchResults.length" class="panel">
      <div class="panel-header"><h2 class="panel-title">搜索结果</h2></div>
      <div class="table-shell">
        <table class="table table-compact">
          <tbody>
            <tr v-for="entry in searchResults" :key="entry.path">
              <td>{{ entry.name }}</td>
              <td><span class="mono text-ellipsis">{{ entry.path }}</span></td>
              <td>{{ entry.type === 'directory' ? '目录' : '文件' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-if="largeResults.length" class="panel">
      <div class="panel-header"><h2 class="panel-title">大文件</h2></div>
      <div class="table-shell">
        <table class="table table-compact">
          <thead><tr><th>名称</th><th>路径</th><th>大小</th><th>更新时间</th></tr></thead>
          <tbody>
            <tr v-for="entry in largeResults" :key="entry.path">
              <td>{{ entry.name }}</td>
              <td><span class="mono text-ellipsis">{{ entry.path }}</span></td>
              <td>{{ formatBytes(entry.size) }}</td>
              <td>{{ formatDate(entry.updated_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <ActionConfirmDialog
      :open="Boolean(pendingAction)"
      :title="pendingAction === 'delete' ? '删除路径' : pendingAction === 'rename' ? '重命名路径' : pendingAction === 'move' ? '移动路径' : pendingAction === 'copy' ? '复制路径' : pendingAction === 'archive' ? '压缩路径' : pendingAction === 'chmod' ? '修改权限' : '解压路径'"
      :message="selectedEntry ? `目标：${selectedEntry.path}` : ''"
      :confirm-label="pendingAction === 'delete' ? '删除' : '确认'"
      :danger="pendingAction === 'delete'"
      @close="pendingAction = null"
      @confirm="confirmAction"
    >
      <div v-if="pendingAction === 'rename'" class="field mb-16">
        <label>新名称</label>
        <input v-model="renameName" class="input" />
      </div>
      <div v-if="pendingAction === 'move' || pendingAction === 'copy'" class="field mb-16">
        <label>目标目录</label>
        <input v-model="transferDestination" class="input" placeholder="留空表示根目录" />
      </div>
      <div v-if="pendingAction === 'chmod'" class="field mb-16">
        <label>权限</label>
        <input v-model="modeInput" class="input mono" placeholder="0644" />
      </div>
    </ActionConfirmDialog>
    </TargetCapabilityGate>
  </section>
</template>
