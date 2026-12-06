<script setup lang="ts">
import { ref, watch } from 'vue'
import { formatDate } from '@/components/shared/Formatters'
import StateBlock from '@/components/shared/StateBlock.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import DerpKeyDiff from '@/components/derp/DerpKeyDiff.vue'
import DerpShell from '@/components/derp/DerpShell.vue'
import { actionLabel, alertKindLabel, nestedDetail, recordLine } from '@/components/derp/labels'
import { useDerp } from '@/composables/useDerp'
import { formatError } from '@/services/api'
import type { DerpAlert, DerpAudit } from '@/types'

const { relay, error, busy, isAdmin, fetchAlerts, fetchAudits, fetchAdmissionLog, acknowledgeAlert } = useDerp()
const alerts = ref<DerpAlert[]>([])
const audits = ref<DerpAudit[]>([])
const pageLoading = ref(false)
const log = ref('')
const logLoading = ref(false)
const logError = ref('')

async function load() {
  if (!relay.value) {
    alerts.value = []
    audits.value = []
    return
  }
  pageLoading.value = true
  try {
    const [alertRows, auditRows] = await Promise.all([fetchAlerts(), fetchAudits()])
    alerts.value = alertRows
    audits.value = auditRows
  } catch (err) {
    error.value = formatError(err)
  } finally {
    pageLoading.value = false
  }
}

watch(() => relay.value?.id, () => {
  log.value = ''
  logError.value = ''
  void load()
}, { immediate: true })

async function acknowledge(alert: DerpAlert) {
  try {
    await acknowledgeAlert(alert.id)
    await load()
  } catch {
    // Shared alert shows the failure.
  }
}

async function readLog() {
  logLoading.value = true
  logError.value = ''
  try {
    log.value = await fetchAdmissionLog()
  } catch (err) {
    logError.value = formatError(err)
  } finally {
    logLoading.value = false
  }
}
</script>

<template>
  <DerpShell title="记录与提醒" description="操作记录、提醒和准入日志。" @reload="load">
    <StateBlock v-if="pageLoading && !alerts.length && !audits.length" title="正在读取记录" />
    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">提醒</h2></div>
      <StateBlock v-if="!alerts.length" title="没有提醒" />
      <div v-else class="table-shell">
        <table class="table">
          <thead>
            <tr><th>时间</th><th>类型</th><th>内容</th><th>状态</th><th></th></tr>
          </thead>
          <tbody>
            <tr v-for="alert in alerts" :key="alert.id">
              <td>{{ formatDate(alert.created_at) }}</td>
              <td>{{ alertKindLabel(alert.kind) }}</td>
              <td>
                <strong>{{ alert.title }}</strong>
                <div>{{ alert.message }}</div>
              </td>
              <td>
                <StatusBadge :status="alert.level === 'critical' ? 'failed' : 'warning'" :label="alert.level === 'critical' ? '严重' : '提醒'" />
                <div class="muted">{{ alert.status === 'acknowledged' ? '已确认' : '未处理' }}</div>
              </td>
              <td>
                <button v-if="isAdmin && alert.status === 'open'" class="btn btn-small" type="button" :disabled="busy" @click="acknowledge(alert)">确认</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">操作记录</h2></div>
      <StateBlock v-if="!audits.length" title="没有操作记录" />
      <div v-else class="table-shell">
        <table class="table">
          <thead>
            <tr><th>时间</th><th>操作者</th><th>动作</th><th>执行</th><th>校验</th><th>变更</th></tr>
          </thead>
          <tbody>
            <tr v-for="row in audits" :key="row.id">
              <td>{{ formatDate(row.created_at) }}</td>
              <td>{{ row.operator }}</td>
              <td>
                {{ actionLabel(row.action) }}
                <div v-if="row.task_id" class="muted">任务 {{ row.task_id }}</div>
              </td>
              <td>{{ recordLine(row.execution_result) }}</td>
              <td>{{ recordLine(row.verification_result) }}</td>
              <td>
                <details>
                  <summary>查看</summary>
                  <DerpKeyDiff :before="row.before" :after="row.after" />
                  <p v-if="nestedDetail(row.execution_result, 'admission')">准入：{{ nestedDetail(row.execution_result, 'admission') }}</p>
                  <p v-if="nestedDetail(row.execution_result, 'relay')">中继：{{ nestedDetail(row.execution_result, 'relay') }}</p>
                </details>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <div class="panel-header">
        <h2 class="panel-title">准入日志</h2>
        <button class="btn btn-small" type="button" :disabled="logLoading" @click="readLog">{{ logLoading ? '读取中' : '读取' }}</button>
      </div>
      <div class="panel-body stack-sm">
        <p class="muted">只显示连接准入记录，不是完整流量日志。</p>
        <div v-if="logError" class="alert alert-danger">{{ logError }}</div>
        <StateBlock v-if="!log && !logError" title="还没有读取准入日志" />
        <pre v-else-if="log" class="code-block">{{ log }}</pre>
      </div>
    </section>
  </DerpShell>
</template>
