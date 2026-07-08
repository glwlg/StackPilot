<script setup lang="ts">
import { computed } from 'vue'
import { brandLogoForKey } from '@/data/brandLogos'

const props = withDefaults(
  defineProps<{
    appKey: string
    appName: string
    size?: 'large' | 'small' | 'tiny'
  }>(),
  {
    size: 'small',
  },
)

const logo = computed(() => brandLogoForKey(props.appKey))

const initials = computed(() => {
  const words = props.appName.replace(/[^\p{L}\p{N}\s-]/gu, ' ').split(/[\s-]+/).filter(Boolean)
  if (words.length >= 2) return `${words[0]?.slice(0, 1) || ''}${words[1]?.slice(0, 1) || ''}`.toUpperCase()
  return (words[0] || props.appName).slice(0, 2).toUpperCase()
})

const logoStyle = computed(() => ({
  '--brand-color': logo.value?.type === 'simple-icon' ? `#${logo.value.icon.hex}` : logo.value?.type === 'image' ? logo.value.color : '#334155',
}))
</script>

<template>
  <span class="app-logo" :class="[`app-logo-${size}`, { 'has-brand-logo': logo }]" :style="logoStyle" :title="appName" :aria-label="`${appName} logo`">
    <svg v-if="logo?.type === 'simple-icon'" viewBox="0 0 24 24" aria-hidden="true">
      <path :d="logo.icon.path" />
    </svg>
    <img v-else-if="logo?.type === 'image'" :src="logo.src" alt="" aria-hidden="true" />
    <span v-else class="app-logo-fallback">{{ initials }}</span>
  </span>
</template>
