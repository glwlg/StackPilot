<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Search } from 'lucide-vue-next'
import Sidebar from './Sidebar.vue'
import TargetSelector from '@/components/target/TargetSelector.vue'
import ThemeToggle from '@/components/shared/ThemeToggle.vue'
import CommandPalette from '@/components/shared/CommandPalette.vue'

const route = useRoute()
const paletteRef = ref<InstanceType<typeof CommandPalette> | null>(null)

function readCollapsed(): boolean {
  if (typeof window === 'undefined') return false
  try {
    return window.localStorage.getItem('sp-sidebar-collapsed') === '1'
  } catch {
    return false
  }
}

const sidebarCollapsed = ref(readCollapsed())

function toggleSidebar() {
  sidebarCollapsed.value = !sidebarCollapsed.value
  try {
    window.localStorage.setItem('sp-sidebar-collapsed', sidebarCollapsed.value ? '1' : '0')
  } catch {
    // ignore storage restriction
  }
}

// Section breadcrumb matches sidebar group labels 1:1 across all routes
const sectionLabel = computed(() => {
  const path = route.path
  if (path === '/overview' || path.startsWith('/marketplace')) return '控制台'
  if (
    path.startsWith('/docker') ||
    path.startsWith('/vps') ||
    path.startsWith('/monitoring') ||
    path.startsWith('/system') ||
    path.startsWith('/files') ||
    path.startsWith('/backups')
  ) {
    return '基础设施'
  }
  if (
    path.startsWith('/openclash') ||
    path.startsWith('/zoraxy') ||
    path.startsWith('/derp') ||
    path.startsWith('/tasks') ||
    path.startsWith('/batch') ||
    path.startsWith('/plugins') ||
    path.startsWith('/settings')
  ) {
    return '网络与系统'
  }
  return '控制台'
})

const currentTitle = computed(() => String(route.meta.title || '总览'))
</script>

<template>
  <div class="app-shell">
    <Sidebar :collapsed="sidebarCollapsed" @toggle-collapse="toggleSidebar" />
    <main class="main">
      <header class="main-topbar">
        <div class="topbar-context">
          <span class="topbar-section">{{ sectionLabel }}</span>
          <span class="topbar-sep" aria-hidden="true">/</span>
          <strong class="topbar-current">{{ currentTitle }}</strong>
        </div>

        <button
          class="cmd-trigger-btn topbar-cmd-center"
          type="button"
          title="快速搜索应用、页面或快捷操作 (Ctrl/⌘ + K)"
          @click="paletteRef?.openPalette()"
        >
          <span class="cmd-trigger-left">
            <Search :size="14" :stroke-width="1.75" aria-hidden="true" />
            <span class="cmd-trigger-label">搜索容器、应用、节点或页面…</span>
          </span>
          <kbd class="cmd-trigger-kbd">⌘K</kbd>
        </button>

        <div class="topbar-actions">
          <TargetSelector />
          <ThemeToggle />
        </div>
      </header>
      <slot />
    </main>
    <CommandPalette ref="paletteRef" />
  </div>
</template>
