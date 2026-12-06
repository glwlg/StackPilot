<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    label: string
    value?: number | null
    detail?: string
    subdetail?: string
    size?: number
  }>(),
  {
    size: 108,
  },
)

const clamped = computed(() => Math.max(0, Math.min(100, Number(props.value ?? 0))))
const radius = 44
const circumference = 2 * Math.PI * radius
const arcSpan = circumference * 0.78
const dashOffset = computed(() => arcSpan * (1 - clamped.value / 100))

const tone = computed(() => {
  if (clamped.value >= 90) return 'danger'
  if (clamped.value >= 75) return 'warning'
  return 'ok'
})
</script>

<template>
  <div class="telemetry-gauge" :class="`gauge-${tone}`">
    <div class="gauge-ring-wrap" :style="{ width: `${size}px`, height: `${size}px` }">
      <svg viewBox="0 0 108 108" class="gauge-svg" aria-hidden="true">
        <circle
          class="gauge-track"
          cx="54"
          cy="54"
          :r="radius"
          fill="none"
          stroke-width="8"
          stroke-linecap="round"
          :stroke-dasharray="`${arcSpan} ${circumference}`"
          transform="rotate(129.6 54 54)"
        />
        <circle
          class="gauge-fill"
          cx="54"
          cy="54"
          :r="radius"
          fill="none"
          stroke-width="8"
          stroke-linecap="round"
          :stroke-dasharray="`${arcSpan} ${circumference}`"
          :stroke-dashoffset="dashOffset"
          transform="rotate(129.6 54 54)"
        />
      </svg>
      <div class="gauge-center">
        <strong class="gauge-value">{{ value == null ? '—' : `${Math.round(clamped)}%` }}</strong>
        <span class="gauge-label">{{ label }}</span>
      </div>
    </div>
    <div v-if="detail || subdetail" class="gauge-meta">
      <strong v-if="detail" class="mono">{{ detail }}</strong>
      <span v-if="subdetail">{{ subdetail }}</span>
    </div>
  </div>
</template>
