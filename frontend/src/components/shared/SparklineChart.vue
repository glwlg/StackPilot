<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    values: number[]
    secondaryValues?: number[]
    color?: string
    secondaryColor?: string
    min?: number
    max?: number
    height?: number
  }>(),
  {
    color: '#3B82F6',
    secondaryColor: '#6366F1',
    min: 0,
    height: 42,
  },
)

const uid = `sp-spark-${Math.random().toString(36).slice(2, 9)}`
const W = 240
const H = 44

const normalizedRange = computed(() => {
  const all = [...props.values, ...(props.secondaryValues || [])].filter((v) => Number.isFinite(v))
  const hi = props.max != null ? props.max : Math.max(10, ...all, 1)
  const lo = props.min
  return { lo, hi: hi <= lo ? lo + 1 : hi }
})

function buildCoords(series: number[]) {
  const pts = series.length >= 2 ? series : [series[0] ?? 0, series[0] ?? 0]
  const { lo, hi } = normalizedRange.value
  const padTop = 5
  const padBottom = 5
  const usableH = H - padTop - padBottom
  return pts.map((val, idx) => {
    const x = (idx / Math.max(1, pts.length - 1)) * W
    const clamped = Math.max(lo, Math.min(hi, Number.isFinite(val) ? val : lo))
    const ratio = (clamped - lo) / (hi - lo)
    const y = padTop + usableH * (1 - ratio)
    return { x: Number(x.toFixed(1)), y: Number(y.toFixed(1)) }
  })
}

const primaryCoords = computed(() => buildCoords(props.values))
const primaryLinePath = computed(() =>
  primaryCoords.value.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x} ${p.y}`).join(' '),
)
const primaryAreaPath = computed(() => {
  if (!primaryCoords.value.length) return ''
  const first = primaryCoords.value[0]!
  const last = primaryCoords.value[primaryCoords.value.length - 1]!
  return `${primaryLinePath.value} L${last.x} ${H} L${first.x} ${H} Z`
})
const lastPoint = computed(() => primaryCoords.value[primaryCoords.value.length - 1])

const secondaryLinePath = computed(() => {
  if (!props.secondaryValues?.length) return ''
  return buildCoords(props.secondaryValues)
    .map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x} ${p.y}`)
    .join(' ')
})
</script>

<template>
  <svg
    class="sp-sparkline"
    :style="{ height: `${height}px` }"
    :viewBox="`0 0 ${W} ${H}`"
    preserveAspectRatio="none"
    aria-hidden="true"
  >
    <defs>
      <linearGradient :id="uid" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" :stop-color="color" stop-opacity="0.28" />
        <stop offset="100%" :stop-color="color" stop-opacity="0" />
      </linearGradient>
    </defs>
    <path :d="primaryAreaPath" :fill="`url(#${uid})`" />
    <path
      v-if="secondaryLinePath"
      :d="secondaryLinePath"
      fill="none"
      :stroke="secondaryColor"
      stroke-width="1.4"
      stroke-dasharray="3 3"
      stroke-linecap="round"
      stroke-linejoin="round"
      vector-effect="non-scaling-stroke"
    />
    <path
      :d="primaryLinePath"
      fill="none"
      :stroke="color"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      vector-effect="non-scaling-stroke"
    />
    <circle v-if="lastPoint" :cx="lastPoint.x" :cy="lastPoint.y" r="2.6" :fill="color" />
  </svg>
</template>
