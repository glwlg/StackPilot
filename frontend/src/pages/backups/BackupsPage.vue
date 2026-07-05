<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { CalendarPlus, DatabaseBackup, Download, Eye, Power, RefreshCw, RotateCcw, Save, Trash2 } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import MetricCard from '@/components/shared/MetricCard.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppInstance, BackupRecord, BackupSchedule } from '@/types'

const rows = ref<BackupRecord[]>([])
const schedules = ref<BackupSchedule[]>([])
const instances = ref<AppInstance[]>([])
const error = ref('')
const status = ref('')
const pendingRestore = ref<BackupRecord | null>(null)
const pendingDeleteSchedule = ref<BackupSchedule | null>(null)
const pendingCleanupBackup = ref<BackupRecord | null>(null)
const restorePreview = ref<any | null>(null)
const previewing = ref(false)
const loading = ref(false)
const scheduleForm = ref({ name: 'StackPilot 数据库定时备份', target_type: 'sqlite', target_id: '', interval_minutes: 1440 })

const availableBackups = computed(() => rows.value.filter((row) => !isBackupMissing(row)))
const restorableBackups = computed(() => rows.value.filter((row) => canPreviewBackup(row)))
const missingBackups = computed(() => rows.value.filter(isBackupMissing))
const metrics = computed(() => ({
  records: rows.value.length,
  restorable: restorableBackups.value.length,
  missing: missingBackups.value.length,
  totalSize: availableBackups.value.reduce((total, row) => total + Number(row.size || 0), 0),
  schedules: schedules.value.length,
  enabled: schedules.value.filter((row) => row.status === 'enabled').length,
}))
const lastBackup = computed(() => [...restorableBackups.value].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0] || null)
const nextSchedule = computed(() => schedules.value.filter((row) => row.status === 'enabled').sort((a, b) => Date.parse(a.next_run_at) - Date.parse(b.next_run_at))[0] || null)
const failedBackups = computed(() => rows.value.filter((row) => row.status === 'failed').length)
const safetyTitle = computed(() => {
  if (missingBackups.value.length) return `${missingBackups.value.length} 个恢复点文件缺失`
  if (failedBackups.value) return `${failedBackups.value} 个备份失败`
  if (!rows.value.length) return '尚未建立恢复点'
  if (!restorableBackups.value.length) return '没有可恢复备份'
  if (!schedules.value.length) return '已有恢复点，未配置定时备份'
  return '备份状态正常'
})
const safetyDescription = computed(() => {
  if (missingBackups.value.length) return '缺失记录不能预览或下载。请清理缺失记录，或为对应数据库和应用重新创建备份。'
  if (failedBackups.value) return '请先检查失败记录，再执行恢复或清理旧备份。'
  if (!rows.value.length) return '创建一次数据库备份后，恢复预览和下载入口会显示在这里。'
  if (!restorableBackups.value.length) return '当前记录不可恢复。请重新创建数据库或应用备份。'
  if (!schedules.value.length) return '可以创建定时计划，让数据库和应用恢复点持续更新。'
  return '最近恢复点、计划和恢复预览可用于回滚关键变更。'
})

