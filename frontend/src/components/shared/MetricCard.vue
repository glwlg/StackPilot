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
      <component :is="icon" :size="22" />
    </div>
  </section>
</template>

<style scoped>
.tone-black {
  background: var(--primary-soft);
  color: var(--primary-strong);
}

.tone-orange {
  background: var(--amber-soft);
  color: var(--amber);
}

.tone-red {
  background: var(--red-soft);
  color: var(--red);
}
</style>
