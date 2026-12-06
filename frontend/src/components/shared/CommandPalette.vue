<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  AppWindow,
  ArrowLeftRight,
  Blocks,
  Box,
  ChartSpline,
  Compass,
  CornerDownLeft,
  ExternalLink,
  FolderClosed,
  Globe,
  HardDrive,
  History,
  Image,
  Layers,
  LayoutGrid,
  ListChecks,
  Moon,
  Network,
  Orbit,
  Puzzle,
  Search,
  Server,
  SlidersHorizontal,
  SquareTerminal,
  Sun,
  X,
} from 'lucide-vue-next'
import BrandLogo from '@/components/marketplace/BrandLogo.vue'
import { useColorScheme } from '@/composables/useColorScheme'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import {
  domainHostForInstance,
  domainUrlForInstance,
  lanAddressLabelForInstance,
  lanUrlForInstance,
  launchUrlForInstance,
  logoKeyForInstance,
  portSummaryForInstance,
} from '@/utils/appRuntime'
import type { AppInstance } from '@/types'

interface PaletteItem {
  id: string
  group: '应用实例' | '工作区页面' | '快捷操作'
  title: string
  subtitle: string
  keywords: string
  icon?: any
  appLogoKey?: string
  launchUrl?: string | null
  lanUrl?: string | null
  lanLabel?: string | null
  action: () => void
}

const open = ref(false)
const query = ref('')
const activeIndex = ref(0)
const dialogRef = ref<HTMLDialogElement | null>(null)
const inputRef = ref<HTMLInputElement | null>(null)
const instances = ref<AppInstance[]>([])
const instancesLoaded = ref(false)

const router = useRouter()
const route = useRoute()
const target = useTargetStore()
const { effectiveScheme, toggleScheme } = useColorScheme()

const pageEntries = [
  { to: '/portal', title: '应用启动页', subtitle: '独立轻盈 C 端自托管桌面入口', keywords: 'portal launchpad home apps desktop qidongye', icon: Compass },
  { to: '/overview', title: '总览工作台', subtitle: '节点实时遥测、编排栈脉冲与多节点雷达', keywords: 'overview home dashboard zonglan', icon: LayoutGrid },
  { to: '/marketplace/instances', title: '应用实例', subtitle: '管理全部已部署的 Compose 与 Docker 应用', keywords: 'apps instances launchpad yingyong', icon: AppWindow },
  { to: '/marketplace', title: '应用市场', subtitle: '浏览并一键安装 100+ 自托管应用模板', keywords: 'market store template install', icon: Blocks },
  { to: '/docker', title: 'Docker 概览', subtitle: 'Docker Engine 与编排资源总览', keywords: 'docker engine summary', icon: Box },
  { to: '/docker/compose', title: 'Compose 项目', subtitle: '查看编排栈、日志与宿主机配置', keywords: 'compose stack yaml', icon: Layers },
  { to: '/docker/containers', title: '容器列表', subtitle: '查看运行中与已停止容器、实时 CPU/内存', keywords: 'container ps docker', icon: Box },
  { to: '/docker/images', title: 'Docker 镜像', subtitle: '拉取镜像与释放无用空间', keywords: 'image pull prune', icon: Image },
  { to: '/docker/volumes', title: 'Docker 数据卷', subtitle: '管理持久化卷与挂载点', keywords: 'volume storage mount', icon: HardDrive },
  { to: '/docker/networks', title: 'Docker 网络', subtitle: '检查网桥、容器连通关系', keywords: 'network bridge host', icon: Network },
  { to: '/vps', title: '服务器资产', subtitle: '管理多台 Linux 节点与 SSH 接入', keywords: 'vps servers ssh nodes', icon: Server },
  { to: '/monitoring', title: '系统监控', subtitle: 'CPU、内存、磁盘、网卡流量与进程排行', keywords: 'monitor metrics cpu memory disk network', icon: ChartSpline },
  { to: '/system/terminal', title: '系统终端', subtitle: '进入当前节点的交互式 Shell', keywords: 'terminal shell ssh bash zsh', icon: SquareTerminal },
  { to: '/system/broadcast', title: '广播终端', subtitle: '对多台在线节点批量执行命令', keywords: 'broadcast multi shell', icon: SquareTerminal },
  { to: '/files', title: '服务器文件', subtitle: '浏览、编辑、上传和下载宿主机文件', keywords: 'files manager editor upload', icon: FolderClosed },
  { to: '/backups', title: '备份与恢复', subtitle: '数据库快照、应用备份与定时计划', keywords: 'backup restore snapshot', icon: History },
  { to: '/tasks', title: '任务中心', subtitle: '查看后台异步任务与批量操作记录', keywords: 'tasks jobs history', icon: ListChecks },
  { to: '/batch', title: '批量任务', subtitle: '按目标范围执行多节点批量检查', keywords: 'batch jobs check', icon: ListChecks },
  { to: '/openclash', title: 'OpenClash', subtitle: '代理内核状态、覆写脚本与规则管理', keywords: 'openclash mihomo proxy', icon: Globe },
  { to: '/zoraxy', title: '反向代理', subtitle: 'Zoraxy 域名路由、TLS 与 WebSocket 规则管理', keywords: 'zoraxy reverse proxy domain tls websocket 反向代理', icon: ArrowLeftRight },
  { to: '/derp', title: 'DERP 中继管理', subtitle: 'Tailscale DERP 状态与白名单', keywords: 'derp tailscale relay', icon: Orbit },
  { to: '/plugins', title: '插件管理', subtitle: '管理可扩展能力与权限边界', keywords: 'plugins extensions', icon: Puzzle },
  { to: '/settings', title: '系统设置', subtitle: '深浅色主题、数据目录与路径诊断', keywords: 'settings theme appearance dark light', icon: SlidersHorizontal },
]

