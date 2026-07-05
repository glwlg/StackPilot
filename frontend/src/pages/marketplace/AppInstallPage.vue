<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { CircleSlash, Play, RefreshCw } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import OperationProgress from '@/components/shared/OperationProgress.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { riskText } from '@/components/shared/Formatters'
import { stackpilotApi } from '@/services/stackpilot'
import { formatError } from '@/services/api'
import type { AppInstallRecommendation, AppTemplate, OperationRecord } from '@/types'

const route = useRoute()
const app = ref<AppTemplate | null>(null)
const recommendation = ref<AppInstallRecommendation | null>(null)
const installResult = ref<{ instance_id: number; url: string; operation: OperationRecord } | null>(null)
const name = ref('')
const hostPort = ref(32101)
const dataPath = ref('')
const dataVolumeName = ref('')
const error = ref('')
const submitting = ref(false)

const isInstallable = computed(() => app.value?.install_enabled === true)
const pendingInstallSteps = computed(() => {
  if (!submitting.value) return []
  return [
    { label: '检查端口、依赖和应用登记', detail: recommendation.value?.checks.summary || '已提交安装配置', status: 'done' },
    { label: '清理未登记旧容器', detail: '如发现未完成安装会自动处理', status: 'checking' },
    { label: '拉取镜像并启动容器', detail: app.value?.image || '', status: 'checking' },
    { label: '检查 HTTP 访问状态', detail: `:${hostPort.value}`, status: 'pending' },
  ]
})
const pendingInstallLabel = computed(() => (submitting.value ? '正在拉取镜像、启动容器并检查访问入口' : ''))

async function load() {
  error.value = ''
  try {
    app.value = await stackpilotApi.appTemplate(String(route.params.key))
    name.value = app.value.name
    hostPort.value = app.value.default_port
    dataPath.value = app.value.volumes[0] || ''
    dataVolumeName.value = ''
    recommendation.value = null
    if (app.value.install_enabled !== true) {
      return
    }
    recommendation.value = await stackpilotApi.appRecommendation(String(route.params.key))
    hostPort.value = recommendation.value.recommended_port
    dataPath.value = recommendation.value.primary_data_path
    dataVolumeName.value = recommendation.value.volume_name
  } catch (err) {
    error.value = formatError(err)
  }
}

