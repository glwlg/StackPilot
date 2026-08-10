<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { Eye, EyeOff, ServerCog } from 'lucide-vue-next'
import { useAuthStore } from '@/stores/auth'
import { formatError } from '@/services/api'

const router = useRouter()
const auth = useAuthStore()
const email = ref('admin@stackpilot.local')
const displayName = ref('管理员')
const password = ref('')
const confirmPassword = ref('')
const showPasswords = ref(false)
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
      <div class="brand auth-brand">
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

      <div class="field auth-field">
        <label for="bootstrap-email">邮箱</label>
        <input id="bootstrap-email" v-model="email" class="input" autocomplete="username" />
      </div>
      <div class="field auth-field">
        <label for="bootstrap-display-name">显示名称</label>
        <input id="bootstrap-display-name" v-model="displayName" class="input" autocomplete="name" />
      </div>
      <div class="field auth-field">
        <label for="bootstrap-password">密码</label>
        <div class="password-control">
          <input id="bootstrap-password" v-model="password" class="input" :type="showPasswords ? 'text' : 'password'" autocomplete="new-password" minlength="8" />
          <button class="password-toggle" type="button" :aria-label="showPasswords ? '隐藏密码' : '显示密码'" @click="showPasswords = !showPasswords">
            <EyeOff v-if="showPasswords" :size="16" />
            <Eye v-else :size="16" />
          </button>
        </div>
      </div>
      <div class="field auth-field">
        <label for="bootstrap-password-confirm">确认密码</label>
        <div class="password-control">
          <input id="bootstrap-password-confirm" v-model="confirmPassword" class="input" :type="showPasswords ? 'text' : 'password'" autocomplete="new-password" minlength="8" />
          <button class="password-toggle" type="button" :aria-label="showPasswords ? '隐藏密码' : '显示密码'" @click="showPasswords = !showPasswords">
            <EyeOff v-if="showPasswords" :size="16" />
            <Eye v-else :size="16" />
          </button>
        </div>
      </div>

      <div v-if="error" class="alert alert-danger auth-error">{{ error }}</div>
      <button class="btn btn-primary auth-submit" type="submit" :disabled="submitting">
        {{ submitting ? '初始化中' : '完成初始化' }}
      </button>
    </form>
  </main>
</template>