function navigate(to: string, extraQuery?: Record<string, string>) {
  const targetQuery = route.query.target
  const queryObj: Record<string, any> = { ...(extraQuery || {}) }
  if (targetQuery) queryObj.target = targetQuery
  void router.push({ path: to, query: Object.keys(queryObj).length ? queryObj : undefined })
  closePalette()
}

const allItems = computed<PaletteItem[]>(() => {
  const appItems: PaletteItem[] = instances.value.map((inst) => {
    const serverHost = target.servers.find((s) => s.id === inst.server_id)?.host
    const domainUrl = domainUrlForInstance(inst)
    const domainHost = domainHostForInstance(inst)
    const lanUrl = lanUrlForInstance(inst, serverHost)
    const lanLabel = lanAddressLabelForInstance(inst, serverHost)
    const launchUrl = launchUrlForInstance(inst, serverHost)
    const portText = portSummaryForInstance(inst)
    return {
      id: `app:${inst.id}`,
      group: '应用实例',
      title: inst.name,
      subtitle: domainHost ? `${domainHost} · ${portText} · ${inst.compose_project || inst.app_key}` : `${portText} · ${inst.compose_project || inst.app_key}`,
      keywords: `${inst.name} ${inst.compose_project} ${inst.app_key} ${portText} ${inst.access_url || ''} ${domainHost || ''} ${lanLabel || ''}`,
      appLogoKey: logoKeyForInstance(inst),
      launchUrl,
      lanUrl: domainUrl && lanUrl ? lanUrl : null,
      lanLabel,
      action: () => navigate('/marketplace/instances', { instance: String(inst.id) }),
    }
  })

  const navItems: PaletteItem[] = pageEntries.map((entry) => ({
    id: `nav:${entry.to}`,
    group: '工作区页面',
    title: entry.title,
    subtitle: entry.subtitle,
    keywords: `${entry.title} ${entry.subtitle} ${entry.keywords}`,
    icon: entry.icon,
    action: () => navigate(entry.to),
  }))

  const actionItems: PaletteItem[] = [
    {
      id: 'act:theme',
      group: '快捷操作',
      title: effectiveScheme.value === 'dark' ? '切换到浅色模式' : '切换到深色模式',
      subtitle: '立即切换控制台外观并跨标签页同步',
      keywords: 'theme dark light color scheme 主题 深色 浅色',
      icon: effectiveScheme.value === 'dark' ? Sun : Moon,
      action: () => {
        toggleScheme()
        closePalette()
      },
    },
  ]

  return [...appItems, ...navItems, ...actionItems]
})

const filteredItems = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) {
    // Show top apps + key pages + quick actions by default
    return [
      ...allItems.value.filter((i) => i.group === '应用实例').slice(0, 6),
      ...allItems.value.filter((i) => i.group === '工作区页面').slice(0, 8),
      ...allItems.value.filter((i) => i.group === '快捷操作'),
    ]
  }
  return allItems.value.filter((item) => item.keywords.toLowerCase().includes(q)).slice(0, 18)
})

const groupedResults = computed(() => {
  const groups: Array<{ name: string; items: Array<{ item: PaletteItem; flatIndex: number }> }> = []
  const map = new Map<string, Array<{ item: PaletteItem; flatIndex: number }>>()
  filteredItems.value.forEach((item, flatIndex) => {
    const arr = map.get(item.group) || []
    arr.push({ item, flatIndex })
    map.set(item.group, arr)
  })
  for (const [name, items] of map.entries()) {
    groups.push({ name, items })
  }
  return groups
})

