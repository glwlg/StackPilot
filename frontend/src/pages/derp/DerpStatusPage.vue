<script setup lang="ts">
import StatusBadge from '@/components/shared/StatusBadge.vue'
import { formatDate } from '@/components/shared/Formatters'
import DerpIsolation from '@/components/derp/DerpIsolation.vue'
import DerpShell from '@/components/derp/DerpShell.vue'
import { identityLabel, portLabel, reachLabel, relayLabel, serviceLabel, serviceTone } from '@/components/derp/labels'
import { useDerp } from '@/composables/useDerp'

const { relay } = useDerp()

function service(unit: string) {
  return relay.value?.services[unit] || { active: 'unknown', sub: '', error: '' }
}
</script>

<template>
  <DerpShell title="中继状态" description="公网地址、端口、服务和最近检查结果。">
    <template v-if="relay">
      <div v-if="relay.compare_status === '无法核对'" class="alert alert-warning">无法核对。{{ relay.compare_detail }}</div>
      <div v-else-if="relay.compare_status === 'pending'" class="alert alert-warning">
        {{ relay.compare_detail }}
        <RouterLink to="/derp/changes">去确认</RouterLink>
      </div>
      <div v-if="relay.deploy_status === 'failed'" class="alert alert-danger">
        最近一次白名单下发失败。
        <RouterLink to="/derp/records">查看记录</RouterLink>
      </div>
      <div v-if="relay.open_alert_count" class="alert alert-warning">
        {{ relay.open_alert_count }} 条未处理提醒。
        <RouterLink to="/derp/records">查看提醒</RouterLink>
      </div>

      <section class="panel">
        <div class="panel-header">
          <h2 class="panel-title">{{ relay.public_host }}</h2>
          <span class="muted">最近检查 {{ formatDate(relay.last_checked_at) }}</span>
        </div>
        <div class="panel-body">
          <div class="table-shell">
            <table class="table table-compact">
              <tbody>
                <tr><th>服务器</th><td>{{ relay.server_name }} · {{ relay.server_host }}<template v-if="relay.server_port">:{{ relay.server_port }}</template></td></tr>
                <tr><th>DERP 端口</th><td>{{ relay.derp_port }}</td></tr>
                <tr><th>STUN 端口</th><td>{{ relay.stun_port }}</td></tr>
                <tr><th>白名单设备</th><td>{{ relay.device_count }}<template v-if="relay.revoked_count"> · 已撤销 {{ relay.revoked_count }}</template></td></tr>
                <tr><th>白名单文件</th><td class="mono">{{ relay.whitelist_path }}</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <div class="derp-status-grid">
        <section class="panel">
          <div class="panel-header">
            <h2 class="panel-title">端口</h2>
            <StatusBadge :status="relay.ports.status" :label="portLabel(relay.ports.status)" />
          </div>
          <div class="panel-body stack-sm">
            <p>{{ relay.ports.detail }}</p>
            <p class="muted">DERP {{ relay.derp_port }} · {{ reachLabel(relay.ports.derp_tcp) }}</p>
            <p class="muted">STUN {{ relay.stun_port }} · {{ reachLabel(relay.ports.stun_udp) }}</p>
          </div>
        </section>
        <section class="panel">
          <div class="panel-header">
            <h2 class="panel-title">身份校验</h2>
            <StatusBadge :status="relay.identity.status" :label="identityLabel(relay.identity.status)" />
          </div>
          <div class="panel-body">
            <p>{{ relay.identity.detail }}</p>
          </div>
        </section>
        <section class="panel">
          <div class="panel-header">
            <h2 class="panel-title">中继通信</h2>
            <StatusBadge :status="relay.relay.status" :label="relayLabel(relay.relay.status)" />
          </div>
          <div class="panel-body">
            <p>{{ relay.relay.detail }}</p>
          </div>
        </section>
      </div>

      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">服务</h2></div>
        <div class="table-shell">
          <table class="table table-compact">
            <thead><tr><th>服务</th><th>状态</th><th>详情</th></tr></thead>
            <tbody>
              <tr v-for="unit in [relay.derper_unit, relay.admission_unit]" :key="unit">
                <td class="mono">{{ unit }}</td>
                <td><StatusBadge :status="serviceTone(service(unit).active)" :label="serviceLabel(service(unit).active)" /></td>
                <td>{{ service(unit).error || service(unit).sub || '--' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <DerpIsolation />
    </template>
  </DerpShell>
</template>

<style scoped>
.derp-status-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 16px;
}
@media (max-width: 900px) {
  .derp-status-grid {
    grid-template-columns: 1fr;
  }
}
</style>
