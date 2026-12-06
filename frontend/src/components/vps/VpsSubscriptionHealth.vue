<script setup lang="ts">
import { ref, watch } from 'vue'
import { Copy, Eye, Loader2 } from 'lucide-vue-next'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { VpsServerRecord } from '@/types'

const props = defineProps<{
  server: VpsServerRecord | null
}>()

const fullUrl = ref('')
const loadingFullUrl = ref(false)
const copyingUrl = ref(false)
const subscriptionMessage = ref('')
const subscriptionError = ref('')

function publicSubscription() {
  const detected = props.server?.install_config?.detected
  const value = detected && typeof detected === 'object' ? detected.public_subscription : null
  return value && typeof value === 'object' ? value as Record<string, any> : null
}

function blockedRefsText() {
  const refs = publicSubscription()?.blocked_refs
  return Array.isArray(refs) && refs.length ? refs.map((item: any) => `${item.value}：${item.count} 个节点`).join('、') : '无'
}

function subscriptionWarningText() {
  const subscription = publicSubscription()
  if (subscription?.status !== 'warning') return ''
  if (Array.isArray(subscription.blocked_refs) && subscription.blocked_refs.length) {
    return `这些节点链接仍包含已加入屏蔽列表的域名：${blockedRefsText()}。`
  }
  return String(subscription.error || '公共订阅检查发现异常')
}

function displayValue(value: unknown, fallback = '--') {
  return value === null || value === undefined || value === '' ? fallback : value
}

function maskedSubscriptionUrl() {
  return props.server?.subscription_url_masked || props.server?.subscription_url || ''
}

async function loadFullUrl() {
  if (fullUrl.value) return fullUrl.value
  if (!props.server) return ''
  loadingFullUrl.value = true
  subscriptionMessage.value = ''
  subscriptionError.value = ''
  try {
    const result = await stackpilotApi.vpsSubscriptionUrl(props.server.id)
    fullUrl.value = result.url
    subscriptionMessage.value = '完整链接已显示'
    return result.url
  } catch (err) {
    subscriptionError.value = formatError(err)
    return ''
  } finally {
    loadingFullUrl.value = false
  }
}

async function copySubscriptionUrl() {
  copyingUrl.value = true
  subscriptionMessage.value = ''
  subscriptionError.value = ''
  try {
    const url = await loadFullUrl()
    if (!url) return
    if (!navigator.clipboard) {
      subscriptionError.value = '剪贴板不可用'
      return
    }
    await navigator.clipboard.writeText(url)
    subscriptionMessage.value = '订阅链接已复制'
  } catch (err) {
    subscriptionError.value = formatError(err) || '剪贴板写入失败'
  } finally {
    copyingUrl.value = false
  }
}

watch(
  () => props.server?.id,
  () => {
    fullUrl.value = ''
    subscriptionMessage.value = ''
    subscriptionError.value = ''
  },
)
</script>

<template>
  <section class="vps-subscription-health">
    <div class="panel-header panel-header-tight">
      <h3 class="panel-title">公共订阅</h3>
      <StatusBadge :status="publicSubscription()?.status || server?.subscription_status || 'unchecked'" />
    </div>
    <div class="detail-grid detail-grid-compact" style="padding: 0">
      <div class="vps-subscription-url-row">
        <span class="meta-label">订阅入口</span>
        <strong class="vps-subscription-url-value">{{ fullUrl || maskedSubscriptionUrl() || '--' }}</strong>
        <div class="vps-subscription-actions">
          <button class="btn btn-small" type="button" :disabled="!server || loadingFullUrl" @click="loadFullUrl">
            <Loader2 v-if="loadingFullUrl" :size="14" class="spin-icon" />
            <Eye v-else :size="14" />
            {{ loadingFullUrl ? '读取中' : fullUrl ? '已显示' : '显示完整链接' }}
          </button>
          <button class="btn btn-small" type="button" :disabled="!server || copyingUrl || loadingFullUrl" @click="copySubscriptionUrl">
            <Loader2 v-if="copyingUrl" :size="14" class="spin-icon" />
            <Copy v-else :size="14" />
            {{ copyingUrl ? '复制中' : '复制订阅链接' }}
          </button>
        </div>
        <p v-if="subscriptionMessage || subscriptionError" class="vps-subscription-feedback" :class="{ 'vps-subscription-feedback-error': subscriptionError }">
          {{ subscriptionError || subscriptionMessage }}
        </p>
      </div>
      <div>
        <span class="meta-label">HTTP</span>
        <strong>{{ displayValue(publicSubscription()?.http_status) }}</strong>
      </div>
      <div>
        <span class="meta-label">节点</span>
        <strong>{{ publicSubscription()?.node_count ?? server?.subscription_total ?? '--' }}</strong>
      </div>
      <div>
        <span class="meta-label">预期地址引用</span>
        <strong>{{ displayValue(publicSubscription()?.expected_refs) }}</strong>
      </div>
      <div>
        <span class="meta-label">预期地址</span>
        <strong>{{ server?.expected_node_host || publicSubscription()?.expected_node_host || '--' }}</strong>
      </div>
      <div>
        <span class="meta-label">屏蔽域名命中</span>
        <strong>{{ blockedRefsText() }}</strong>
      </div>
      <div v-if="subscriptionWarningText()" class="vps-subscription-url-row">
        <p class="vps-subscription-feedback vps-subscription-feedback-error">{{ subscriptionWarningText() }}</p>
      </div>
    </div>
  </section>
</template>
