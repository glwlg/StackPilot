<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RefreshCw } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import { TASKS_WORKSPACE_TABS } from '@/data/workspaceTabs'
import { formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { OperationRecord, OpsBatch } from '@/types'

const batches = ref<OpsBatch[]>([])
const tasks = ref<OperationRecord[]>([])
const error = ref('')
const loading = ref(false)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const data = await stackpilotApi.tasks()
    batches.value = data.batches
    tasks.value = data.tasks
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="任务中心" description="查看后台任务与批量任务记录。">
      <button class="btn" type="button" :disabled="loading" @click="load"><RefreshCw :size="16" aria-hidden="true" />刷新</button>
    </PageHeader>
    <WorkspaceTabs :items="TASKS_WORKSPACE_TABS" aria-label="任务工作区" />
    <div v-if="error" class="alert alert-danger">{{ error }}</div>

    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">批量任务</h2>
        <RouterLink class="btn" to="/batch">新建批量任务</RouterLink>
      </div>
      <StateBlock v-if="!loading && !batches.length" title="暂无批量任务" description="批量检查和广播命令会记录到这里。" />
      <div v-if="batches.length" class="table-shell">
        <table class="table table-compact">
          <thead><tr><th>任务</th><th>状态</th><th>风险</th><th>结果</th><th>创建时间</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="batch in batches" :key="batch.id">
              <td><strong>{{ batch.title }}</strong></td>
              <td><StatusBadge :status="batch.status" /></td>
              <td><StatusBadge :status="batch.risk_level" /></td>
              <td>{{ batch.summary?.success || 0 }} 成功 / {{ batch.summary?.failed || 0 }} 失败 / {{ batch.summary?.total || 0 }} 总数</td>
              <td>{{ formatDate(batch.created_at) }}</td>
              <td><RouterLink class="btn" :to="`/batch/${batch.id}`">查看</RouterLink></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">后台任务</h2></div>
      <StateBlock v-if="!loading && !tasks.length" title="暂无后台任务" description="应用安装、服务器检查和维护任务会显示在这里。" />
      <div v-if="tasks.length" class="table-shell">
        <table class="table table-compact">
          <thead><tr><th>任务</th><th>来源</th><th>状态</th><th>风险</th><th>服务器</th><th>创建时间</th></tr></thead>
          <tbody>
            <tr v-for="task in tasks" :key="task.id">
              <td><strong>{{ task.title }}</strong></td>
              <td>{{ task.source || task.task_type || '--' }}</td>
              <td><StatusBadge :status="task.status" /></td>
              <td><StatusBadge :status="task.risk_level" /></td>
              <td>{{ task.server_id || '--' }}</td>
              <td>{{ task.created_at ? formatDate(task.created_at) : '--' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>
