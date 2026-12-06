<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppInstance, ComposeEnvironmentChange, ComposeEnvironmentFile, ManagedComposePreview } from '@/types'

type VariableRow = { key: string; value: string; existing: boolean; action: 'keep' | 'edit' | 'remove' }
const props = defineProps<{ instance: AppInstance | null }>()
const emit = defineEmits<{ close: []; updated: [] }>()
const current = ref<ManagedComposePreview | null>(null)
const file = ref<ComposeEnvironmentFile | null>(null)
const path = ref('')
const rows = ref<VariableRow[]>([])
const plan = ref<Array<{ key: string; action: string }> | null>(null)
const prepared = ref<ComposeEnvironmentChange | null>(null)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
let requestVersion = 0
const hasChanges = computed(() => rows.value.some((row) => !row.existing || row.action !== 'keep'))

async function loadFile(id: number, selected: string, version: number) {
  file.value = null
  rows.value = []
  if (!selected) return
  const result = await stackpilotApi.composeEnvironmentFile(id, selected)
  if (version !== requestVersion) return
  file.value = result
  rows.value = result.variables.map(({ key }) => ({ key, value: '', existing: true, action: 'keep' }))
}

watch(() => props.instance?.id, async (id) => {
  const version = ++requestVersion
  current.value = null
  file.value = null
  path.value = ''
  rows.value = []
  plan.value = null
  prepared.value = null
  error.value = ''
  if (!id) return
  loading.value = true
  try {
    const result = await stackpilotApi.managedComposePreview(id)
    if (version !== requestVersion) return
    current.value = result
    path.value = result.context.env_files[0] || ''
    await loadFile(id, path.value, version)
  } catch (err) {
    if (version === requestVersion) error.value = formatError(err)
  } finally {
    if (version === requestVersion) loading.value = false
  }
}, { immediate: true })

async function changeFile() {
  if (!props.instance) return
  const version = ++requestVersion
  loading.value = true
  error.value = ''
  try { await loadFile(props.instance.id, path.value, version) }
  catch (err) { if (version === requestVersion) error.value = formatError(err) }
  finally { if (version === requestVersion) loading.value = false }
}

function close() {
  if (busy.value) return
  if (plan.value) { plan.value = null; prepared.value = null }
  else emit('close')
}

function payload(): ComposeEnvironmentChange {
  if (!current.value || !file.value) throw new Error('请先读取环境文件')
  const updates: Record<string, string> = {}
  const removals: string[] = []
  const names = new Set<string>()
  for (const row of rows.value) {
    const key = row.key.trim()
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) throw new Error('请填写有效的环境变量名称')
    if (names.has(key)) throw new Error(`环境变量 ${key} 重复`)
    names.add(key)
    if (row.action === 'remove') removals.push(key)
    else if (!row.existing || row.action === 'edit') updates[key] = row.value
  }
  return {
    path: file.value.path, revision: file.value.revision, base_revision: current.value.revision,
    runtime_revision: current.value.runtime_revision, variable_updates: updates, variable_remove: removals,
  }
}

async function submit() {
  if (!props.instance || busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (!plan.value) {
      const request = payload()
      const result = await stackpilotApi.previewComposeEnvironment(props.instance.id, request)
      plan.value = result.changes
      prepared.value = request
    } else if (prepared.value) {
      await stackpilotApi.saveComposeEnvironment(props.instance.id, prepared.value)
      emit('updated')
    }
  } catch (err) { error.value = formatError(err) }
  finally { busy.value = false }
}
</script>

<template>
  <ActionConfirmDialog
    :open="Boolean(instance)" :title="plan ? '确认环境变量变更' : '编辑环境变量'"
    :message="instance ? `项目：${instance.compose_project}` : ''"
    :confirm-label="plan ? '保存环境文件' : '预览变更'" :cancel-label="plan ? '返回' : '取消'"
    :busy="busy" :confirm-disabled="loading || !file?.editable || current?.drift || !hasChanges || (Boolean(plan) && !plan?.length)"
    @close="close" @confirm="submit"
  >
    <div class="environment-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="loading">正在读取环境文件…</div>
      <template v-else-if="current && !plan">
        <div v-if="current.drift" class="alert alert-warning">当前配置已变化，请先在项目管理中确认。</div>
        <label class="field">环境文件
          <select v-model="path" class="select mono" @change="changeFile">
            <option v-for="item in current.context.env_files" :key="item" :value="item">{{ item }}</option>
          </select>
        </label>
        <div v-if="file && !file.editable" class="alert alert-warning">环境文件不可写，或未开放宿主机写入。</div>
        <div class="environment-heading"><strong>变量</strong><button class="btn" type="button" :disabled="!file?.editable" @click="rows.push({ key: '', value: '', existing: false, action: 'edit' })">添加变量</button></div>
        <div v-for="(row, index) in rows" :key="index" class="environment-row">
          <input v-model="row.key" class="input mono" :readonly="row.existing" placeholder="变量名称" aria-label="变量名称" />
          <input v-model="row.value" class="input mono" type="password" :disabled="row.action !== 'edit'" :placeholder="row.existing ? '已设置' : '变量值'" autocomplete="off" aria-label="变量值" />
          <select v-if="row.existing" v-model="row.action" class="select" aria-label="变量操作">
            <option value="keep">保留</option><option value="edit">修改</option><option value="remove">删除</option>
          </select>
          <button v-else class="btn" type="button" @click="rows.splice(index, 1)">移除</button>
        </div>
        <div class="alert alert-warning">保存会影响使用此环境文件的项目。保存后需在项目管理中确认并应用配置。</div>
      </template>
      <template v-else-if="plan">
        <div>环境文件：<span class="mono">{{ path }}</span></div>
        <table class="table"><thead><tr><th>变量</th><th>操作</th></tr></thead><tbody>
          <tr v-for="item in plan" :key="item.key"><td class="mono">{{ item.key }}</td><td>{{ item.action }}</td></tr>
        </tbody></table>
        <div class="alert alert-warning">保存环境文件后，运行中的服务不会立即重建。</div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.environment-content { display: grid; gap: 12px; max-height: 60vh; overflow: auto; overflow-wrap: anywhere; }
.environment-heading { display: flex; justify-content: space-between; align-items: center; }
.environment-row { display: grid; grid-template-columns: minmax(120px, 1fr) minmax(120px, 1.2fr) auto; gap: 8px; }
@media (max-width: 600px) { .environment-row { grid-template-columns: minmax(0, 1fr) auto; } .environment-row input:first-child { grid-column: 1 / -1; } }
</style>
