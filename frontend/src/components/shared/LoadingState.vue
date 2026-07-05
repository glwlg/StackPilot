<script setup lang="ts">
import { LoaderCircle } from 'lucide-vue-next'

defineProps<{
  title: string
  description?: string
  stage?: string
  elapsedSeconds?: number
  current?: number
  total?: number
}>()
</script>

<template>
  <section class="loading-state">
    <div class="loading-icon">
      <LoaderCircle :size="22" />
    </div>
    <div class="min-w-0">
      <div class="state-title">{{ title }}</div>
      <div v-if="description" class="state-description">{{ description }}</div>
      <div class="loading-meta">
        <span v-if="stage">{{ stage }}</span>
        <span v-if="elapsedSeconds !== undefined">已用 {{ elapsedSeconds }} 秒</span>
        <span v-if="current !== undefined">{{ current }}{{ total !== undefined ? ` / ${total}` : '' }}</span>
      </div>
      <slot />
    </div>
  </section>
</template>