watch(filteredItems, () => {
  activeIndex.value = 0
})

async function ensureInstancesLoaded() {
  if (instancesLoaded.value) return
  try {
    instances.value = await stackpilotApi.appInstances({ skipGlobalError: true })
    instancesLoaded.value = true
  } catch {
    // Non-critical: palette still works for navigation & actions
  }
}

async function openPalette() {
  open.value = true
  query.value = ''
  activeIndex.value = 0
  void ensureInstancesLoaded()
  await nextTick()
  if (dialogRef.value && !dialogRef.value.open) {
    dialogRef.value.showModal()
  }
  inputRef.value?.focus()
}

function closePalette() {
  if (dialogRef.value?.open) {
    dialogRef.value.close()
  }
  open.value = false
}

function handleKeydown(event: KeyboardEvent) {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    if (open.value) closePalette()
    else void openPalette()
    return
  }
  if (!open.value) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (filteredItems.value.length) activeIndex.value = (activeIndex.value + 1) % filteredItems.value.length
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (filteredItems.value.length) activeIndex.value = (activeIndex.value - 1 + filteredItems.value.length) % filteredItems.value.length
  } else if (event.key === 'Enter') {
    const current = filteredItems.value[activeIndex.value]
    if (current) {
      event.preventDefault()
      current.action()
    }
  }
}

function openExternalUrl(url: string) {
  window.open(url, '_blank', 'noopener,noreferrer')
  closePalette()
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
})

defineExpose({ openPalette })
</script>

<template>
  <Teleport to="body">
    <dialog
      v-if="open"
      ref="dialogRef"
      class="cmd-palette-dialog"
      aria-label="全局命令面板"
      @cancel.prevent="closePalette"
      @click.self="closePalette"
    >
      <div class="cmd-palette-box">
        <div class="cmd-palette-input-row">
          <Search :size="17" class="cmd-palette-search-icon" aria-hidden="true" />
          <input
            ref="inputRef"
            v-model="query"
            class="cmd-palette-input"
            placeholder="搜索应用实例、页面、Docker 资源或快捷操作…"
            autocomplete="off"
          />
          <button class="cmd-palette-close" type="button" aria-label="关闭命令面板" @click="closePalette">
            <X :size="16" aria-hidden="true" />
          </button>
        </div>

        <div class="cmd-palette-results">
          <template v-if="groupedResults.length">
            <div v-for="group in groupedResults" :key="group.name" class="cmd-palette-group">
              <div class="cmd-palette-group-title">{{ group.name }}</div>
              <div
                v-for="{ item, flatIndex } in group.items"
                :key="item.id"
                class="cmd-palette-item"
                :class="{ 'is-active': flatIndex === activeIndex }"
                role="button"
                tabindex="0"
                @mouseenter="activeIndex = flatIndex"
                @click="item.action()"
                @keydown.enter.prevent="item.action()"
              >
                <BrandLogo v-if="item.appLogoKey" :app-key="item.appLogoKey" :app-name="item.title" size="tiny" />
                <span v-else class="cmd-palette-item-icon" aria-hidden="true">
                  <component :is="item.icon" :size="16" />
                </span>
                <div class="cmd-palette-item-copy">
                  <strong>{{ item.title }}</strong>
                  <span>{{ item.subtitle }}</span>
                </div>
                <div class="cmd-palette-item-trail">
                  <a
                    v-if="item.lanUrl"
                    class="btn btn-small cmd-palette-open-btn mono"
                    :href="item.lanUrl"
                    target="_blank"
                    rel="noopener noreferrer"
                    :title="`内网直连 ${item.lanLabel || item.lanUrl}`"
                    @click.stop="closePalette()"
                  >
                    LAN
                  </a>
                  <button
                    v-if="item.launchUrl"
                    class="btn btn-small cmd-palette-open-btn"
                    type="button"
                    :title="`打开 ${item.launchUrl}`"
                    @click.stop="openExternalUrl(item.launchUrl)"
                  >
                    <ExternalLink :size="13" aria-hidden="true" />
                    打开
                  </button>
                  <CornerDownLeft v-else-if="flatIndex === activeIndex" :size="14" class="muted" aria-hidden="true" />
                </div>
              </div>
            </div>
          </template>
          <div v-else class="cmd-palette-empty">
            未找到与 “{{ query }}” 匹配的应用或页面。
          </div>
        </div>

        <div class="cmd-palette-footer">
          <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span>
          <span><kbd>Enter</kbd> 进入</span>
          <span><kbd>Esc</kbd> 关闭</span>
        </div>
      </div>
    </dialog>
  </Teleport>
</template>
