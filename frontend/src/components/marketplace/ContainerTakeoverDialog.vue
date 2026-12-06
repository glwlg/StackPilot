<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppInstance, DockerContainer } from '@/types'

type Preview = { revision: string; container_id: string; name: string; image: string; status: string; ports: DockerContainer['ports']; mounts: DockerContainer['mounts'] }
const props = defineProps<{ instance: AppInstance | null }>()
const emit = defineEmits<{ close: []; takenOver: [] }>()
const preview = ref<Preview | null>(null)
const accepted = ref(false)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
let version = 0

watch(() => props.instance?.id, async (id) => {
  const current = ++version
  preview.value = null
  accepted.value = false
  error.value = ''
  if (!id) return
  loading.value = true
  try {
    const result = await stackpilotApi.previewContainerTakeover(id)
    if (current === version) preview.value = result
  } catch (err) {
    if (current === version) error.value = formatError(err)
  } finally {
    if (current === version) loading.value = false
  }
}, { immediate: true })

async function submit() {
  if (!props.instance || !preview.value || !accepted.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await stackpilotApi.takeOverContainer(props.instance.id, preview.value.revision)
    emit('takenOver')
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ActionConfirmDialog
    :open="Boolean(instance)" title="接管 Docker 容器"
    :message="instance ? `实例：${instance.name}` : ''"
    confirm-label="确认接管" :busy="busy" :confirm-disabled="loading || !preview || !accepted"
    @close="emit('close')" @confirm="submit"
  >
    <div class="takeover-content">
      <div v-if="loading">正在检查容器配置…</div>
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <template v-if="preview">
        <div>容器：{{ preview.name }} · {{ preview.status }}</div>
        <div>镜像：<span class="mono">{{ preview.image }}</span></div>
        <div v-for="port in preview.ports" :key="`${port.container}:${port.host_ip}:${port.host_port}`">端口：{{ port.host_ip || '*' }}:{{ port.host_port || '未发布' }} → {{ port.container }}</div>
        <div v-for="mount in preview.mounts" :key="String(mount.destination)" class="mono">{{ mount.name || mount.source }} → {{ mount.destination }}</div>
        <div class="alert alert-warning">接管会重建容器，运行中的服务可能中断。原管理平台仍可能操作容器；请先处理管理权冲突。现有数据会保留。</div>
        <label class="toolbar"><input v-model="accepted" type="checkbox" />我已核对容器配置和现有管理平台的控制权</label>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.takeover-content { display: grid; gap: 12px; max-height: 60vh; overflow: auto; overflow-wrap: anywhere; }
</style>
