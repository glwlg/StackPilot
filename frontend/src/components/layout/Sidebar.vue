<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import {
  AppWindow,
  ArrowLeftRight,
  ArrowUpRight,
  Blocks,
  Box,
  ChartSpline,
  Compass,
  FolderClosed,
  Globe,
  History,
  LayoutGrid,
  ListChecks,
  LogOut,
  Orbit,
  PanelLeftClose,
  PanelLeftOpen,
  Puzzle,
  Server,
  SlidersHorizontal,
  SquareTerminal,
} from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import BrandMark from '@/components/shared/BrandMark.vue'
import { useAuthStore } from '@/stores/auth'

const props = defineProps<{
  collapsed?: boolean
}>()

const emit = defineEmits<{
  'toggle-collapse': []
}>()

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const navRef = ref<HTMLElement | null>(null)

const navGroups = [
  {
    label: '控制台',
    items: [
      { to: '/overview', label: '总览', icon: LayoutGrid, match: (p: string) => p === '/overview' },
      { to: '/marketplace/instances', label: '应用实例', icon: AppWindow, match: (p: string) => p.startsWith('/marketplace/instances') },
      { to: '/marketplace', label: '应用市场', icon: Blocks, match: (p: string) => p === '/marketplace' || p.startsWith('/marketplace/templates') || p.startsWith('/marketplace/sources') },
    ],
  },
  {
    label: '基础设施',
    items: [
      { to: '/docker', label: 'Docker', icon: Box, match: (p: string) => p === '/docker' || p.startsWith('/docker/') },
      { to: '/vps', label: '服务器资产', icon: Server, match: (p: string) => p.startsWith('/vps') },
      { to: '/monitoring', label: '系统监控', icon: ChartSpline, match: (p: string) => p.startsWith('/monitoring') },
      { to: '/system/terminal', label: '终端', icon: SquareTerminal, match: (p: string) => p.startsWith('/system/') },
      { to: '/files', label: '文件', icon: FolderClosed, match: (p: string) => p.startsWith('/files') },
      { to: '/backups', label: '备份', icon: History, match: (p: string) => p.startsWith('/backups') },
    ],
  },
  {
    label: '网络与系统',
    items: [
      { to: '/openclash', label: 'OpenClash', icon: Globe, match: (p: string) => p.startsWith('/openclash') },
      { to: '/zoraxy', label: '反向代理', icon: ArrowLeftRight, match: (p: string) => p.startsWith('/zoraxy') },
      { to: '/derp', label: 'DERP 中继', icon: Orbit, match: (p: string) => p.startsWith('/derp') },
      { to: '/tasks', label: '任务中心', icon: ListChecks, match: (p: string) => p.startsWith('/tasks') || p.startsWith('/batch') },
      { to: '/plugins', label: '插件', icon: Puzzle, match: (p: string) => p.startsWith('/plugins') },
      { to: '/settings', label: '设置', icon: SlidersHorizontal, match: (p: string) => p.startsWith('/settings') },
    ],
  },
]

const userLabel = computed(() => auth.user?.display_name || auth.user?.email || 'Master')
const userInitial = computed(() => {
  const label = String(userLabel.value || 'M').trim()
  return label.slice(0, 1).toUpperCase()
})

function navLocation(to: string) {
  const targetQuery = route.query.target
  return targetQuery ? { path: to, query: { target: targetQuery } } : to
}

function currentNavTarget() {
  const items = navGroups.flatMap((group) => group.items)
  return items.find((item) => item.match(route.path))?.to || '/overview'
}

async function scrollCurrentNavIntoView() {
  await nextTick()
  if (!window.matchMedia('(max-width: 860px)').matches) return
  const target = currentNavTarget()
  const links = Array.from(navRef.value?.querySelectorAll<HTMLElement>('[data-nav-to]') || [])
  links.find((link) => link.dataset.navTo === target)?.scrollIntoView({ block: 'nearest', inline: 'center' })
}

function logout() {
  auth.logout()
  router.push('/login')
}

watch(() => route.fullPath, scrollCurrentNavIntoView, { immediate: true })
onMounted(scrollCurrentNavIntoView)
</script>

<template>
  <aside class="sidebar" :class="{ 'sidebar-collapsed': props.collapsed }">
    <div class="sidebar-brand-row">
      <RouterLink class="brand" :to="navLocation('/overview')" :title="props.collapsed ? 'StackPilot' : undefined">
        <BrandMark :size="28" />
        <div v-if="!props.collapsed" class="brand-title">
          <strong>StackPilot</strong>
          <span>Control Plane</span>
        </div>
      </RouterLink>
      <button
        class="sidebar-collapse-btn"
        type="button"
        :title="props.collapsed ? '展开侧边栏' : '折叠为图标栏'"
        :aria-label="props.collapsed ? '展开侧边栏' : '折叠侧边栏'"
        @click="emit('toggle-collapse')"
      >
        <PanelLeftOpen v-if="props.collapsed" :size="15" :stroke-width="1.65" aria-hidden="true" />
        <PanelLeftClose v-else :size="15" :stroke-width="1.65" aria-hidden="true" />
      </button>
    </div>

    <div class="sidebar-portal-wrap">
      <RouterLink
        class="sidebar-portal-pill"
        to="/portal"
        :title="props.collapsed ? '应用启动页' : '切换到独立应用启动页 (/portal)'"
      >
        <span class="sidebar-portal-pill-l">
          <Compass :size="15" :stroke-width="1.7" aria-hidden="true" />
          <span v-if="!props.collapsed">应用启动页</span>
        </span>
        <ArrowUpRight v-if="!props.collapsed" :size="13" :stroke-width="1.8" class="sidebar-portal-arrow" aria-hidden="true" />
      </RouterLink>
    </div>

    <nav ref="navRef" class="nav" aria-label="主导航">
      <template v-for="group in navGroups" :key="group.label">
        <div v-if="!props.collapsed" class="nav-section">{{ group.label }}</div>
        <div v-else class="nav-section-divider" aria-hidden="true" />
        <RouterLink
          v-for="item in group.items"
          :key="item.to"
          class="nav-link"
          :class="{ 'is-current': item.match(route.path) }"
          :aria-current="item.match(route.path) ? 'page' : undefined"
          :title="props.collapsed ? item.label : undefined"
          :data-nav-to="item.to"
          :to="navLocation(item.to)"
        >
          <component :is="item.icon" :size="15" :stroke-width="1.65" aria-hidden="true" />
          <span v-if="!props.collapsed">{{ item.label }}</span>
        </RouterLink>
      </template>
    </nav>

    <div class="sidebar-footer">
      <div class="user-box" :title="props.collapsed ? userLabel : undefined">
        <div class="user-avatar" aria-hidden="true">{{ userInitial }}</div>
        <div v-if="!props.collapsed" class="user-meta">
          <span class="user-name" :title="userLabel">{{ userLabel }}</span>
          <span class="user-role">控制平面管理员</span>
        </div>
        <button v-if="!props.collapsed" class="sidebar-logout-btn" type="button" title="退出登录" aria-label="退出登录" @click="logout">
          <LogOut :size="14" :stroke-width="1.7" aria-hidden="true" />
        </button>
      </div>
    </div>
  </aside>
</template>
