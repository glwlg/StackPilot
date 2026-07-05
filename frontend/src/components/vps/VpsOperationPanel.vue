<script setup lang="ts">
import { Archive, CheckCircle2, FileCode2, HeartPulse, RotateCw, ShieldCheck, UploadCloud } from 'lucide-vue-next'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { formatDate } from '@/components/shared/Formatters'
import type { VpsOperationRecord, VpsServerRecord } from '@/types'

defineProps<{
  server: VpsServerRecord | null
  operations: VpsOperationRecord[]
  busyOperation?: string
}>()

defineEmits<{
  run: [operationType: string, confirm: boolean]
}>()

const safeActions = [
  { key: 'health', label: '健康检查', icon: HeartPulse },
  { key: 'verify-subscription', label: '验证订阅', icon: ShieldCheck },
  { key: 'backup', label: '备份配置', icon: Archive },
  { key: 'upload-script-lint', label: '脚本预检', icon: FileCode2 },
  { key: 'tunnel-check', label: '检查隧道', icon: CheckCircle2 },
]

const plannedActions = [
  { key: 'install', label: '准备安装', icon: UploadCloud },
  { key: 'reconfigure', label: '准备改配置', icon: RotateCw },
  { key: 'restart-services', label: '准备重启', icon: RotateCw },
]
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
            :disabled="!server || busyOperation === action.key"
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
            :disabled="!server || busyOperation === action.key"
            @click="$emit('run', action.key, false)"
          >
            <component :is="action.icon" :size="16" />
            {{ busyOperation === action.key ? '创建中' : action.label }}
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
  </section>
</template>
