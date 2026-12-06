<script setup lang="ts">
import { History } from 'lucide-vue-next'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { formatDate } from '@/components/shared/Formatters'
import type { VpsOperationRecord } from '@/types'

defineProps<{ operations: VpsOperationRecord[] }>()
</script>

<template>
  <section class="panel maintenance-history">
    <header><h2><History :size="17" />最近维护任务</h2><span>{{ operations.length }} 条记录</span></header>
    <div v-if="operations.length" class="maintenance-history-list">
      <details v-for="operation in operations.slice(0, 5)" :key="operation.id" class="maintenance-history-item">
        <summary>
          <span class="maintenance-history-name"><strong>{{ operation.title }}</strong><small>{{ formatDate(operation.created_at) }}</small></span>
          <StatusBadge :status="operation.status" />
        </summary>
        <div v-if="operation.steps?.length" class="maintenance-history-steps">
          <div v-for="(step, index) in operation.steps" :key="`${index}-${step.label}`">
            <StatusBadge :status="step.status" /><strong>{{ step.label }}</strong><span>{{ step.detail }}</span>
          </div>
        </div>
        <p v-if="operation.result?.next_step" class="maintenance-next-step">{{ operation.result.next_step }}</p>
      </details>
    </div>
    <p v-else class="maintenance-history-empty">暂无维护记录</p>
  </section>
</template>

<style scoped>
.maintenance-history { overflow: hidden; }
.maintenance-history > header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 16px 20px; border-bottom: 1px solid var(--line); }
.maintenance-history h2 { display: flex; align-items: center; gap: 8px; margin: 0; font-size: 15px; }
.maintenance-history h2 svg { color: var(--accent); }
.maintenance-history header span { color: var(--muted); font-size: 12px; }
.maintenance-history-item + .maintenance-history-item { border-top: 1px solid var(--line); }
.maintenance-history-item > summary { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 11px 20px; cursor: pointer; list-style: none; }
.maintenance-history-item > summary::-webkit-details-marker { display: none; }
.maintenance-history-name { display: grid; gap: 3px; min-width: 0; }
.maintenance-history-name strong { font-size: 12px; overflow-wrap: anywhere; }
.maintenance-history-name small { color: var(--muted); font-size: 11px; }
.maintenance-history-steps { display: grid; gap: 8px; padding: 0 20px 12px; }
.maintenance-history-steps > div { display: grid; grid-template-columns: auto 120px minmax(0, 1fr); gap: 8px; align-items: start; font-size: 12px; }
.maintenance-history-steps span { color: var(--muted); overflow-wrap: anywhere; }
.maintenance-next-step { margin: 0 20px 14px; color: var(--muted); font-size: 12px; }
.maintenance-history-empty { margin: 0; padding: 18px 20px; color: var(--muted); font-size: 12px; }
@media (max-width: 600px) { .maintenance-history-steps > div { grid-template-columns: auto 1fr; } .maintenance-history-steps > div > span:last-child { grid-column: 1 / -1; } }
</style>
