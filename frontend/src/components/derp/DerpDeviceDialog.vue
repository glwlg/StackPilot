<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { privateKeyError } from '@/components/derp/labels'
import { useDerp } from '@/composables/useDerp'
import type { DerpDevice, DerpPlanStep } from '@/types'

const props = defineProps<{
  open: boolean
  device?: DerpDevice | null
}>()
const emit = defineEmits<{ close: []; done: [] }>()
const { busy, error, notice, addDevice, updateDevice } = useDerp()
const form = reactive({ name: '', public_key: '', ipv4: '', ipv6: '' })
const plan = ref<DerpPlanStep[]>([])
const warning = ref('')

watch(
  () => props.open,
  (open) => {
    if (!open) return
    error.value = ''
    plan.value = []
    warning.value = ''
    form.name = props.device?.name || ''
    form.public_key = props.device?.public_key || ''
    form.ipv4 = props.device?.ipv4 || ''
    form.ipv6 = props.device?.ipv6 || ''
  },
)

function dirty() {
  plan.value = []
  warning.value = ''
}

async function submit(confirm: boolean) {
  const blocked = privateKeyError(form.public_key)
  if (blocked) {
    error.value = blocked
    return
  }
  if (!form.name.trim() || !form.public_key.trim()) {
    error.value = '需要填写设备名称和公钥'
    return
  }
  const payload = {
    name: form.name.trim(),
    public_key: form.public_key.trim(),
    ipv4: form.ipv4.trim(),
    ipv6: form.ipv6.trim(),
    confirm,
  }
  try {
    const result = props.device ? await updateDevice(props.device.id, payload) : await addDevice(payload)
    if (result.needs_confirmation) {
      plan.value = result.plan || []
      warning.value = result.warning || ''
      return
    }
    notice.value = result.task ? '白名单已下发，没有重启 DERP 服务' : '已更新，没有改写白名单文件'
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
    <section class="modal" role="dialog" aria-modal="true" :aria-label="device ? '更新设备' : '添加设备'">
      <h2>{{ device ? '更新设备' : '添加设备' }}</h2>
      <p>只填写设备公钥。确认后写入白名单，不会重启 DERP 服务。</p>
      <div v-if="error" class="alert alert-danger">{{ error }}</div>
      <div v-if="warning" class="alert alert-warning">{{ warning }}</div>
      <div class="form-grid">
        <div class="field">
          <label>设备名称</label>
          <input v-model="form.name" class="input" @input="dirty" />
        </div>
        <div class="field">
          <label>Tailscale IPv4</label>
          <input v-model="form.ipv4" class="input" placeholder="100.64.0.1" @input="dirty" />
        </div>
        <div class="field">
          <label>Tailscale IPv6</label>
          <input v-model="form.ipv6" class="input" placeholder="fd7a:115c:a1e0::1" @input="dirty" />
        </div>
        <div class="field" style="grid-column: 1 / -1">
          <label>公钥</label>
          <textarea v-model="form.public_key" class="textarea" rows="4" autocomplete="off" spellcheck="false" placeholder="nodekey:" @input="dirty" />
        </div>
      </div>
      <ol v-if="plan.length" class="derp-plan">
        <li v-for="step in plan" :key="step.label"><strong>{{ step.label }}</strong> {{ step.detail }}</li>
      </ol>
      <div class="modal-actions">
        <button class="btn" type="button" :disabled="busy" @click="close">取消</button>
        <button class="btn btn-primary" type="button" :disabled="busy" @click="submit(plan.length > 0)">
          {{ busy ? '处理中' : plan.length ? '确认写入' : device ? '保存' : '添加' }}
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.derp-plan {
  margin: 14px 0;
  padding-left: 18px;
}
.textarea {
  min-height: 96px;
}
</style>
