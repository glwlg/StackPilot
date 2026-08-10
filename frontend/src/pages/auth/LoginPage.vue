<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { Eye, EyeOff, LogIn, ShieldCheck } from 'lucide-vue-next'
import { useAuthStore } from '@/stores/auth'
import { formatError } from '@/services/api'

const router = useRouter()
const auth = useAuthStore()
const email = ref('admin@stackpilot.local')
const password = ref('')
const showPassword = ref(false)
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
      <div class="brand auth-brand">
        <div class="brand-mark">
          <ShieldCheck :size="18" />
        </div>
        <div class="brand-title">
          <strong>StackPilot</strong>
          <span>服务器管理中枢</span>
        </div>
      </div>
      <h1 class="auth-title">登录工作台</h1>
      <p class="auth-copy">管理服务器、Docker、应用与文件，统一目标上下文。</p>

      <div class="field auth-field">
        <label for="login-email">邮箱</label>
        <input id="login-email" v-model="email" class="input" autocomplete="username" />
      </div>
      <div class="field auth-field">
        <label for="login-password">密码</label>
        <div class="password-control">
          <input id="login-password" v-model="password" class="input" :type="showPassword ? 'text' : 'password'" autocomplete="current-password" />
          <button class="password-toggle" type="button" :aria-label="showPassword ? '隐藏密码' : '显示密码'" @click="showPassword = !showPassword">
            <EyeOff v-if="showPassword" :size="16" />
            <Eye v-else :size="16" />
          </button>
        </div>
      </div>

      <div v-if="error" class="alert alert-danger auth-error">{{ error }}</div>
      <button class="btn btn-primary auth-submit" type="submit" :disabled="submitting">
        <LogIn :size="16" />
        {{ submitting ? '登录中…' : '登录' }}
      </button>
    </form>
  </main>
</template>
