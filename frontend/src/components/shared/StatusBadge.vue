<script setup lang="ts">
const props = defineProps<{
  status?: string | null
  label?: string
}>()

function statusClass(status?: string | null) {
  const value = (status || '').toLowerCase()
  if (['unused', 'unmounted', 'disconnected', 'detached', 'idle', 'neutral', 'not_installed', 'none'].includes(value)) return 'status-muted'
  if (['success', 'running', 'available', 'enabled', 'ok', 'done', 'low', 'online', 'reachable', 'authorized', 'normal', 'pass', 'active', 'applied'].includes(value)) return 'status-success'
  if (['queued', 'installing', 'checking', 'info', 'pending', 'acknowledged', 'resolved'].includes(value)) return 'status-info'
  if (['warning', 'medium', 'waiting_confirmation', 'created', 'unchecked', 'paused', 'unknown', 'planned', 'unverified', 'untested', 'partial', 'dismissed'].includes(value)) return 'status-warning'
  if (['failed', 'danger', 'critical', 'unavailable', 'missing', 'exited', 'dead', 'disabled', 'high', 'offline', 'unreachable', 'revoked', 'fail', 'inactive'].includes(value)) return 'status-danger'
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
    skipped: '无需执行',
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
    revoked: '已撤销',
    acknowledged: '已确认',
    dismissed: '已忽略',
    applied: '已更新',
    resolved: '已消失',
    reachable: '可达',
    unreachable: '不可达',
    partial: '部分可达',
    normal: '正常',
    unverified: '未完成',
    untested: '未测试',
    authorized: '已授权',
    pass: '通过',
    fail: '未通过',
    active: '运行中',
    inactive: '已停止',
    unused: '未使用',
    unmounted: '当前未挂载',
    disconnected: '当前未连接',
    not_installed: '未安装',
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
