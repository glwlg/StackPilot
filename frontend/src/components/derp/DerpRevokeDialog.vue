<script setup lang="ts">
import { ref, watch } from 'vue'
import { useDerp } from '@/composables/useDerp'
import type { DerpDevice, DerpPlanStep } from '@/types'

const props = defineProps<{
  open: boolean
  device?: DerpDevice | null
}>()
const emit = defineEmits<{ close: []; done: [] }>()
const { busy, error, notice, revokeDevice } = useDerp()
const disconnectNow = ref(false)
const plan = ref<DerpPlanStep[]>([])
const warning = ref('')

watch(
  () => props.open,
  (open) => {
    if (!open) return
    error.value = ''
    disconnectNow.value = false
    plan.value = []
    warning.value = ''
  },
)

function dirty() {
  plan.value = []
  warning.value = ''
}

async function submit(confirm: boolean) {
  if (!props.device) return
  try {
    const result = await revokeDevice(props.device.id, { confirm, disconnect_now: disconnectNow.value })
    if (result.needs_confirmation) {
      plan.value = result.plan || []
      warning.value = result.warning || ''
      return
    }
    notice.value = disconnectNow.value ? '授权已撤销，DERP 服务已短暂重启' : '授权已撤销，已经建立的连接没有立刻断开'
    emit('done')
    emit('close')
  } catch {
    // Failure stays in the dialog.
  }
}

function close() {
  if (!busy.value) emit('close')
}
</script>

<template>
  <div v-if="open" class="modal-mask" @click.self="close" @keydown.esc="close">
    <section class="modal" role="dialog" aria-modal="true" aria-label="撤销授权">
      <h2>撤销授权</h2>
      <p v-if="device">{{ device.name }} 将不能再使用这台中继。</p>
      <div v-if="error" class="alert alert-danger">{{ error }}</div>
      <label class="revoke-option">
        <input v-model="disconnectNow" type="checkbox" :disabled="busy" @change="dirty" />
        立即断开
      </label>
      <p v-if="disconnectNow" class="alert alert-warning">会短暂重启整个 DERP 服务，当前经过这台中继的连接都会断开。</p>
      <p v-else class="muted">已经建立的连接不会立刻断开。</p>
      <div v-if="warning && warning !== '会短暂重启整个 DERP 服务，当前经过这台中继的连接都会断开。'" class="alert alert-warning">{{ warning }}</div>
      <ol v-if="plan.length" class="derp-plan">
        <li v-for="step in plan" :key="step.label"><strong>{{ step.label }}</strong> {{ step.detail }}</li>
      </ol>
      <div class="modal-actions">
        <button class="btn" type="button" :disabled="busy" @click="close">取消</button>
        <button class="btn btn-danger" type="button" :disabled="busy || !device" @click="submit(plan.length > 0)">
          {{ busy ? '处理中' : plan.length ? '确认撤销' : '撤销授权' }}
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.revoke-option {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 12px 0;
}
.derp-plan {
  margin: 0 0 14px;
  padding-left: 18px;
}
</style>
