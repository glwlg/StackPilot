<script setup lang="ts">
import { ref, watch } from 'vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import DerpShell from '@/components/derp/DerpShell.vue'
import { checkLabel, failOpenLabel, identityLabel, portLabel, relayLabel } from '@/components/derp/labels'
import { useDerp } from '@/composables/useDerp'

const { relay, error, notice, busy, isAdmin, saveRegion, runRejectTest, runRelayTest } = useDerp()
const region = ref('')

watch(
  () => relay.value?.derp_region_id,
  (value) => {
    region.value = value ? String(value) : ''
  },
  { immediate: true },
)

async function save() {
  const value = Number(region.value)
  if (!Number.isInteger(value) || value < 1 || value > 65535) {
    error.value = '需要填写 DERP 区域编号'
    return
  }
  try {
    await saveRegion(value)
    notice.value = '区域编号已保存'
  } catch {
    // Shared alert shows the failure.
  }
}

async function rejectTest() {
  try {
    await runRejectTest()
  } catch {
    // Shared alert shows the failure.
  }
}

async function relayTest() {
  try {
    await runRelayTest()
  } catch {
    // Shared alert shows the failure.
  }
}
</script>

<template>
  <DerpShell title="安全检查" description="监听范围、失败拒绝、白名单和两项测试结果。">
    <template v-if="relay">
      <div class="derp-status-grid">
        <section class="panel">
          <div class="panel-header">
            <h2 class="panel-title">端口</h2>
            <StatusBadge :status="relay.ports.status" :label="portLabel(relay.ports.status)" />
          </div>
          <div class="panel-body"><p>{{ relay.ports.detail }}</p></div>
        </section>
        <section class="panel">
          <div class="panel-header">
            <h2 class="panel-title">身份校验</h2>
            <StatusBadge :status="relay.identity.status" :label="identityLabel(relay.identity.status)" />
          </div>
          <div class="panel-body"><p>{{ relay.identity.detail }}</p></div>
        </section>
        <section class="panel">
          <div class="panel-header">
            <h2 class="panel-title">中继通信</h2>
            <StatusBadge :status="relay.relay.status" :label="relayLabel(relay.relay.status)" />
          </div>
          <div class="panel-body"><p>{{ relay.relay.detail }}</p></div>
        </section>
      </div>

      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">准入检查</h2></div>
        <div class="table-shell">
          <table class="table table-compact">
            <thead><tr><th>检查</th><th>结果</th><th>说明</th></tr></thead>
            <tbody>
              <tr v-for="check in relay.security.checks" :key="check.key">
                <td>{{ check.label }}</td>
                <td><StatusBadge :status="check.status" :label="checkLabel(check.status)" /></td>
                <td>{{ check.detail }}</td>
              </tr>
              <tr>
                <td>失败放行</td>
                <td><StatusBadge :status="relay.fail_open === true ? 'fail' : relay.fail_open === false ? 'pass' : 'unknown'" :label="relay.fail_open === true ? '会放行' : relay.fail_open === false ? '不放行' : '未确认'" /></td>
                <td>{{ failOpenLabel(relay.fail_open) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel">
        <div class="panel-header"><h2 class="panel-title">区域编号</h2></div>
        <div class="panel-body stack-sm">
          <div class="derp-region">
            <input v-model="region" class="input" type="number" min="1" max="65535" :disabled="!isAdmin || busy" />
            <button v-if="isAdmin" class="btn" type="button" :disabled="busy" @click="save">保存</button>
          </div>
          <p v-if="!relay.derp_region_id" class="muted">还没有区域编号。没有测到这台中继时，不会显示为通信正常。</p>
          <p v-if="relay.verify_client_url" class="muted mono">{{ relay.verify_client_url }}</p>
        </div>
      </section>

      <div class="grid-two">
        <section class="panel">
          <div class="panel-header">
            <h2 class="panel-title">随机公钥拒绝测试</h2>
            <StatusBadge v-if="relay.reject_test" :status="relay.reject_test.status" :label="checkLabel(relay.reject_test.status)" />
          </div>
          <div class="panel-body stack-sm">
            <p>{{ relay.reject_test?.detail || '还没有做过随机公钥拒绝测试。' }}</p>
            <button v-if="isAdmin" class="btn" type="button" :disabled="busy" @click="rejectTest">开始测试</button>
          </div>
        </section>
        <section class="panel">
          <div class="panel-header">
            <h2 class="panel-title">授权设备中继测试</h2>
            <StatusBadge v-if="relay.relay_test" :status="relay.relay_test.relay.status" :label="relayLabel(relay.relay_test.relay.status)" />
          </div>
          <div class="panel-body stack-sm">
            <p v-if="relay.relay_test">准入：{{ relay.relay_test.admission.detail }}</p>
            <p v-if="relay.relay_test">中继：{{ relay.relay_test.relay.detail }}</p>
            <p v-else>还没有做过授权设备的中继测试。</p>
            <button v-if="isAdmin" class="btn" type="button" :disabled="busy" @click="relayTest">开始测试</button>
          </div>
        </section>
      </div>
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
.derp-region {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  max-width: 420px;
}
@media (max-width: 900px) {
  .derp-status-grid {
    grid-template-columns: 1fr;
  }
}
</style>
