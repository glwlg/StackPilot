<script setup lang="ts">
import { computed, ref } from 'vue'
import { Archive, Download, FileCode2, Gamepad2, HeartPulse, PencilLine, RefreshCw, RotateCw, ShieldCheck, Shuffle } from 'lucide-vue-next'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import type { VpsServerRecord } from '@/types'

const props = defineProps<{
  server: VpsServerRecord | null
  busyOperation: string
  checking: boolean
  saving: boolean
}>()
const emit = defineEmits<{
  check: []
  run: [operationType: string, confirm: boolean]
  sni: []
}>()

const disabled = computed(() => !props.server || props.checking || props.saving || Boolean(props.busyOperation))
const pendingAction = ref<'update-sing-box' | 'rotate-ports' | ''>('')
const checks = [
  { key: 'health', label: '健康检查', icon: HeartPulse },
  { key: 'verify-subscription', label: '验证订阅', icon: ShieldCheck },
  { key: 'upload-script-lint', label: '脚本预检', icon: FileCode2 },
]
const planned = [
  { key: 'install', label: '准备安装' },
  { key: 'reconfigure', label: '准备改配置' },
  { key: 'restart-services', label: '准备重启' },
]
const confirmationTitle = computed(() => pendingAction.value === 'update-sing-box' ? '确认更新 Sing-Box' : '确认换端口')
const confirmationMessage = computed(() => pendingAction.value === 'update-sing-box'
  ? '将更新到最新稳定版，检查现有配置并备份程序和配置。服务重启时连接会短暂中断。'
  : '将重新分配节点端口、重载 Sing-Box 并刷新订阅。请确认云防火墙会放行新端口。')

function confirmAction() {
  if (!pendingAction.value) return
  emit('run', pendingAction.value, true)
  pendingAction.value = ''
}
</script>

<template>
  <section class="panel maintenance-actions">
    <div class="maintenance-actions-heading">
      <div>
        <h2>日常维护</h2>
        <p>检查服务状态，管理远端配置</p>
      </div>
    </div>
    <div class="maintenance-action-groups">
      <section>
        <h3>检查</h3>
        <div class="maintenance-action-grid">
          <button class="maintenance-action" type="button" :disabled="disabled" @click="$emit('check')">
            <RefreshCw :size="17" />
            <span>{{ checking ? '检测中' : '自动检测' }}</span>
          </button>
          <button v-for="action in checks" :key="action.key" class="maintenance-action" type="button" :disabled="disabled" @click="$emit('run', action.key, false)">
            <component :is="action.icon" :size="17" />
            <span>{{ busyOperation === action.key ? '执行中' : action.label }}</span>
          </button>
        </div>
      </section>
      <section>
        <h3>远端操作</h3>
        <div class="maintenance-action-grid">
          <button class="maintenance-action" type="button" :disabled="disabled" @click="$emit('run', 'backup', false)">
            <Archive :size="17" /><span>{{ busyOperation === 'backup' ? '执行中' : '备份配置' }}</span>
          </button>
          <button class="maintenance-action maintenance-action-change" type="button" :disabled="disabled" @click="pendingAction = 'update-sing-box'">
            <Download :size="17" /><span>{{ busyOperation === 'update-sing-box' ? '执行中' : '更新 Sing-Box' }}</span>
          </button>
          <button class="maintenance-action maintenance-action-change" type="button" :disabled="disabled" @click="pendingAction = 'rotate-ports'">
            <Shuffle :size="17" /><span>{{ busyOperation === 'rotate-ports' ? '执行中' : '一键换端口' }}</span>
          </button>
          <button class="maintenance-action maintenance-action-change" type="button" :disabled="disabled" @click="$emit('sni')">
            <RotateCw :size="17" /><span>修改 SNI</span>
          </button>
          <button class="maintenance-action maintenance-action-change" type="button" :disabled="disabled" @click="$emit('run', 'update-website', true)">
            <Gamepad2 :size="17" /><span>{{ busyOperation === 'update-website' ? '执行中' : '更新静态网站' }}</span>
          </button>
          <button class="maintenance-action maintenance-action-change" type="button" :disabled="disabled" @click="$emit('run', 'shorten-node-names', true)">
            <PencilLine :size="17" /><span>{{ busyOperation === 'shorten-node-names' ? '执行中' : '更新节点名称' }}</span>
          </button>
        </div>
      </section>
    </div>
    <details class="maintenance-planned">
      <summary>准备变更任务</summary>
      <div class="maintenance-planned-actions">
        <button v-for="action in planned" :key="action.key" class="btn btn-small" type="button" :disabled="disabled" @click="$emit('run', action.key, false)">
          {{ busyOperation === action.key ? '创建中' : action.label }}
        </button>
      </div>
    </details>
    <ActionConfirmDialog
      :open="Boolean(pendingAction)"
      :title="confirmationTitle"
      :message="confirmationMessage"
      :confirm-label="pendingAction === 'update-sing-box' ? '立即更新' : '执行换端口'"
      :danger="true"
      :busy="Boolean(pendingAction && busyOperation === pendingAction)"
      @close="pendingAction = ''"
      @confirm="confirmAction"
    />
  </section>
</template>

<style scoped>
.maintenance-actions { padding: 18px 20px; }
.maintenance-actions-heading { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 18px; }
.maintenance-actions-heading h2 { margin: 0; font-size: 15px; }
.maintenance-actions-heading p { margin: 4px 0 0; color: var(--muted); font-size: 12px; }
.maintenance-action-groups { display: grid; grid-template-columns: 1.15fr 1fr; gap: 20px; }
.maintenance-action-groups section { min-width: 0; }
.maintenance-action-groups section + section { border-left: 1px solid var(--line); padding-left: 20px; }
.maintenance-action-groups h3 { margin: 0 0 10px; color: var(--muted); font-size: 12px; font-weight: 700; }
.maintenance-action-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.maintenance-action { min-height: 42px; display: flex; align-items: center; gap: 9px; padding: 8px 10px; border: 1px solid var(--line); border-radius: 7px; background: var(--surface-solid); color: var(--text); font-size: 12px; text-align: left; }
.maintenance-action svg { flex: 0 0 auto; color: var(--accent); }
.maintenance-action:hover:not(:disabled) { border-color: var(--accent); background: var(--surface-tint); }
.maintenance-action-change svg { color: var(--amber); }
.maintenance-action:disabled { cursor: not-allowed; opacity: .55; }
.maintenance-planned { margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--line); }
.maintenance-planned summary { color: var(--muted); cursor: pointer; font-size: 12px; font-weight: 600; }
.maintenance-planned-actions { display: flex; flex-wrap: wrap; gap: 8px; padding-top: 12px; }
@media (max-width: 900px) {
  .maintenance-action-groups { grid-template-columns: 1fr; gap: 16px; }
  .maintenance-action-groups section + section { border-left: 0; border-top: 1px solid var(--line); padding: 16px 0 0; }
}
@media (max-width: 420px) { .maintenance-action-grid { grid-template-columns: 1fr; } }
</style>
