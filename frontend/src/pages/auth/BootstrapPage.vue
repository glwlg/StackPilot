<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { Eye, EyeOff, Layers, Server, ShieldCheck } from 'lucide-vue-next'
import BrandMark from '@/components/shared/BrandMark.vue'
import ThemeToggle from '@/components/shared/ThemeToggle.vue'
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
    <div class="auth-theme-corner">
      <ThemeToggle />
    </div>
    <div class="auth-shell">
      <section class="auth-showcase" aria-label="首次初始化说明">
        <div class="auth-showcase-top">
          <div class="auth-lockup">
            <BrandMark :size="44" />
            <div class="auth-lockup-text">
              <strong>StackPilot</strong>
              <span>首次初始化</span>
            </div>
          </div>
          <p class="auth-showcase-lead">
            配置首个管理员身份以启用服务器接入、Compose 应用编排与受控运维审计。
          </p>
        </div>

        <ul class="auth-pillars">
          <li>
            <Layers :size="18" aria-hidden="true" />
            <div>
              <strong>零外部依赖本地运行</strong>
              <span>所有状态持久化至本地数据库与受控工作目录。</span>
            </div>
          </li>
          <li>
            <Server :size="18" aria-hidden="true" />
            <div>
              <strong>本机与远程节点统一纳管</strong>
              <span>支持本机 Docker Socket 及多台 SSH 服务器接入。</span>
            </div>
          </li>
          <li>
            <ShieldCheck :size="18" aria-hidden="true" />
            <div>
              <strong>高风险操作二次确认</strong>
              <span>停服、更新、删除与配置写回均提供差异预览和回滚保护。</span>
            </div>
          </li>
        </ul>
      </section>

      <form class="auth-panel" @submit.prevent="submit">
        <div class="auth-mobile-brand">
          <BrandMark :size="36" />
          <div class="brand-title">
            <strong>StackPilot</strong>
            <span>首次初始化</span>
          </div>
        </div>
        <h1 class="auth-title">创建管理员账号</h1>
        <p class="auth-copy">管理员用于登录 StackPilot、部署应用和执行受控运维操作。</p>

        <div class="field auth-field">
          <label for="bootstrap-email">邮箱</label>
          <input id="bootstrap-email" v-model="email" class="input" type="email" required autocomplete="username" />
        </div>
        <div class="field auth-field">
          <label for="bootstrap-display-name">显示名称</label>
          <input id="bootstrap-display-name" v-model="displayName" class="input" required autocomplete="name" />
        </div>
        <div class="field auth-field">
          <label for="bootstrap-password">密码</label>
          <div class="password-control">
            <input id="bootstrap-password" v-model="password" class="input" :type="showPasswords ? 'text' : 'password'" required autocomplete="new-password" minlength="8" />
            <button class="password-toggle" type="button" :aria-label="showPasswords ? '隐藏密码' : '显示密码'" @click="showPasswords = !showPasswords">
              <EyeOff v-if="showPasswords" :size="16" aria-hidden="true" />
              <Eye v-else :size="16" aria-hidden="true" />
            </button>
          </div>
        </div>
        <div class="field auth-field">
          <label for="bootstrap-password-confirm">确认密码</label>
          <div class="password-control">
            <input id="bootstrap-password-confirm" v-model="confirmPassword" class="input" :type="showPasswords ? 'text' : 'password'" required autocomplete="new-password" minlength="8" />
            <button class="password-toggle" type="button" :aria-label="showPasswords ? '隐藏密码' : '显示密码'" @click="showPasswords = !showPasswords">
              <EyeOff v-if="showPasswords" :size="16" aria-hidden="true" />
              <Eye v-else :size="16" aria-hidden="true" />
            </button>
          </div>
        </div>

        <div v-if="error" class="alert alert-danger auth-error">{{ error }}</div>
        <button class="btn btn-primary auth-submit" type="submit" :disabled="submitting">
          {{ submitting ? '初始化中…' : '完成初始化' }}
        </button>
      </form>
    </div>
  </main>
</template>
