<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppCatalogSourcePreview } from '@/types'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: []; saved: [name: string] }>()
const manifest = ref('')
const preview = ref<AppCatalogSourcePreview | null>(null)
const accepted = ref(false)
const busy = ref(false)
const error = ref('')
const permissionNames: Record<string, string> = {
  host_pid: '宿主 PID 命名空间', host_network: '宿主机网络',
}
const riskNames: Record<string, string> = { low: '低风险', medium: '中风险', high: '高风险' }

watch(() => props.open, (open) => {
  if (!open) return
  manifest.value = ''
  preview.value = null
  accepted.value = false
  error.value = ''
})

async function selectFile(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (!file) return
  if (file.size > 2 * 1024 * 1024) {
    error.value = '应用源清单不能超过 2 MB'
    return
  }
  error.value = ''
  manifest.value = await file.text()
}

function close() {
  if (busy.value) return
  if (preview.value) {
    preview.value = null
    accepted.value = false
  } else {
    emit('close')
  }
}

async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (!preview.value) {
      preview.value = await stackpilotApi.previewAppCatalogSource(manifest.value)
    } else if (accepted.value) {
      const result = await stackpilotApi.saveAppCatalogSource(manifest.value, preview.value.revision)
      emit('saved', result.name)
    }
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ActionConfirmDialog
    :open="open" :title="preview ? '确认应用源' : '导入应用源'"
    :message="preview ? `${preview.name} · ${preview.template_count} 个模板` : '选择 JSON 清单文件或粘贴清单内容。'"
    :confirm-label="preview ? (preview.updating ? '更新应用源' : '导入应用源') : '检查清单'"
    :cancel-label="preview ? '返回' : '取消'" :busy="busy"
    :confirm-disabled="!manifest.trim() || (Boolean(preview) && !accepted)"
    @close="close" @confirm="submit"
  >
    <div class="source-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <template v-if="!preview">
        <label class="field">清单文件<input class="input" type="file" accept=".json,application/json" @change="selectFile" /></label>
        <label class="field">清单内容<textarea v-model="manifest" class="input mono" rows="12"></textarea></label>
      </template>
      <template v-else>
        <div>来源标识：<span class="mono">{{ preview.key }}</span></div>
        <div>维护者：{{ preview.maintainer || '未提供' }} · 版本：{{ preview.version || '未提供' }}</div>
        <div v-if="preview.updating">
          新增 {{ preview.added.length }} · 更新 {{ preview.changed.length }} · 移除 {{ preview.removed.length }}
          <div v-if="preview.removed.length">移除模板：{{ preview.removed.join('、') }}</div>
        </div>
        <div v-for="app in preview.templates" :key="app.key" class="source-template">
          <strong>{{ app.name }}</strong> · {{ app.runtime === 'compose' ? 'Compose' : 'Docker' }} · {{ app.version }} · {{ riskNames[app.risk_level] || app.risk_level }}
          <div v-if="app.image" class="mono">{{ app.image }}</div>
          <div v-if="Object.values(app.runtime_options).some(Boolean)">权限：{{ Object.entries(app.runtime_options).filter(([, enabled]) => enabled).map(([name]) => permissionNames[name] || name).join('、') }}</div>
          <div v-for="mount in app.mounts" :key="`${mount.source}:${mount.destination}`" class="mono">
            {{ mount.type === 'bind' ? '宿主路径' : '数据卷' }}：{{ mount.source }} → {{ mount.destination }}（{{ mount.read_only ? '只读' : '读写' }}）
          </div>
          <details v-if="app.compose_content"><summary>查看 Compose 配置</summary><pre class="source-compose">{{ app.compose_content }}</pre></details>
        </div>
        <div class="alert alert-warning">应用源可以指定镜像和运行权限。请确认清单来源及每个模板可信。</div>
        <label class="toolbar"><input v-model="accepted" type="checkbox" />我已核对应用源和模板内容</label>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.source-content { display: grid; gap: 12px; max-height: 60vh; overflow: auto; overflow-wrap: anywhere; }
.source-template { padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
.source-compose { max-height: 240px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
