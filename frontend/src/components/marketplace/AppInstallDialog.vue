<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { CircleCheck, CircleSlash, ExternalLink, Play, X } from 'lucide-vue-next'
import BrandLogo from '@/components/marketplace/BrandLogo.vue'
import OperationProgress from '@/components/shared/OperationProgress.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { stackpilotApi } from '@/services/stackpilot'
import { formatError } from '@/services/api'
import { useTargetStore } from '@/stores/target'
import type { AppInstallRecommendation, AppTemplate, OperationRecord, OperationStep } from '@/types'

const props = defineProps<{
  open: boolean
  app: AppTemplate | null
}>()

const emit = defineEmits<{
  close: []
  installed: [operation: OperationRecord]
  operationUpdated: [operation: OperationRecord]
}>()

const target = useTargetStore()
const recommendation = ref<AppInstallRecommendation | null>(null)
const installResult = ref<{ instance_id?: number; url?: string; operation: OperationRecord } | null>(null)
const activeOperation = ref<OperationRecord | null>(null)
const name = ref('')
const hostPort = ref(32101)
const dataPath = ref('')
const dataVolumeName = ref('')
const environment = ref<Record<string, string>>({})
const error = ref('')
const loadingRecommendation = ref(false)
const submitting = ref(false)
let loadSeq = 0
let operationPollTimer: number | undefined

const isInstallable = computed(() => props.app?.install_enabled === true)
const dataPathOptions = computed(() => recommendation.value?.data_paths?.length ? recommendation.value.data_paths : props.app?.volumes || [])
const installOperation = computed(() => activeOperation.value || installResult.value?.operation || null)
const isInstallRunning = computed(() => submitting.value || installOperation.value?.status === 'queued' || installOperation.value?.status === 'running')
const installSucceeded = computed(() => installOperation.value?.status === 'success')
const installFailed = computed(() => installOperation.value?.status === 'failed')
const installUrl = computed(() => {
  const resultUrl = installOperation.value?.result?.url
  return installResult.value?.url || (typeof resultUrl === 'string' ? resultUrl : '')
})
const installDisabled = computed(
  () => isInstallRunning.value || installSucceeded.value || loadingRecommendation.value || !target.scope || !isInstallable.value || !recommendation.value || !name.value.trim() || !hostPort.value
    || props.app?.environment_fields?.some((field) => field.required && !environment.value[field.key]?.trim()),
)
const pendingInstallSteps = computed<OperationStep[]>(() => {
  const operation = installOperation.value
  if (operation?.steps?.length) return operation.steps
  if (!isInstallRunning.value) return []
  return [
    { label: '检查端口和应用登记', detail: recommendation.value?.checks.summary || '已提交安装配置', status: 'done' },
    { label: '准备网络和数据卷', detail: dataVolumeName.value || dataPath.value || '使用模板配置', status: 'checking' },
    { label: '拉取镜像并启动容器', detail: props.app?.image || '', status: 'checking' },
    { label: '检查访问入口', detail: `:${hostPort.value}`, status: 'pending' },
  ]
})
const pendingInstallLabel = computed(() => {
  const latest = [...pendingInstallSteps.value].reverse().find((step) => step.status === 'checking' || step.status === 'running' || step.status === 'pending')
  if (installSucceeded.value) return '安装完成'
  if (installFailed.value) return '安装失败'
  return latest?.label || '后台安装中'
})
const progressDone = computed(() => pendingInstallSteps.value.filter((step) => ['done', 'success'].includes(step.status)).length)
const progressTotal = computed(() => Math.max(4, pendingInstallSteps.value.length))
const resultTitle = computed(() => {
  if (installSucceeded.value) return '安装结果'
  if (installFailed.value) return '安装失败'
  return '安装进度'
})
const resultStatusLabel = computed(() => {
  if (installSucceeded.value) return '成功'
  if (installFailed.value) return '失败'
  return '处理中'
})

function shortPortText(app: AppTemplate) {
  if (!app.default_port) return '--'
  if (app.default_port === app.container_port) return String(app.default_port)
  return `${app.default_port}:${app.container_port}`
}

function closeDialog() {
  emit('close')
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    closeDialog()
  }
}

