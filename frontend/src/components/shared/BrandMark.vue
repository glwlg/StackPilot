<script setup lang="ts">
const props = withDefaults(
  defineProps<{
    size?: number
  }>(),
  {
    size: 32,
  },
)

const instanceId = `sp-brand-${Math.random().toString(36).slice(2, 9)}`
const shellId = `${instanceId}-shell`
const rimId = `${instanceId}-rim`
const glowId = `${instanceId}-glow`
const topId = `${instanceId}-top`
const botId = `${instanceId}-bot`
</script>

<template>
  <span class="sp-brand-mark" :style="{ width: `${props.size}px`, height: `${props.size}px` }" aria-hidden="true">
    <svg :width="props.size" :height="props.size" viewBox="0 0 36 36" fill="none" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <linearGradient :id="shellId" x1="4" y1="2" x2="32" y2="34" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#1E2638" />
          <stop offset="55%" stop-color="#101522" />
          <stop offset="100%" stop-color="#080B12" />
        </linearGradient>
        <linearGradient :id="rimId" x1="4" y1="2" x2="32" y2="34" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.34" />
          <stop offset="45%" stop-color="#94A3B8" stop-opacity="0.10" />
          <stop offset="100%" stop-color="#38BDF8" stop-opacity="0.28" />
        </linearGradient>
        <radialGradient :id="glowId" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(26 28) rotate(-135) scale(24)">
          <stop offset="0%" stop-color="#38BDF8" stop-opacity="0.30" />
          <stop offset="100%" stop-color="#38BDF8" stop-opacity="0" />
        </radialGradient>
        <linearGradient :id="topId" x1="9" y1="8" x2="27" y2="19" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#FFFFFF" />
          <stop offset="100%" stop-color="#CBD5E1" />
        </linearGradient>
        <linearGradient :id="botId" x1="9" y1="18" x2="27" y2="28" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#38BDF8" />
          <stop offset="100%" stop-color="#2563EB" />
        </linearGradient>
      </defs>
      <rect x="1" y="1" width="34" height="34" rx="9.5" :fill="`url(#${shellId})`" />
      <rect x="1" y="1" width="34" height="34" rx="9.5" :fill="`url(#${glowId})`" />
      <rect x="1.5" y="1.5" width="33" height="33" rx="9" :stroke="`url(#${rimId})`" stroke-width="1" />
      <path d="M10.2 14.4L23.6 8.8C24.9 8.26 26.2 9.48 25.7 10.8L23.5 16.5C23.22 17.22 22.55 17.7 21.78 17.7H11.1C9.58 17.7 8.8 15 10.2 14.4Z" :fill="`url(#${topId})`" />
      <path d="M12.5 19.5H23.18C24.7 19.5 25.48 22.2 24.08 22.8L10.68 28.4C9.38 28.94 8.08 27.72 8.58 26.4L10.78 20.7C11.06 19.98 11.73 19.5 12.5 19.5Z" :fill="`url(#${botId})`" />
    </svg>
  </span>
</template>
