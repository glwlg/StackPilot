<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { AlertTriangle, Archive, ExternalLink, RefreshCw, RotateCw, Trash2 } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import MetricCard from '@/components/shared/MetricCard.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import DetailDrawer from '@/components/shared/DetailDrawer.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { AppInstance, BackupRecord, OperationRecord } from '@/types'

const target = useTargetStore()
const rows = ref<AppInstance[]>([])
const composeProjects = ref<any[]>([])
const error = ref('')
const status = ref('')
const loading = ref(false)
const pending = ref<{ instance: AppInstance; action: 'update' | 'uninstall' } | null>(null)
const pendingBackup = ref<AppInstance | null>(null)
const deleteData = ref(false)
const updateVersion = ref('')
const backingUp = ref<number | null>(null)
const selected = ref<AppInstance | null>(null)
const operationResult = ref<{ action: 'update' | 'uninstall'; instanceName: string; operation: OperationRecord } | null>(null)
const backupResult = ref<{ instanceName: string; backup: BackupRecord } | null>(null)

const metrics = computed(() => ({
  total: rows.value.length,
  running: rows.value.filter((row) => row.status === 'running').length,
  missing: rows.value.filter((row) => row.status === 'missing').length,
  withEntry: rows.value.filter((row) => row.url).length,
}))

