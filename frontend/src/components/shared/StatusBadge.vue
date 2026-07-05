<script setup lang="ts">
const props = defineProps<{
  status?: string | null
  label?: string
}>()

function statusClass(status?: string | null) {
  const value = (status || '').toLowerCase()
  if (['success', 'running', 'available', 'enabled', 'ok', 'done', 'low', 'online'].includes(value)) return 'status-success'
  if (['queued', 'installing', 'checking', 'info', 'pending'].includes(value)) return 'status-info'
  if (['warning', 'medium', 'waiting_confirmation', 'created', 'unchecked', 'paused', 'unknown', 'planned'].includes(value)) return 'status-warning'
  if (['failed', 'danger', 'critical', 'unavailable', 'missing', 'exited', 'dead', 'disabled', 'high', 'offline'].includes(value)) return 'status-danger'
  return 'status-muted'
}

function text(status?: string | null) {
  if (props.label) return props.label
  const map: Record<string, string> = {
    running: '运行中',
    ok: '正常',
    success: '成功',
    warning: '警告',
    failed: '失败',
    done: '已完成',
    pending: '待执行',
    queued: '排队中',
    installing: '安装中',
    available: '可用',
    online: '在线',
    offline: '离线',
    enabled: '已启用',
    disabled: '已停用',
    waiting_confirmation: '等待确认',
    exited: '已退出',
    created: '已创建',
    unchecked: '未检查',
    unavailable: '不可用',
    missing: '已丢失',
    checking: '检查中',
    unknown: '未检查',
    planned: '已计划',
    paused: '已暂停',
    low: '低风险',
    medium: '中风险',
    high: '高风险',
  }
  return map[status || ''] || status || '未知'
}
</script>

<template>
  <span class="status-badge" :class="statusClass(status)">
    <span>{{ text(status) }}</span>
  </span>
</template>
