<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { TargetScope } from '@/types'

interface Project {
  name: string
  services: string[]
  container_count: number
  config_files: Array<{ host_path: string; readable: boolean }>
}

const props = defineProps<{ open: boolean; projects: Project[]; targetScope: TargetScope | null }>()
const emit = defineEmits<{ close: []; associated: [] }>()
const projectName = ref('')
const name = ref('')
const busy = ref(false)
const error = ref('')
const project = computed(() => props.projects.find((item) => item.name === projectName.value))

watch(() => props.open, (open) => {
  if (!open) return
  projectName.value = props.projects[0]?.name || ''
  name.value = projectName.value
  error.value = ''
})
watch(projectName, (next) => { name.value = next })

async function associate() {
  if (!props.targetScope || !project.value || !name.value.trim() || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await stackpilotApi.associateComposeApp({ target_scope: props.targetScope, project: project.value.name, name: name.value.trim() })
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
    :open="open"
    title="关联 Compose 项目"
    message="关联后可在应用实例中查看项目。项目配置和容器保持原状。"
    confirm-label="关联项目"
    busy-label="正在关联"
    :busy="busy"
    :confirm-disabled="!project || !name.trim() || !targetScope"
    @close="emit('close')"
    @confirm="associate"
  >
    <div class="associate-form">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="!projects.length" class="muted">没有可关联的 Compose 项目。</div>
      <template v-else>
        <label class="field">Compose 项目
          <select v-model="projectName" class="select">
            <option v-for="item in projects" :key="item.name" :value="item.name">{{ item.name }}</option>
          </select>
        </label>
        <label class="field">实例名称<input v-model="name" class="input" maxlength="160" /></label>
        <div v-if="project" class="associate-details">
          <div>服务：{{ project.services.join('、') || '未发现服务' }}</div>
          <div>容器：{{ project.container_count }}</div>
          <div v-for="file in project.config_files" :key="file.host_path" class="mono">{{ file.host_path }}{{ file.readable ? '' : '（不可读取）' }}</div>
          <div v-if="!project.config_files.length">未发现配置文件</div>
        </div>
        <div class="alert">此实例为仅关联状态，可查看项目或取消关联。</div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.associate-form { display: grid; gap: 12px; }
.associate-details { display: grid; gap: 4px; color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
</style>
