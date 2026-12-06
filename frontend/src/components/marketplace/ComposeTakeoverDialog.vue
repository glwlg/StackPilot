<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppInstance, ManagedComposePreview } from '@/types'

const props = defineProps<{ instance: AppInstance | null }>()
const emit = defineEmits<{ close: []; takenOver: [] }>()
const directory = ref('')
const files = ref('')
const envFiles = ref('')
const profiles = ref('')
const registryDir = ref('')
const preview = ref<ManagedComposePreview | null>(null)
const accepted = ref(false)
const busy = ref(false)
const error = ref('')

function lines(value: string) {
  return value.split('\n').map((line) => line.trim()).filter(Boolean)
}

watch(() => props.instance?.id, () => {
  const containers = props.instance?.compose?.containers || []
  const labels = containers.map((container) => container.labels || {})
  const directories = new Set(labels.map((item) => item['com.docker.compose.project.working_dir'] || ''))
  const fileLists = new Set(labels.map((item) => item['com.docker.compose.project.config_files'] || ''))
  directory.value = directories.size === 1 ? [...directories][0] || '' : ''
  files.value = fileLists.size === 1 ? ([...fileLists][0] || '').split(',').join('\n') : ''
  envFiles.value = ''
  profiles.value = ''
  registryDir.value = ''
  preview.value = null
  accepted.value = false
  error.value = ''
}, { immediate: true })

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
  if (!props.instance || busy.value) return
  error.value = ''
  busy.value = true
  try {
    if (!preview.value) {
      preview.value = await stackpilotApi.previewComposeTakeover(props.instance.id, {
        working_dir: directory.value.trim(), files: lines(files.value),
        env_files: lines(envFiles.value), profiles: lines(profiles.value), registry_config_dir: registryDir.value.trim(),
      })
    } else if (accepted.value) {
      await stackpilotApi.takeOverCompose(props.instance.id, {
        context: preview.value.context, revision: preview.value.revision, runtime_revision: preview.value.runtime_revision,
      })
      emit('takenOver')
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
    :open="Boolean(instance)"
    :title="preview ? '确认接管 Compose 项目' : '接管 Compose 项目'"
    :message="instance ? `项目：${instance.compose_project}` : ''"
    :confirm-label="preview ? '确认接管' : '检查配置'"
    :cancel-label="preview ? '返回' : '取消'"
    :busy="busy"
    :confirm-disabled="!directory.trim() || !files.trim() || (Boolean(preview) && !accepted)"
    @close="close"
    @confirm="submit"
  >
    <div class="takeover-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <template v-if="!preview">
        <label class="field">宿主机工作目录
          <input v-model="directory" class="input mono" placeholder="宿主机绝对路径" />
        </label>
        <label class="field">Compose 文件（每行一个，按合并顺序填写）
          <textarea v-model="files" class="input mono" rows="3"></textarea>
        </label>
        <label class="field">环境文件（可选，每行一个）
          <textarea v-model="envFiles" class="input mono" rows="2"></textarea>
        </label>
        <label class="field">Profiles（可选，每行一个）
          <textarea v-model="profiles" class="input mono" rows="2"></textarea>
        </label>
        <label class="field">Docker 凭据目录（可选）
          <input v-model="registryDir" class="input mono" placeholder="包含 config.json 的宿主机绝对路径" />
        </label>
        <div class="alert">请核对项目使用的工作目录、文件顺序、环境文件和 profiles。未指定环境文件时不会自动加载 .env。</div>
      </template>
      <template v-else>
        <div>工作目录：<span class="mono">{{ preview.context.working_dir }}</span></div>
        <div v-for="file in preview.context.files" :key="file" class="mono">{{ file }}</div>
        <div>环境文件：{{ preview.context.env_files.join('、') || '无' }}</div>
        <div>Profiles：{{ preview.context.profiles.join('、') || '无' }}</div>
        <div>Docker 凭据目录：{{ preview.context.registry_config_dir || '未指定' }}</div>
        <div v-for="build in preview.builds" :key="build.service" class="alert alert-warning">
          服务 {{ build.service }} 将从 {{ build.context }} 构建镜像，Dockerfile：{{ build.dockerfile }}。
        </div>
        <div v-if="!preview.containers.length" class="alert alert-warning">没有发现项目容器，无法根据容器核对原配置来源。</div>
        <div v-for="container in preview.containers" :key="container.id" class="takeover-item">
          <strong>{{ container.name }}</strong> · {{ container.status }}
          <div>配置来源：{{ container.source_match === 'match' ? '与容器记录一致' : container.source_match === 'different' ? '与容器记录不同' : '容器未记录完整来源' }}</div>
          <div>运行配置：{{ container.drift ? '与当前配置不一致或无法确认' : '与当前配置一致' }}</div>
          <div v-if="container.source_match === 'different'">
            原工作目录：<span class="mono">{{ container.source_working_dir }}</span>
            <div v-for="file in container.source_files" :key="file" class="mono">{{ file }}</div>
          </div>
        </div>
        <div v-for="service in preview.services" :key="service.name" class="takeover-item">
          <strong>{{ service.name }}</strong> · <span class="mono">{{ service.image }}</span>
          <div v-if="service.container_name">容器名称：{{ service.container_name }}</div>
          <div v-if="service.network_mode">网络模式：{{ service.network_mode }}</div>
          <div v-if="service.pid">PID 模式：{{ service.pid }}</div>
          <div v-if="service.privileged || service.cap_add.length">特权：{{ service.privileged ? 'privileged' : '' }} {{ service.cap_add.join('、') }}</div>
          <div v-for="port in service.ports" :key="`${port.published}:${port.target}:${port.protocol}`">端口：{{ port.published || '自动' }} → {{ port.target }}/{{ port.protocol }}</div>
          <div v-for="mount in service.mounts" :key="`${mount.source}:${mount.target}`">{{ mount.type }}：{{ mount.source }} → {{ mount.target }}</div>
          <div v-if="service.mounts.some((mount) => mount.source === '/var/run/docker.sock' || mount.target === '/var/run/docker.sock')" class="alert alert-warning">
            Docker socket 可控制宿主 Docker；只读挂载也不能限制 Docker API 权限。
          </div>
        </div>
        <div v-for="volume in preview.volumes" :key="volume.key">数据卷：{{ volume.name }}{{ volume.external ? '（外部）' : '' }}</div>
        <div v-for="network in preview.networks" :key="network.key">网络：{{ network.name }}{{ network.external ? '（外部）' : '' }}</div>
        <div class="alert alert-warning">接管后可从 StackPilot 修改和操作该项目。原管理平台仍可能修改同一项目；请先处理管理权冲突。</div>
        <label class="toolbar"><input v-model="accepted" type="checkbox" />我已核对配置来源和现有管理平台的控制权</label>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.takeover-content { display: grid; gap: 12px; max-height: 60vh; overflow: auto; overflow-wrap: anywhere; }
.takeover-item { padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
</style>
