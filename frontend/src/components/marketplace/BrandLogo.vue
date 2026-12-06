<script setup lang="ts">
import { computed } from 'vue'
import { useColorScheme } from '@/composables/useColorScheme'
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

const { effectiveScheme } = useColorScheme()
const logo = computed(() => brandLogoForKey(props.appKey, props.appName))

const resolvedImgSrc = computed(() => {
  const asset = logo.value
  if (asset?.type !== 'image') return ''
  return effectiveScheme.value === 'dark' && asset.darkSrc ? asset.darkSrc : asset.src
})

const initials = computed(() => {
  const words = props.appName.replace(/[^\p{L}\p{N}\s-]/gu, ' ').split(/[\s-]+/).filter(Boolean)
  if (words.length >= 2) return `${words[0]?.slice(0, 1) || ''}${words[1]?.slice(0, 1) || ''}`.toUpperCase()
  return (words[0] || props.appName).slice(0, 2).toUpperCase()
})

const logoStyle = computed(() => {
  const asset = logo.value
  if (asset?.type === 'simple-icon') return { '--brand-color': `#${asset.icon.hex}` }
  if (asset?.type === 'image') return { '--brand-color': asset.color }
  return { '--brand-color': '#64748B' }
})
</script>

<template>
  <span
    class="app-logo"
    :class="[
      `app-logo-${size}`,
      {
        'has-brand-logo': logo,
        'has-official-image': logo?.type === 'image',
        'has-rounded-photo': logo?.type === 'image' && logo.rounded,
      },
    ]"
    :style="logoStyle"
    :title="appName"
    :aria-label="`${appName} logo`"
  >
    <img v-if="logo?.type === 'image'" :src="resolvedImgSrc" alt="" aria-hidden="true" />
    <svg v-else-if="logo?.type === 'simple-icon'" viewBox="0 0 24 24" aria-hidden="true">
      <path :d="logo.icon.path" />
    </svg>
    <span v-else class="app-logo-fallback">{{ initials }}</span>
  </span>
</template>
