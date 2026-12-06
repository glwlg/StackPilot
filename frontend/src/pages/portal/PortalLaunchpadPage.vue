<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight, ArrowUpRight, RefreshCw, Search } from 'lucide-vue-next'
import BrandMark from '@/components/shared/BrandMark.vue'
import BrandLogo from '@/components/marketplace/BrandLogo.vue'
import ThemeToggle from '@/components/shared/ThemeToggle.vue'
import CommandPalette from '@/components/shared/CommandPalette.vue'
import { stackpilotApi } from '@/services/stackpilot'
import { useAuthStore } from '@/stores/auth'
import { useTargetStore } from '@/stores/target'
import {
  appCategoryForInstance,
  appTaglineForInstance,
  domainHostForInstance,
  domainUrlForInstance,
  lanAddressLabelForInstance,
  lanUrlForInstance,
  launchUrlForInstance,
  logoKeyForInstance,
  portSummaryForInstance,
} from '@/utils/appRuntime'
import type { AppInstance } from '@/types'

const router = useRouter()
const auth = useAuthStore()
const target = useTargetStore()

const paletteRef = ref<InstanceType<typeof CommandPalette> | null>(null)
const instances = ref<AppInstance[]>([])
const overview = ref<any>(null)
const query = ref('')
const category = ref<'all' | 'personal' | 'infra'>('all')
const loading = ref(false)

const greeting = computed(() => {
  const hour = new Date().getHours()
  const name = auth.user?.display_name || 'Master'
  if (hour < 6) return `夜深了，${name}`
  if (hour < 12) return `早安，${name}`
  if (hour < 18) return `午安，${name}`
  return `晚安，${name}`
})

const runningCount = computed(() => instances.value.filter((i) => i.status === 'running').length)
const hostname = computed(() => overview.value?.server?.hostname || 'debian')
const cpuPct = computed(() => Math.round(Number(overview.value?.server?.cpu_percent || 0)))
const ramPct = computed(() => Math.round(Number(overview.value?.server?.memory?.percent || 0)))

const enrichedApps = computed(() =>
  instances.value
    .map((inst) => {
      const serverHost = target.servers.find((s) => s.id === inst.server_id)?.host
      const domainUrl = domainUrlForInstance(inst)
      const domainHost = domainHostForInstance(inst)
      const lanUrl = lanUrlForInstance(inst, serverHost)
      const lanLabel = lanAddressLabelForInstance(inst, serverHost)
      const launchUrl = launchUrlForInstance(inst, serverHost)
      return {
        instance: inst,
        logoKey: logoKeyForInstance(inst),
        tagline: appTaglineForInstance(inst),
        category: appCategoryForInstance(inst),
        portLabel: portSummaryForInstance(inst),
        domainUrl,
        domainHost,
        lanUrl,
        lanLabel,
        launchUrl,
        running: inst.status === 'running',
      }
    })
    .sort((a, b) => Number(Boolean(b.launchUrl)) - Number(Boolean(a.launchUrl)) || a.instance.name.localeCompare(b.instance.name)),
)

const filteredApps = computed(() => {
  const q = query.value.trim().toLowerCase()
  return enrichedApps.value.filter((item) => {
    if (category.value !== 'all' && item.category !== category.value) return false
    if (!q) return true
    return [
      item.instance.name,
      item.tagline,
      item.portLabel,
      item.instance.compose_project,
      item.instance.access_url || '',
      item.domainHost || '',
      item.lanLabel || '',
    ]
      .join(' ')
      .toLowerCase()
      .includes(q)
  })
})

const appGroups = computed(() => {
  const personal = filteredApps.value.filter((i) => i.category === 'personal')
  const infra = filteredApps.value.filter((i) => i.category === 'infra')
  const list: Array<{ key: string; title: string; items: typeof filteredApps.value }> = []
  if (personal.length) list.push({ key: 'personal', title: '常用自托管服务', items: personal })
  if (infra.length) list.push({ key: 'infra', title: '网关与系统工具', items: infra })
  return list
})

async function load() {
  loading.value = true
  try {
    if (!target.servers.length || !target.scope) {
      await target.loadServers().catch(() => null)
    }
    const [ov, insts] = await Promise.all([
      target.scope ? stackpilotApi.overview(target.scope, { skipGlobalError: true }).catch(() => null) : Promise.resolve(null),
      stackpilotApi.appInstances({ skipGlobalError: true }).catch(() => []),
    ])
    overview.value = ov
    instances.value = insts
  } finally {
    loading.value = false
  }
}

function handleAppClick(item: (typeof enrichedApps.value)[number]) {
  if (item.launchUrl) {
    window.open(item.launchUrl, '_blank', 'noopener,noreferrer')
    return
  }
  void router.push({ path: '/marketplace/instances', query: { instance: String(item.instance.id) } })
}

function onCardKeydown(event: KeyboardEvent, item: (typeof enrichedApps.value)[number]) {
  if (event.target !== event.currentTarget) return
  if (event.key === ' ' || event.key === 'Spacebar') {
    event.preventDefault()
  }
  handleAppClick(item)
}

