<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Download, Layers, Plus, RefreshCw, Trash2 } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import MetricCard from '@/components/shared/MetricCard.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { riskText } from '@/components/shared/Formatters'
import { stackpilotApi } from '@/services/stackpilot'
import { formatError } from '@/services/api'
import type { AppInstance, AppTemplate } from '@/types'

const apps = ref<AppTemplate[]>([])
const instances = ref<AppInstance[]>([])
const error = ref('')
const query = ref('')
const category = ref('all')
const loading = ref(false)
const deleting = ref<AppTemplate | null>(null)

function isInstallable(app: AppTemplate) {
  return app.install_enabled === true
}

const filteredApps = computed(() => {
  const needle = query.value.trim().toLowerCase()
  return apps.value.filter((app) => {
    const matchesCategory = category.value === 'all' || app.category === category.value
    const matchesQuery =
      !needle || [app.name, app.key, app.category, app.description, app.image, app.version, ...app.capabilities].some((item) => item.toLowerCase().includes(needle))
    return matchesCategory && matchesQuery
  })
})

const categories = computed(() => Array.from(new Set(apps.value.map((app) => app.category))).sort())

const metrics = computed(() => ({
  total: apps.value.length,
  installable: apps.value.filter(isInstallable).length,
  installed: apps.value.filter((app) => installed(app)).length,
  custom: apps.value.filter((app) => app.custom).length,
}))

const recommendedApps = computed(() => filteredApps.value.filter(isInstallable).slice(0, 3))

const installedTemplates = computed(() => apps.value.filter((app) => installed(app)))

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [templates, appInstances] = await Promise.all([stackpilotApi.appTemplates(), stackpilotApi.appInstances()])
    apps.value = templates
    instances.value = appInstances
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

function installed(app: AppTemplate) {
  return instances.value.some((instance) => instance.app_key === app.key)
}

function installedInstance(app: AppTemplate) {
  return instances.value.find((instance) => instance.app_key === app.key)
}

function instanceUrl(app: AppTemplate) {
  return installedInstance(app)?.url || ''
}

function portText(app: AppTemplate) {
  if (!app.default_port && !app.container_port) return '端口按模板配置'
  if (app.default_port === app.container_port) return `端口 ${app.default_port}`
  return `端口 ${app.default_port}:${app.container_port}`
}

