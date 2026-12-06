<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import AppAdvancedConfig from '@/components/marketplace/AppAdvancedConfig.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppConfiguration, AppConfigurationChanges, AppConfigurationPreview, AppInstance } from '@/types'

type EnvironmentRow = {
  key: string
  value: string
  original: string | null
  sensitive: boolean
  existing: boolean
  remove: boolean
}

const props = defineProps<{ instance: AppInstance | null }>()
const emit = defineEmits<{ close: []; updated: [] }>()

const config = ref<AppConfiguration | null>(null)
const plan = ref<AppConfigurationPreview | null>(null)
const prepared = ref<AppConfigurationChanges | null>(null)
const name = ref('')
const hostPort = ref<number | null>(null)
const hostPid = ref(false)
const networkMode = ref('')
const bridgePort = ref<number | null>(null)
const environment = ref<EnvironmentRow[]>([])
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const advancedEditor = ref<InstanceType<typeof AppAdvancedConfig> | null>(null)
let requestVersion = 0

async function load() {
  const instance = props.instance
  const version = ++requestVersion
  config.value = null
  plan.value = null
  prepared.value = null
  error.value = ''
  if (!instance) return
  loading.value = true
  try {
    const data = await stackpilotApi.appConfiguration(instance.id)
    if (version !== requestVersion) return
    config.value = data
    name.value = data.name
    hostPort.value = data.host_port
    hostPid.value = data.host_pid
    networkMode.value = data.network_mode
    bridgePort.value = data.bridge_port
    environment.value = data.environment.map((item) => ({
      key: item.key,
      value: item.value ?? '',
      original: item.value,
      sensitive: item.sensitive,
      existing: true,
      remove: false,
    }))
  } catch (err) {
    if (version === requestVersion) error.value = formatError(err)
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

function close() {
  if (busy.value) return
  if (plan.value) {
    plan.value = null
    prepared.value = null
  } else {
    emit('close')
  }
}

function addVariable() {
  environment.value.push({ key: '', value: '', original: null, sensitive: true, existing: false, remove: false })
}

function removeVariable(index: number) {
  const row = environment.value[index]
  if (!row) return
  if (row.existing) row.remove = !row.remove
  else environment.value.splice(index, 1)
}

function changeNetworkMode(event: Event) {
  const next = (event.target as HTMLSelectElement).value
  if (next === 'host') {
    bridgePort.value = hostPort.value
    hostPort.value = config.value?.service_port ?? null
  } else {
    hostPort.value = bridgePort.value
  }
  networkMode.value = next
}

function payload(): AppConfigurationChanges {
  if (!config.value) throw new Error('请先读取实例配置')
  const updates: Record<string, string> = {}
  const removals: string[] = []
  const names = new Set<string>()
  for (const row of environment.value) {
    const key = row.key.trim()
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) throw new Error('请填写有效的环境变量名称')
    if (names.has(key)) throw new Error(`环境变量 ${key} 重复`)
    names.add(key)
    if (row.remove) removals.push(key)
    else if (!row.existing || (row.sensitive ? row.value !== '' : row.value !== row.original)) updates[key] = row.value
  }
  return {
    revision: config.value.revision,
    name: name.value.trim(),
    host_port: hostPort.value === null ? null : Number(hostPort.value),
    host_pid: hostPid.value,
    network_mode: networkMode.value === 'host' || networkMode.value === 'bridge' ? networkMode.value : null,
    environment_updates: updates,
    environment_remove: removals,
    advanced: advancedEditor.value?.changes() ?? null,
  }
}

async function submit() {
  const instance = props.instance
  if (!instance || busy.value) return
  error.value = ''
  busy.value = true
  try {
    if (!plan.value) {
      const changes = payload()
      plan.value = await stackpilotApi.previewAppConfiguration(instance.id, changes)
      prepared.value = changes
    } else if (prepared.value) {
      await stackpilotApi.applyAppConfiguration(instance.id, prepared.value)
      emit('updated')
    }
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busy.value = false
  }
}

watch(() => props.instance?.id, load, { immediate: true })
</script>

<template>
  <ActionConfirmDialog
    :open="Boolean(instance)"
    :title="plan ? '确认配置变更' : '实例配置'"
    :message="instance ? `${instance.name} · ${instance.container_name || ''}` : ''"
    :confirm-label="plan ? '确认应用' : '预览变更'"
    :cancel-label="plan ? '返回配置' : '取消'"
    :busy="busy"
    :confirm-disabled="loading || !config || (Boolean(plan) && !plan?.changes.length)"
    @close="close"
    @confirm="submit"
  >
    <div class="app-config-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="loading">正在读取实例配置…</div>
      <template v-else-if="config">
      <div v-show="!plan" class="app-config-form">
        <div class="form-grid">
          <div class="field">
            <label>实例名称</label>
            <input v-model="name" class="input" maxlength="160" />
          </div>
          <div class="field">
            <label>访问端口</label>
            <input v-model.number="hostPort" class="input" type="number" min="1024" max="65535" :disabled="config.host_port === null || networkMode === 'host'" />
          </div>
        </div>
        <div class="field">
          <label>网络模式</label>
          <select class="select" :value="networkMode" :disabled="!config.network_editable" @change="changeNetworkMode">
            <option v-if="networkMode !== 'bridge' && networkMode !== 'host'" :value="networkMode">{{ networkMode }}</option>
            <option value="bridge">桥接网络</option>
            <option value="host">宿主网络</option>
          </select>
          <div v-if="!config.network_editable" class="muted">当前网络配置不支持在此切换。</div>
          <div v-if="networkMode === 'host'" class="alert alert-warning">
            应用使用宿主机网络，所有监听端口直接暴露在宿主机；访问端口由应用决定。
          </div>
        </div>
        <div class="field">
          <label>镜像</label>
          <input class="input mono" :value="config.image" readonly />
        </div>
        <div class="field">
          <div class="app-config-heading"><label>环境变量</label><button class="btn" type="button" @click="addVariable">添加变量</button></div>
          <div v-for="(row, index) in environment" :key="`${row.key}-${index}`" class="app-config-env">
            <input v-model="row.key" class="input mono" aria-label="变量名称" placeholder="变量名称" :readonly="row.existing" :disabled="row.remove" />
            <input
              v-model="row.value"
              class="input mono"
              :type="row.sensitive ? 'password' : 'text'"
              :placeholder="row.sensitive ? '已设置，留空保持不变' : '变量值'"
              :disabled="row.remove"
              autocomplete="off"
              aria-label="变量值"
            />
            <button class="btn" type="button" @click="removeVariable(index)">{{ row.remove ? '保留' : '删除' }}</button>
          </div>
        </div>
        <AppAdvancedConfig ref="advancedEditor" v-model:host-pid="hostPid" :config="config" :network-mode="networkMode" />
      </div>
      <template v-if="plan">
        <div v-if="!plan.changes.length" class="alert">没有需要应用的变更。</div>
        <table v-else class="table">
          <thead><tr><th>项目</th><th>当前</th><th>变更后</th></tr></thead>
          <tbody><tr v-for="item in plan.changes" :key="item.label"><td>{{ item.label }}</td><td>{{ item.before }}</td><td>{{ item.after }}</td></tr></tbody>
        </table>
        <div v-if="plan.recreate" class="alert alert-warning">
          应用更改需要重建容器{{ plan.running ? '，服务可能中断' : '' }}；现有数据卷会保留。
        </div>
      </template>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.app-config-content { display: grid; gap: 14px; max-height: 60vh; overflow: auto; padding: 4px 2px; }
.app-config-form { display: grid; gap: 14px; }
.app-config-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.app-config-env { display: grid; grid-template-columns: minmax(100px, 1fr) minmax(120px, 1.2fr) auto; gap: 8px; margin-top: 8px; }
@media (max-width: 600px) { .app-config-env { grid-template-columns: minmax(0, 1fr) auto; } .app-config-env input:first-child { grid-column: 1 / -1; } }
</style>
