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
      <span>{{ label }}</span>
      <strong>{{ value == null ? '--' : `${value}%` }}</strong>
    </div>
    <div class="resource-track">
      <span class="resource-fill" :class="`resource-${tone()}`" :style="{ width: `${Math.max(0, Math.min(value ?? 0, 100))}%` }" />
    </div>
    <div v-if="detail" class="resource-detail">{{ detail }}</div>
  </div>
</template>
