<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Pencil, Plus, RefreshCw, SearchCheck, Trash2, X } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import MetricCard from '@/components/shared/MetricCard.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatBytes, formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { SubscriptionRecord } from '@/types'

const rows = ref<SubscriptionRecord[]>([])
const name = ref('')
const url = ref('')
const error = ref('')
const status = ref('')
const loading = ref(false)
const checkingId = ref<number | null>(null)
const editing = ref<SubscriptionRecord | null>(null)
const deleting = ref<SubscriptionRecord | null>(null)
const expandedId = ref<number | null>(null)

const metrics = computed(() => {
  const available = rows.value.filter((row) => row.status === 'available').length
  const nodes = rows.value.reduce((total, row) => total + Number(row.node_count || 0), 0)
  const checked = rows.value.filter((row) => row.last_checked_at).length
  return { available, nodes, checked }
})

async function load(clearStatus = true) {
  loading.value = true
  error.value = ''
  if (clearStatus) status.value = ''
  try {
    rows.value = await stackpilotApi.subscriptions()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

function startEdit(row: SubscriptionRecord) {
  editing.value = row
  name.value = row.name
  url.value = row.url
  status.value = ''
  error.value = ''
}

function resetForm() {
  editing.value = null
  name.value = ''
  url.value = ''
}

async function save() {
  if (!name.value.trim() || !url.value.trim()) return
  error.value = ''
  status.value = ''
  try {
    if (editing.value) {
      await stackpilotApi.updateSubscription(editing.value.id, { name: name.value.trim(), url: url.value.trim() })
      status.value = `入口 ${name.value.trim()} 已更新`
    } else {
      await stackpilotApi.addSubscription({ name: name.value.trim(), url: url.value.trim() })
      status.value = `入口 ${name.value.trim()} 已添加`
    }
    resetForm()
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

async function check(row: SubscriptionRecord) {
  error.value = ''
  status.value = ''
  checkingId.value = row.id
  try {
    const result = await stackpilotApi.checkSubscription(row.id)
    status.value = `${result.name}：${result.check_result?.summary || '检查完成'}`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    checkingId.value = null
  }
}

async function confirmDelete() {
  if (!deleting.value) return
  error.value = ''
  status.value = ''
  try {
    const deletedName = deleting.value.name
    await stackpilotApi.deleteSubscription(deleting.value.id)
    deleting.value = null
    status.value = `入口 ${deletedName} 已删除`
    await load(false)
  } catch (err) {
    error.value = formatError(err)
  }
}

function originStatus(row: SubscriptionRecord) {
  return row.check_result?.origin?.status || 'unchecked'
}

function originSummary(row: SubscriptionRecord) {
  return row.check_result?.origin?.summary || '未检查'
}

function responseSummary(row: SubscriptionRecord) {
  if (row.check_result?.error) return row.check_result.error
  if (!row.last_checked_at) return '未检查'
  return row.check_result?.summary || `HTTP ${row.check_result?.http_status || '--'}`
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="订阅入口检查" description="检查订阅响应、节点解析和公开入口状态。">
      <button class="btn" type="button" :disabled="loading" @click="load()">
        <RefreshCw :size="17" />
        刷新
      </button>
    </PageHeader>

    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <StateBlock v-if="loading && !rows.length" title="正在读取入口" description="正在加载订阅响应、节点数量和最近检查结果。" />

    <div class="metric-grid metric-grid-compact">
      <MetricCard label="入口" :value="rows.length" note="已登记地址" />
      <MetricCard label="可用" :value="metrics.available" note="最近检查通过" tone="black" />
      <MetricCard label="节点" :value="metrics.nodes" note="解析节点总数" tone="orange" />
      <MetricCard label="已检查" :value="metrics.checked" note="保留最近结果" />
    </div>

    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">{{ editing ? '编辑入口' : '新增入口' }}</h2>
        <button v-if="editing" class="btn" type="button" @click="resetForm">
          <X :size="16" />
          取消编辑
        </button>
      </div>
      <div class="panel-body">
        <div class="form-grid">
          <div class="field">
            <label>名称</label>
            <input v-model="name" class="input" placeholder="例如 JP2 订阅" />
          </div>
          <div class="field">
            <label>入口地址</label>
            <input v-model="url" class="input" placeholder="https://example.com/sub/..." />
          </div>
        </div>
        <button class="btn btn-primary" style="margin-top: 16px" type="button" @click="save">
          <Plus v-if="!editing" :size="17" />
          <Pencil v-else :size="17" />
          {{ editing ? '保存入口' : '添加入口' }}
        </button>
      </div>
    </section>

    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">入口列表</h2>
        <span class="muted">{{ rows.length }} 个入口</span>
      </div>
      <div v-if="rows.length" class="object-list">
        <div v-for="row in rows" :key="row.id" class="object-row" :class="{ 'object-row-warning': row.status !== 'available' }">
          <div class="object-main">
            <StatusBadge :status="row.status" />
            <div class="min-w-0">
              <strong class="object-title">{{ row.name }}</strong>
              <div class="muted mono text-ellipsis">{{ row.url }}</div>
            </div>
          </div>
          <div class="object-meta">
            <span class="meta-label">节点</span>
            <strong>{{ row.node_count }}</strong>
          </div>
          <div class="object-meta">
            <span class="meta-label">入口探测</span>
            <strong>{{ originSummary(row) }}</strong>
          </div>
          <div class="object-meta">
            <span class="meta-label">最近检查</span>
            <strong>{{ formatDate(row.last_checked_at) }}</strong>
          </div>
          <div class="object-actions">
            <button class="btn" type="button" :disabled="checkingId === row.id" @click="check(row)">
              <SearchCheck :size="16" />
              {{ checkingId === row.id ? '检查中' : '检查' }}
            </button>
            <button class="btn" type="button" @click="expandedId = expandedId === row.id ? null : row.id">
              {{ expandedId === row.id ? '收起' : '管理' }}
            </button>
          </div>
          <div v-if="expandedId === row.id" class="object-expanded">
            <div class="detail-grid" style="flex: 1; padding: 0">
              <div>
                <span class="meta-label">响应</span>
                <strong>{{ responseSummary(row) }}</strong>
              </div>
              <div>
                <span class="meta-label">入口状态</span>
                <strong><StatusBadge :status="originStatus(row)" :label="originStatus(row) === 'ok' ? '正常' : '需检查'" /></strong>
              </div>
              <div>
                <span class="meta-label">响应大小</span>
                <strong>{{ row.check_result?.response_bytes ? formatBytes(row.check_result.response_bytes) : '--' }}</strong>
              </div>
              <div>
                <span class="meta-label">内容类型</span>
                <strong>{{ row.check_result?.content_type || '--' }}</strong>
              </div>
            </div>
            <div class="toolbar">
              <button class="btn" type="button" @click="startEdit(row)">
                <Pencil :size="16" />
                编辑
              </button>
              <button class="btn btn-ghost-danger" type="button" @click="deleting = row">
                <Trash2 :size="16" />
                删除
              </button>
            </div>
          </div>
        </div>
      </div>
      <StateBlock v-if="!loading && !rows.length && !error" title="暂无入口" description="添加入口后，可以检查 HTTP 响应、节点解析和公开入口探测结果。" />
    </section>

    <ActionConfirmDialog
      :open="Boolean(deleting)"
      title="删除入口"
      :message="deleting ? `目标入口：${deleting.name}` : ''"
      confirm-label="删除"
      danger
      @close="deleting = null"
      @confirm="confirmDelete"
    />
  </section>
</template>
