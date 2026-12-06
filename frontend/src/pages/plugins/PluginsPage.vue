<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Pause, Play, RefreshCw, ShieldCheck } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'

const rows = ref<any[]>([])
const error = ref('')
const status = ref('')
const loading = ref(false)
const pending = ref<{ row: any; status: 'enabled' | 'disabled' } | null>(null)

const metrics = computed(() => ({
  total: rows.value.length,
  enabled: rows.value.filter((row) => row.status === 'enabled').length,
  aiCallable: rows.value.filter((row) => row.ai_callable).length,
}))

function pluginState(row: any) {
  if (row.status !== 'enabled') return '未启用'
  if (row.ai_callable) return 'AI 可调用'
  return '页面可用'
}

async function load(clearStatus = true) {
  loading.value = true
  error.value = ''
  if (clearStatus) status.value = ''
  try {
    rows.value = await stackpilotApi.plugins()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function confirmStatus() {
  if (!pending.value) return
  error.value = ''
  status.value = ''
  try {
    await stackpilotApi.updatePlugin(pending.value.row.id, pending.value.status)
    status.value = `${pending.value.row.name} 已${pending.value.status === 'enabled' ? '启用' : '停用'}`
    pending.value = null
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="插件" description="管理可扩展能力、权限声明与调用边界。">
      <button class="btn btn-small" type="button" :disabled="loading" @click="load()"><RefreshCw :size="15" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <StateBlock v-if="loading && !rows.length" title="正在读取插件" description="正在加载插件权限、启用状态和调用边界。" />

    <div v-if="rows.length" class="sp-pulse-ribbon">
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">已登记插件</span>
        <strong class="mono">{{ metrics.total }}</strong>
        <span class="sp-pulse-hint">内置与扩展能力</span>
      </div>
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">已启用</span>
        <strong class="mono">{{ metrics.enabled }} <em>/ {{ metrics.total }}</em></strong>
        <span class="sp-pulse-hint is-ok">可被控制台调用</span>
      </div>
      <div class="sp-pulse-item">
        <span class="sp-pulse-k">外部可调用</span>
        <strong class="mono">{{ metrics.aiCallable }}</strong>
        <span class="sp-pulse-hint">受权限声明约束</span>
      </div>
      <RouterLink class="sp-pulse-item" to="/plugins/subscriptions">
        <span class="sp-pulse-k">订阅入口检查</span>
        <strong class="mono">→</strong>
        <span class="sp-pulse-hint">打开入口探测页</span>
      </RouterLink>
    </div>

    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">权限治理</h2>
        <span class="muted">{{ metrics.enabled }} / {{ metrics.total }} 已启用</span>
      </div>
      <div v-if="rows.length" class="object-list">
        <div v-for="row in rows" :key="row.key" class="object-row">
          <div class="object-main">
            <div class="app-icon"><ShieldCheck :size="18" /></div>
            <div class="min-w-0">
              <strong class="object-title">{{ row.name }}</strong>
              <div class="muted mono text-ellipsis">{{ row.key }}</div>
            </div>
          </div>
          <div class="object-meta">
            <span class="meta-label">版本</span>
            <strong class="mono">{{ row.version }}</strong>
          </div>
          <div class="object-meta">
            <span class="meta-label">权限</span>
            <div class="chip-list">
              <span v-for="permission in row.permissions" :key="permission" class="chip mono">{{ permission }}</span>
              <span v-if="!row.permissions.length" class="muted">未声明权限</span>
            </div>
          </div>
          <div class="object-meta">
            <span class="meta-label">状态</span>
            <div class="toolbar">
              <StatusBadge v-if="row.status === 'enabled'" status="enabled" label="已启用" />
              <StatusBadge v-if="row.status === 'enabled'" :status="row.ai_callable ? 'running' : 'info'" :label="pluginState(row)" />
              <StatusBadge v-else status="neutral" label="未启用" />
            </div>
          </div>
          <div class="object-actions">
            <button v-if="row.status !== 'enabled'" class="btn btn-small" type="button" @click="pending = { row, status: 'enabled' }"><Play :size="14" />启用</button>
            <button v-else class="btn btn-small" type="button" @click="pending = { row, status: 'disabled' }"><Pause :size="14" />停用</button>
          </div>
        </div>
      </div>
      <StateBlock v-if="!loading && !rows.length && !error" title="暂无插件" description="已安装插件会在这里显示权限、状态和可调用范围。" />
    </section>
    <ActionConfirmDialog
      :open="Boolean(pending)"
      :title="pending?.status === 'enabled' ? '启用插件' : '停用插件'"
      :message="pending ? `目标插件：${pending.row.name}` : ''"
      :confirm-label="pending?.status === 'enabled' ? '启用' : '停用'"
      :danger="pending?.status === 'disabled'"
      @close="pending = null"
      @confirm="confirmStatus"
    />
  </section>
</template>
