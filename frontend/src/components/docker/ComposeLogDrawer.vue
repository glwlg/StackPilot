<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Copy, Download, RefreshCw, Search } from 'lucide-vue-next'
import DetailDrawer from '@/components/shared/DetailDrawer.vue'
import EmptyState from '@/components/shared/EmptyState.vue'
import ErrorState from '@/components/shared/ErrorState.vue'
import LoadingState from '@/components/shared/LoadingState.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { ComposeLogContainer, ComposeProjectLogs, DockerContainer, TargetScope } from '@/types'

interface ComposeProjectForLogs {
  name: string
  services: string[]
  container_count: number
  running_count: number
  containers?: DockerContainer[]
}

const props = defineProps<{
  open: boolean
  project: ComposeProjectForLogs | null
  targetScope?: TargetScope | null
  initialService?: string
  initialContainer?: string
}>()

const emit = defineEmits<{
  close: []
}>()

const data = ref<ComposeProjectLogs | null>(null)
const error = ref('')
const status = ref('')
const loading = ref(false)
const tail = ref(500)
const keyword = ref('')
const serviceFilter = ref('')
const containerFilter = ref('')
const since = ref('')
const until = ref('')
const wrapLogs = ref(true)
const viewer = ref<HTMLElement | null>(null)

const projectContainers = computed<ComposeLogContainer[]>(() =>
  (props.project?.containers || []).map((container) => ({
    id: container.id,
    short_id: container.short_id,
    name: container.name,
    service: container.compose_service,
    status: container.status,
    health: container.health,
  })),
)

const serviceOptions = computed(() => {
  const services = data.value?.services?.length ? data.value.services : props.project?.services || []
  return [...new Set(services)].sort((a, b) => a.localeCompare(b))
})

const containerOptions = computed(() => {
  const containers = data.value?.containers?.length ? data.value.containers : projectContainers.value
  return containers
    .filter((container) => !serviceFilter.value || container.service === serviceFilter.value)
    .sort((a, b) => String(a.service || '').localeCompare(String(b.service || '')) || a.name.localeCompare(b.name))
})

const logLines = computed(() => (data.value?.logs || '').split(/\r?\n/).filter((line) => line.length > 0))
const selectedScopeLabel = computed(() => {
  if (containerFilter.value) {
    const container = containerOptions.value.find((item) => item.id === containerFilter.value || item.short_id === containerFilter.value || item.name === containerFilter.value)
    return container ? `容器：${container.name}` : '容器日志'
  }
  if (serviceFilter.value) return `服务：${serviceFilter.value}`
  return '全部服务'
})
const partialErrorCount = computed(() => data.value?.partial_errors?.length || 0)
const sourceCount = computed(() => data.value?.sources?.length ?? containerOptions.value.length)

function resetFilters() {
  serviceFilter.value = props.initialService || ''
  containerFilter.value = props.initialContainer || ''
  keyword.value = ''
  since.value = ''
  until.value = ''
  tail.value = 500
  error.value = ''
  status.value = ''
}

