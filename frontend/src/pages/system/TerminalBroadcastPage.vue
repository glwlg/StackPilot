<script setup lang="ts">
import { computed, ref } from 'vue'
import { Send } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import WorkspaceTabs from '@/components/shared/WorkspaceTabs.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { TERMINAL_WORKSPACE_TABS } from '@/data/workspaceTabs'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { OpsBatch } from '@/types'

const target = useTargetStore()
const command = ref('uptime')
const batch = ref<OpsBatch | null>(null)
const error = ref('')
const running = ref(false)

const targets = computed(() => batch.value?.targets || [])
const waitingConfirmation = computed(() => batch.value?.status === 'waiting_confirmation')

async function runBroadcast() {
  if (!target.scope || !command.value.trim()) return
  running.value = true
  error.value = ''
  try {
    batch.value = await stackpilotApi.createBatch({
      target_scope: target.scope,
      operation_type: 'broadcast-command',
      params: { command: command.value.trim() },
    })
  } catch (err) {
    error.value = formatError(err)
  } finally {
    running.value = false
  }
}

function targetName(row: { server_id: number; result: Record<string, unknown> }) {
  const server = row.result?.server
  return server && typeof server === 'object' && 'name' in server ? String((server as { name?: unknown }).name || row.server_id) : String(row.server_id)
}
</script>

<template>
  <section class="page">
    <PageHeader title="广播终端" description="将低风险命令发送到当前目标范围，并查看逐台输出。" />
    <WorkspaceTabs :items="TERMINAL_WORKSPACE_TABS" aria-label="终端工作区" />
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <TargetCapabilityGate capability="ssh">
      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">命令广播</h2>
          <StatusBadge status="available" :label="target.targetLabel" />
        </div>
        <div class="panel-body">
          <div class="field">
            <label>命令</label>
            <textarea v-model="command" class="textarea mono min-h-88" placeholder="uptime"></textarea>
          </div>
          <button class="btn btn-primary" type="button" :disabled="running || !command.trim()" @click="runBroadcast">
            <Send :size="17" />
            {{ running ? '执行中' : '广播命令' }}
          </button>
        </div>
      </section>
    </TargetCapabilityGate>

    <div v-if="waitingConfirmation" class="alert alert-warning">
      <strong>需要确认</strong>
      <span>该命令不会直接执行，请进入批量任务查看影响目标和风险信息。</span>
      <RouterLink class="btn" :to="`/batch/${batch?.id}`">查看任务</RouterLink>
    </div>

    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">逐台输出</h2>
        <StatusBadge v-if="batch" :status="batch.status" />
      </div>
      <StateBlock v-if="!batch" title="暂无输出" description="执行广播命令后，每台服务器的结果会显示在这里。" />
      <div v-else class="broadcast-grid">
        <article v-for="row in targets" :key="row.id" class="broadcast-card">
          <div class="broadcast-card-head">
            <strong>{{ targetName(row) }}</strong>
            <StatusBadge :status="row.status" />
          </div>
          <pre class="terminal-output">{{ row.stdout_summary || row.stderr_summary || '无输出' }}</pre>
          <div class="muted">{{ row.duration_ms ? `${row.duration_ms} ms` : '--' }}</div>
        </article>
      </div>
    </section>
  </section>
</template>
