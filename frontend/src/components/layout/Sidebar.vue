<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import {
  Archive,
  Bot,
  ChartNoAxesCombined,
  Container,
  FileText,
  HardDrive,
  Image,
  Layers,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Network,
  PackageSearch,
  Plug,
  Settings,
  Server,
  ShieldCheck,
  SquareTerminal,
  Store,
} from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const navRef = ref<HTMLElement | null>(null)

const navGroups = [
  {
    label: '服务器',
    items: [
      { to: '/overview', label: '总览', icon: LayoutDashboard },
      { to: '/vps', label: '服务器资产', icon: Server },
      { to: '/monitoring', label: '监控', icon: ChartNoAxesCombined },
    ],
  },
  {
    label: 'Docker',
    items: [
      { to: '/docker', label: '概览', icon: Container },
      { to: '/docker/containers', label: '容器', icon: Server },
      { to: '/docker/images', label: '镜像', icon: Image },
      { to: '/docker/volumes', label: '数据卷', icon: HardDrive },
      { to: '/docker/networks', label: '网络', icon: Network },
      { to: '/docker/compose', label: 'Compose', icon: Layers },
    ],
  },
  {
    label: '运维',
    items: [
      { to: '/marketplace', label: '应用市场', icon: Store },
      { to: '/marketplace/instances', label: '应用实例', icon: PackageSearch },
      { to: '/chatops', label: '对话运维', icon: Bot },
      { to: '/system/terminal', label: '系统终端', icon: SquareTerminal },
      { to: '/system/broadcast', label: '广播终端', icon: SquareTerminal },
      { to: '/batch', label: '批量任务', icon: ListChecks },
      { to: '/tasks', label: '任务中心', icon: ListChecks },
      { to: '/files', label: '文件', icon: FileText },
      { to: '/backups', label: '备份', icon: Archive },
    ],
  },
  {
    label: '扩展',
    items: [
      { to: '/plugins', label: '插件', icon: Plug },
      { to: '/settings', label: '设置', icon: Settings },
    ],
  },
]

const userLabel = computed(() => auth.user?.display_name || auth.user?.email || '用户')
const userInitial = computed(() => {
  const label = String(userLabel.value || 'S').trim()
  return label.slice(0, 1).toUpperCase()
})

function currentNavTarget() {
  const items = navGroups.flatMap((group) => group.items).sort((left, right) => right.to.length - left.to.length)
  return items.find((item) => route.path === item.to || route.path.startsWith(`${item.to}/`))?.to || '/overview'
}

async function scrollCurrentNavIntoView() {
  await nextTick()
  if (!window.matchMedia('(max-width: 960px)').matches) return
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
  <aside class="sidebar">
    <RouterLink class="brand" to="/overview">
      <div class="brand-mark">
        <ShieldCheck :size="18" />
      </div>
      <div class="brand-title">
        <strong>StackPilot</strong>
        <span>服务器管理中枢</span>
      </div>
    </RouterLink>

    <nav ref="navRef" class="nav">
      <template v-for="group in navGroups" :key="group.label">
        <div class="nav-section">{{ group.label }}</div>
        <RouterLink v-for="item in group.items" :key="item.to" class="nav-link" :data-nav-to="item.to" :to="item.to">
          <component :is="item.icon" :size="16" />
          <span>{{ item.label }}</span>
        </RouterLink>
      </template>
    </nav>

    <div class="sidebar-footer">
      <div class="user-box">
        <div class="user-avatar">{{ userInitial }}</div>
        <span :title="userLabel">{{ userLabel }}</span>
      </div>
      <button class="btn" type="button" style="width: 100%" @click="logout">
        <LogOut :size="15" />
        退出登录
      </button>
    </div>
  </aside>
</template>
