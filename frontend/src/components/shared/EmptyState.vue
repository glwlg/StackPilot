<script setup lang="ts">
import type { Component } from 'vue'
import StateBlock from './StateBlock.vue'

defineProps<{
  title: string
  description?: string
  icon?: Component
}>()
</script>

<template>
  <StateBlock :title="title" :description="description" :icon="icon">
    <slot />
  </StateBlock>
</template>
