<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppInstance, ManagedComposeContext, ManagedComposePreview } from '@/types'

const props = defineProps<{ instance: AppInstance | null }>()
const emit = defineEmits<{ close: []; updated: [] }>()
const current = ref<ManagedComposePreview | null>(null)
const proposed = ref<ManagedComposePreview | null>(null)
const prepared = ref<ManagedComposeContext | null>(null)
const directory = ref('')
const files = ref('')
const envFiles = ref('')
const profiles = ref('')
const registryDir = ref('')
const loading = ref(false)
const busy = ref(false)
const error = ref('')
let requestVersion = 0

function lines(value: string) { return value.split('\n').map((line) => line.trim()).filter(Boolean) }

watch(() => props.instance?.id, async (id) => {
  const version = ++requestVersion
  current.value = null
  proposed.value = null
  prepared.value = null
  error.value = ''
  if (!id) return
  loading.value = true
  try {
    const result = await stackpilotApi.managedComposePreview(id)
    if (version !== requestVersion) return
    current.value = result
    directory.value = result.context.working_dir
    files.value = result.context.files.join('\n')
    envFiles.value = result.context.env_files.join('\n')
    profiles.value = result.context.profiles.join('\n')
    registryDir.value = result.context.registry_config_dir || ''
  } catch (err) {
    if (version === requestVersion) error.value = formatError(err)
  } finally {
    if (version === requestVersion) loading.value = false
  }
}, { immediate: true })

function close() {
  if (busy.value) return
  if (proposed.value) {
    proposed.value = null
    prepared.value = null
  } else emit('close')
}

async function submit() {
  if (!props.instance || !current.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (!proposed.value) {
      const context = {
        working_dir: directory.value.trim(), files: lines(files.value), env_files: lines(envFiles.value),
        profiles: lines(profiles.value), registry_config_dir: registryDir.value.trim(),
      }
      proposed.value = await stackpilotApi.previewComposeContext(props.instance.id, {
        context, base_revision: current.value.revision, runtime_revision: current.value.runtime_revision,
      })
      prepared.value = context
    } else if (prepared.value) {
      await stackpilotApi.saveComposeContext(props.instance.id, {
        context: prepared.value, base_revision: current.value.revision,
        runtime_revision: current.value.runtime_revision, revision: proposed.value.revision,
      })
      emit('updated')
    }
  } catch (err) { error.value = formatError(err) }
  finally { busy.value = false }
}
</script>

<template>
  <ActionConfirmDialog
    :open="Boolean(instance)" :title="proposed ? '确认执行配置' : '修改 Compose 执行配置'"
    :message="instance ? `项目：${instance.compose_project}` : ''"
    :confirm-label="proposed ? '保存配置' : '检查配置'" :cancel-label="proposed ? '返回' : '取消'"
    :busy="busy" :confirm-disabled="loading || !current || current.drift || !directory.trim() || !files.trim()"
    @close="close" @confirm="submit"
  >
    <div class="context-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="loading">正在读取 Compose 配置…</div>
      <template v-else-if="current && !proposed">
        <div v-if="current.drift" class="alert alert-warning">当前配置已变化，请先在项目管理中确认。</div>
        <label class="field">宿主机工作目录<input v-model="directory" class="input mono" /></label>
        <label class="field">Compose 文件（每行一个，按合并顺序填写）<textarea v-model="files" class="input mono" rows="3"></textarea></label>
        <label class="field">环境文件（可选，每行一个）<textarea v-model="envFiles" class="input mono" rows="2"></textarea></label>
        <label class="field">Profiles（可选，每行一个）<textarea v-model="profiles" class="input mono" rows="2"></textarea></label>
        <label class="field">Docker 凭据目录（可选）<input v-model="registryDir" class="input mono" placeholder="包含 config.json 的宿主机绝对路径" /></label>
      </template>
      <template v-else-if="proposed">
        <div>工作目录：<span class="mono">{{ proposed.context.working_dir }}</span></div>
        <div v-for="file in proposed.context.files" :key="file" class="mono">{{ file }}</div>
        <div>环境文件：{{ proposed.context.env_files.join('、') || '无' }}</div>
        <div>Profiles：{{ proposed.context.profiles.join('、') || '无' }}</div>
        <div>Docker 凭据目录：{{ proposed.context.registry_config_dir || '未指定' }}</div>
        <div v-for="build in proposed.builds" :key="build.service" class="alert alert-warning">
          服务 {{ build.service }} 将从 {{ build.context }} 构建镜像，Dockerfile：{{ build.dockerfile }}。
        </div>
        <div v-for="service in proposed.services" :key="service.name" class="context-service">
          <strong>{{ service.name }}</strong> · <span class="mono">{{ service.image }}</span>
          <div v-if="service.network_mode">网络模式：{{ service.network_mode }}</div>
          <div v-if="service.pid">PID 模式：{{ service.pid }}</div>
          <div v-if="service.privileged || service.cap_add.length">特权：{{ service.privileged ? 'privileged' : '' }} {{ service.cap_add.join('、') }}</div>
          <div v-for="port in service.ports" :key="`${port.published}:${port.target}`">端口：{{ port.published || '自动' }} → {{ port.target }}/{{ port.protocol }}</div>
          <div v-for="mount in service.mounts" :key="`${mount.source}:${mount.target}`">{{ mount.type }}：{{ mount.source }} → {{ mount.target }}</div>
        </div>
        <div v-for="volume in proposed.volumes" :key="volume.key">数据卷：{{ volume.name }}{{ volume.external ? '（外部）' : '' }}</div>
        <div v-for="network in proposed.networks" :key="network.key">网络：{{ network.name }}{{ network.external ? '（外部）' : '' }}</div>
        <div class="alert alert-warning">保存后需在项目管理中启动或应用配置；未启用的服务不会自动删除。</div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.context-content { display: grid; gap: 12px; max-height: 60vh; overflow: auto; overflow-wrap: anywhere; }
.context-service { padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
</style>
