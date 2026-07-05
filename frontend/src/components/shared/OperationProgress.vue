<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  total: number
  done: number
  failed?: number
  currentLabel?: string
  label?: string
  indeterminate?: boolean
}>()

const percent = computed(() => {
  if (!props.total) return 0
  return Math.min(100, Math.round((props.done / props.total) * 100))
})
</script>

<template>
  <div class="operation-progress" :class="{ 'operation-progress-indeterminate': indeterminate }" role="status" aria-live="polite">
    <div class="operation-progress-head">
      <strong>{{ label || `正在处理 ${done} / ${total}` }}</strong>
      <span v-if="failed">失败 {{ failed }} 个</span>
    </div>
    <div class="operation-progress-bar" aria-hidden="true">
      <span :style="{ width: `${percent}%` }"></span>
    </div>
    <div v-if="currentLabel" class="operation-progress-current mono">{{ currentLabel }}</div>
  </div>
</template>
