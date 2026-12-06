<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Plus, RefreshCw, Trash2 } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import SourceImportDialog from '@/components/marketplace/SourceImportDialog.vue'
import { formatDate } from '@/components/shared/Formatters'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppCatalogSource } from '@/types'

const sources = ref<AppCatalogSource[]>([])
const loading = ref(false)
const importing = ref(false)
const deleting = ref<AppCatalogSource | null>(null)
const busy = ref(false)
const error = ref('')
const status = ref('')

function downloadExample() {
  const source = {
    schema_version: 1,
    source: { key: 'community-web', name: '社区 Web 应用', maintainer: '社区维护者', version: '1.0' },
    templates: [{
      key: 'community-nginx', name: 'Nginx', category: '网络入口', description: 'Nginx Web 服务器',
      image: 'nginx:stable-alpine', version: 'stable-alpine', default_port: 32808, container_port: 80,
      risk_level: 'low', capabilities: ['Web 服务'], volumes: [], install_enabled: true,
    }],
  }
  const url = URL.createObjectURL(new Blob([JSON.stringify(source, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'stackpilot-app-source-example.json'
  link.click()
  URL.revokeObjectURL(url)
}

async function load() {
  loading.value = true
  error.value = ''
  try { sources.value = await stackpilotApi.appCatalogSources() }
  catch (err) { error.value = formatError(err) }
  finally { loading.value = false }
}

async function remove() {
  if (!deleting.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await stackpilotApi.deleteAppCatalogSource(deleting.value.key)
    status.value = `应用源 ${deleting.value.name} 已移除`
    deleting.value = null
    await load()
  } catch (err) { error.value = formatError(err) }
  finally { busy.value = false }
}

function onSaved(name: string) {
  importing.value = false
  status.value = `应用源 ${name} 已保存`
  void load()
}
onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="应用源" description="管理应用市场中的外部模板来源。">
      <RouterLink class="btn" to="/marketplace">返回应用市场</RouterLink>
      <button class="btn" :disabled="loading" @click="load"><RefreshCw :size="16" />刷新</button>
      <button class="btn" @click="downloadExample">下载清单样例</button>
      <button class="btn btn-primary" @click="importing = true"><Plus :size="16" />导入应用源</button>
    </PageHeader>
    <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
    <div v-if="status" class="alert">{{ status }}</div>
    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">外部应用源</h2></div>
      <div class="panel-body muted">重新导入相同标识的清单可更新应用源。</div>
      <table v-if="sources.length" class="table">
        <thead><tr><th>来源</th><th>维护者</th><th>版本</th><th>模板</th><th>更新时间</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="source in sources" :key="source.key">
            <td><strong>{{ source.name }}</strong><div class="muted mono">{{ source.key }}</div></td>
            <td>{{ source.maintainer || '未提供' }}</td>
            <td>{{ source.version || '未提供' }}</td>
            <td>{{ source.template_count }}</td>
            <td>{{ formatDate(source.updated_at) }}</td>
            <td><button class="btn btn-ghost-danger" @click="deleting = source"><Trash2 :size="16" />移除</button></td>
          </tr>
        </tbody>
      </table>
      <StateBlock v-else-if="!loading && !error" title="暂无外部应用源" description="可导入可信来源提供的 JSON 清单。" />
    </section>
    <SourceImportDialog :open="importing" @close="importing = false" @saved="onSaved" />
    <ActionConfirmDialog
      :open="Boolean(deleting)" title="移除应用源"
      :message="deleting ? `移除 ${deleting.name} 后，其模板将从应用市场消失，已安装实例会保留。` : ''"
      confirm-label="移除" :busy="busy" @close="deleting = null" @confirm="remove"
    />
  </section>
</template>
