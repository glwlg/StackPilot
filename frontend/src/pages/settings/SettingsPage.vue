<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Copy, RefreshCw } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatBytes } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'

const data = ref<any>(null)
const error = ref('')
const status = ref('')
const loading = ref(false)

const pathHealth = computed(() => {
  const paths = data.value?.paths || []
  const missing = paths.filter((item: any) => !item.exists).length
  const readonly = paths.filter((item: any) => item.exists && !item.writable).length
  return { missing, readonly, total: paths.length }
})

const diagnosticText = computed(() => {
  if (!data.value) return ''
  return [
    `environment=${data.value.environment}`,
    `public_origin=${data.value.public_origin}`,
    `sqlite_path=${data.value.sqlite_path}`,
    `data_dir=${data.value.data_dir}`,
    `managed_apps_dir=${data.value.managed_apps_dir}`,
    `server_files_root=${data.value.server_files_root}`,
    `backup_dir=${data.value.backup_dir}`,
  ].join('\n')
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await stackpilotApi.settings()
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}

async function copy(value: string) {
  await navigator.clipboard.writeText(value)
  status.value = '路径已复制'
}

async function copyDiagnostics() {
  await navigator.clipboard.writeText(diagnosticText.value)
  status.value = '诊断信息已复制'
}

onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="设置" description="查看当前运行配置、数据目录和持久化路径。">
      <button class="btn" :disabled="loading" @click="load"><RefreshCw :size="17" />刷新</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <StateBlock v-if="loading && !data" title="正在读取设置" description="正在检查运行配置和关键路径状态。" />
    <section v-if="data" class="panel panel-flat health-panel" :class="{ 'health-panel-warning': pathHealth.missing || pathHealth.readonly }">
      <div class="health-copy">
        <StatusBadge :status="pathHealth.missing ? 'failed' : pathHealth.readonly ? 'warning' : 'running'" :label="pathHealth.missing ? '路径缺失' : pathHealth.readonly ? '部分只读' : '路径正常'" />
        <div>
          <h2>{{ pathHealth.missing || pathHealth.readonly ? '配置路径需要关注' : '运行配置正常' }}</h2>
          <p>{{ pathHealth.total }} 个关键路径，{{ pathHealth.missing }} 个缺失，{{ pathHealth.readonly }} 个只读。</p>
        </div>
      </div>
      <div class="health-actions">
        <button class="btn" @click="copyDiagnostics"><Copy :size="16" />复制诊断信息</button>
        <button class="btn" @click="copy(data.sqlite_path)"><Copy :size="16" />复制 SQLite 路径</button>
      </div>
    </section>
    <section v-if="data" class="panel">
      <div class="panel-header"><h2 class="panel-title">运行配置</h2></div>
      <div class="table-shell">
        <table class="table table-compact">
          <tbody>
            <tr><th>环境</th><td>{{ data.environment }}</td></tr>
            <tr><th>访问地址</th><td>{{ data.public_origin }}</td></tr>
            <tr><th>数据库</th><td><span class="mono text-ellipsis">{{ data.database_url }}</span></td></tr>
            <tr><th>SQLite 文件</th><td><span class="mono text-ellipsis">{{ data.sqlite_path }}</span></td></tr>
            <tr><th>数据目录</th><td><span class="mono text-ellipsis">{{ data.data_dir }}</span></td></tr>
            <tr><th>应用目录</th><td><span class="mono text-ellipsis">{{ data.managed_apps_dir }}</span></td></tr>
            <tr><th>服务器文件根目录</th><td><span class="mono text-ellipsis">{{ data.server_files_root }}</span></td></tr>
            <tr><th>备份目录</th><td><span class="mono text-ellipsis">{{ data.backup_dir }}</span></td></tr>
          </tbody>
        </table>
      </div>
    </section>
    <section v-if="data" class="panel">
      <div class="panel-header"><h2 class="panel-title">路径状态</h2></div>
      <div class="table-shell">
        <table class="table table-compact">
          <thead><tr><th>对象</th><th>状态</th><th>类型</th><th>大小</th><th>路径</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="item in data.paths || []" :key="item.label">
              <td>{{ item.label }}</td>
              <td><StatusBadge :status="item.status" :label="item.exists ? item.writable ? '可写' : '只读' : '缺失'" /></td>
              <td>{{ item.type === 'file' ? '文件' : item.type === 'directory' ? '目录' : '不存在' }}</td>
              <td>{{ item.size ? formatBytes(item.size) : '--' }}</td>
              <td><span class="mono text-ellipsis">{{ item.path }}</span></td>
              <td><button class="btn" @click="copy(item.path)"><Copy :size="16" />复制</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>
