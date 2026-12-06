<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import ComposePlanSummary from '@/components/marketplace/ComposePlanSummary.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { AppTemplate, ComposeTemplateInstallDraft, ManagedComposePreview } from '@/types'

const props = defineProps<{ open: boolean; app: AppTemplate | null }>()
const emit = defineEmits<{ close: []; installed: [] }>()
const target = useTargetStore()
const name = ref('')
const environment = ref<Record<string, string>>({})
const profiles = ref('')
const prepared = ref<ComposeTemplateInstallDraft | null>(null)
const preview = ref<ManagedComposePreview | null>(null)
const result = ref<{ instance_id: number; status: string; error: string } | null>(null)
const busy = ref(false)
const error = ref('')
const dockerTarget = computed(() => target.selectedServers.length === 1 && !target.isMultiTarget)
const missingRequired = computed(() => props.app?.environment_fields?.some((field) => field.required && !environment.value[field.key]?.trim()) ?? false)

watch([() => props.open, () => props.app?.key], ([open]) => {
  if (!open || !props.app) return
  name.value = props.app.name
  environment.value = Object.fromEntries((props.app.environment_fields || []).map((field) => [field.key, '']))
  profiles.value = ''
  prepared.value = null
  preview.value = null
  result.value = null
  busy.value = false
  error.value = ''
}, { immediate: true })

watch(() => target.scopeQuery, () => {
  preview.value = null
  prepared.value = null
  error.value = ''
})

function close() {
  if (busy.value) return
  if (preview.value && !result.value) {
    preview.value = null
    prepared.value = null
    error.value = ''
  } else {
    environment.value = {}
    emit('close')
  }
}

async function submit() {
  if (!props.app || !target.scope || !dockerTarget.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (!preview.value) {
      const values = Object.fromEntries(Object.entries(environment.value).filter(([, value]) => value !== ''))
      const draft: ComposeTemplateInstallDraft = {
        target_scope: target.scope, app_key: props.app.key, template_revision: props.app.template_revision,
        environment: values, profiles: profiles.value.split('\n').map((value) => value.trim()).filter(Boolean),
      }
      const scopeAtStart = target.scopeQuery
      const checked = await stackpilotApi.previewComposeTemplate(draft)
      if (scopeAtStart !== target.scopeQuery) {
        error.value = '目标已变化，请重新检查配置。'
        return
      }
      preview.value = checked
      prepared.value = draft
    } else if (prepared.value) {
      result.value = await stackpilotApi.installComposeTemplate({
        ...prepared.value, name: name.value.trim(), project: preview.value.project,
        revision: preview.value.revision, runtime_revision: preview.value.runtime_revision,
      })
      prepared.value = null
      environment.value = {}
      emit('installed')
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
    :open="open" :title="result ? '安装结果' : preview ? '确认 Compose 应用' : '安装 Compose 应用'"
    :message="app ? `${app.name} · ${app.source.name} · ${app.version}` : ''"
    :confirm-label="preview ? '安装应用' : '检查配置'"
    :cancel-label="result ? '关闭' : preview ? '返回' : '取消'"
    :show-confirm="!result" :busy="busy" :confirm-disabled="!dockerTarget || !name.trim() || missingRequired"
    busy-label="处理中" @close="close" @confirm="submit"
  >
    <div class="compose-template-install">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <template v-if="result">
        <div :class="result.status === 'running' ? 'alert' : 'alert alert-warning'">
          {{ result.status === 'running' ? '应用已安装' : `应用未能启动：${result.error}。实例已保留，可检查配置后重试。` }}
        </div>
        <RouterLink class="btn" :to="{ name: 'AppInstances', query: { instance: result.instance_id } }" @click="emit('close')">查看实例</RouterLink>
      </template>
      <template v-else-if="!preview">
        <div v-if="!dockerTarget" class="alert alert-warning">请选择单台 Docker 目标服务器。</div>
        <label class="field">实例名称<input v-model="name" class="input" maxlength="160" /></label>
        <label v-for="field in app?.environment_fields || []" :key="field.key" class="field">{{ field.label }}{{ field.required ? '（必填）' : '' }}
          <input v-model="environment[field.key]" class="input mono" :type="field.type === 'password' ? 'password' : 'text'" :autocomplete="field.type === 'password' ? 'new-password' : 'off'" />
        </label>
        <label class="field">Profiles（可选，每行一个）<textarea v-model="profiles" class="input mono" rows="2"></textarea></label>
        <div class="alert">配置和环境文件保存在应用目录中；环境文件仅限服务用户读取。</div>
      </template>
      <template v-else>
        <ComposePlanSummary :preview="preview" />
        <div class="alert alert-warning">安装会启动项目服务，并可能使用配置中指定的现有卷、目录和端口。请确认配置来源可信。</div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.compose-template-install { display: grid; gap: 12px; max-height: 60vh; overflow: auto; overflow-wrap: anywhere; }
</style>
