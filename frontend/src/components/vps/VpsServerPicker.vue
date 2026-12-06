<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { Check, ChevronDown, Search, Server } from 'lucide-vue-next'
import type { VpsServerRecord } from '@/types'

const props = defineProps<{ rows: VpsServerRecord[]; selected: VpsServerRecord | null; disabled?: boolean }>()
const emit = defineEmits<{ select: [row: VpsServerRecord] }>()
const open = ref(false)
const search = ref('')
const root = ref<HTMLElement | null>(null)
const searchInput = ref<HTMLInputElement | null>(null)
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  if (!query) return props.rows
  return props.rows.filter((row) => [row.name, row.host, row.region, row.provider, row.tags.join(' ')].filter(Boolean).some((value) => String(value).toLowerCase().includes(query)))
})

async function toggle() {
  if (props.disabled) return
  open.value = !open.value
  if (open.value) {
    search.value = ''
    await nextTick()
    searchInput.value?.focus()
  }
}
function choose(row: VpsServerRecord) {
  open.value = false
  emit('select', row)
}
function closeOutside(event: PointerEvent) {
  if (!root.value?.contains(event.target as Node)) open.value = false
}
onMounted(() => document.addEventListener('pointerdown', closeOutside))
onBeforeUnmount(() => document.removeEventListener('pointerdown', closeOutside))
</script>

<template>
  <div ref="root" class="maintenance-picker" @keydown.esc="open = false">
    <span class="maintenance-picker-label">目标服务器</span>
    <button class="maintenance-picker-trigger" type="button" :disabled="disabled || !rows.length" aria-haspopup="listbox" :aria-expanded="open" @click="toggle">
      <span class="maintenance-picker-icon"><Server :size="18" /></span>
      <span class="maintenance-picker-value">
        <strong>{{ selected?.name || '选择服务器' }}</strong>
        <small v-if="selected">{{ selected.host }} · {{ selected.region || selected.environment }}</small>
      </span>
      <ChevronDown :size="16" />
    </button>
    <div v-if="open" class="maintenance-picker-menu">
      <div class="maintenance-picker-search"><Search :size="15" /><input ref="searchInput" v-model="search" aria-label="搜索服务器" placeholder="搜索名称、IP 或标签" /></div>
      <div class="maintenance-picker-options" role="listbox" aria-label="服务器">
        <button v-for="row in filtered" :key="row.id" type="button" role="option" :aria-selected="selected?.id === row.id" @click="choose(row)">
          <span><strong>{{ row.name }}</strong><small>{{ row.host }} · {{ row.region || row.environment }}</small></span>
          <Check v-if="selected?.id === row.id" :size="16" />
        </button>
        <p v-if="!filtered.length">没有匹配的服务器</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.maintenance-picker { position: relative; min-width: 0; }
.maintenance-picker-label { display: block; margin-bottom: 6px; color: var(--muted); font-size: 11px; font-weight: 700; }
.maintenance-picker-trigger { width: 100%; min-width: 230px; display: flex; align-items: center; gap: 10px; padding: 9px 10px; border: 1px solid var(--line); border-radius: 7px; background: var(--surface-solid); color: var(--text); text-align: left; }
.maintenance-picker-trigger:disabled { opacity: .6; cursor: not-allowed; }
.maintenance-picker-icon { display: grid; place-items: center; width: 34px; height: 34px; flex: 0 0 auto; border-radius: 7px; background: var(--accent-soft); color: var(--accent); }
.maintenance-picker-value { min-width: 0; display: grid; flex: 1; gap: 3px; }
.maintenance-picker-value strong, .maintenance-picker-value small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.maintenance-picker-value strong { font-size: 13px; }
.maintenance-picker-value small { color: var(--muted); font-size: 11px; }
.maintenance-picker-menu { position: absolute; z-index: 15; top: calc(100% + 5px); left: 0; width: max(100%, 280px); padding: 8px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface-solid); box-shadow: 0 8px 24px rgba(15, 23, 42, .12); }
.maintenance-picker-search { display: flex; align-items: center; gap: 7px; padding: 7px 8px; border: 1px solid var(--line); border-radius: 6px; color: var(--muted); }
.maintenance-picker-search input { min-width: 0; width: 100%; border: 0; outline: 0; color: var(--text); background: transparent; font-size: 12px; }
.maintenance-picker-options { max-height: 260px; overflow-y: auto; padding-top: 5px; }
.maintenance-picker-options button { display: flex; width: 100%; align-items: center; justify-content: space-between; gap: 8px; padding: 8px; border: 0; border-radius: 5px; background: transparent; color: var(--text); text-align: left; }
.maintenance-picker-options button:hover, .maintenance-picker-options button[aria-selected='true'] { background: var(--surface-tint); }
.maintenance-picker-options button span { min-width: 0; display: grid; gap: 2px; }
.maintenance-picker-options strong { font-size: 12px; }
.maintenance-picker-options small, .maintenance-picker-options p { color: var(--muted); font-size: 11px; }
.maintenance-picker-options svg { color: var(--accent); }
.maintenance-picker-options p { margin: 10px 8px; }
@media (max-width: 480px) { .maintenance-picker-trigger { min-width: 0; } .maintenance-picker-menu { width: 100%; min-width: min(280px, 100%); } }
</style>