async function resetDialog() {
  const current = ++loadSeq
  const app = props.app
  if (!props.open || !app) return

  error.value = ''
  installResult.value = null
  activeOperation.value = null
  recommendation.value = null
  submitting.value = false
  clearOperationPoll()
  name.value = app.name
  hostPort.value = app.default_port
  dataPath.value = app.volumes[0] || ''
  dataVolumeName.value = ''
  environment.value = Object.fromEntries((app.environment_fields || []).map((field) => [field.key, '']))

  if (app.install_enabled !== true) return

  loadingRecommendation.value = true
  try {
    if (!target.scope) {
      error.value = '请选择目标服务器。'
      return
    }
    const next = await stackpilotApi.appRecommendation(app.key, target.scope)
    if (current !== loadSeq || !props.open) return
    recommendation.value = next
    hostPort.value = next.recommended_port
    dataPath.value = next.primary_data_path
    dataVolumeName.value = next.volume_name
  } catch (err) {
    if (current === loadSeq) error.value = formatError(err)
  } finally {
    if (current === loadSeq) loadingRecommendation.value = false
  }
}

function isTerminalOperation(operation: OperationRecord) {
  return ['success', 'failed', 'cancelled', 'canceled'].includes(operation.status)
}

function operationFailureText(operation: OperationRecord) {
  const resultError = operation.result?.error
  if (typeof resultError === 'string' && resultError.trim()) return resultError
  const failed = [...(operation.steps || [])].reverse().find((step) => step.status === 'failed')
  return failed?.detail || failed?.label || '安装失败'
}

function operationUrl(operation: OperationRecord) {
  const resultUrl = operation.result?.url
  return typeof resultUrl === 'string' ? resultUrl : ''
}

function clearOperationPoll() {
  if (operationPollTimer) {
    window.clearInterval(operationPollTimer)
    operationPollTimer = undefined
  }
}

async function refreshOperation(operationId: number) {
  const operation = await stackpilotApi.appOperation(operationId)
  activeOperation.value = operation
  installResult.value = { ...(installResult.value || {}), operation, url: operationUrl(operation) || installResult.value?.url }
  emit('operationUpdated', operation)
  if (!isTerminalOperation(operation)) return
  clearOperationPoll()
  if (operation.status === 'success') {
    error.value = ''
    emit('installed', operation)
    return
  }
  error.value = operationFailureText(operation)
}

function startOperationPoll(operationId: number) {
  clearOperationPoll()
  operationPollTimer = window.setInterval(() => {
    refreshOperation(operationId).catch((err) => {
      error.value = formatError(err)
      clearOperationPoll()
    })
  }, 1600)
}

async function install() {
  const app = props.app
  if (!app || installDisabled.value) return

  error.value = ''
  installResult.value = null
  activeOperation.value = null
  submitting.value = true
  try {
    if (!target.scope) {
      error.value = '请选择目标服务器。'
      return
    }
    installResult.value = await stackpilotApi.installApp({
      target_scope: target.scope,
      app_key: app.key,
      name: name.value,
      host_port: hostPort.value,
      data_path: dataPath.value,
      data_volume_name: dataVolumeName.value,
      environment: environment.value,
    })
    activeOperation.value = installResult.value.operation
    emit('operationUpdated', installResult.value.operation)
    startOperationPoll(installResult.value.operation.id)
    await refreshOperation(installResult.value.operation.id)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    submitting.value = false
  }
}

watch([() => props.open, () => props.app?.key, () => target.scopeQuery], resetDialog, { immediate: true })
onUnmounted(clearOperationPoll)
</script>