onMounted(load)
</script>

<template>
  <div class="portal-page">
    <div class="portal-mesh" aria-hidden="true" />

    <header class="portal-header">
      <RouterLink class="portal-brand" to="/portal">
        <BrandMark :size="32" />
        <div>
          <strong>StackPilot</strong>
          <span>Home Launchpad</span>
        </div>
      </RouterLink>

      <div class="portal-host-capsule">
        <span class="portal-live-dot" aria-hidden="true" />
        <span class="mono">{{ hostname }}</span>
        <span class="portal-cap-sep" aria-hidden="true">·</span>
        <span class="mono">CPU {{ cpuPct }}%</span>
        <span class="portal-cap-sep" aria-hidden="true">·</span>
        <span class="mono">RAM {{ ramPct }}%</span>
        <span class="portal-cap-sep" aria-hidden="true">·</span>
        <span>{{ runningCount }}/{{ instances.length }} 在线</span>
      </div>

      <div class="portal-header-actions">
        <button class="portal-icon-pill" type="button" title="刷新应用状态" :disabled="loading" @click="load">
          <RefreshCw :size="14" :class="{ 'is-spinning': loading }" aria-hidden="true" />
        </button>
        <ThemeToggle />
        <RouterLink class="portal-admin-btn" to="/overview">
          <span>进入运维控制平面</span>
          <ArrowRight :size="14" aria-hidden="true" />
        </RouterLink>
      </div>
    </header>

    <main class="portal-stage">
      <section class="portal-hero">
        <h1>{{ greeting }}</h1>
        <p>{{ instances.length }} 项自托管服务运行平稳 · 点击图标直达 Web 服务</p>

        <div class="portal-spotlight">
          <Search :size="15" class="portal-spot-icon" aria-hidden="true" />
          <input
            v-model="query"
            class="portal-spot-input"
            type="search"
            placeholder="搜索应用名称、域名、用途或端口…"
            autocomplete="off"
          />
          <div class="portal-spot-tabs" role="tablist" aria-label="应用分类">
            <button type="button" :class="{ 'is-on': category === 'all' }" @click="category = 'all'">全部</button>
            <button type="button" :class="{ 'is-on': category === 'personal' }" @click="category = 'personal'">常用服务</button>
            <button type="button" :class="{ 'is-on': category === 'infra' }" @click="category = 'infra'">网关与工具</button>
          </div>
          <button class="portal-kbd-btn" type="button" title="打开全局命令面板" @click="paletteRef?.openPalette()">⌘K</button>
        </div>
      </section>

      <section v-for="group in appGroups" :key="group.key" class="portal-group">
        <div class="portal-group-head">
          <h2>{{ group.title }}</h2>
          <span class="mono">{{ group.items.length }}</span>
        </div>

        <div class="portal-grid">
          <article
            v-for="item in group.items"
            :key="item.instance.id"
            class="portal-card"
            :class="{ 'is-internal': !item.launchUrl, 'has-domain': Boolean(item.domainHost) }"
            role="button"
            tabindex="0"
            @click="handleAppClick(item)"
            @keydown.enter="onCardKeydown($event, item)"
            @keydown.space="onCardKeydown($event, item)"
          >
            <div class="portal-card-top">
              <div class="portal-app-well">
                <BrandLogo :app-key="item.logoKey" :app-name="item.instance.name" size="large" />
              </div>
              <div class="portal-card-meta">
                <span v-if="item.domainHost" class="portal-domain-chip mono" :title="item.domainUrl || item.domainHost">
                  {{ item.domainHost }}
                </span>
                <span v-else class="portal-port mono">{{ item.portLabel }}</span>
                <span v-if="item.launchUrl" class="portal-open-circle" aria-hidden="true">
                  <ArrowUpRight :size="14" :stroke-width="1.9" />
                </span>
                <span v-else class="portal-live-tag">
                  <i :class="{ 'is-down': !item.running }" />
                  {{ item.running ? '运行中' : '已停止' }}
                </span>
              </div>
            </div>
            <div class="portal-card-copy">
              <strong>{{ item.instance.name }}</strong>
              <span>{{ item.tagline }}</span>
            </div>
            <div v-if="item.domainUrl && item.lanUrl" class="portal-card-access">
              <a
                class="portal-lan-link mono"
                :href="item.lanUrl"
                target="_blank"
                rel="noopener noreferrer"
                :title="`内网直连 ${item.lanLabel || item.lanUrl}`"
                @click.stop
              >
                LAN {{ item.lanLabel || item.portLabel }}
                <ArrowUpRight :size="11" aria-hidden="true" />
              </a>
            </div>
          </article>
        </div>
      </section>

      <div v-if="!loading && !filteredApps.length" class="portal-empty">
        未找到与 “{{ query }}” 匹配的应用服务。
      </div>
    </main>

    <CommandPalette ref="paletteRef" />
  </div>
</template>
