<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Pause, Play, RefreshCw, ShieldCheck } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import MetricCard from '@/components/shared/MetricCard.vue'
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
    <PageHeader title="插件" description="管理可扩展能力和 AI 可调用权限。">
      <button class="btn" :disabled="loading" @click="load()"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <StateBlock v-if="loading && !rows.length" title="正在读取插件" description="正在加载插件权限、启用状态和 AI 调用边界。" />
    <div class="metric-grid metric-grid-compact">
      <MetricCard label="插件" :value="metrics.total" note="已登记能力" />
      <MetricCard label="已启用" :value="metrics.enabled" note="可被页面使用" tone="black" />
      <MetricCard label="AI 可调用" :value="metrics.aiCallable" note="受权限声明约束" tone="orange" />
      <MetricCard label="入口检查" value="插件" note="订阅和公开入口探测" />
    </div>
    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">权限治理</h2>
        <span class="muted">{{ metrics.enabled }} / {{ metrics.total }} 已启用</span>
      </div>
      <div v-if="rows.length" class="object-list">
        <div v-for="row in rows" :key="row.key" class="object-row">
          <div class="object-main">
            <div class="app-icon"><ShieldCheck :size="20" /></div>
            <div class="min-w-0">
              <strong class="object-title">{{ row.name }}</strong>
              <div class="muted mono text-ellipsis">{{ row.key }}</div>
            </div>
          </div>
          <div class="object-meta">
            <span class="meta-label">版本</span>
            <strong>{{ row.version }}</strong>
          </div>
          <div class="object-meta">
            <span class="meta-label">权限</span>
            <div class="chip-list">
              <span v-for="permission in row.permissions" :key="permission" class="chip">{{ permission }}</span>
              <span v-if="!row.permissions.length" class="muted">未声明权限</span>
            </div>
          </div>
          <div class="object-meta">
            <span class="meta-label">状态</span>
            <div class="toolbar">
              <StatusBadge :status="row.status" />
              <StatusBadge :status="row.ai_callable ? 'available' : 'disabled'" :label="pluginState(row)" />
            </div>
          </div>
          <div class="object-actions">
            <button v-if="row.status !== 'enabled'" class="btn" @click="pending = { row, status: 'enabled' }"><Play :size="16" />启用</button>
            <button v-else class="btn" @click="pending = { row, status: 'disabled' }"><Pause :size="16" />停用</button>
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
