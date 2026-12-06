<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import ComposePlanSummary from '@/components/marketplace/ComposePlanSummary.vue'
import { formatError } from '@/services/api'
import { stackpilotApi, targetScopeParam } from '@/services/stackpilot'
import type { ManagedComposeContext, ManagedComposePreview, TargetScope } from '@/types'

const props = defineProps<{ open: boolean; targetScope: TargetScope | null }>()
const emit = defineEmits<{ close: []; installed: [id: number, status: string, error: string] }>()
const name = ref('')
const directory = ref('')
const files = ref('')
const envFiles = ref('')
const profiles = ref('')
const registryDir = ref('')
const preview = ref<ManagedComposePreview | null>(null)
const prepared = ref<ManagedComposeContext | null>(null)
const busy = ref(false)
const error = ref('')

function lines(value: string) { return value.split('\n').map((line) => line.trim()).filter(Boolean) }
watch(() => props.open, (open) => {
  if (!open) return
  name.value = ''
  directory.value = ''
  files.value = ''
  envFiles.value = ''
  profiles.value = ''
  registryDir.value = ''
  preview.value = null
  prepared.value = null
  error.value = ''
})
watch(() => targetScopeParam(props.targetScope), () => {
  preview.value = null
  prepared.value = null
  error.value = ''
})
function close() {
  if (busy.value) return
  if (preview.value) { preview.value = null; prepared.value = null }
  else emit('close')
}
async function submit() {
  if (!props.targetScope || busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (!preview.value) {
      const context = { working_dir: directory.value.trim(), files: lines(files.value), env_files: lines(envFiles.value), profiles: lines(profiles.value), registry_config_dir: registryDir.value.trim() }
      const targetAtStart = targetScopeParam(props.targetScope)
      const checked = await stackpilotApi.previewComposeInstall({ target_scope: props.targetScope, context })
      if (targetAtStart !== targetScopeParam(props.targetScope)) {
        error.value = '目标已变化，请重新检查配置。'
        return
      }
      preview.value = checked
      prepared.value = context
    } else if (prepared.value) {
      const result = await stackpilotApi.installComposeApp({ target_scope: props.targetScope, context: prepared.value, name: name.value.trim(), project: preview.value.project, revision: preview.value.revision, runtime_revision: preview.value.runtime_revision })
      emit('installed', result.instance_id, result.status, result.error)
    }
  } catch (err) { error.value = formatError(err) }
  finally { busy.value = false }
}
</script>

<template>
  <ActionConfirmDialog
    :open="open" :title="preview ? '确认 Compose 应用' : '安装 Compose 应用'"
    :message="preview ? `实例：${name} · 项目：${preview.project}` : '选择宿主机上的 Compose 配置文件。'"
    :confirm-label="preview ? '安装应用' : '检查配置'" :cancel-label="preview ? '返回' : '取消'"
    :busy="busy" :confirm-disabled="!targetScope || !name.trim() || !directory.trim() || !files.trim()"
    @close="close" @confirm="submit"
  >
    <div class="compose-install-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <template v-if="!preview">
        <label class="field">实例名称<input v-model="name" class="input" maxlength="160" /></label>
        <label class="field">宿主机工作目录<input v-model="directory" class="input mono" placeholder="宿主机绝对路径" /></label>
        <label class="field">Compose 文件（每行一个，按合并顺序填写）<textarea v-model="files" class="input mono" rows="3" placeholder="相对于工作目录或宿主机绝对路径"></textarea></label>
        <label class="field">环境文件（可选，每行一个）<textarea v-model="envFiles" class="input mono" rows="2"></textarea></label>
        <label class="field">Profiles（可选，每行一个）<textarea v-model="profiles" class="input mono" rows="2"></textarea></label>
        <label class="field">Docker 凭据目录（可选）<input v-model="registryDir" class="input mono" placeholder="包含 config.json 的宿主机绝对路径" /></label>
        <div class="alert">未指定环境文件时不会自动加载 .env。工作目录和文件会保留在原位置。</div>
      </template>
      <template v-else>
        <ComposePlanSummary :preview="preview" />
        <div class="alert alert-warning">安装会启动项目服务，并可能使用配置中指定的现有卷、目录和端口。请确认配置来源可信。</div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.compose-install-content { display: grid; gap: 12px; max-height: 60vh; overflow: auto; overflow-wrap: anywhere; }
</style>
