<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppInstance, SystemServiceInfo } from '@/types'

type Action = 'takeover' | 'start' | 'stop' | 'restart' | 'remove'
const props = defineProps<{ instance: AppInstance | null }>()
const emit = defineEmits<{ close: []; updated: [message: string] }>()
const info = ref<SystemServiceInfo | null>(null)
const pending = ref<Action | null>(null)
const loading = ref(false)
const busy = ref(false)
const logText = ref<string | null>(null)
const error = ref('')
let requestVersion = 0
const labels: Record<Action, string> = { takeover: '接管服务', start: '启动服务', stop: '停止服务', restart: '重启服务', remove: '取消登记' }
const descriptions: Record<Action, string> = {
  takeover: '接管后可从 StackPilot 启动、停止和重启服务。请确认其他管理平台的控制权。',
  start: '将启动该系统服务。',
  stop: '将停止该系统服务，依赖此服务的应用可能受到影响。',
  restart: '将重启该系统服务，依赖此服务的应用可能中断。',
  remove: '将移除实例登记，系统服务及其文件会保留。',
}
const stateNames: Record<string, string> = { active: '运行中', inactive: '已停止', failed: '失败', activating: '启动中', deactivating: '停止中' }
const startupNames: Record<string, string> = { enabled: '开机启用', disabled: '未启用', static: '静态', masked: '已屏蔽', indirect: '间接启用' }

async function load() {
  const id = props.instance?.id
  const version = ++requestVersion
  info.value = null
  pending.value = null
  logText.value = null
  error.value = ''
  if (!id) return
  loading.value = true
  try {
    const result = await stackpilotApi.systemServiceInfo(id)
    if (version === requestVersion) info.value = result
  } catch (err) {
    if (version === requestVersion) error.value = formatError(err)
  } finally {
    if (version === requestVersion) loading.value = false
  }
}
watch(() => props.instance?.id, load, { immediate: true })

function close() {
  if (busy.value) return
  if (pending.value) pending.value = null
  else emit('close')
}

async function showLogs() {
  if (!props.instance || busy.value) return
  busy.value = true
  error.value = ''
  try { logText.value = (await stackpilotApi.systemServiceLogs(props.instance.id)).logs }
  catch (err) { error.value = formatError(err) }
  finally { busy.value = false }
}

async function execute() {
  if (!props.instance || !pending.value || busy.value) return
  const action = pending.value
  if (action !== 'remove' && !info.value) return
  busy.value = true
  error.value = ''
  try {
    if (action === 'takeover' && info.value) await stackpilotApi.takeOverSystemService(props.instance.id, info.value.revision)
    else if (action === 'remove') await stackpilotApi.unregisterSystemService(props.instance.id)
    else if (info.value && action !== 'takeover') await stackpilotApi.systemServiceAction(props.instance.id, action, info.value.revision)
    emit('updated', `${props.instance.name}：${labels[action]}已完成`)
    emit('close')
  } catch (err) { error.value = formatError(err) }
  finally { busy.value = false }
}
</script>

<template>
  <ActionConfirmDialog
    :open="Boolean(instance)" :title="pending ? labels[pending] : '系统服务'"
    :message="pending ? descriptions[pending] : instance?.name || ''"
    :show-confirm="Boolean(pending)" :confirm-label="pending ? labels[pending] : ''"
    :cancel-label="pending ? '返回' : '关闭'" :busy="busy" :danger="pending === 'stop' || pending === 'remove'"
    @close="close" @confirm="execute"
  >
    <div class="service-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="loading">正在读取系统服务…</div>
      <button v-if="!loading && !info && !pending" class="btn btn-ghost-danger" @click="pending = 'remove'">取消登记</button>
      <template v-if="info && !pending">
        <div>服务：<span class="mono">{{ info.unit }}</span></div>
        <div>状态：{{ stateNames[info.active] || info.active }} · {{ info.sub }}</div>
        <div>启动方式：{{ startupNames[info.unit_file_state] || info.unit_file_state || '未知' }}</div>
        <div>服务文件：<span class="mono">{{ info.fragment_path || '未知' }}</span></div>
        <div v-if="info.dropin_paths">附加配置：<span class="mono">{{ info.dropin_paths }}</span></div>
        <div class="toolbar">
          <button v-if="instance?.config?.management === 'associated'" class="btn btn-primary" @click="pending = 'takeover'">接管服务</button>
          <template v-else>
            <button class="btn btn-primary" @click="pending = 'start'">启动</button>
            <button class="btn" @click="pending = 'stop'">停止</button>
            <button class="btn" @click="pending = 'restart'">重启</button>
          </template>
          <button class="btn" @click="showLogs">查看日志</button>
          <button class="btn" @click="load">刷新</button>
          <button class="btn btn-ghost-danger" @click="pending = 'remove'">取消登记</button>
        </div>
        <pre v-if="logText !== null" class="service-logs">{{ logText || '暂无日志' }}</pre>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.service-content { display: grid; gap: 12px; max-height: 60vh; overflow: auto; overflow-wrap: anywhere; }
.service-logs { max-height: 260px; overflow: auto; white-space: pre-wrap; font-size: 12px; }
</style>
