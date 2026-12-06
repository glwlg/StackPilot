<script setup lang="ts">
import type { AppTemplateMount } from '@/types'

defineProps<{ disabled?: boolean; editDescription?: boolean }>()
const mounts = defineModel<AppTemplateMount[]>({ required: true })

function addMount() {
  mounts.value.push({ type: 'bind', source: '', destination: '', read_only: true, description: '' })
}
</script>

<template>
  <div class="mount-editor">
    <div class="mount-heading">
      <strong>挂载</strong>
      <button class="btn" type="button" :disabled="disabled" @click="addMount">添加挂载</button>
    </div>
    <div v-if="!mounts.length" class="muted">暂无挂载</div>
    <div v-for="(mount, index) in mounts" :key="index" class="mount-item">
      <div class="mount-grid">
        <label class="field">类型
          <select v-model="mount.type" class="select" :disabled="disabled">
            <option value="bind">宿主路径</option>
            <option value="volume">已有数据卷</option>
          </select>
        </label>
        <label class="field">来源
          <input v-model.trim="mount.source" class="input mono" :disabled="disabled" :placeholder="mount.type === 'bind' ? '/path/on/host' : '数据卷名称'" />
        </label>
        <label class="field">容器路径
          <input v-model.trim="mount.destination" class="input mono" :disabled="disabled" placeholder="/path/in/container" />
        </label>
      </div>
      <label v-if="editDescription" class="field">用途（可选）
        <input v-model.trim="mount.description" class="input" maxlength="240" :disabled="disabled" />
      </label>
      <div v-else-if="mount.description" class="muted">{{ mount.description }}</div>
      <div class="mount-actions">
        <label><input v-model="mount.read_only" type="checkbox" :disabled="disabled" /> 只读</label>
        <button class="btn" type="button" :disabled="disabled" @click="mounts.splice(index, 1)">移除</button>
      </div>
      <div v-if="mount.type === 'bind' && (mount.source.endsWith('/docker.sock') || mount.destination.endsWith('/docker.sock'))" class="alert alert-warning">
        Docker socket 即使只读挂载，也可通过 Docker API 控制宿主机容器。
      </div>
    </div>
  </div>
</template>

<style scoped>
.mount-editor, .mount-item { display: grid; gap: 10px; }
.mount-item { padding: 12px; border: 1px solid var(--border); border-radius: 8px; }
.mount-heading, .mount-actions { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.mount-grid { display: grid; grid-template-columns: minmax(120px, .7fr) minmax(0, 1fr) minmax(0, 1fr); gap: 10px; }
@media (max-width: 700px) { .mount-grid { grid-template-columns: 1fr; } }
</style>
