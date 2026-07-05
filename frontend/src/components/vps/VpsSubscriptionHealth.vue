<script setup lang="ts">
import StatusBadge from '@/components/shared/StatusBadge.vue'
import type { VpsServerRecord } from '@/types'

const props = defineProps<{
  server: VpsServerRecord | null
}>()

function publicSubscription() {
  const detected = props.server?.install_config?.detected
  const value = detected && typeof detected === 'object' ? detected.public_subscription : null
  return value && typeof value === 'object' ? value as Record<string, any> : null
}

function blockedRefsText() {
  const refs = publicSubscription()?.blocked_refs
  return Array.isArray(refs) && refs.length ? refs.map((item: any) => `${item.value}=${item.count}`).join('、') : '无'
}

function displayValue(value: unknown, fallback = '--') {
  return value === null || value === undefined || value === '' ? fallback : value
}
</script>

<template>
  <section class="vps-subscription-health">
    <div class="panel-header panel-header-tight">
      <h3 class="panel-title">公共订阅</h3>
      <StatusBadge :status="publicSubscription()?.status || server?.subscription_status || 'unchecked'" />
    </div>
    <div class="detail-grid detail-grid-compact" style="padding: 0">
      <div>
        <span class="meta-label">订阅入口</span>
        <strong>{{ server?.subscription_url_masked || server?.subscription_url || '--' }}</strong>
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
        <span class="meta-label">风险引用</span>
        <strong>{{ blockedRefsText() }}</strong>
      </div>
    </div>
  </section>
</template>