const unregisteredProjects = computed(() => {
  const known = new Set(rows.value.map((row) => row.compose_project))
  return composeProjects.value.filter((project) => String(project.name).startsWith('stackpilot-app-') && !known.has(project.name))
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [instances, projects] = await Promise.all([
      stackpilotApi.appInstances({ skipGlobalError: true }),
      target.scope ? stackpilotApi.composeProjects(target.scope, { skipGlobalError: true }) : Promise.resolve([]),
    ])
    rows.value = instances
    composeProjects.value = projects
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function confirmAction() {
  if (!pending.value) return
  error.value = ''
  operationResult.value = null
  backupResult.value = null
  const current = pending.value
  try {
    const result =
      current.action === 'update'
        ? await stackpilotApi.updateAppInstance(current.instance.id, updateVersion.value.trim())
        : await stackpilotApi.uninstallAppInstance(current.instance.id, deleteData.value)
    operationResult.value = { action: current.action, instanceName: current.instance.name, operation: result.operation }
    status.value = current.action === 'update' ? `${current.instance.name} 已更新` : `${current.instance.name} 已卸载`
    pending.value = null
    selected.value = null
    deleteData.value = false
    updateVersion.value = ''
    await load()
  } catch (err) {
    error.value = formatError(err)
  }
}

function startUpdate(instance: AppInstance) {
  updateVersion.value = imageVersion(instance)
  pending.value = { instance, action: 'update' }
}

function imageVersion(instance: AppInstance) {
  const image = String((instance.config || {}).image || '').split('@', 1)[0] || ''
  const colon = image.lastIndexOf(':')
  return colon > image.lastIndexOf('/') ? image.slice(colon + 1) : instance.version || 'latest'
}

async function confirmBackupInstance() {
  if (!pendingBackup.value) return
  const instance = pendingBackup.value
  error.value = ''
  status.value = ''
  backingUp.value = instance.id
  backupResult.value = null
  try {
    const backup = await stackpilotApi.backupAppInstance(instance.id)
    status.value = `${instance.name} 备份已创建`
    backupResult.value = { instanceName: instance.name, backup }
    pendingBackup.value = null
  } catch (err) {
    error.value = formatError(err)
  } finally {
    backingUp.value = null
  }
}

function backupObjects(instance: AppInstance) {
  const config = instance.config || {}
  const items = ['实例元数据']
  const composeFile = String(config.compose_file || '')
  const volume = String(config.volume || '')
  if (composeFile) items.push(`Compose 文件 ${composeFile}`)
  if (volume) items.push(`数据卷 ${volume}`)
  return items.join('、')
}

function backupSourcePath(instance: AppInstance) {
  const composeFile = String((instance.config || {}).compose_file || '')
  return composeFile || instance.install_path
}

onMounted(load)
watch(() => target.scopeQuery, load)
</script>

<template>
  <section class="page">
    <PageHeader title="应用实例" description="查看 StackPilot 已安装应用的运行状态和访问入口。">
      <button class="btn" :disabled="loading" @click="load"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="error && rows.length" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <section v-if="operationResult" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">{{ operationResult.action === 'update' ? '更新结果' : '卸载结果' }}</h2>
        <StatusBadge :status="operationResult.operation.status" />
      </div>
      <table v-if="operationResult.operation.steps?.length" class="table">
        <tbody>
          <tr v-for="step in operationResult.operation.steps" :key="step.label">
            <td>{{ step.label }}</td>
            <td>{{ step.detail || '--' }}</td>
            <td><StatusBadge :status="step.status" /></td>
          </tr>
        </tbody>
      </table>
    </section>
    <section v-if="backupResult" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">备份结果</h2>
        <StatusBadge :status="backupResult.backup.status" :label="backupResult.backup.status_label" />
      </div>
      <div class="detail-grid pad-0">
        <div><span class="meta-label">实例</span><strong>{{ backupResult.instanceName }}</strong></div>
        <div><span class="meta-label">大小</span><strong>{{ formatBytes(backupResult.backup.size) }}</strong></div>
        <div><span class="meta-label">输出位置</span><strong class="mono text-ellipsis">{{ backupResult.backup.path }}</strong></div>
        <div><span class="meta-label">下一步</span><RouterLink class="btn" to="/backups">查看备份</RouterLink></div>
      </div>
    </section>
    <StateBlock v-if="loading && !rows.length" title="正在读取应用实例" description="正在对照实例登记、Compose 项目和 Docker 容器状态。" />
    <StateBlock v-else-if="error && !rows.length" title="应用实例加载失败" :description="error" :icon="AlertTriangle">
      <button class="btn btn-primary" type="button" @click="load"><RefreshCw :size="16" />重试</button>
      <RouterLink class="btn" to="/docker">Docker 概览</RouterLink>
    </StateBlock>
    <div v-if="rows.length" class="metric-grid metric-grid-compact">
      <MetricCard label="实例" :value="metrics.total" note="已登记应用" />
      <MetricCard label="运行中" :value="metrics.running" note="容器可用" tone="black" />
      <MetricCard label="入口" :value="metrics.withEntry" note="可打开" />
      <MetricCard label="异常" :value="metrics.missing" note="登记或容器需检查" tone="orange" />
    </div>
    <section v-if="unregisteredProjects.length" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">未登记应用项目</h2>
        <StatusBadge status="warning" label="需检查" />
      </div>
      <table class="table">
        <thead><tr><th>项目</th><th>服务</th><th>容器</th><th>运行中</th><th>状态</th></tr></thead>
        <tbody>
          <tr v-for="project in unregisteredProjects" :key="project.name">
            <td class="mono">{{ project.name }}</td>
            <td>{{ project.services.join('、') || '--' }}</td>
            <td>{{ project.container_count }}</td>
            <td>{{ project.running_count }}</td>
            <td><StatusBadge status="warning" label="未登记" /></td>
          </tr>
        </tbody>
      </table>
      <div class="alert alert-warning">
        <AlertTriangle :size="17" />
        <span>发现 StackPilot 应用容器，但实例表中没有对应记录。</span>
      </div>
    </section>
    <section v-if="rows.length || (!loading && !error)" class="panel">
      <div v-if="rows.length" class="object-list">
        <article v-for="row in rows" :key="row.id" class="object-row app-instance-row" :class="{ 'object-row-warning': row.status !== 'running' }">
          <div class="object-main">
            <StatusBadge :status="row.status" />
            <div class="stack-xs min-w-0">
              <strong class="object-title">{{ row.name }}</strong>
              <span class="muted text-ellipsis">{{ row.compose_project }} · {{ row.container_name || '未绑定容器' }}</span>
            </div>
          </div>
          <div class="object-meta">
            <span class="meta-label">入口</span>
            <strong>{{ row.host_port ? `:${row.host_port}` : '未配置' }}</strong>
          </div>
          <div class="object-meta">
            <span class="meta-label">版本</span>
            <strong class="text-ellipsis">{{ imageVersion(row) }}</strong>
          </div>
          <div class="object-meta">
            <span class="meta-label">创建时间</span>
            <strong>{{ formatDate(row.created_at) }}</strong>
          </div>
          <div class="object-actions">
            <a v-if="row.url" class="btn" :href="row.url" target="_blank" rel="noreferrer">
              <ExternalLink :size="16" />
              打开
            </a>
            <button class="btn" :disabled="backingUp === row.id" @click="pendingBackup = row"><Archive :size="16" />{{ backingUp === row.id ? '备份中' : '备份' }}</button>
            <button class="btn" @click="selected = row">管理</button>
          </div>
        </article>
      </div>
      <StateBlock v-if="!loading && !rows.length && !error" title="暂无应用实例" description="通过应用市场安装的应用会登记在这里，并关联入口、容器和备份操作。">
        <RouterLink class="btn" to="/marketplace">应用市场</RouterLink>
      </StateBlock>
    </section>
    <DetailDrawer
      :open="Boolean(selected)"
      :title="selected?.name || '应用实例'"
      :description="selected ? `${selected.compose_project} · ${selected.container_name || '未绑定容器'}` : ''"
      @close="selected = null"
    >
      <template #meta>
        <StatusBadge v-if="selected" :status="selected.status" />
        <span v-if="selected?.host_port" class="chip mono">:{{ selected.host_port }}</span>
        <span v-if="selected" class="chip">{{ imageVersion(selected) }}</span>
      </template>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">实例入口</h3>
        <div class="detail-grid pad-0">
          <div><span class="meta-label">访问地址</span><strong class="text-ellipsis">{{ selected.url || '未配置' }}</strong></div>
          <div><span class="meta-label">Compose 项目</span><strong class="mono text-ellipsis">{{ selected.compose_project }}</strong></div>
          <div><span class="meta-label">容器</span><strong>{{ selected.container_name || '未绑定' }}</strong></div>
          <div><span class="meta-label">安装路径</span><strong class="mono text-ellipsis">{{ selected.install_path }}</strong></div>
        </div>
      </div>
      <div v-if="selected" class="drawer-section">
        <h3 class="drawer-section-title">生命周期</h3>
        <div class="scan-steps pad-0">
          <div class="scan-step scan-step-done"><span>访问</span><strong>{{ selected.url ? '可打开' : '未配置入口' }}</strong></div>
          <div class="scan-step scan-step-done"><span>备份</span><strong>可创建记录</strong></div>
          <div class="scan-step"><span>更新</span><strong>确认后执行</strong></div>
          <div class="scan-step"><span>卸载</span><strong>确认后执行</strong></div>
        </div>
      </div>
      <div v-if="selected" class="danger-panel">
        <strong>变更操作</strong>
        <span class="muted">更新和卸载会影响应用容器。卸载前需要确认是否保留应用数据卷。</span>
        <div class="action-cell">
          <button class="btn" @click="startUpdate(selected)"><RotateCw :size="16" />更新</button>
          <button class="btn btn-ghost-danger danger-zone" @click="pending = { instance: selected, action: 'uninstall' }"><Trash2 :size="16" />卸载</button>
        </div>
      </div>
      <template #footer>
        <a v-if="selected?.url" class="btn" :href="selected.url" target="_blank" rel="noreferrer">
          <ExternalLink :size="16" />
          打开
        </a>
        <button v-if="selected" class="btn" :disabled="backingUp === selected.id" @click="pendingBackup = selected">
          <Archive :size="16" />
          {{ backingUp === selected.id ? '备份中' : '备份' }}
        </button>
        <RouterLink v-if="selected?.container?.id" class="btn" :to="`/docker/containers/${selected.container.id}#logs`">查看容器日志</RouterLink>
      </template>
    </DetailDrawer>
    <ActionConfirmDialog
      :open="Boolean(pending)"
      :title="pending?.action === 'update' ? '更新应用' : '卸载应用'"
      :message="pending ? (pending.action === 'update' ? `目标应用：${pending.instance.name}；目标版本：${updateVersion || '未设置'}。升级前建议先创建备份。` : `目标应用：${pending.instance.name}`) : ''"
      :confirm-label="pending?.action === 'update' ? '更新' : '卸载'"
      :danger="pending?.action === 'uninstall'"
      :confirm-disabled="Boolean(pending?.action === 'update' && !updateVersion.trim())"
      @close="pending = null"
      @confirm="confirmAction"
    >
      <label v-if="pending?.action === 'update'" class="version-update-field">
        <span class="version-update-label">目标版本</span>
        <span class="version-update-current">当前 {{ imageVersion(pending.instance) }}</span>
        <input v-model.trim="updateVersion" class="version-update-input" maxlength="80" pattern="[A-Za-z0-9_][A-Za-z0-9_.-]*" placeholder="例如 1.37.0 或 latest" />
      </label>
      <label v-if="pending?.action === 'uninstall'" class="toolbar mt-12">
        <input v-model="deleteData" type="checkbox" />
        <span>同时删除应用数据卷</span>
      </label>
    </ActionConfirmDialog>
    <ActionConfirmDialog
      :open="Boolean(pendingBackup)"
      title="创建应用备份"
      :message="pendingBackup ? `实例：${pendingBackup.name}。备份会写入服务器备份目录。` : ''"
      confirm-label="创建备份"
      busy-label="正在备份"
      :busy="Boolean(pendingBackup && backingUp === pendingBackup.id)"
      :confirm-disabled="Boolean(pendingBackup && backingUp === pendingBackup.id)"
      @close="pendingBackup = null"
      @confirm="confirmBackupInstance"
    >
      <div v-if="pendingBackup" class="confirm-fields">
        <div class="confirm-detail-grid">
          <div><span class="meta-label">实例</span><strong>{{ pendingBackup.name }}</strong></div>
          <div><span class="meta-label">包含对象</span><strong>{{ backupObjects(pendingBackup) }}</strong></div>
          <div><span class="meta-label">来源路径</span><strong class="mono text-ellipsis">{{ backupSourcePath(pendingBackup) }}</strong></div>
          <div><span class="meta-label">磁盘占用</span><strong>备份大小取决于配置文件和数据卷内容</strong></div>
        </div>
      </div>
    </ActionConfirmDialog>
  </section>
</template>
