<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { LogIn, ShieldCheck } from 'lucide-vue-next'
import { useAuthStore } from '@/stores/auth'
import { formatError } from '@/services/api'

const router = useRouter()
const auth = useAuthStore()
const email = ref('admin@stackpilot.local')
const password = ref('')
const error = ref('')
const submitting = ref(false)

async function submit() {
  error.value = ''
  submitting.value = true
  try {
    await auth.login({ email: email.value, password: password.value })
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
          <ShieldCheck :size="21" />
        </div>
        <div class="brand-title">
          <strong>StackPilot</strong>
          <span>服务器管理中枢</span>
        </div>
      </div>
      <h1 class="auth-title">登录</h1>
      <p class="auth-copy">进入服务器、Docker、应用和文件管理工作台。</p>

      <div class="field">
        <label>邮箱</label>
        <input v-model="email" class="input" autocomplete="username" />
      </div>
      <div class="field" style="margin-top: 14px">
        <label>密码</label>
        <input v-model="password" class="input" type="password" autocomplete="current-password" />
      </div>

      <div v-if="error" class="alert alert-danger" style="margin-top: 16px">{{ error }}</div>
      <button class="btn btn-primary" type="submit" style="width: 100%; margin-top: 20px" :disabled="submitting">
        <LogIn :size="17" />
        {{ submitting ? '登录中' : '登录' }}
      </button>
    </form>
  </main>
</template>