<template>
  <div v-if="open" class="modal-mask app-install-mask" @click.self="closeDialog" @keydown="handleKeydown">
    <section class="modal app-install-modal" role="dialog" aria-modal="true" :aria-label="app ? `安装 ${app.name}` : '安装应用'" tabindex="-1">
      <header class="app-install-modal-head">
        <div v-if="app" class="app-install-titleline">
          <BrandLogo :app-key="app.key" :app-name="app.name" size="large" />
          <div>
            <span>安装应用</span>
            <h2>{{ app.name }}</h2>
            <p>{{ app.category }} · 端口 {{ shortPortText(app) }}</p>
          </div>
        </div>
        <button class="modal-close-button" type="button" aria-label="关闭" @click="closeDialog">
          <X :size="19" />
        </button>
      </header>

      <div v-if="error" class="alert alert-danger">{{ error }}</div>

      <StateBlock v-if="!app" title="未选择应用" description="请选择要安装的应用。" />

      <StateBlock v-else-if="!isInstallable" title="当前不可安装" description="该模板当前不能直接安装。" :icon="CircleSlash" tone="warning" />

      <template v-else>
        <div v-if="installSucceeded" class="alert app-install-success">
          <CircleCheck :size="18" />
          <div>
            <strong>安装已完成</strong>
            <span>访问入口：{{ installUrl }}</span>
          </div>
        </div>

        <div class="app-install-modal-grid">
          <section class="app-install-card">
            <div class="app-install-card-head">
              <h3>配置</h3>
              <StatusBadge v-if="loadingRecommendation" status="checking" label="检查中" />
              <StatusBadge v-else-if="recommendation" :status="recommendation.checks.status" :label="recommendation.checks.summary" />
            </div>

            <div class="form-grid">
              <div class="field">
                <label>实例名称</label>
            <input v-model="name" class="input" :disabled="isInstallRunning || installSucceeded" />
              </div>
              <div class="field">
                <label>访问端口</label>
            <input v-model.number="hostPort" class="input" type="number" min="1024" max="65535" :disabled="isInstallRunning || installSucceeded" />
              </div>
            </div>

            <div v-if="app.environment_fields?.length" class="form-grid">
              <div v-for="field in app.environment_fields" :key="field.key" class="field">
                <label>{{ field.label }}</label>
                <input
                  v-model="environment[field.key]"
                  class="input mono"
                  :type="field.type || 'text'"
                  :required="field.required"
                  :autocomplete="field.type === 'password' ? 'new-password' : 'off'"
                  :disabled="isInstallRunning || installSucceeded"
                />
              </div>
            </div>

            <div class="field">
              <label>镜像</label>
              <input class="input mono" :value="app.image" readonly />
            </div>

            <div class="form-grid">
              <div class="field">
                <label>数据目录</label>
            <select v-model="dataPath" class="select" :disabled="isInstallRunning || installSucceeded">
                  <option v-for="path in dataPathOptions" :key="path" :value="path">{{ path }}</option>
                </select>
              </div>
              <div class="field">
                <label>数据卷</label>
            <input v-model="dataVolumeName" class="input mono" :disabled="isInstallRunning || installSucceeded" />
              </div>
            </div>

            <div v-if="recommendation" class="inline-checklist app-install-checks">
              <div class="inline-checklist-header">
                <strong>安装检查</strong>
                <StatusBadge :status="recommendation.checks.status" :label="recommendation.checks.summary" />
              </div>
              <table class="table">
                <tbody>
                  <tr v-for="check in recommendation.checks.checks" :key="check.name">
                    <td>{{ check.name }}</td>
                    <td>{{ check.detail }}</td>
                    <td><StatusBadge :status="check.status" /></td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <aside class="app-install-card app-install-plan-card">
            <div class="app-install-card-head">
              <h3>安装计划</h3>
              <span>{{ app.version }}</span>
            </div>
            <ol class="app-install-plan">
              <li>检查端口和应用登记</li>
              <li>创建应用网络和数据卷</li>
              <li>拉取镜像并启动容器</li>
              <li>检查 HTTP 访问状态</li>
            </ol>
            <div class="app-install-summary">
              <span>访问端口</span>
              <strong>{{ hostPort }}/{{ app.container_port }}</strong>
            </div>
            <div class="app-install-capabilities">
              <span v-for="capability in app.capabilities.slice(0, 5)" :key="capability">{{ capability }}</span>
            </div>
          </aside>
        </div>

        <OperationProgress
          v-if="isInstallRunning"
          label="安装进行中"
          :total="progressTotal"
          :done="progressDone"
          :current-label="pendingInstallLabel"
          indeterminate
        />

        <div v-if="pendingInstallSteps.length" class="inline-checklist app-install-progress-table">
          <div class="inline-checklist-header">
            <strong>{{ resultTitle }}</strong>
            <StatusBadge :status="installOperation?.status || 'checking'" :label="resultStatusLabel" />
          </div>
          <table class="table">
            <tbody>
              <tr v-for="step in pendingInstallSteps" :key="step.label">
                <td>{{ step.label }}</td>
                <td>{{ step.detail || '--' }}</td>
                <td><StatusBadge :status="step.status" /></td>
              </tr>
            </tbody>
          </table>
        </div>

      </template>

      <footer class="modal-actions app-install-actions">
        <button class="btn" type="button" @click="closeDialog">{{ isInstallRunning ? '后台安装' : installSucceeded ? '关闭' : '取消' }}</button>
        <RouterLink v-if="installSucceeded" class="btn" to="/marketplace/instances">查看实例</RouterLink>
        <a v-if="installSucceeded && installUrl" class="btn btn-primary" :href="installUrl" target="_blank" rel="noreferrer"><ExternalLink :size="16" />打开应用</a>
        <button v-else-if="isInstallRunning" class="btn btn-primary" type="button" disabled>
          <span class="btn-spinner" aria-hidden="true"></span>
          后台安装中
        </button>
        <button v-else-if="isInstallable" class="btn btn-primary" type="button" :disabled="installDisabled" @click="install">
          <span v-if="submitting" class="btn-spinner" aria-hidden="true"></span>
          <Play v-else :size="17" />
          {{ submitting ? '安装中' : '开始安装' }}
        </button>
      </footer>
    </section>
  </div>
</template>
