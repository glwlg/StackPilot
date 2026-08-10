<script setup lang="ts">
import type { Component } from 'vue'

defineProps<{
  label: string
  value: string | number
  note?: string
  icon?: Component
  tone?: 'blue' | 'black' | 'orange' | 'red'
}>()
</script>

<template>
  <section class="metric-card">
    <div>
      <div class="metric-label">{{ label }}</div>
      <div class="metric-value">{{ value }}</div>
      <div v-if="note" class="metric-note">{{ note }}</div>
    </div>
    <div v-if="icon" class="metric-icon" :class="tone ? `tone-${tone}` : ''">
      <component :is="icon" :size="18" />
    </div>
  </section>
</template>

<style scoped>
.tone-black {
  border-color: var(--line);
  background: var(--primary-soft);
  color: var(--primary-strong);
}

.tone-orange {
  border-color: color-mix(in srgb, var(--amber) 22%, var(--line));
  background: var(--amber-soft);
  color: var(--amber);
}

.tone-red {
  border-color: color-mix(in srgb, var(--red) 22%, var(--line));
  background: var(--red-soft);
  color: var(--red);
}
</style>
