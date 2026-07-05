<script setup lang="ts">
import type { Component } from 'vue'

defineProps<{
  title: string
  description?: string
  icon?: Component
  tone?: 'default' | 'warning' | 'danger'
}>()
</script>

<template>
  <div class="state-block" :class="tone ? `state-${tone}` : ''">
    <div v-if="icon" class="state-icon">
      <component :is="icon" :size="22" />
    </div>
    <div>
      <div class="state-title">{{ title }}</div>
      <div v-if="description" class="state-description">{{ description }}</div>
      <div v-if="$slots.default" class="state-actions">
        <slot />
      </div>
    </div>
  </div>
</template>
