<script setup lang="ts">
import { computed } from 'vue'
import { RefreshCw, Rows3, UploadCloud } from 'lucide-vue-next'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import type { VpsInventoryDiff } from '@/types'

const props = defineProps<{
  diff: VpsInventoryDiff | null
  loading?: boolean
  syncing?: boolean
  error?: string
}>()

defineEmits<{
  refresh: []
  sync: []
}>()

function rowLabel(status: string) {
  if (status === 'matched') return '一致'
  if (status === 'drift') return '有差异'
  if (status === 'missing_in_stackpilot') return '待导入'
  return '清单缺失'
}

const issueCount = computed(() => {
  const summary = props.diff?.summary
  return (summary?.missing_in_stackpilot || 0) + (summary?.drift || 0) + (summary?.missing_in_inventory || 0)
})

const hasIssues = computed(() => issueCount.value > 0)

const syncStatus = computed(() => {
  if (props.error) return { status: 'failed', label: '读取失败' }
  if (!props.diff) return { status: 'unchecked', label: props.loading ? '读取中' : '未读取' }
  if (hasIssues.value) return { status: 'warning', label: `${issueCount.value} 项需处理` }
  return { status: 'available', label: '清单一致' }
})
</script>

<template>
  <section class="panel vps-inventory-panel" :class="{ 'vps-inventory-panel-compact': diff && !hasIssues }">
    <div class="panel-header">
      <div class="vps-inventory-heading">
        <h2 class="panel-title">Sing-Box-Plus 清单</h2>
        <p v-if="diff && hasIssues" class="muted mono inventory-path">{{ diff.inventory_path }}</p>
        <p v-else-if="error" class="muted">{{ error }}</p>
      </div>
      <div class="vps-inventory-actions">
        <StatusBadge :status="syncStatus.status" :label="syncStatus.label" />
        <div class="toolbar">
          <button class="btn" type="button" :disabled="loading" @click="$emit('refresh')">
            <RefreshCw :size="16" />
            刷新差异
          </button>
          <button class="btn btn-primary" type="button" :disabled="syncing || loading || !diff" @click="$emit('sync')">
            <UploadCloud :size="16" />
            {{ syncing ? '同步中' : '同步清单' }}
          </button>
        </div>
      </div>
    </div>
    <div v-if="diff && !hasIssues" class="inventory-compact-row">
      <span>{{ diff.summary.inventory_total }} 台清单服务器已匹配</span>
      <details class="inventory-path-details">
        <summary>清单位置</summary>
        <span class="muted mono">{{ diff.inventory_path }}</span>
      </details>
    </div>
    <div v-if="diff && hasIssues" class="inventory-summary">
      <div><span>清单服务器</span><strong>{{ diff.summary.inventory_total }}</strong></div>
      <div><span>待导入</span><strong>{{ diff.summary.missing_in_stackpilot }}</strong></div>
      <div><span>有差异</span><strong>{{ diff.summary.drift }}</strong></div>
      <div><span>清单缺失</span><strong>{{ diff.summary.missing_in_inventory }}</strong></div>
    </div>
    <div v-if="diff?.rows.length && hasIssues" class="inventory-row-list">
      <div v-for="row in diff.rows.slice(0, 6)" :key="`${row.inventory?.name || row.stackpilot?.name}-${row.status}`" class="inventory-row">
        <Rows3 :size="16" />
        <div class="min-w-0">
          <strong>{{ row.inventory?.name || row.stackpilot?.name }}</strong>
          <span>{{ row.inventory?.host || row.stackpilot?.host }}</span>
        </div>
        <StatusBadge :status="row.status === 'matched' ? 'available' : row.status === 'drift' ? 'warning' : 'planned'" :label="rowLabel(row.status)" />
      </div>
    </div>
  </section>
</template>
