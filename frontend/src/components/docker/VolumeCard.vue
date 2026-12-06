<script setup lang="ts">
import { computed } from 'vue'
import { Eye, Trash2 } from 'lucide-vue-next'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { formatBytes } from '@/components/shared/Formatters'
import type { DockerVolume } from '@/types'

const props = defineProps<{
  row: DockerVolume
  selected: boolean
  owner: string
  actionsDisabled?: boolean
}>()

defineEmits<{
  toggle: [row: DockerVolume]
  inspect: [row: DockerVolume]
  remove: [row: DockerVolume]
}>()

const visibleContainers = computed(() => props.row.containers.slice(0, 2))
const remainingContainers = computed(() => Math.max(props.row.containers.length - visibleContainers.value.length, 0))
</script>

<template>
  <article class="volume-card" :class="{ 'is-selected': selected, 'is-muted': row.in_use }">
    <label class="volume-card-check" :aria-label="`选择数据卷 ${row.name}`">
      <input type="checkbox" :disabled="row.in_use || actionsDisabled" :checked="selected" @change="$emit('toggle', row)" />
    </label>

    <div class="volume-card-main">
      <strong class="mono volume-card-name">{{ row.name }}</strong>
      <div class="volume-card-meta">
        <span>{{ owner }}</span>
        <span>{{ row.driver }}</span>
      </div>
    </div>

    <div class="volume-card-status">
      <StatusBadge :status="row.in_use ? 'running' : 'unmounted'" :label="row.in_use ? '使用中' : '当前未挂载'" />
      <strong>{{ row.size === null || row.size === undefined ? '--' : formatBytes(row.size) }}</strong>
    </div>

    <div class="volume-card-mounts">
      <div v-if="visibleContainers.length" class="chip-list">
        <span v-for="container in visibleContainers" :key="`${row.name}:${container.id}`" class="chip">
          {{ container.name }} / {{ container.destination }}
        </span>
        <span v-if="remainingContainers" class="chip">+{{ remainingContainers }} 个挂载</span>
      </div>
      <span v-else class="muted">无当前连接</span>
    </div>

    <div class="volume-card-actions">
      <button class="btn" type="button" @click="$emit('inspect', row)">
        <Eye :size="16" />
        查看影响
      </button>
      <button class="btn btn-ghost-danger" type="button" :disabled="row.in_use || actionsDisabled" @click="$emit('remove', row)">
        <Trash2 :size="16" />
        删除
      </button>
    </div>
  </article>
</template>
