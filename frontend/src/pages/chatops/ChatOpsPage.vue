<script setup lang="ts">
import { ref } from 'vue'
import { CheckCircle2, ClipboardCheck, Send, ShieldAlert } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import StatusBadge from '@/components/shared/StatusBadge.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import TargetCapabilityGate from '@/components/target/TargetCapabilityGate.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import { useTargetStore } from '@/stores/target'
import type { ChatOpsConfirmation, OperationStep } from '@/types'

const target = useTargetStore()
const message = ref('检查当前目标资源压力')
const history = ref<Array<{ role: 'user' | 'assistant'; content: string; confirmations?: ChatOpsConfirmation[] }>>([])
const error = ref('')
const sending = ref(false)
const approving = ref(false)
const lastRun = ref<{
  target: string
  risk: string
  riskLabel: string
  answer: string
  steps: OperationStep[]
  confirmations: number
  abnormal: number
  verification: string
} | null>(null)
const examples = [
  '检查当前目标资源压力',
  '检查 SSH 连通性',
  '查看 nginx 服务状态',
]

async function send() {
  const text = message.value.trim()
  if (!text) return
  history.value.push({ role: 'user', content: text })
  message.value = ''
  error.value = ''
  if (!target.scope) return
  sending.value = true
  try {
    const result = await stackpilotApi.chatops(text, target.scope)
    history.value.push({ role: 'assistant', content: result.answer, confirmations: result.confirmations })
    const confirmations = result.confirmations?.length || 0
    const abnormal = result.abnormal_containers?.length || 0
    lastRun.value = {
      target: text,
      risk: confirmations ? 'high' : 'low',
      riskLabel: confirmations ? '等待确认' : '低风险',
      answer: result.answer,
      confirmations,
      abnormal,
      steps: result.operation?.steps || [],
      verification: confirmations ? '确认后进入任务执行' : result.batch ? `批量任务 ${result.batch.id}` : abnormal ? `发现 ${abnormal} 个需关注容器` : '检查已完成',
    }
  } catch (err) {
    error.value = formatError(err)
  } finally {
    sending.value = false
  }
}

async function approveConfirmation(confirmation: ChatOpsConfirmation) {
  if (approving.value || confirmation.status !== 'pending') return
  error.value = ''
  approving.value = true
  try {
    const result = await stackpilotApi.approveChatopsConfirmation(confirmation.action)
    confirmation.status = 'approved'
    history.value.push({ role: 'assistant', content: result.answer })
    lastRun.value = {
      target: confirmation.title,
      risk: 'high',
      riskLabel: '已执行',
      answer: result.answer,
      confirmations: 0,
      abnormal: 0,
      steps: result.operation?.steps || [],
      verification: '操作请求已完成',
    }
  } catch (err) {
    confirmation.status = 'failed'
    error.value = formatError(err)
  } finally {
    approving.value = false
  }
}
</script>

<template>
  <section class="page">
    <PageHeader title="对话运维" description="通过对话触发低风险读取、分析和诊断。" />
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <TargetCapabilityGate capability="ssh">
    <section class="panel command-center">
      <div class="panel-header">
        <h2 class="panel-title">运维命令中心</h2>
        <StatusBadge :status="sending ? 'running' : 'available'" :label="sending ? '执行中' : '待命'" />
      </div>
      <div class="command-center-body">
        <div class="conversation-stream">
          <StateBlock v-if="!history.length" title="输入运维目标" description="低风险检查会直接执行，高风险容器操作需要确认。" />
          <div v-for="(item, index) in history" :key="index" class="chat-message">
            <div class="chat-speaker">{{ item.role === 'user' ? '我' : 'StackPilot' }}</div>
            <div class="chat-content">
              {{ item.content }}
              <div v-if="item.confirmations?.length" class="chat-confirmations">
                <div v-for="confirmation in item.confirmations" :key="confirmation.title" class="command-card">
                  <strong>{{ confirmation.title }}</strong>
                  <span>{{ confirmation.message }}</span>
                  <div class="toolbar">
                    <StatusBadge :status="confirmation.status === 'pending' ? 'waiting_confirmation' : confirmation.status" :label="confirmation.status === 'pending' ? '等待确认' : confirmation.status === 'approved' ? '已执行' : '执行失败'" />
                    <button class="btn btn-primary" type="button" :disabled="approving || confirmation.status !== 'pending'" @click="approveConfirmation(confirmation)">
                      {{ approving ? '执行中' : '确认执行' }}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
        <aside class="command-rail">
          <div class="command-card">
            <CheckCircle2 :size="20" />
            <strong>低风险检查</strong>
            <span>读取状态、分析异常并生成结论。</span>
          </div>
          <div class="command-card">
            <ShieldAlert :size="20" />
            <strong>高风险操作</strong>
            <span>停止、重启、删除需要确认后执行。</span>
          </div>
          <div class="scan-step scan-step-done">
            <span>解析目标</span>
            <strong>识别操作对象</strong>
          </div>
          <div class="scan-step">
            <span>判断风险</span>
            <strong>确认执行边界</strong>
          </div>
          <div class="scan-step">
            <span>执行步骤</span>
            <strong>执行并返回结果</strong>
          </div>
          <div class="scan-step">
            <span>验证结果</span>
            <strong>关联容器状态</strong>
          </div>
        </aside>
      </div>
      <div v-if="lastRun" class="command-result">
        <div class="command-card">
          <ClipboardCheck :size="20" />
          <strong>系统理解</strong>
          <span>{{ lastRun.target }}</span>
        </div>
          <div class="command-card">
            <ShieldAlert :size="20" />
            <strong>风险等级</strong>
          <span>{{ lastRun.riskLabel }} · {{ lastRun.confirmations ? '需要确认执行' : '直接执行读取和分析' }}</span>
          </div>
        <div class="command-card">
          <CheckCircle2 :size="20" />
          <strong>验证结果</strong>
          <span>{{ lastRun.verification }}</span>
        </div>
      </div>
      <div v-if="lastRun" class="command-timeline">
        <div v-for="(step, index) in lastRun.steps" :key="`${step.label}:${index}`" class="timeline-item">
          <span class="timeline-index">{{ index + 1 }}</span>
          <span class="stack-xs min-w-0">
            <strong>{{ step.label }}</strong>
            <span class="muted">{{ step.detail }}</span>
          </span>
          <StatusBadge :status="step.status" />
        </div>
      </div>
      <div class="command-composer">
        <div class="chip-list" style="margin-bottom: 12px">
          <button v-for="item in examples" :key="item" class="chip" type="button" @click="message = item">{{ item }}</button>
        </div>
        <div class="field">
          <label>运维目标</label>
          <textarea v-model="message" class="textarea" style="min-height: 110px" @keydown.ctrl.enter.prevent="send"></textarea>
        </div>
        <button class="btn btn-primary" style="margin-top: 12px" :disabled="sending" @click="send">
          <Send :size="17" />
          {{ sending ? '执行中' : '发送' }}
        </button>
      </div>
    </section>
    </TargetCapabilityGate>
  </section>
</template>
