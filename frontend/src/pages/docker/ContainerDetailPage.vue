<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Pause, Play, RefreshCw, RotateCw, SquareTerminal, Trash2 } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { containerBadgeStatus, containerDeleteNeedsForce, containerStatusLabel } from '@/components/docker/containerStatus'
import { formatBytes } from '@/components/shared/Formatters'
import { stackpilotApi } from '@/services/stackpilot'
import { notifySuccess } from '@/services/notifications'
import { formatError } from '@/services/api'
import { useTargetStore } from '@/stores/target'
import type { DockerContainer } from '@/types'

const route = useRoute()
const router = useRouter()
const target = useTargetStore()
const detail = ref<DockerContainer | null>(null)
const logs = ref('')
const error = ref('')
const detailLoading = ref(true)
const logsLoading = ref(true)
const pending = ref<'start' | 'stop' | 'restart' | 'delete' | null>(null)
const actionBusy = ref(false)
const logsSection = ref<HTMLElement | null>(null)

async function load() {
  error.value = ''
  detailLoading.value = true
  logsLoading.value = true
  logs.value = ''
  try {
    const id = String(route.params.id)
    await Promise.all([
      stackpilotApi
        .container(id, target.scope)
        .then((container) => {
          detail.value = container
        })
        .finally(() => {
          detailLoading.value = false
        }),
      stackpilotApi
        .containerLogs(id, 400, target.scope)
        .then((logPayload) => {
          logs.value = logPayload.logs
        })
        .finally(() => {
          logsLoading.value = false
        }),
    ])
    await scrollToLogsIfRequested()
  } catch (err) {
    error.value = formatError(err)
    detailLoading.value = false
    logsLoading.value = false
  }
}

async function confirmAction() {
  if (!detail.value || !pending.value) return
  actionBusy.value = true
  error.value = ''
  try {
    const name = detail.value.name
    if (pending.value === 'delete') {
      await stackpilotApi.removeContainer(detail.value.id, containerDeleteNeedsForce(detail.value), target.scope)
      pending.value = null
      notifySuccess(`删除已执行：${name}`)
      await router.push('/docker/containers')
      return
    }
    const action = pending.value
    detail.value = await stackpilotApi.containerAction(detail.value.id, action, target.scope)
    pending.value = null
    notifySuccess(`${actionName(action)}已执行：${name}`)
    await load()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    actionBusy.value = false
  }
}

function portsText(container: DockerContainer) {
  const ports = container.ports.map((port) => (port.host_port ? `${port.host_port}:${port.container}` : port.container))
  return ports.join('、') || '--'
}

function impactText(container: DockerContainer) {
  return [
    container.compose_project ? `Compose：${container.compose_project}` : '独立容器',
    container.compose_service ? `服务：${container.compose_service}` : '',
    container.ports.some((port) => port.host_port) ? `端口：${portsText(container)}` : '无公开端口',
  ]
    .filter(Boolean)
    .join('；')
}

function actionName(action: typeof pending.value) {
  if (action === 'start') return '启动'
  if (action === 'stop') return '停止'
  if (action === 'restart') return '重启'
  if (action === 'delete') return '删除'
  return '操作'
}

function confirmTitle() {
  return `${actionName(pending.value)}容器`
}

function confirmLabel() {
  return actionName(pending.value)
}

function confirmMessage() {
  if (!detail.value) return ''
  if (pending.value !== 'delete') {
    return `将${actionName(pending.value)}容器：${detail.value.name}；${impactText(detail.value)}。运行状态可能短暂中断。`
  }
  const forceText = containerDeleteNeedsForce(detail.value) ? '容器仍在运行、暂停或重启中，将强制删除，相关服务可能中断。' : ''
  const composeText = detail.value.compose_project ? '重新启动 Compose 项目时可能重新创建该容器。' : ''
  return `将删除容器：${detail.value.name}；${impactText(detail.value)}。容器的可写层会被删除，挂载的数据卷和宿主机目录会保留。${forceText}${composeText}`
}

function busyLabel() {
  return `正在${actionName(pending.value)}`
}

async function scrollToLogsIfRequested() {
  if (route.hash !== '#logs') return
  await nextTick()
  logsSection.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

onMounted(load)
watch(() => target.scopeQuery, load)
watch(() => route.hash, () => {
  void scrollToLogsIfRequested()
})
</script>

<template>
  <section class="page">
    <PageHeader :title="detail?.name || '容器详情'" description="查看容器资源、挂载、端口和最近日志。">
      <button class="btn" type="button" @click="load">
        <RefreshCw :size="17" />
        刷新
      </button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="detailLoading" class="alert">正在加载容器详情。</div>

    <div v-if="detail" class="metric-grid">
      <section class="metric-card">
        <div><div class="metric-label">状态</div><div class="metric-value"><StatusBadge :status="containerBadgeStatus(detail)" :label="containerStatusLabel(detail)" /></div></div>
      </section>
      <section class="metric-card">
        <div><div class="metric-label">CPU</div><div class="metric-value">{{ detail.stats.cpu_percent ?? '--' }}%</div></div>
      </section>
      <section class="metric-card">
        <div><div class="metric-label">内存</div><div class="metric-value">{{ detail.stats.memory_percent ?? '--' }}%</div><div class="metric-note">{{ formatBytes(detail.stats.memory_usage) }}</div></div>
      </section>
      <section class="metric-card">
        <div><div class="metric-label">Compose</div><div class="metric-value metric-value-sm">{{ detail.compose_project || '--' }}</div></div>
      </section>
    </div>

    <section v-if="detail" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">操作</h2>
        <div class="toolbar">
          <button v-if="detail.status !== 'running'" class="btn" type="button" :disabled="actionBusy" @click="pending = 'start'"><Play :size="16" />启动</button>
          <button v-if="detail.status === 'running'" class="btn" type="button" :disabled="actionBusy" @click="pending = 'stop'"><Pause :size="16" />停止</button>
          <button class="btn" type="button" :disabled="actionBusy" @click="pending = 'restart'"><RotateCw :size="16" />重启</button>
          <RouterLink class="btn" :to="`/docker/containers/${detail.id}/terminal`"><SquareTerminal :size="16" />终端</RouterLink>
          <button class="btn btn-danger" type="button" :disabled="actionBusy" @click="pending = 'delete'"><Trash2 :size="16" />删除</button>
        </div>
      </div>
      <table class="table">
        <tbody>
          <tr><th>镜像</th><td class="mono">{{ detail.image }}</td></tr>
          <tr><th>端口</th><td>{{ portsText(detail) }}</td></tr>
          <tr><th>服务</th><td>{{ detail.compose_service || '--' }}</td></tr>
        </tbody>
      </table>
    </section>

    <section id="logs" ref="logsSection" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">最近日志</h2>
      </div>
      <div class="panel-body">
        <pre class="code-block" :class="{ 'code-block-muted': logsLoading }">{{ logsLoading ? '正在加载日志。' : logs || '暂无日志' }}</pre>
      </div>
    </section>

    <ActionConfirmDialog
      :open="Boolean(pending)"
      :title="confirmTitle()"
      :message="confirmMessage()"
      :confirm-label="confirmLabel()"
      :busy-label="busyLabel()"
      :danger="pending !== 'start'"
      :busy="actionBusy"
      :confirm-disabled="actionBusy"
      @close="pending = null"
      @confirm="confirmAction"
    />
  </section>
</template>