async function deleteTemplate() {
  if (!deleting.value) return
  error.value = ''
  try {
    await stackpilotApi.deleteAppTemplate(deleting.value.key)
    deleting.value = null
    await load()
  } catch (err) {
    error.value = formatError(err)
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="应用市场" description="安装和管理常见自托管应用。">
      <input v-model="query" class="input" style="width: 240px" placeholder="搜索应用" />
      <select v-model="category" class="select" style="width: 150px">
        <option value="all">全部分类</option>
        <option v-for="item in categories" :key="item" :value="item">{{ item }}</option>
      </select>
      <RouterLink class="btn" to="/marketplace/templates/new"><Plus :size="17" />自定义模板</RouterLink>
      <button class="btn" :disabled="loading" @click="load"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <StateBlock v-if="loading && !apps.length" title="正在读取应用市场" description="正在加载模板、安装状态和实例登记。" />
    <div v-if="apps.length" class="metric-grid metric-grid-compact">
      <MetricCard label="应用" :value="metrics.total" note="模板数量" />
      <MetricCard label="可安装" :value="metrics.installable" note="当前开放" tone="black" />
      <MetricCard label="已安装" :value="metrics.installed" note="实例登记" tone="orange" />
      <MetricCard label="自定义" :value="metrics.custom" note="本地模板" />
    </div>
    <section v-if="recommendedApps.length" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">推荐应用</h2>
        <RouterLink class="btn" to="/marketplace/instances">应用实例</RouterLink>
      </div>
      <div class="catalog-grid catalog-grid-featured">
        <article v-for="app in recommendedApps" :key="app.key" class="app-card">
          <div class="app-card-head">
            <div class="app-icon">{{ app.name.slice(0, 1) }}</div>
            <div class="stack-xs min-w-0">
              <h3 class="text-ellipsis">{{ app.name }}</h3>
              <span class="muted">{{ app.category }} · {{ app.version }}</span>
            </div>
            <StatusBadge :status="installed(app) ? 'running' : 'available'" :label="installed(app) ? '已安装' : '可安装'" />
          </div>
          <p class="line-clamp">{{ app.description }}</p>
          <div class="app-card-foot">
            <span class="chip mono">{{ portText(app) }}</span>
            <StatusBadge :status="app.risk_level" :label="`${riskText(app.risk_level)}风险`" />
            <a v-if="instanceUrl(app)" class="btn" :href="instanceUrl(app)" target="_blank" rel="noreferrer">打开</a>
            <RouterLink v-if="installed(app)" class="btn" to="/marketplace/instances">实例详情</RouterLink>
            <RouterLink v-else class="btn btn-primary" :to="`/marketplace/install/${app.key}`">
              <Download :size="17" />
              安装
            </RouterLink>
          </div>
        </article>
      </div>
    </section>
    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">应用清单</h2>
        <span class="muted">{{ filteredApps.length }} / {{ apps.length }}</span>
      </div>
      <div v-if="filteredApps.length" class="catalog-grid">
        <article v-for="app in filteredApps" :key="app.key" class="app-card">
          <div class="app-card-head">
            <div class="app-icon">{{ app.name.slice(0, 1) }}</div>
            <div class="stack-xs min-w-0">
              <h3 class="text-ellipsis">{{ app.name }}</h3>
              <span class="muted">{{ app.category }} · {{ app.version }}</span>
            </div>
            <StatusBadge :status="installed(app) ? 'running' : isInstallable(app) ? 'available' : 'unchecked'" :label="installed(app) ? '已安装' : isInstallable(app) ? '可安装' : '未开放'" />
          </div>
          <p>{{ app.description }}</p>
          <div class="chip-list">
            <span class="chip mono">{{ portText(app) }}</span>
            <span v-for="capability in app.capabilities" :key="`${app.key}:${capability}`" class="chip">{{ capability }}</span>
          </div>
          <div class="app-card-foot">
            <StatusBadge :status="app.risk_level" :label="`${riskText(app.risk_level)}风险`" />
            <a v-if="instanceUrl(app)" class="btn" :href="instanceUrl(app)" target="_blank" rel="noreferrer">打开</a>
            <RouterLink v-if="installed(app)" class="btn" to="/marketplace/instances">实例详情</RouterLink>
            <RouterLink v-else-if="isInstallable(app)" class="btn btn-primary" :to="`/marketplace/install/${app.key}`">
              <Download :size="17" />
              安装
            </RouterLink>
            <button v-if="app.custom" class="btn btn-ghost-danger" type="button" @click="deleting = app"><Trash2 :size="16" />删除模板</button>
          </div>
        </article>
      </div>
      <StateBlock v-if="!loading && !apps.length && !error" title="暂无应用模板" description="当前没有可安装模板。可以创建自定义模板。" :icon="Layers">
        <RouterLink class="btn" to="/marketplace/templates/new">自定义模板</RouterLink>
      </StateBlock>
      <StateBlock v-else-if="apps.length && !filteredApps.length" title="没有匹配的应用" description="调整搜索关键词或分类后再试。" />
    </section>
    <section v-if="installedTemplates.length" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">已安装应用</h2>
        <RouterLink class="btn" to="/marketplace/instances">查看实例</RouterLink>
      </div>
      <div class="panel-body">
        <div class="chip-list">
          <RouterLink v-for="app in installedTemplates" :key="app.key" class="chip" to="/marketplace/instances">{{ app.name }}</RouterLink>
        </div>
      </div>
    </section>
    <ActionConfirmDialog
      :open="Boolean(deleting)"
      title="删除模板"
      :message="deleting ? `模板：${deleting.name}` : ''"
      confirm-label="删除"
      danger
      @close="deleting = null"
      @confirm="deleteTemplate"
    />
  </section>
</template>
