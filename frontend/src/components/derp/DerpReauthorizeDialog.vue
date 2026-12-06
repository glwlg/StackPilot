<script setup lang="ts">
import { ref, watch } from 'vue'
import { useDerp } from '@/composables/useDerp'
import type { DerpDevice, DerpPlanStep } from '@/types'

const props = defineProps<{
  open: boolean
  device?: DerpDevice | null
}>()
const emit = defineEmits<{ close: []; done: [] }>()
const { busy, error, notice, reauthorizeDevice } = useDerp()
const plan = ref<DerpPlanStep[]>([])
const warning = ref('')

watch(
  () => props.open,
  (open) => {
    if (!open) return
    error.value = ''
    plan.value = []
    warning.value = ''
  },
)

async function submit(confirm: boolean) {
  if (!props.device) return
  try {
    const result = await reauthorizeDevice(props.device.id, { confirm })
    if (result.needs_confirmation) {
      plan.value = result.plan || []
      warning.value = result.warning || ''
      return
    }
    notice.value = '已重新授权，没有重启 DERP 服务'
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
    <section class="modal" role="dialog" aria-modal="true" aria-label="重新授权">
      <h2>重新授权</h2>
      <p v-if="device">{{ device.name }} 将重新允许使用这台中继。写回当前保存的公钥，不会重启 DERP 服务。</p>
      <p v-if="device" class="mono">{{ device.fingerprint }}</p>
      <div v-if="error" class="alert alert-danger">{{ error }}</div>
      <div v-if="warning" class="alert alert-warning">{{ warning }}</div>
      <ol v-if="plan.length" class="derp-plan">
        <li v-for="step in plan" :key="step.label"><strong>{{ step.label }}</strong> {{ step.detail }}</li>
      </ol>
      <div class="modal-actions">
        <button class="btn" type="button" :disabled="busy" @click="close">取消</button>
        <button class="btn btn-primary" type="button" :disabled="busy || !device" @click="submit(plan.length > 0)">
          {{ busy ? '处理中' : plan.length ? '确认写回' : '重新授权' }}
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.derp-plan {
  margin: 0 0 14px;
  padding-left: 18px;
}
</style>
