<script setup lang="ts">
import { CircleAlert } from 'lucide-vue-next'

defineProps<{
  title?: string
  message: string
}>()
</script>

<template>
  <section class="error-state">
    <CircleAlert :size="19" />
    <div class="min-w-0">
      <strong>{{ title || '操作失败' }}</strong>
      <div>{{ message }}</div>
      <div v-if="$slots.default" class="state-actions">
        <slot />
      </div>
    </div>
  </section>
</template>
