<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { RefreshCw, Save } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import EmptyState from '@/components/shared/EmptyState.vue'
import YamlCodeEditor from '@/components/docker/YamlCodeEditor.vue'
import { stackpilotApi } from '@/services/stackpilot'
import { formatError } from '@/services/api'
import type { ComposeConfig, ComposeConfigFile } from '@/types'

type DiffLine = {
  type: 'context' | 'add' | 'remove'
  oldLine?: number
  newLine?: number
  text: string
}

const route = useRoute()
const router = useRouter()
const config = ref<ComposeConfig | null>(null)
const configFiles = ref<ComposeConfigFile[]>([])
const updatePlan = ref<any | null>(null)
const content = ref('')
const loadFailed = ref(false)
const notice = ref('')
const error = ref('')
const confirming = ref(false)
const saving = ref(false)

const projectName = computed(() => String(route.params.name))
const selectedPath = computed(() => normalizeQueryValue(route.query.path))
const originalContent = computed(() => config.value?.content || '')
const serviceCount = computed(() => updatePlan.value?.services?.length || 0)
const unchanged = computed(() => Boolean(config.value) && isNoopComposeDiff(originalContent.value, content.value))
const backupNotice = computed(() => '保存前会创建原配置备份，再写入新配置。')
const diffRows = computed(() => buildLineDiff(originalContent.value, content.value))
const visibleDiffRows = computed(() => diffRows.value.slice(0, 220))
const hiddenDiffRows = computed(() => Math.max(0, diffRows.value.length - visibleDiffRows.value.length))
const diffSummary = computed(() => summarizeDiff(originalContent.value, content.value))
const validation = computed(() => validateComposeContent(content.value))
const selectedFile = computed(() => {
  const loadedFile = config.value?.file
  if (loadedFile) return loadedFile
  const currentPath = selectedPath.value
  return configFiles.value.find((file) => [file.host_path, file.container_path, file.path].includes(currentPath)) || configFiles.value[0] || null
})
const configViewState = computed<'loading' | 'editable' | 'readonly' | 'unmounted' | 'unavailable'>(() => {
  if (!selectedFile.value && !config.value && !loadFailed.value) return 'loading'
  if (loadFailed.value && !selectedFile.value && !config.value) return 'unavailable'
  if (config.value?.editable || selectedFile.value?.editable) return 'editable'
  if (config.value || selectedFile.value?.readable) return 'readonly'
  return 'unmounted'
})
const pageDescription = computed(() => {
  if (configViewState.value === 'editable') return '查看配置内容和保存检查'
  if (configViewState.value === 'readonly') return '查看只读 Compose 配置'
  if (configViewState.value === 'unmounted') return '查看 Compose 配置路径'
  if (configViewState.value === 'unavailable') return '等待重新加载配置'
  return '查看 Compose 配置'
})
const readonlyReason = computed(() => selectedFile.value?.readonly_reason || config.value?.file?.readonly_reason || '只读项目不能从此页面保存。')
const canShowSaveAction = computed(() => Boolean(config.value?.editable) && !unchanged.value && validation.value.status === 'passed')
const canSubmitSave = computed(() => canShowSaveAction.value && !saving.value)
const actionStatusLabel = computed(() => {
  if (configViewState.value === 'readonly') return '只读配置'
  if (configViewState.value === 'unmounted') return selectedFile.value?.status_label || '未挂载'
  if (configViewState.value === 'unavailable') return '未加载'
  if (configViewState.value !== 'editable' || !config.value) return '加载中'
  if (saving.value) return '保存中'
  if (unchanged.value) return '配置未变更'
  if (validation.value.status !== 'passed') return '校验未通过'
  return '可保存'
})
const actionStatusKind = computed(() => {
  if (configViewState.value === 'readonly') return 'info'
  if (configViewState.value === 'unmounted') return 'warning'
  if (configViewState.value !== 'editable' || !config.value || saving.value) return 'checking'
  if (validation.value.status !== 'passed') return 'warning'
  if (unchanged.value) return 'info'
  return 'available'
})
const saveBlockedReason = computed(() => {
  if (!config.value) return '需要先加载配置。'
  if (!config.value.editable) return readonlyReason.value
  if (unchanged.value) return '配置未变更。'
  if (validation.value.status !== 'passed') return validation.value.summary
  return ''
})
const saveConfirmMessage = computed(() =>
  `项目：${projectName.value}。路径：${selectedFile.value?.host_path || config.value?.path || '未加载'}。${diffSummary.value.summary}。${validation.value.summary}。${backupNotice.value}`,
)

