<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'

const props = defineProps<{
  modelValue: string
  serverId?: number
  serverName?: string
  disabled?: boolean
  busy?: boolean
}>()
const emit = defineEmits<{
  'update:modelValue': [value: string]
  confirm: [sni: string]
}>()
const pendingSni = ref('')

function confirm() {
  if (!pendingSni.value || props.disabled || props.busy) return
  emit('confirm', pendingSni.value)
  pendingSni.value = ''
}

watch(() => props.serverId, () => { pendingSni.value = '' })
</script>

<template>
  <div class="field">
    <label for="vps-reality-sni">Reality SNI</label>
    <div class="sni-editor-actions">
      <input
        id="vps-reality-sni"
        class="input"
        :value="modelValue"
        :disabled="disabled || busy"
        placeholder="www.bing.com"
        @input="emit('update:modelValue', ($event.target as HTMLInputElement).value)"
      />
      <button class="btn" type="button" :disabled="disabled || busy || !serverId || !modelValue.trim()" @click="pendingSni = modelValue.trim()">
        {{ busy ? '更新中' : '更新 SNI' }}
      </button>
    </div>
    <ActionConfirmDialog
      :open="Boolean(pendingSni)"
      title="确认更新 Reality SNI"
      :message="`将 ${serverName} 的 Reality SNI 更新为 ${pendingSni}。系统将备份配置、重载 Sing-Box 并更新订阅，现有连接可能短暂中断。`"
      confirm-label="更新 SNI"
      :busy="busy"
      :confirm-disabled="disabled"
      @close="pendingSni = ''"
      @confirm="confirm"
    />
  </div>
</template>

<style scoped>
.sni-editor-actions { display: flex; gap: 8px; min-width: 0; }
.sni-editor-actions .input { min-width: 0; flex: 1; }
.sni-editor-actions .btn { flex-shrink: 0; }
</style>
