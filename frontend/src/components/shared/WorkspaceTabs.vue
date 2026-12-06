<script setup lang="ts">
import type { Component } from 'vue'
import { useRoute } from 'vue-router'

export interface WorkspaceTabItem {
  to: string
  label: string
  icon?: Component
  exact?: boolean
}

defineProps<{
  items: WorkspaceTabItem[]
  ariaLabel?: string
}>()

const route = useRoute()

function isActive(item: WorkspaceTabItem) {
  if (item.exact) return route.path === item.to
  return route.path === item.to || route.path.startsWith(`${item.to}/`)
}

function targetLocation(to: string) {
  const targetQuery = route.query.target
  return targetQuery ? { path: to, query: { target: targetQuery } } : to
}
</script>

<template>
  <nav class="workspace-tabs" :aria-label="ariaLabel || '工作区导航'">
    <RouterLink
      v-for="item in items"
      :key="item.to"
      class="workspace-tab"
      :aria-current="isActive(item) ? 'page' : undefined"
      :to="targetLocation(item.to)"
    >
      <component :is="item.icon" v-if="item.icon" :size="15" aria-hidden="true" />
      <span>{{ item.label }}</span>
    </RouterLink>
  </nav>
</template>
