<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { RefreshCw, RotateCcw, Send } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { TASKS_WORKSPACE_TABS } from '@/data/workspaceTabs'
import { formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { OpsBatch } from '@/types'

const target = useTargetStore()
const route = useRoute()
const rows = ref<OpsBatch[]>([])
const active = ref<OpsBatch | null>(null)
const error = ref('')
const loading = ref(false)
const creating = ref(false)
const operationType = ref('connectivity-check')
const serviceName = ref('ssh')

const operationOptions = [
  { value: 'connectivity-check', label: '连通性检查' },
  { value: 'resource-check', label: '资源检查' },
  { value: 'systemd-status', label: '服务状态' },
]

const activeTargets = computed(() => active.value?.targets || [])

async function load() {
  loading.value = true
  error.value = ''
  try {
    rows.value = await stackpilotApi.batches()
    const requestedId = Number(route.params.id || 0)
    active.value = rows.value.find((row) => row.id === requestedId) || active.value || rows.value[0] || null
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function createBatch() {
  if (!target.scope) return
  creating.value = true
  error.value = ''
  try {
    const params = operationType.value === 'systemd-status' ? { service: serviceName.value || 'ssh' } : {}
    active.value = await stackpilotApi.createBatch({ target_scope: target.scope, operation_type: operationType.value, params })
    await load()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    creating.value = false
  }
}

async function retryFailed(batch: OpsBatch) {
  error.value = ''
  try {
    active.value = await stackpilotApi.retryBatchFailed(batch.id)
    await load()
  } catch (err) {
    error.value = formatError(err)
  }
}

function batchTargetName(row: { server_id: number; result: Record<string, unknown> }) {
  const server = row.result?.server
  return server && typeof server === 'object' && 'name' in server ? String((server as { name?: unknown }).name || row.server_id) : String(row.server_id)
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="批量任务" description="按当前目标范围执行连通性、资源和服务状态检查。">
      <button class="btn" type="button" :disabled="loading" @click="load"><RefreshCw :size="16" aria-hidden="true" />刷新</button>
    </PageHeader>
    <WorkspaceTabs :items="TASKS_WORKSPACE_TABS" aria-label="任务工作区" />
    <div v-if="error" class="alert alert-danger">{{ error }}</div>

    <TargetCapabilityGate capability="ssh">
      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">创建任务</h2>
          <StatusBadge status="available" :label="target.targetLabel" />
        </div>
        <div class="panel-body form-grid">
          <div class="field">
            <label>操作</label>
            <select v-model="operationType" class="select">
              <option v-for="item in operationOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </div>
          <div v-if="operationType === 'systemd-status'" class="field">
            <label>服务</label>
            <input v-model="serviceName" class="input" placeholder="ssh" />
          </div>
          <div class="field">
            <label>目标</label>
            <input class="input" :value="target.targetLabel" readonly />
          </div>
        </div>
        <div class="panel-body">
          <button class="btn btn-primary" type="button" :disabled="creating || !target.scope" @click="createBatch">
            <Send :size="17" />
            {{ creating ? '执行中' : '执行检查' }}
          </button>
        </div>
      </section>
    </TargetCapabilityGate>

    <div class="grid-two">
      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">任务列表</h2></div>
        <StateBlock v-if="!loading && !rows.length" title="暂无批量任务" description="创建检查任务后，结果会显示在这里。" />
        <div v-if="rows.length" class="table-shell">
          <table class="table table-compact">
            <thead><tr><th>任务</th><th>状态</th><th>目标</th><th>时间</th></tr></thead>
            <tbody>
              <tr v-for="row in rows" :key="row.id" :class="{ active: active?.id === row.id }" @click="active = row">
                <td><strong>{{ row.title }}</strong></td>
                <td><StatusBadge :status="row.status" /></td>
                <td>{{ row.summary?.total || 0 }} 台</td>
                <td>{{ formatDate(row.created_at) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">{{ active?.title || '结果矩阵' }}</h2>
          <button v-if="active && (active.summary?.failed || 0) > 0" class="btn" type="button" @click="retryFailed(active)">
            <RotateCcw :size="16" />
            重试失败
          </button>
        </div>
        <StateBlock v-if="!active" title="选择任务" description="选择左侧任务查看逐目标结果。" />
        <div v-else class="table-shell">
          <table class="table table-compact">
            <thead><tr><th>服务器</th><th>状态</th><th>耗时</th><th>输出</th><th>错误</th></tr></thead>
            <tbody>
              <tr v-for="targetRow in activeTargets" :key="targetRow.id">
                <td>{{ batchTargetName(targetRow) }}</td>
                <td><StatusBadge :status="targetRow.status" /></td>
                <td>{{ targetRow.duration_ms ? `${targetRow.duration_ms} ms` : '--' }}</td>
                <td><span class="mono text-ellipsis">{{ targetRow.stdout_summary || '--' }}</span></td>
                <td><span class="mono text-ellipsis">{{ targetRow.stderr_summary || '--' }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
  </section>
</template>
