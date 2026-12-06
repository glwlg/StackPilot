<script setup lang="ts">
import type { Component } from 'vue'

defineProps<{
  label: string
  value: string | number
  note?: string
  icon?: Component
  tone?: 'blue' | 'black' | 'green' | 'orange' | 'red'
}>()
</script>

<template>
  <section class="metric-card" :class="tone ? `metric-card-${tone}` : ''">
    <div class="metric-body">
      <div class="metric-label">{{ label }}</div>
      <div class="metric-value">{{ value }}</div>
      <div v-if="note" class="metric-note">{{ note }}</div>
    </div>
    <div v-if="icon" class="metric-icon" :class="tone ? `tone-${tone}` : ''">
      <component :is="icon" :size="18" aria-hidden="true" />
    </div>
  </section>
</template>