async function loadLogs(showStatus = false) {
  if (!props.project) return
  loading.value = true
  error.value = ''
  if (showStatus) status.value = ''
  try {
    data.value = await stackpilotApi.composeProjectLogs(props.project.name, {
      tail: tail.value,
      q: keyword.value,
      service: serviceFilter.value,
      container: containerFilter.value,
      since: since.value,
      until: until.value,
    }, props.targetScope)
    if (partialErrorCount.value) {
      status.value = `${partialErrorCount.value} 个容器日志未读取`
    } else if (showStatus) {
      status.value = '日志已刷新'
    } else {
      status.value = ''
    }
    await nextTick()
    viewer.value?.scrollTo({ top: viewer.value.scrollHeight })
  } catch (err) {
    data.value = null
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

function onServiceChange() {
  containerFilter.value = ''
  void loadLogs(true)
}

function onContainerChange() {
  serviceFilter.value = ''
  void loadLogs(true)
}

async function copyLogs() {
  if (!data.value?.logs) return
  try {
    await navigator.clipboard.writeText(data.value.logs)
    status.value = '日志已复制'
  } catch (err) {
    error.value = formatError(err)
  }
}

function downloadLogs() {
  if (!data.value?.logs || !props.project) return
  const scope = containerFilter.value || serviceFilter.value || 'all'
  const blob = new Blob([data.value.logs], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${props.project.name}-${scope}.log`
  link.click()
  URL.revokeObjectURL(url)
  status.value = '日志已下载'
}

function logLineClass(line: string) {
  if (/error|failed|fatal|exception|traceback/i.test(line)) return 'log-line log-line-error'
  if (/warn|warning|timeout|retry/i.test(line)) return 'log-line log-line-warn'
  return 'log-line'
}

function escapeRegex(value: string) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function highlightParts(line: string) {
  const needle = keyword.value.trim()
  if (!needle) return [{ text: line, hit: false }]
  const matcher = new RegExp(`(${escapeRegex(needle)})`, 'ig')
  return line
    .split(matcher)
    .filter((part) => part.length > 0)
    .map((part) => ({ text: part, hit: part.toLowerCase() === needle.toLowerCase() }))
}

function close() {
  emit('close')
}

watch(
  () => [props.open, props.project?.name, props.initialService, props.initialContainer] as const,
  ([open]) => {
    if (!open) return
    resetFilters()
    data.value = null
    void loadLogs()
  },
  { immediate: true },
)
</script>

<template>
  <DetailDrawer
    :open="open"
    size="wide"
    :title="project ? `${project.name} 日志` : 'Compose 日志'"
    :description="project ? `默认读取 ${project.container_count} 个容器的项目日志` : ''"
    @close="close"
  >
    <template #meta>
      <StatusBadge :status="partialErrorCount ? 'warning' : loading ? 'checking' : 'running'" :label="partialErrorCount ? '部分失败' : loading ? '读取中' : selectedScopeLabel" />
      <span class="chip">{{ sourceCount }} 个来源</span>
      <span class="chip">尾行 {{ tail }}</span>
      <span v-if="status" class="chip">{{ status }}</span>
    </template>

    <div class="compose-log-toolbar">
      <div class="field">
        <label>服务</label>
        <select v-model="serviceFilter" class="select" @change="onServiceChange">
          <option value="">全部服务</option>
          <option v-for="service in serviceOptions" :key="service" :value="service">{{ service }}</option>
        </select>
      </div>
      <div class="field">
        <label>容器</label>
        <select v-model="containerFilter" class="select" @change="onContainerChange">
          <option value="">全部容器</option>
          <option v-for="container in containerOptions" :key="container.id" :value="container.id">
            {{ container.service ? `${container.service} / ${container.name}` : container.name }}
          </option>
        </select>
      </div>
      <div class="field">
        <label>尾行</label>
        <input v-model.number="tail" class="input" type="number" min="50" max="2000" @change="loadLogs(true)" />
      </div>
      <div class="field compose-log-keyword">
        <label>关键词</label>
        <div class="toolbar input-with-icon">
          <Search :size="16" class="muted" />
          <input v-model="keyword" class="input" placeholder="错误、服务或请求 ID" @keyup.enter="loadLogs(true)" />
        </div>
      </div>
      <div class="field">
        <label>开始时间</label>
        <input v-model="since" class="input" type="datetime-local" @change="loadLogs(true)" />
      </div>
      <div class="field">
        <label>结束时间</label>
        <input v-model="until" class="input" type="datetime-local" @change="loadLogs(true)" />
      </div>
    </div>

    <div v-if="error" class="drawer-section">
      <ErrorState title="项目日志读取失败" :message="error">
        <button class="btn" type="button" @click="loadLogs(true)">重试</button>
      </ErrorState>
    </div>

    <div v-if="data?.partial_errors?.length" class="alert alert-warning compose-log-partial">
      <strong>部分容器日志未读取</strong>
      <span v-for="item in data.partial_errors.slice(0, 3)" :key="`${item.container_id}:${item.message}`">
        {{ item.service || item.container_name }}：{{ item.message }}
      </span>
      <span v-if="data.partial_errors.length > 3">还有 {{ data.partial_errors.length - 3 }} 个容器</span>
    </div>

    <section class="drawer-section compose-log-stream-section">
      <div class="compose-log-stream-head">
        <h3 class="drawer-section-title">日志流</h3>
        <div class="toolbar">
          <span class="muted">{{ logLines.length }} 行</span>
          <button class="btn" type="button" @click="wrapLogs = !wrapLogs">{{ wrapLogs ? '关闭换行' : '开启换行' }}</button>
          <button class="btn" type="button" :disabled="!data?.logs" @click="copyLogs"><Copy :size="16" />复制</button>
          <button class="btn" type="button" :disabled="!data?.logs" @click="downloadLogs"><Download :size="16" />下载</button>
          <button class="btn" type="button" :disabled="loading" @click="loadLogs(true)"><RefreshCw :size="16" />刷新</button>
        </div>
      </div>
      <LoadingState v-if="loading && !data" title="正在读取项目日志" description="正在拉取 Compose 项目内的容器日志。" stage="Compose logs" />
      <div v-else-if="logLines.length" ref="viewer" class="log-viewer compose-log-viewer" :class="{ 'log-nowrap': !wrapLogs }">
        <div v-for="(line, index) in logLines" :key="`${index}:${line.slice(0, 20)}`" :class="logLineClass(line)">
          <span class="log-line-number">{{ index + 1 }}</span>
          <span class="log-line-text">
            <template v-for="(part, partIndex) in highlightParts(line)" :key="`${index}:${partIndex}`">
              <mark v-if="part.hit" class="log-highlight">{{ part.text }}</mark>
              <template v-else>{{ part.text }}</template>
            </template>
          </span>
        </div>
      </div>
      <EmptyState v-else-if="!error" title="当前范围暂无日志" description="可以调整服务、容器、时间范围、关键词或尾行数量后刷新。" />
    </section>

    <template #footer>
      <button class="btn" type="button" @click="close">关闭</button>
      <button class="btn btn-primary" type="button" :disabled="loading" @click="loadLogs(true)"><RefreshCw :size="16" />刷新日志</button>
    </template>
  </DetailDrawer>
</template>
