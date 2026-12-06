<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { DockerContainer, TargetScope } from '@/types'

const props = defineProps<{ open: boolean; containers: DockerContainer[]; targetScope: TargetScope | null }>()
const emit = defineEmits<{ close: []; associated: [] }>()
const containerId = ref('')
const name = ref('')
const busy = ref(false)
const error = ref('')
const container = computed(() => props.containers.find((item) => item.id === containerId.value))

watch(() => props.open, (open) => {
  if (!open) return
  containerId.value = props.containers[0]?.id || ''
  name.value = props.containers[0]?.name || ''
  error.value = ''
})
watch(containerId, () => { name.value = container.value?.name || '' })

async function associate() {
  if (!props.targetScope || !container.value || !name.value.trim() || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await stackpilotApi.associateContainerApp({ target_scope: props.targetScope, container_id: container.value.id, name: name.value.trim() })
    emit('associated')
  } catch (err) {
    error.value = formatError(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ActionConfirmDialog
    :open="open" title="关联 Docker 容器" message="关联后可查看容器状态。"
    confirm-label="关联容器" :busy="busy" :confirm-disabled="!container || !name.trim() || !targetScope"
    @close="emit('close')" @confirm="associate"
  >
    <div class="associate-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="!containers.length" class="muted">没有可关联的独立容器。</div>
      <template v-else>
        <label class="field">容器
          <select v-model="containerId" class="select">
            <option v-for="item in containers" :key="item.id" :value="item.id">{{ item.name }} · {{ item.status }}</option>
          </select>
        </label>
        <label class="field">实例名称<input v-model="name" class="input" maxlength="160" /></label>
        <div v-if="container" class="associate-details">
          <div>镜像：<span class="mono">{{ container.image }}</span></div>
          <div>容器 ID：<span class="mono">{{ container.short_id }}</span></div>
          <div v-for="port in container.ports" :key="`${port.container}:${port.host_ip}:${port.host_port}`">端口：{{ port.host_ip || '*' }}:{{ port.host_port || '未发布' }} → {{ port.container }}</div>
          <div v-for="mount in container.mounts" :key="String(mount.destination)" class="mono">{{ mount.name || mount.source }} → {{ mount.destination }}</div>
        </div>
        <div class="alert">仅关联状态可查看和取消关联；接管需要单独确认。</div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.associate-content { display: grid; gap: 12px; }
.associate-details { display: grid; gap: 4px; overflow-wrap: anywhere; font-size: 13px; }
</style>