async function load(clearStatus = true) {
  loading.value = true
  error.value = ''
  if (clearStatus) status.value = ''
  try {
    const [backupRows, scheduleRows, appRows] = await Promise.all([
      stackpilotApi.backups(),
      stackpilotApi.backupSchedules(),
      stackpilotApi.appInstances(),
    ])
    rows.value = backupRows
    schedules.value = scheduleRows
    instances.value = appRows
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function createBackup() {
  error.value = ''
  status.value = ''
  try {
    const backup = await stackpilotApi.createSqliteBackup()
    status.value = `备份 ${backup.name} 已创建`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

async function confirmRestore() {
  if (!pendingRestore.value || !canPreviewBackup(pendingRestore.value)) return
  error.value = ''
  status.value = ''
  try {
    const backupName = pendingRestore.value.name
    await stackpilotApi.restoreBackup(pendingRestore.value.id)
    closeRestore()
    status.value = `备份 ${backupName} 已恢复`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

async function openRestore(row: BackupRecord) {
  if (!canPreviewBackup(row)) return
  error.value = ''
  previewing.value = true
  try {
    restorePreview.value = await stackpilotApi.backupPreview(row.id)
    pendingRestore.value = row
  } catch (err) {
    error.value = formatError(err)
  } finally {
    previewing.value = false
  }
}

async function downloadBackup(row: BackupRecord) {
  if (!canDownloadBackup(row)) return
  error.value = ''
  try {
    await stackpilotApi.downloadBackup(row.id, row.path || row.name)
  } catch (err) {
    error.value = formatError(err)
  }
}

function closeRestore() {
  pendingRestore.value = null
  restorePreview.value = null
}

async function createSchedule() {
  error.value = ''
  status.value = ''
  try {
    const schedule = await stackpilotApi.createBackupSchedule({
      name: scheduleForm.value.name,
      target_type: scheduleForm.value.target_type,
      target_id: scheduleForm.value.target_type === 'app' ? scheduleForm.value.target_id : null,
      interval_minutes: scheduleForm.value.interval_minutes,
    })
    status.value = `计划 ${schedule.name} 已创建`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

async function deleteSchedule() {
  if (!pendingDeleteSchedule.value) return
  error.value = ''
  status.value = ''
  try {
    const scheduleName = pendingDeleteSchedule.value.name
    await stackpilotApi.deleteBackupSchedule(pendingDeleteSchedule.value.id)
    pendingDeleteSchedule.value = null
    status.value = `计划 ${scheduleName} 已删除`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

async function cleanupMissingBackupRecord() {
  if (!pendingCleanupBackup.value) return
  error.value = ''
  status.value = ''
  try {
    const backupName = pendingCleanupBackup.value.name
    await stackpilotApi.deleteMissingBackupRecord(pendingCleanupBackup.value.id)
    pendingCleanupBackup.value = null
    status.value = `缺失记录 ${backupName} 已清理`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

async function toggleSchedule(schedule: BackupSchedule) {
  error.value = ''
  status.value = ''
  try {
    await stackpilotApi.updateBackupSchedule(schedule.id, { status: schedule.status === 'enabled' ? 'disabled' : 'enabled' })
    status.value = `计划 ${schedule.name} 已${schedule.status === 'enabled' ? '停用' : '启用'}`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

async function saveSchedule(schedule: BackupSchedule) {
  error.value = ''
  status.value = ''
  try {
    await stackpilotApi.updateBackupSchedule(schedule.id, {
      name: schedule.name,
      interval_minutes: schedule.interval_minutes,
    })
    status.value = `计划 ${schedule.name} 已保存`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

function targetText(row: BackupRecord | BackupSchedule) {
  if (row.target_type === 'sqlite') return 'StackPilot 数据库'
  if (row.target_type === 'app') return `应用 ${row.target_id || ''}`.trim()
  if (row.target_type === 'app-restore') return `应用恢复 ${row.target_id || ''}`.trim()
  if (row.target_type === 'sqlite-restore') return '数据库恢复'
  return row.target_type
}

function isBackupMissing(row: BackupRecord) {
  return row.file_exists === false || row.status === 'missing'
}

function canDownloadBackup(row: BackupRecord) {
  return !isBackupMissing(row) && row.can_download !== false
}

function canPreviewBackup(row: BackupRecord) {
  return !isBackupMissing(row) && (row.target_type === 'sqlite' || row.target_type === 'app') && row.can_preview !== false
}

function rowStatus(row: BackupRecord) {
  return isBackupMissing(row) ? 'missing' : row.status
}

function rowStatusLabel(row: BackupRecord) {
  if (isBackupMissing(row)) return '文件缺失/不可恢复'
  return row.status_label || undefined
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="备份" description="创建、下载和恢复数据库与应用备份。">
      <button class="btn" :disabled="loading" @click="load()"><RefreshCw :size="17" />刷新</button>
      <button class="btn btn-primary" @click="createBackup"><DatabaseBackup :size="17" />创建备份</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <StateBlock v-if="loading && !rows.length" title="正在读取备份" description="正在加载备份文件、恢复预览能力和定时计划。" />
    <div v-if="rows.length || schedules.length" class="metric-grid metric-grid-compact">
      <MetricCard label="记录" :value="metrics.records" note="备份记录" />
      <MetricCard label="可恢复" :value="metrics.restorable" note="文件存在" tone="black" />
      <MetricCard label="文件缺失" :value="metrics.missing" note="需处理" tone="orange" />
      <MetricCard label="容量" :value="formatBytes(metrics.totalSize)" note="现存文件" />
    </div>
    <section class="panel panel-flat health-panel" :class="{ 'health-panel-warning': missingBackups.length || failedBackups || !rows.length || !restorableBackups.length || !schedules.length }">
      <div class="health-copy">
        <StatusBadge :status="missingBackups.length || failedBackups ? 'failed' : restorableBackups.length && schedules.length ? 'running' : 'warning'" :label="missingBackups.length || failedBackups ? '需要处理' : restorableBackups.length && schedules.length ? '可恢复' : '待配置'" />
        <div>
          <h2>{{ safetyTitle }}</h2>
          <p>{{ safetyDescription }}</p>
        </div>
      </div>
      <div class="health-actions">
        <button class="btn" @click="createBackup"><DatabaseBackup :size="17" />立即备份</button>
      </div>
    </section>
    <div class="summary-strip">
      <div class="summary-item">
        <span>最近恢复点</span>
        <strong>{{ lastBackup ? `${lastBackup.name} · ${formatDate(lastBackup.created_at)}` : '暂无可恢复备份' }}</strong>
      </div>
      <div class="summary-item">
        <span>下次计划</span>
        <strong>{{ nextSchedule ? `${nextSchedule.name} · ${formatDate(nextSchedule.next_run_at)}` : '未启用计划' }}</strong>
      </div>
      <div class="summary-item">
        <span>恢复能力</span>
        <strong>{{ rows.length ? `${restorableBackups.length} / ${rows.length} 可恢复` : '未生成备份' }}</strong>
      </div>
    </div>
    <section class="panel">
      <div v-if="rows.length" class="table-shell">
        <table class="table table-compact">
          <thead><tr><th>备份</th><th>目标</th><th>大小</th><th>状态</th><th>位置</th><th>创建时间</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="row in rows" :key="row.id">
              <td><strong>{{ row.name }}</strong></td>
              <td>{{ targetText(row) }}</td>
              <td>{{ formatBytes(row.size) }}</td>
              <td><StatusBadge :status="rowStatus(row)" :label="rowStatusLabel(row)" /></td>
              <td><span class="mono text-ellipsis">{{ row.path }}</span></td>
              <td>{{ formatDate(row.created_at) }}</td>
              <td>
                <div class="toolbar">
                  <button class="btn" :disabled="!canDownloadBackup(row)" @click="downloadBackup(row)"><Download :size="16" />下载</button>
                  <span v-if="row.target_type === 'sqlite' || row.target_type === 'app'" class="restore-risk-label">恢复会覆盖当前目标</span>
                  <button v-if="row.target_type === 'sqlite' || row.target_type === 'app'" class="btn" :disabled="previewing || !canPreviewBackup(row)" @click="openRestore(row)"><Eye :size="16" />恢复预览</button>
                  <button v-if="isBackupMissing(row)" class="btn btn-ghost-danger" @click="pendingCleanupBackup = row"><Trash2 :size="16" />清理记录</button>
                  <button v-if="isBackupMissing(row) && row.target_type === 'sqlite'" class="btn" @click="createBackup"><RotateCcw :size="16" />重新备份</button>
                  <RouterLink v-if="isBackupMissing(row) && row.target_type === 'app'" class="btn" to="/marketplace/instances">应用实例</RouterLink>
                </div>
                <div v-if="isBackupMissing(row)" class="muted backup-row-next-step">{{ row.next_step || '清理这条缺失记录，或重新创建备份。' }}</div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <StateBlock v-if="!loading && !rows.length && !error" title="暂无备份" description="创建数据库备份后，可在这里下载或执行恢复预览。" />
    </section>

    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">定时备份</h2></div>
      <div class="panel-body">
        <div class="form-grid">
          <div class="field">
            <label>计划名称</label>
            <input v-model="scheduleForm.name" class="input" />
          </div>
          <div class="field">
            <label>备份目标</label>
            <select v-model="scheduleForm.target_type" class="select">
              <option value="sqlite">StackPilot 数据库</option>
              <option value="app">应用实例</option>
            </select>
          </div>
          <div v-if="scheduleForm.target_type === 'app'" class="field">
            <label>应用实例</label>
            <select v-model="scheduleForm.target_id" class="select">
              <option value="">请选择</option>
              <option v-for="instance in instances" :key="instance.id" :value="String(instance.id)">{{ instance.name }}</option>
            </select>
          </div>
          <div class="field">
            <label>间隔分钟</label>
            <input v-model.number="scheduleForm.interval_minutes" class="input" type="number" min="5" max="10080" />
          </div>
        </div>
        <button class="btn btn-primary" style="margin-top: 16px" @click="createSchedule"><CalendarPlus :size="17" />创建计划</button>
      </div>
      <div v-if="schedules.length" class="table-shell">
        <table class="table table-compact">
          <thead><tr><th>计划</th><th>目标</th><th>间隔</th><th>状态</th><th>上次执行</th><th>下次执行</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="schedule in schedules" :key="schedule.id">
              <td><input v-model="schedule.name" class="input" /></td>
              <td>{{ targetText(schedule) }}</td>
              <td><input v-model.number="schedule.interval_minutes" class="input" type="number" min="5" max="10080" /></td>
              <td><StatusBadge :status="schedule.status" /></td>
              <td>{{ schedule.last_run_at ? formatDate(schedule.last_run_at) : '--' }}</td>
              <td>{{ formatDate(schedule.next_run_at) }}</td>
              <td>
                <div class="toolbar">
                  <button class="btn" @click="saveSchedule(schedule)"><Save :size="16" />保存</button>
                  <button class="btn" @click="toggleSchedule(schedule)"><Power :size="16" />{{ schedule.status === 'enabled' ? '停用' : '启用' }}</button>
                  <button class="btn btn-ghost-danger" @click="pendingDeleteSchedule = schedule"><Trash2 :size="16" />删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <StateBlock v-if="!schedules.length" title="暂无定时备份" description="创建计划后，StackPilot 会按间隔执行备份并记录上次结果。" />
    </section>
    <ActionConfirmDialog
      :open="Boolean(pendingRestore)"
      :title="pendingRestore?.target_type === 'app' ? '恢复应用备份' : '恢复 SQLite 备份'"
      :message="pendingRestore ? `目标备份：${pendingRestore.name}` : ''"
      confirm-label="恢复"
      danger
      @close="closeRestore"
      @confirm="confirmRestore"
    >
      <div v-if="restorePreview" style="margin-bottom: 18px">
        <div v-if="restorePreview.target_type === 'sqlite'" class="grid-two">
          <div>
            <div class="muted">备份大小</div>
            <strong>{{ formatBytes(restorePreview.backup_size) }}</strong>
          </div>
          <div>
            <div class="muted">当前大小</div>
            <strong>{{ restorePreview.current_size ? formatBytes(restorePreview.current_size) : '--' }}</strong>
          </div>
        </div>
        <div v-else>
          <div class="muted">文件变更</div>
          <div style="margin-top: 8px">
            备份 {{ restorePreview.backup_file_count }} 个文件，当前 {{ restorePreview.current_file_count }} 个文件。
          </div>
          <div v-if="restorePreview.changes?.length" class="table-shell" style="max-height: 220px; margin-top: 12px">
            <table class="table table-compact">
              <tbody>
                <tr v-for="item in restorePreview.changes.slice(0, 12)" :key="`${item.change}:${item.path}`">
                  <td>{{ item.change }}</td>
                  <td><span class="mono text-ellipsis">{{ item.path }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else class="muted" style="margin-top: 12px">未发现文件差异</div>
        </div>
      </div>
    </ActionConfirmDialog>
    <ActionConfirmDialog
      :open="Boolean(pendingDeleteSchedule)"
      title="删除备份计划"
      :message="pendingDeleteSchedule ? `计划：${pendingDeleteSchedule.name}` : ''"
      confirm-label="删除"
      danger
      @close="pendingDeleteSchedule = null"
      @confirm="deleteSchedule"
    />
    <ActionConfirmDialog
      :open="Boolean(pendingCleanupBackup)"
      title="清理缺失备份记录"
      :message="pendingCleanupBackup ? `仅移除记录：${pendingCleanupBackup.name}。不会删除服务器文件。` : ''"
      confirm-label="清理记录"
      danger
      @close="pendingCleanupBackup = null"
      @confirm="cleanupMissingBackupRecord"
    />
  </section>
</template>
