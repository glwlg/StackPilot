<script setup lang="ts">
import { CheckCircle2 } from 'lucide-vue-next'
import VpsSniEditor from '@/components/vps/VpsSniEditor.vue'
import { protocolOptions } from '@/components/vps/protocolLabels'
import type { VpsInstallPlan, VpsServerRecord } from '@/types'
import type { MaintenanceInstallConfig } from './maintenanceTypes'

const props = defineProps<{
  server: VpsServerRecord | null
  config: MaintenanceInstallConfig
  plan: VpsInstallPlan | null
  riskConfirmed: boolean
  busy: boolean
  sniBusy: boolean
  saving: boolean
  detectedNodeCount: number
}>()
const emit = defineEmits<{
  'update:riskConfirmed': [value: boolean]
  preview: []
  install: []
  'update-sni': [value: string]
}>()
function toggleProtocol(protocol: string) {
  if (props.config.protocols.includes(protocol)) {
    if (props.config.protocols.length > 1) props.config.protocols = props.config.protocols.filter((item) => item !== protocol)
    return
  }
  if (protocol === 'VLESS King') {
    if (props.config.web_entry === 'disabled') props.config.web_entry = 'built-in'
    if (props.config.subscription_scheme === 'http') props.config.subscription_scheme = 'https'
  }
  props.config.protocols = [...props.config.protocols, protocol]
}
</script>

<template>
  <div class="maintenance-config-body">
    <div class="maintenance-config-heading">
      <div>
        <h3>Sing-Box-Plus 配置</h3>
        <p v-if="detectedNodeCount">已检测到 {{ detectedNodeCount }} 个节点</p>
      </div>
      <select v-model="config.template" class="select maintenance-template" aria-label="配置模板" :disabled="busy">
        <option value="balanced">推荐组合</option>
        <option value="compatibility">兼容优先</option>
        <option value="performance">性能优先</option>
      </select>
    </div>
    <div class="maintenance-config-grid">
      <div class="field">
        <label for="maintenance-node-name">节点名称</label>
        <input id="maintenance-node-name" v-model="config.node_name" class="input" maxlength="32" placeholder="Tokyo-01" :disabled="busy" />
      </div>
      <div class="field">
        <label for="maintenance-region">区域标签</label>
        <input id="maintenance-region" v-model="config.region_label" class="input" placeholder="JP · 日本东京" :disabled="busy" />
      </div>
      <VpsSniEditor v-model="config.sni" :server-id="server?.id" :server-name="server?.name" :disabled="busy" :busy="sniBusy" @confirm="$emit('update-sni', $event)" />
      <div class="field">
        <label for="maintenance-subscription-domain">订阅域名</label>
        <input id="maintenance-subscription-domain" v-model="config.subscription_domain" class="input" placeholder="sub.example.com" :disabled="busy" />
      </div>
      <div class="field">
        <label for="maintenance-subscription-scheme">订阅协议</label>
        <select id="maintenance-subscription-scheme" v-model="config.subscription_scheme" class="select" :disabled="busy">
          <option value="">按远端配置</option><option value="http" :disabled="config.protocols.includes('VLESS King')">http</option><option value="https">https</option>
        </select>
      </div>
      <div class="field">
        <label for="maintenance-expected-host">预期节点地址</label>
        <input id="maintenance-expected-host" v-model="config.expected_node_host" class="input" placeholder="VPS IP 或节点域名" :disabled="busy" />
      </div>
      <div class="field maintenance-config-wide">
        <label>协议组合</label>
        <div class="segmented segmented-protocols">
          <button v-for="protocol in protocolOptions" :key="protocol.value" type="button" :disabled="busy" :aria-pressed="config.protocols.includes(protocol.value)" :class="{ active: config.protocols.includes(protocol.value) }" @click="toggleProtocol(protocol.value)">{{ protocol.label }}</button>
        </div>
        <p v-if="!config.protocols.length" class="field-hint">请选择至少一种协议。</p>
        <p v-if="config.protocols.includes('VLESS King')" class="field-hint">VR 443：VLESS + Reality + Vision，使用订阅域名与 TCP 443；需直连本机并开放 80/443 端口。</p>
      </div>
      <div class="field">
        <label>WARP</label>
        <button class="switch-button" type="button" :disabled="busy" :class="{ active: config.warp_enabled }" :aria-pressed="config.warp_enabled" @click="config.warp_enabled = !config.warp_enabled">
          <span />{{ config.warp_enabled ? '启用' : '停用' }}
        </button>
      </div>
      <div class="field maintenance-config-wide">
        <label>Web 入口</label>
        <div class="segmented segmented-entry">
          <button type="button" :disabled="busy || config.protocols.includes('VLESS King')" :class="{ active: config.web_entry === 'disabled' }" @click="config.web_entry = 'disabled'">不使用</button>
          <button type="button" :disabled="busy" :class="{ active: config.web_entry === 'built-in' }" @click="config.web_entry = 'built-in'">内置面板</button>
          <button type="button" :disabled="busy" :class="{ active: config.web_entry === 'custom' }" @click="config.web_entry = 'custom'">自定义面板</button>
        </div>
      </div>
    </div>
    <div v-if="plan" class="maintenance-plan" :class="{ 'maintenance-plan-warning': plan.risk_items.length }">
      <strong><CheckCircle2 :size="16" />安装预检</strong>
      <ul v-if="plan.risk_items.length"><li v-for="item in plan.risk_items" :key="item.message">{{ item.message }}</li></ul>
      <p v-else>未发现阻断项</p>
    </div>
    <div class="maintenance-config-actions">
      <button class="btn" type="button" :disabled="!server || !config.protocols.length || busy" @click="$emit('preview')">{{ saving ? '预检中' : '预检安装计划' }}</button>
      <label><input type="checkbox" :checked="riskConfirmed" :disabled="busy || !plan" @change="$emit('update:riskConfirmed', ($event.target as HTMLInputElement).checked)" />已确认远端变更风险</label>
      <button class="btn btn-primary" type="button" :disabled="!server || !plan || !riskConfirmed || !config.protocols.length || busy" @click="$emit('install')">创建安装任务</button>
    </div>
  </div>
</template>

<style scoped>
.maintenance-config-body { padding: 18px 20px 20px; }
.maintenance-config-heading { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 16px; }
.maintenance-config-heading h3 { margin: 0; font-size: 14px; }
.maintenance-config-heading p { margin: 4px 0 0; color: var(--muted); font-size: 12px; }
.maintenance-template { max-width: 170px; }
.maintenance-config-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 15px; }
.maintenance-config-wide { grid-column: 1 / -1; }
.maintenance-plan { margin-top: 16px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 7px; background: var(--surface-soft); font-size: 12px; }
.maintenance-plan-warning { border-color: rgba(217,119,6,.3); background: var(--amber-soft); }
.maintenance-plan strong { display: flex; align-items: center; gap: 6px; }
.maintenance-plan ul { margin: 8px 0 0; padding-left: 20px; }
.maintenance-plan p { margin: 6px 0 0; }
.maintenance-config-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-top: 18px; }
.maintenance-config-actions label { display: inline-flex; align-items: center; gap: 6px; color: var(--text); font-size: 12px; }
.maintenance-config-actions .btn-primary { margin-left: auto; }
@media (max-width: 900px) { .maintenance-config-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 600px) { .maintenance-config-grid { grid-template-columns: 1fr; } .maintenance-config-actions .btn-primary { margin-left: 0; } }
</style>
