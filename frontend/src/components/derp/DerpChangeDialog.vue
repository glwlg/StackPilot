<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import DerpKeyDiff from '@/components/derp/DerpKeyDiff.vue'
import { changeKindLabel } from '@/components/derp/labels'
import { useDerp } from '@/composables/useDerp'
import type { DerpChange, DerpPlanStep } from '@/types'

const props = defineProps<{
  open: boolean
  change?: DerpChange | null
}>()
const emit = defineEmits<{ close: []; done: [] }>()
const { busy, error, notice, confirmChange } = useDerp()
const disconnectNow = ref(false)
const plan = ref<DerpPlanStep[]>([])
const warning = ref('')
const intro = computed(() => {
  const kind = props.change?.kind
  if (kind === 'unknown_device') return '这台设备还没有中继授权。确认后才会加入白名单。'
  if (kind === 'device_removed') return '确认后会撤销这台设备的中继授权。'
  if (kind === 'relogin') return '这台设备重新登录后公钥变了。确认后才会替换授权。'
  return '公钥已变化。确认后才会替换授权。'
})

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
  if (!props.change) return
  try {
    const result = await confirmChange(props.change.id, { confirm, disconnect_now: disconnectNow.value })
    if (result.needs_confirmation) {
      plan.value = result.plan || []
      warning.value = result.warning || ''
      return
    }
    notice.value = disconnectNow.value ? '授权已更新，DERP 服务已短暂重启' : '授权已按确认结果更新'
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
    <section class="modal" role="dialog" aria-modal="true" aria-label="确认公钥变更">
      <h2>{{ change ? changeKindLabel(change.kind) : '确认变更' }}</h2>
      <p>{{ change?.title }}</p>
      <p>{{ intro }}</p>
      <div v-if="error" class="alert alert-danger">{{ error }}</div>
      <DerpKeyDiff v-if="change" :before="change.before" :after="change.after" />
      <label v-if="change?.disconnect_allowed" class="revoke-option">
        <input v-model="disconnectNow" type="checkbox" :disabled="busy" @change="dirty" />
        立即断开
      </label>
      <div v-if="warning" class="alert alert-warning">{{ warning }}</div>
      <p v-if="disconnectNow && !warning" class="alert alert-warning">会短暂重启整个 DERP 服务，当前经过这台中继的连接都会断开。</p>
      <p v-else-if="change?.disconnect_allowed" class="muted">不勾选时，已经建立的连接不会立刻断开。</p>
      <p v-else class="muted">这次更新不会重启 DERP 服务。</p>
      <ol v-if="plan.length" class="derp-plan">
        <li v-for="step in plan" :key="step.label"><strong>{{ step.label }}</strong> {{ step.detail }}</li>
      </ol>
      <div class="modal-actions">
        <button class="btn" type="button" :disabled="busy" @click="close">取消</button>
        <button class="btn btn-primary" type="button" :disabled="busy || !change" @click="submit(plan.length > 0)">
          {{ busy ? '处理中' : plan.length ? '确认更新' : '确认' }}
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
