<script setup lang="ts">
import { visibleText } from '@/components/derp/labels'
import type { DerpKeyState } from '@/types'

defineProps<{
  before?: DerpKeyState | Record<string, unknown> | null
  after?: DerpKeyState | Record<string, unknown> | null
}>()

const rows = [
  ['name', '名称'],
  ['fingerprint', '公钥指纹'],
  ['public_key', '公钥'],
  ['ipv4', 'Tailscale IPv4'],
  ['ipv6', 'Tailscale IPv6'],
  ['authorization', '授权'],
  ['device_count', '设备数量'],
] as const

function cell(source: Record<string, unknown> | null | undefined, key: string) {
  if (!source || !(key in source)) return '--'
  return visibleText(source[key])
}
</script>

<template>
  <div class="table-shell">
    <table class="table table-compact">
      <thead>
        <tr><th>项目</th><th>变更前</th><th>变更后</th></tr>
      </thead>
      <tbody>
        <tr v-for="[key, label] in rows" :key="key">
          <td>{{ label }}</td>
          <td class="mono">{{ cell(before as Record<string, unknown> | null, key) }}</td>
          <td class="mono">{{ cell(after as Record<string, unknown> | null, key) }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
