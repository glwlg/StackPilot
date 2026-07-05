<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { ServerCog } from 'lucide-vue-next'
import { useAuthStore } from '@/stores/auth'
import { formatError } from '@/services/api'

const router = useRouter()
const auth = useAuthStore()
const email = ref('admin@stackpilot.local')
const displayName = ref('管理员')
const password = ref('')
const confirmPassword = ref('')
const error = ref('')
const submitting = ref(false)

async function submit() {
  error.value = ''
  if (password.value !== confirmPassword.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  submitting.value = true
  try {
    await auth.bootstrap({ email: email.value, display_name: displayName.value, password: password.value })
    router.push('/overview')
  } catch (err) {
    error.value = formatError(err)
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <main class="auth-page">
    <form class="auth-panel" @submit.prevent="submit">
      <div class="brand" style="border: 0; padding: 0; margin-bottom: 20px">
        <div class="brand-mark">
          <ServerCog :size="21" />
        </div>
        <div class="brand-title">
          <strong>StackPilot</strong>
          <span>首次初始化</span>
        </div>
      </div>
      <h1 class="auth-title">创建管理员账号</h1>
      <p class="auth-copy">管理员用于登录 StackPilot、部署应用和执行受控运维操作。</p>

      <div class="field">
        <label>邮箱</label>
        <input v-model="email" class="input" autocomplete="username" />
      </div>
      <div class="field" style="margin-top: 14px">
        <label>显示名称</label>
        <input v-model="displayName" class="input" />
      </div>
      <div class="field" style="margin-top: 14px">
        <label>密码</label>
        <input v-model="password" class="input" type="password" autocomplete="new-password" minlength="8" />
      </div>
      <div class="field" style="margin-top: 14px">
        <label>确认密码</label>
        <input v-model="confirmPassword" class="input" type="password" autocomplete="new-password" minlength="8" />
      </div>

      <div v-if="error" class="alert alert-danger" style="margin-top: 16px">{{ error }}</div>
      <button class="btn btn-primary" type="submit" style="width: 100%; margin-top: 20px" :disabled="submitting">
        {{ submitting ? '初始化中' : '完成初始化' }}
      </button>
    </form>
  </main>
</template>
