<script setup lang="ts">
const props = defineProps<{
  label: string
  value?: number | null
  detail?: string
}>()

function tone() {
  const value = props.value ?? 0
  if (value >= 90) return 'danger'
  if (value >= 75) return 'warning'
  return 'ok'
}
</script>

<template>
  <div class="resource-bar">
    <div class="resource-bar-head">
      <span class="resource-bar-label">{{ label }}</span>
      <span class="resource-bar-values">
        <span v-if="detail" class="resource-detail">{{ detail }}</span>
        <strong class="resource-percent">{{ value == null ? '—' : `${value}%` }}</strong>
      </span>
    </div>
    <div class="resource-track">
      <span class="resource-fill" :class="`resource-${tone()}`" :style="{ width: `${Math.max(0, Math.min(value ?? 0, 100))}%` }" />
    </div>
  </div>
</template>