async function install() {
  if (!app.value || !isInstallable.value) return
  error.value = ''
  installResult.value = null
  submitting.value = true
  try {
    installResult.value = await stackpilotApi.installApp({
      app_key: app.value.key,
      name: name.value,
      host_port: hostPort.value,
      data_path: dataPath.value,
      data_volume_name: dataVolumeName.value,
    })
  } catch (err) {
    error.value = formatError(err)
  } finally {
    submitting.value = false
  }
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader
      :title="app ? (isInstallable ? `安装 ${app.name}` : app.name) : '安装应用'"
      :description="isInstallable ? '确认端口、持久化数据卷和部署计划后开始安装。' : '该应用暂未开放安装。'"
    >
      <button class="btn" @click="load"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="installResult" class="alert">
      <strong>安装已完成</strong>
      <span>实例 ID：{{ installResult.instance_id }}，访问入口：{{ installResult.url }}</span>
      <RouterLink class="btn" to="/marketplace/instances">查看实例</RouterLink>
      <a class="btn" :href="installResult.url" target="_blank" rel="noreferrer">打开应用</a>
    </div>

    <div v-if="app" class="grid-two">
      <section v-if="!isInstallable" class="panel" style="grid-column: 1 / -1">
        <div class="panel-header">
          <h2 class="panel-title">应用信息</h2>
          <StatusBadge status="unchecked" label="未开放" />
        </div>
        <div class="panel-body">
          <StateBlock title="暂未开放安装" description="可以先查看模板信息，开放后再安装。" :icon="CircleSlash" tone="warning">
            <RouterLink class="btn" to="/marketplace">返回应用市场</RouterLink>
          </StateBlock>
          <table class="table" style="margin-top: 18px">
            <tbody>
              <tr><th>镜像</th><td class="mono">{{ app.image }}</td></tr>
              <tr><th>版本</th><td>{{ app.version }}</td></tr>
              <tr><th>分类</th><td>{{ app.category }}</td></tr>
              <tr><th>端口</th><td>{{ app.default_port }} / {{ app.container_port }}</td></tr>
              <tr><th>数据目录</th><td>{{ app.volumes.length ? app.volumes.join('、') : '无' }}</td></tr>
            </tbody>
          </table>
          <p style="margin-top: 18px">{{ app.description }}</p>
          <div class="chip-list" style="margin-top: 14px">
            <span v-for="capability in app.capabilities" :key="capability" class="chip">{{ capability }}</span>
          </div>
        </div>
      </section>

      <section v-else class="panel">
        <div class="panel-header">
          <h2 class="panel-title">配置</h2>
          <StatusBadge :status="app.risk_level" :label="`${riskText(app.risk_level)}风险`" />
        </div>
        <div class="panel-body">
          <div class="form-grid">
            <div class="field">
              <label>实例名称</label>
              <input v-model="name" class="input" />
            </div>
            <div class="field">
              <label>访问端口</label>
              <input v-model.number="hostPort" class="input" type="number" min="1024" max="65535" />
            </div>
          </div>
          <div class="field" style="margin-top: 16px">
            <label>镜像</label>
            <input class="input mono" :value="app.image" readonly />
          </div>
          <div class="form-grid" style="margin-top: 16px">
            <div class="field">
              <label>数据目录</label>
              <select v-model="dataPath" class="select">
                <option v-for="path in recommendation?.data_paths || app.volumes" :key="path" :value="path">{{ path }}</option>
              </select>
            </div>
            <div class="field">
              <label>数据卷</label>
              <input v-model="dataVolumeName" class="input mono" />
            </div>
          </div>
          <div v-if="recommendation" class="inline-checklist" style="margin-top: 18px">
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
          <div class="alert alert-warning" style="margin-top: 18px">
            将创建独立网络、独立数据卷和独立容器。访问入口：{{ hostPort }}/{{ app.container_port }}。
          </div>
          <button class="btn btn-primary" style="margin-top: 18px" :disabled="submitting" @click="install">
            <span v-if="submitting" class="btn-spinner" aria-hidden="true"></span>
            <Play v-else :size="17" />
            {{ submitting ? '安装中' : '开始安装' }}
          </button>
          <OperationProgress
            v-if="submitting"
            label="安装进行中"
            :total="4"
            :done="1"
            :current-label="pendingInstallLabel"
            indeterminate
          />
          <div v-if="pendingInstallSteps.length" class="inline-checklist" style="margin-top: 18px">
            <div class="inline-checklist-header">
              <strong>安装进度</strong>
              <StatusBadge status="checking" label="处理中" />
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
          <div v-if="installResult?.operation?.steps?.length" class="inline-checklist" style="margin-top: 18px">
            <div class="inline-checklist-header">
              <strong>安装结果</strong>
              <StatusBadge :status="installResult.operation.status" />
            </div>
            <table class="table">
              <tbody>
                <tr v-for="step in installResult.operation.steps" :key="step.label">
                  <td>{{ step.label }}</td>
                  <td>{{ step.detail || '--' }}</td>
                  <td><StatusBadge :status="step.status" /></td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section v-if="isInstallable" class="panel">
        <div class="panel-header"><h2 class="panel-title">安装计划</h2></div>
        <table class="table">
          <tbody>
            <tr><th>1</th><td>检查端口和应用登记</td></tr>
            <tr><th>2</th><td>创建 StackPilot 管理的网络和数据卷</td></tr>
            <tr><th>3</th><td>拉取镜像并启动容器</td></tr>
            <tr><th>4</th><td>检查 HTTP 访问状态</td></tr>
          </tbody>
        </table>
      </section>
    </div>
  </section>
</template>
