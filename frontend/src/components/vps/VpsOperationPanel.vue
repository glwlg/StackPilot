<script setup lang="ts">
import { computed, ref } from 'vue'
import { Archive, Download, FileCode2, HeartPulse, RotateCw, ShieldCheck, Shuffle, UploadCloud } from 'lucide-vue-next'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { formatDate } from '@/components/shared/Formatters'
import type { VpsOperationRecord, VpsServerRecord } from '@/types'

defineProps<{
  server: VpsServerRecord | null
  operations: VpsOperationRecord[]
  busyOperation?: string
}>()

const emit = defineEmits<{
  run: [operationType: string, confirm: boolean]
}>()

const safeActions = [
  { key: 'health', label: '健康检查', icon: HeartPulse },
  { key: 'verify-subscription', label: '验证订阅', icon: ShieldCheck },
  { key: 'backup', label: '备份配置', icon: Archive },
  { key: 'upload-script-lint', label: '脚本预检', icon: FileCode2 },
]

const plannedActions = [
  { key: 'install', label: '准备安装', icon: UploadCloud },
  { key: 'reconfigure', label: '准备改配置', icon: RotateCw },
  { key: 'restart-services', label: '准备重启', icon: RotateCw },
]

const executeActions = [
  { key: 'rotate-ports', label: '一键换端口', icon: Shuffle },
  { key: 'update-sing-box', label: '更新 Sing-Box', icon: Download },
]

const confirmTitle = computed(() => {
  if (pendingActionKey.value === 'update-sing-box') return '确认更新 Sing-Box'
  return '确认换端口'
})

const confirmMessage = computed(() => {
  if (pendingActionKey.value === 'update-sing-box') {
    return '将更新到最新稳定版，检查现有配置并备份程序和配置。服务重启时连接会短暂中断。'
  }
  return '将重新分配节点端口、重载 Sing-Box 并刷新订阅。请确认云防火墙会放行新端口。'
})

const confirmLabel = computed(() => {
  if (pendingActionKey.value === 'update-sing-box') return '立即更新'
  return '执行换端口'
})

const pendingActionKey = ref('')
const pendingAction = computed(() => executeActions.find((action) => action.key === pendingActionKey.value) || null)

function requestExecute(actionKey: string) {
  pendingActionKey.value = actionKey
}

function confirmExecute() {
  if (!pendingAction.value) return
  emit('run', pendingAction.value.key, true)
  pendingActionKey.value = ''
}
</script>

<template>
  <section class="panel vps-operation-panel">
    <div class="panel-header">
      <h2 class="panel-title">维护任务</h2>
      <StatusBadge :status="operations[0]?.status || 'unchecked'" :label="operations[0] ? '最近任务' : '暂无任务'" />
    </div>

    <div class="operation-action-groups">
      <section class="operation-action-group">
        <div class="operation-action-group-head">
          <strong>只读检查</strong>
          <span>不改动远端服务</span>
        </div>
        <div class="operation-action-grid">
          <button
            v-for="action in safeActions"
            :key="action.key"
            class="btn"
            type="button"
            :disabled="!server || Boolean(busyOperation)"
            @click="$emit('run', action.key, false)"
          >
            <component :is="action.icon" :size="16" />
            {{ busyOperation === action.key ? '执行中' : action.label }}
          </button>
        </div>
      </section>
      <section class="operation-action-group operation-action-group-warning">
        <div class="operation-action-group-head">
          <strong>需要确认</strong>
          <span>创建任务后再确认执行</span>
        </div>
        <div class="operation-action-grid">
          <button
            v-for="action in plannedActions"
            :key="action.key"
            class="btn btn-warning-soft"
            type="button"
            :disabled="!server || Boolean(busyOperation)"
            @click="$emit('run', action.key, false)"
          >
            <component :is="action.icon" :size="16" />
            {{ busyOperation === action.key ? '创建中' : action.label }}
          </button>
        </div>
      </section>
      <section class="operation-action-group operation-action-group-danger">
        <div class="operation-action-group-head">
          <strong>高风险执行</strong>
          <span>确认后立即改动远端服务</span>
        </div>
        <div class="operation-action-grid">
          <button
            v-for="action in executeActions"
            :key="action.key"
            class="btn btn-danger-soft"
            type="button"
            :disabled="!server || Boolean(busyOperation)"
            @click="requestExecute(action.key)"
          >
            <component :is="action.icon" :size="16" />
            {{ busyOperation === action.key ? '执行中' : action.label }}
          </button>
        </div>
      </section>
    </div>

    <div v-if="operations.length" class="operation-list">
      <article v-for="operation in operations.slice(0, 5)" :key="operation.id" class="operation-card">
        <div class="operation-card-head">
          <div>
            <strong>{{ operation.title }}</strong>
            <span>{{ formatDate(operation.created_at) }}</span>
          </div>
          <StatusBadge :status="operation.status" />
        </div>
        <div v-if="operation.steps?.length" class="inline-checklist">
          <div v-for="step in operation.steps" :key="`${operation.id}-${step.label}`" class="inline-check-row">
            <StatusBadge :status="step.status" />
            <span>{{ step.label }}</span>
            <small>{{ step.detail }}</small>
          </div>
        </div>
        <p v-if="operation.result?.next_step" class="muted">{{ operation.result.next_step }}</p>
      </article>
    </div>

    <ActionConfirmDialog
      :open="Boolean(pendingAction)"
      :title="confirmTitle"
      :message="confirmMessage"
      :confirm-label="confirmLabel"
      busy-label="执行中"
      :danger="Boolean(pendingAction)"
      :busy="Boolean(pendingAction && busyOperation === pendingAction.key)"
      @close="pendingActionKey = ''"
      @confirm="confirmExecute"
    />
  </section>
</template>