async function load() {
  loadFailed.value = false
  notice.value = ''
  error.value = ''
  configFiles.value = []
  config.value = null
  updatePlan.value = null
  content.value = ''
  try {
    configFiles.value = await stackpilotApi.composeFiles(projectName.value)
  } catch {
    loadFailed.value = true
    return
  }
  try {
    const configData = await stackpilotApi.composeConfig(projectName.value, selectedPath.value)
    config.value = configData
    content.value = config.value.content
    configFiles.value = configData.files?.length ? configData.files : configFiles.value
  } catch {
    config.value = null
    content.value = ''
    return
  }
  try {
    updatePlan.value = await stackpilotApi.composeUpdatePlan(projectName.value)
  } catch {
    updatePlan.value = null
  }
}

async function submitSave() {
  if (!canSubmitSave.value || !config.value) return
  notice.value = ''
  loadFailed.value = false
  saving.value = true
  try {
    const result = await stackpilotApi.saveComposeConfig(projectName.value, {
      config_path: selectedFile.value?.host_path || config.value.path,
      content: content.value,
      baseline_sha256: config.value.content_sha256,
    })
    confirming.value = false
    await load()
    notice.value = `配置已保存，备份路径：${result.backup_path}`
  } catch (err) {
    error.value = formatError(err)
  } finally {
    saving.value = false
  }
}

async function selectFile(file: ComposeConfigFile) {
  if (!file.host_path || file.host_path === selectedPath.value) return
  await router.replace({ name: 'ComposeConfig', params: { name: projectName.value }, query: { path: file.host_path } })
}

function normalizeQueryValue(value: unknown) {
  if (Array.isArray(value)) return String(value[0] || '')
  return typeof value === 'string' ? value : ''
}

function fileStatus(file: ComposeConfigFile) {
  if (file.editable) return 'available'
  if (file.readable) return 'info'
  if (file.status === 'missing') return 'missing'
  return 'warning'
}

function summarizeDiff(original: string, updated: string) {
  if (isNoopComposeDiff(original, updated)) {
    return { changed: false, added: 0, removed: 0, hunks: 0, summary: '配置未变更' }
  }
  const originalLines = splitLines(original)
  const updatedLines = splitLines(updated)
  const prefix = commonPrefixLength(originalLines, updatedLines)
  const suffix = commonSuffixLength(originalLines, updatedLines, prefix)
  const removed = Math.max(0, originalLines.length - prefix - suffix)
  const added = Math.max(0, updatedLines.length - prefix - suffix)
  return { changed: true, added, removed, hunks: added || removed ? 1 : 0, summary: `新增 ${added} 行，删除 ${removed} 行，变更区块 ${added || removed ? 1 : 0} 个` }
}

function buildLineDiff(original: string, updated: string): DiffLine[] {
  if (isNoopComposeDiff(original, updated)) return []
  const originalLines = splitLines(original)
  const updatedLines = splitLines(updated)
  const prefix = commonPrefixLength(originalLines, updatedLines)
  const suffix = commonSuffixLength(originalLines, updatedLines, prefix)
  const rows: DiffLine[] = []
  const contextBeforeStart = Math.max(0, prefix - 4)
  for (let index = contextBeforeStart; index < prefix; index += 1) {
    rows.push({ type: 'context', oldLine: index + 1, newLine: index + 1, text: originalLines[index] || '' })
  }
  const originalChangeEnd = originalLines.length - suffix
  const updatedChangeEnd = updatedLines.length - suffix
  for (let index = prefix; index < originalChangeEnd; index += 1) {
    rows.push({ type: 'remove', oldLine: index + 1, text: originalLines[index] || '' })
  }
  for (let index = prefix; index < updatedChangeEnd; index += 1) {
    rows.push({ type: 'add', newLine: index + 1, text: updatedLines[index] || '' })
  }
  const contextAfterEnd = Math.min(originalLines.length, originalChangeEnd + 4)
  for (let index = originalChangeEnd; index < contextAfterEnd; index += 1) {
    rows.push({ type: 'context', oldLine: index + 1, newLine: updatedChangeEnd + (index - originalChangeEnd) + 1, text: originalLines[index] || '' })
  }
  return rows
}

function splitLines(value: string) {
  const lines = normalizeNewlines(value).split('\n')
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop()
  return lines
}

function normalizeNewlines(value: string) {
  return value.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
}

function normalizeComposeForNoopDiff(value: string) {
  const lines = normalizeNewlines(value).split('\n').map((line) => line.replace(/[ \t]+$/g, ''))
  while (lines.length && lines[lines.length - 1] === '') lines.pop()
  return lines.join('\n')
}

function isNoopComposeDiff(original: string, updated: string) {
  return normalizeComposeForNoopDiff(original) === normalizeComposeForNoopDiff(updated)
}

function commonPrefixLength(left: string[], right: string[]) {
  const end = Math.min(left.length, right.length)
  let index = 0
  while (index < end && left[index] === right[index]) index += 1
  return index
}

