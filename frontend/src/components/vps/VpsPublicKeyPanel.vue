<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { Copy, KeyRound } from 'lucide-vue-next'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useAuthStore } from '@/stores/auth'
import type { ServerPublicKey } from '@/types'

const props = defineProps<{ serverId: number; configured: boolean; loading: boolean }>()
const auth = useAuthStore()
const publicKey = ref<ServerPublicKey | null>(null)
const keyField = ref<HTMLTextAreaElement | null>(null)
const fetching = ref(false)
const message = ref('')
const error = ref('')
let generation = 0

async function showKey() {
  const current = ++generation
  fetching.value = true
  error.value = ''
  message.value = ''
  try {
    const result = await stackpilotApi.credentialPublicKey(props.serverId)
    if (current === generation) publicKey.value = result
  } catch (err) {
    if (current === generation) error.value = formatError(err)
  } finally {
    if (current === generation) fetching.value = false
  }
}

function copyKey() {
  if (!keyField.value) return
  message.value = ''
  error.value = ''
  keyField.value.focus()
  keyField.value.select()
  try {
    if (!document.execCommand('copy')) throw new Error('copy failed')
    message.value = '公钥已复制'
  } catch {
    error.value = '复制失败，请手动选择并复制公钥'
  }
}

watch(() => props.serverId, () => {
  generation++
  publicKey.value = null
  fetching.value = false
  message.value = ''
  error.value = ''
})
onBeforeUnmount(() => { generation++ })
</script>

<template>
  <section v-if="auth.user?.role === 'admin'" class="public-key-panel">
    <div class="public-key-heading">
      <strong><KeyRound :size="16" />SSH 登录公钥</strong>
      <button v-if="!publicKey" class="btn btn-small" type="button" :disabled="loading || fetching || !configured" @click="showKey">
        {{ fetching ? '读取中' : '查看公钥' }}
      </button>
      <button v-else class="btn btn-small" type="button" @click="copyKey"><Copy :size="14" />复制公钥</button>
    </div>
    <template v-if="publicKey">
      <label :for="`ssh-public-key-${serverId}`">SSH 用户：{{ publicKey.username }}</label>
      <textarea :id="`ssh-public-key-${serverId}`" ref="keyField" class="input mono public-key-text" readonly rows="3" :value="publicKey.public_key" />
      <p class="mono public-key-fingerprint">公钥指纹：{{ publicKey.fingerprint }}</p>
      <p>在 {{ publicKey.username }} 用户下，将公钥添加到 ~/.ssh/authorized_keys，然后重新检测。</p>
    </template>
    <p v-if="message" class="public-key-success" role="status">{{ message }}</p>
    <p v-if="error" class="public-key-error" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.public-key-panel { display: grid; gap: 8px; min-width: 0; padding-top: 12px; border-top: 1px solid var(--line); }
.public-key-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.public-key-heading strong { display: flex; align-items: center; gap: 6px; }
.public-key-panel label, .public-key-panel p { margin: 0; font-size: 12px; color: var(--text-secondary); }
.public-key-text { width: 100%; min-height: 68px; resize: vertical; overflow-wrap: anywhere; font-size: 12px; }
.public-key-fingerprint { overflow-wrap: anywhere; }
.public-key-panel .public-key-success { color: var(--success, #16a34a); }
.public-key-panel .public-key-error { color: var(--danger, #dc2626); }
</style>
