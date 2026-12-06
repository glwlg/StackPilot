<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { Eye, EyeOff, Layers, LogIn, Server, ShieldCheck } from 'lucide-vue-next'
import BrandMark from '@/components/shared/BrandMark.vue'
import ThemeToggle from '@/components/shared/ThemeToggle.vue'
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
    <div class="auth-theme-corner">
      <ThemeToggle />
    </div>
    <div class="auth-shell">
      <section class="auth-showcase" aria-label="产品概览">
        <div class="auth-showcase-top">
          <div class="auth-lockup">
            <BrandMark :size="44" />
            <div class="auth-lockup-text">
              <strong>StackPilot</strong>
              <span>基础设施控制平面</span>
            </div>
          </div>
          <p class="auth-showcase-lead">
            面向自托管服务器、Docker Compose 栈与容器应用的统一编排控制台。
          </p>
        </div>

        <ul class="auth-pillars">
          <li>
            <Layers :size="18" aria-hidden="true" />
            <div>
              <strong>Compose 全生命周期托管</strong>
              <span>统一接管配置校验、拉取更新、日志排查与受控启停。</span>
            </div>
          </li>
          <li>
            <Server :size="18" aria-hidden="true" />
            <div>
              <strong>多节点上下文与实时遥测</strong>
              <span>随时切换单机或集群视角，掌握 CPU、内存、磁盘与容器健康。</span>
            </div>
          </li>
          <li>
            <ShieldCheck :size="18" aria-hidden="true" />
            <div>
              <strong>应用实例与备份可追溯</strong>
              <span>集中管理应用入口、数据卷快照与系统服务变更记录。</span>
            </div>
          </li>
        </ul>
      </section>

      <form class="auth-panel" @submit.prevent="submit">
        <div class="auth-mobile-brand">
          <BrandMark :size="36" />
          <div class="brand-title">
            <strong>StackPilot</strong>
            <span>基础设施控制平面</span>
          </div>
        </div>

        <h1 class="auth-title">登录控制台</h1>
        <p class="auth-copy">使用管理员凭据进入当前节点工作台。</p>

        <div class="field auth-field">
          <label for="login-email">邮箱</label>
          <input
            id="login-email"
            v-model="email"
            class="input"
            type="email"
            required
            autocomplete="username"
            placeholder="admin@stackpilot.local"
          />
        </div>
        <div class="field auth-field">
          <label for="login-password">密码</label>
          <div class="password-control">
            <input
              id="login-password"
              v-model="password"
              class="input"
              :type="showPassword ? 'text' : 'password'"
              required
              autocomplete="current-password"
              placeholder="输入登录密码"
            />
            <button
              class="password-toggle"
              type="button"
              :aria-label="showPassword ? '隐藏密码' : '显示密码'"
              @click="showPassword = !showPassword"
            >
              <EyeOff v-if="showPassword" :size="16" aria-hidden="true" />
              <Eye v-else :size="16" aria-hidden="true" />
            </button>
          </div>
        </div>

        <div v-if="error" class="alert alert-danger auth-error">{{ error }}</div>
        <button class="btn btn-primary auth-submit" type="submit" :disabled="submitting">
          <LogIn :size="16" aria-hidden="true" />
          {{ submitting ? '登录中…' : '登录工作台' }}
        </button>
      </form>
    </div>
  </main>
</template>