function commonSuffixLength(left: string[], right: string[], prefix: number) {
  let count = 0
  while (left.length - count - 1 >= prefix && right.length - count - 1 >= prefix && left[left.length - count - 1] === right[right.length - count - 1]) {
    count += 1
  }
  return count
}

function validateComposeContent(value: string) {
  const lines = splitLines(value)
  const issues: string[] = []
  const warnings: string[] = []
  if (!value.trim()) issues.push('配置内容不能为空')
  if (lines.some((line) => leadingWhitespace(line).includes('\t'))) issues.push('缩进不能使用 Tab')
  const services = composeServiceNames(lines)
  if (!lines.some((line) => /^\s*services\s*:\s*(?:#.*)?$/.test(line))) issues.push('缺少 services 配置段')
  else if (!services.length) issues.push('services 配置段下未识别到服务')
  if (lines.some((line) => line.trimEnd() !== line)) warnings.push('存在行尾空格')
  return {
    status: issues.length ? 'failed' : 'passed',
    summary: issues.length ? issues.join('；') : '基础结构检查通过',
    issues,
    warnings,
    services,
    service_count: services.length,
  }
}

function leadingWhitespace(line: string) {
  return line.slice(0, line.length - line.trimStart().length)
}

function composeServiceNames(lines: string[]) {
  const services: string[] = []
  let inServices = false
  let servicesIndent = 0
  let serviceIndent: number | null = null
  for (const line of lines) {
    const stripped = line.trim()
    if (!stripped || stripped.startsWith('#')) continue
    const indent = line.length - line.trimStart().length
    if (/^\s*services\s*:\s*(?:#.*)?$/.test(line)) {
      inServices = true
      servicesIndent = indent
      serviceIndent = null
      continue
    }
    if (!inServices) continue
    if (indent <= servicesIndent) break
    if (stripped.startsWith('-')) continue
    const match = stripped.match(/^([A-Za-z0-9_.-]+)\s*:\s*(?:#.*)?$/)
    if (!match) continue
    if (serviceIndent === null) serviceIndent = indent
    if (indent === serviceIndent && match[1]) services.push(match[1])
  }
  return services
}

watch(() => route.query.path, () => {
  void load()
})
onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader :title="`${projectName} 配置`" :description="pageDescription">
      <button class="btn" type="button" @click="load"><RefreshCw :size="17" />刷新</button>
      <button v-if="canShowSaveAction" class="btn btn-primary" type="button" :disabled="!canSubmitSave" @click="confirming = true">
        <Save :size="17" />
        {{ saving ? '保存中' : '保存配置' }}
      </button>
      <StatusBadge v-else :status="actionStatusKind" :label="actionStatusLabel" />
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="notice" class="alert">{{ notice }}</div>
    <EmptyState v-if="loadFailed" title="配置未加载" description="刷新后重试。">
      <button class="btn" type="button" @click="load">刷新</button>
    </EmptyState>

    <section v-if="configFiles.length" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">配置文件</h2>
        <span class="muted">{{ configFiles.length }} 个文件</span>
      </div>
      <div class="panel-body">
        <div class="compose-file-list">
          <button
            v-for="file in configFiles"
            :key="file.host_path"
            class="compose-file-row"
            :class="{ 'compose-file-row-active': selectedFile?.host_path === file.host_path }"
            type="button"
            @click="selectFile(file)"
          >
            <div class="min-w-0">
              <strong class="mono text-ellipsis">{{ file.name }}</strong>
              <span class="mono text-ellipsis">{{ file.host_path }}</span>
              <span v-if="file.container_path" class="muted mono text-ellipsis">{{ file.container_path }}</span>
            </div>
            <StatusBadge :status="fileStatus(file)" :label="file.status_label" />
          </button>
        </div>
        <div v-if="selectedFile && !selectedFile.readable" class="alert alert-warning" style="margin-top: 14px">
          {{ selectedFile.readonly_reason || '当前配置文件暂不能读取。' }}
        </div>
      </div>
    </section>

    <section v-if="updatePlan" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">更新计划</h2>
        <StatusBadge status="warning" :label="updatePlan.editable ? '需发布流程' : '只读项目'" />
      </div>
      <div class="panel-body">
        <div class="alert alert-warning">配置当前为只读。更新需走发布流程；操作前请确认备份、服务影响和回滚窗口。</div>
        <div class="grid-two">
          <div>
            <div class="muted">执行步骤</div>
            <div style="margin-top: 8px">{{ updatePlan.steps.join('、') }}</div>
          </div>
          <div>
            <div class="muted">配置备份</div>
            <div style="margin-top: 8px">{{ updatePlan.backup_required ? '更新前创建备份' : '无需备份' }}</div>
          </div>
        </div>
      </div>
      <table class="table">
        <thead><tr><th>服务</th><th>容器</th><th>镜像</th><th>状态</th></tr></thead>
        <tbody>
          <tr v-for="service in updatePlan.services" :key="service.container">
            <td>{{ service.service || '--' }}</td>
            <td class="mono">{{ service.container }}</td>
            <td class="mono">{{ service.image || '--' }}</td>
            <td><StatusBadge :status="service.status" /></td>
          </tr>
        </tbody>
      </table>
    </section>

    <section v-if="config" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">保存检查</h2>
        <StatusBadge :status="canSubmitSave ? 'available' : 'warning'" :label="canSubmitSave ? '可保存' : saveBlockedReason" />
      </div>
      <div class="panel-body">
        <div class="detail-grid" style="padding: 0">
          <div><span class="meta-label">变更状态</span><strong>{{ unchanged ? '配置未变更' : diffSummary.summary }}</strong></div>
          <div><span class="meta-label">配置校验</span><strong>{{ validation.summary }}</strong></div>
          <div><span class="meta-label">服务数量</span><strong>{{ validation.service_count }} 个</strong></div>
          <div><span class="meta-label">备份</span><strong>{{ backupNotice }}</strong></div>
        </div>
        <div v-if="!config.editable" class="alert alert-warning" style="margin-top: 14px">{{ readonlyReason }}</div>
        <div v-if="validation.warnings.length" class="alert alert-warning" style="margin-top: 14px">{{ validation.warnings.join('；') }}</div>
        <div v-if="validation.issues.length" class="alert alert-danger" style="margin-top: 14px">{{ validation.issues.join('；') }}</div>
      </div>
    </section>

    <section v-if="config && diffRows.length" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">配置差异</h2>
        <span class="muted">{{ diffSummary.summary }}</span>
      </div>
      <div class="diff-preview">
        <div v-for="(line, index) in visibleDiffRows" :key="`${line.type}:${index}:${line.oldLine}:${line.newLine}`" class="diff-line" :class="`diff-line-${line.type}`">
          <span class="diff-sign">{{ line.type === 'add' ? '+' : line.type === 'remove' ? '-' : ' ' }}</span>
          <span class="diff-number">{{ line.oldLine || '' }}</span>
          <span class="diff-number">{{ line.newLine || '' }}</span>
          <code>{{ line.text || ' ' }}</code>
        </div>
        <div v-if="hiddenDiffRows" class="diff-more">还有 {{ hiddenDiffRows }} 行差异未显示，请在配置内容中继续复核。</div>
      </div>
    </section>

    <section v-if="config" class="panel">
      <div class="panel-header">
        <h2 class="panel-title">配置文件</h2>
        <StatusBadge :status="config.editable ? 'available' : 'warning'" :label="config.editable ? '可保存' : selectedFile?.status_label || '只读'" />
      </div>
      <div class="panel-body">
        <div class="field">
          <label>宿主机路径</label>
          <input class="input mono" :value="config.host_path || config.path" readonly />
        </div>
        <div v-if="config.container_path" class="field" style="margin-top: 12px">
          <label>访问路径</label>
          <input class="input mono" :value="config.container_path" readonly />
        </div>
        <div class="field" style="margin-top: 16px">
          <label>内容</label>
          <YamlCodeEditor v-model="content" :readonly="!config.editable" />
        </div>
      </div>
    </section>

    <ActionConfirmDialog
      :open="confirming"
      title="保存 Compose 配置"
      :message="saveConfirmMessage"
      confirm-label="保存配置"
      busy-label="正在保存"
      danger
      :busy="saving"
      :confirm-disabled="!canSubmitSave"
      @close="confirming = false"
      @confirm="submitSave"
    >
      <div class="confirm-fields">
        <div class="confirm-detail-grid">
          <div><span class="meta-label">项目</span><strong class="mono">{{ projectName }}</strong></div>
          <div><span class="meta-label">路径</span><strong class="mono">{{ selectedFile?.host_path || config?.path }}</strong></div>
          <div><span class="meta-label">差异</span><strong>{{ diffSummary.summary }}</strong></div>
          <div><span class="meta-label">校验</span><strong>{{ validation.summary }}</strong></div>
        </div>
        <div class="field">
          <span>差异预览</span>
          <div class="diff-preview diff-preview-compact">
            <div v-for="(line, index) in visibleDiffRows.slice(0, 80)" :key="`confirm:${line.type}:${index}:${line.oldLine}:${line.newLine}`" class="diff-line" :class="`diff-line-${line.type}`">
              <span class="diff-sign">{{ line.type === 'add' ? '+' : line.type === 'remove' ? '-' : ' ' }}</span>
              <span class="diff-number">{{ line.oldLine || '' }}</span>
              <span class="diff-number">{{ line.newLine || '' }}</span>
              <code>{{ line.text || ' ' }}</code>
            </div>
          </div>
        </div>
      </div>
    </ActionConfirmDialog>
  </section>
</template>
