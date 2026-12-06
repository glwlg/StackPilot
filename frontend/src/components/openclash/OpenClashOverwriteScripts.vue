<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref } from 'vue'
import { ChevronDown, Code2, Copy, RefreshCw, X } from 'lucide-vue-next'
import { formatError } from '@/services/api'
import { stackpilotApi, type OpenClashOverwriteScript } from '@/services/stackpilot'

const dialog = ref<HTMLDialogElement | null>(null)
const open = ref(false)
const scripts = ref<OpenClashOverwriteScript[]>([])
const loading = ref(false)
const error = ref('')
const copyMessage = ref('')
let requestNumber = 0

async function loadScripts() {
  const request = ++requestNumber
  loading.value = true
  error.value = ''
  copyMessage.value = ''
  try {
    const result = await stackpilotApi.openclashOverwriteScripts()
    if (request === requestNumber) scripts.value = result.scripts
  } catch (err) {
    if (request === requestNumber) {
      scripts.value = []
      error.value = formatError(err)
    }
  } finally {
    if (request === requestNumber) loading.value = false
  }
}

async function openDialog() {
  open.value = true
  await nextTick()
  dialog.value?.showModal()
  void loadScripts()
}

function closeDialog() {
  requestNumber++
  dialog.value?.close()
  open.value = false
  scripts.value = []
  loading.value = false
}

async function copyScript(content: string) {
  try {
    await navigator.clipboard.writeText(content)
    copyMessage.value = '已复制脚本'
  } catch {
    copyMessage.value = '无法复制，请选择脚本内容后手动复制'
  }
}

function scriptTitle(script: OpenClashOverwriteScript) {
  return script.id === 'openclash' ? 'OpenClash 自定义覆写' : 'Debian 本机覆写'
}

function filename(path: string) {
  return path.split('/').pop() || path
}

onBeforeUnmount(() => {
  requestNumber++
  if (dialog.value?.open) dialog.value.close()
})
</script>

<template>
  <button class="overwrite-trigger" type="button" @click="openDialog">
    <Code2 :size="16" aria-hidden="true" />
    配置覆写脚本
  </button>

  <Teleport to="body">
    <dialog
      v-if="open"
      ref="dialog"
      class="overwrite-dialog"
      aria-labelledby="overwrite-title"
      @cancel.prevent="closeDialog"
      @click.self="closeDialog"
    >
      <div class="overwrite-dialog-content">
        <header class="overwrite-dialog-header">
          <div class="overwrite-dialog-title">
            <div><h2 id="overwrite-title">配置覆写脚本</h2><span class="readonly-badge">只读</span></div>
            <p>生成配置时按顺序执行。</p>
          </div>
          <div class="overwrite-dialog-actions">
            <button class="overwrite-action" type="button" :disabled="loading" @click="loadScripts">
              <RefreshCw :size="15" aria-hidden="true" />刷新
            </button>
            <button class="overwrite-close" type="button" aria-label="关闭" @click="closeDialog">
              <X :size="19" aria-hidden="true" />
            </button>
          </div>
        </header>
        <div class="overwrite-dialog-body">
          <p v-if="loading" class="overwrite-message">正在读取脚本…</p>
          <p v-else-if="error" class="alert alert-danger">{{ error }}</p>
          <template v-else>
            <p v-if="copyMessage" class="overwrite-message" role="status">{{ copyMessage }}</p>
            <details v-for="(script, index) in scripts" :key="script.id" class="overwrite-script" :open="index === 0">
              <summary class="overwrite-script-summary">
                <ChevronDown class="overwrite-chevron" :size="16" aria-hidden="true" />
                <strong>{{ index + 1 }}. {{ scriptTitle(script) }}</strong>
                <span class="overwrite-filename">{{ filename(script.path) }}</span>
              </summary>
              <div class="overwrite-script-body">
                <div class="overwrite-code-header">
                  <span class="overwrite-path">{{ script.path }}</span>
                  <button v-if="script.content !== null" type="button" class="overwrite-copy" @click="copyScript(script.content)">
                    <Copy :size="14" aria-hidden="true" />复制内容
                  </button>
                </div>
                <pre v-if="script.content !== null" tabindex="0"><code>{{ script.content }}</code></pre>
                <p v-else class="overwrite-message">脚本不存在，生成配置时不会执行。</p>
              </div>
            </details>
          </template>
        </div>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.overwrite-trigger { display: inline-flex; align-items: center; gap: 6px; padding: 6px 4px; border: 0; background: transparent; color: var(--accent); font-size: 13px; font-weight: 500; white-space: nowrap; }
.overwrite-trigger:hover { color: var(--accent-strong); }
.overwrite-dialog { width: min(960px, calc(100vw - 32px)); max-width: none; max-height: min(85vh, 900px); margin: auto; padding: 0; border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface-solid); color: var(--text); box-shadow: var(--shadow-strong); }
.overwrite-dialog::backdrop { background: rgba(9, 13, 22, .56); backdrop-filter: blur(4px); }
.overwrite-dialog-content { display: flex; max-height: min(85vh, 900px); flex-direction: column; }
.overwrite-dialog-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 20px 22px; border-bottom: 1px solid var(--line); }
.overwrite-dialog-title > div, .overwrite-dialog-actions { display: flex; align-items: center; gap: 10px; }
.overwrite-dialog-title h2 { margin: 0; font-size: 18px; font-weight: 600; color: var(--text); }
.overwrite-dialog-title p { margin: 6px 0 0; color: var(--muted); font-size: 13px; }
.readonly-badge, .overwrite-filename { border: 1px solid var(--line); border-radius: 6px; background: var(--surface-soft); color: var(--text-secondary); font-size: 12px; }
.readonly-badge { padding: 2px 7px; }
.overwrite-dialog-actions { flex: 0 0 auto; }
.overwrite-action, .overwrite-copy, .overwrite-close { display: inline-flex; align-items: center; justify-content: center; gap: 6px; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface-solid); color: var(--text-secondary); font-size: 12px; }
.overwrite-action { min-height: 32px; padding: 5px 9px; }
.overwrite-copy { padding: 5px 8px; }
.overwrite-close { width: 32px; height: 32px; border-color: transparent; }
.overwrite-action:hover, .overwrite-copy:hover, .overwrite-close:hover { background: var(--surface-soft); color: var(--text); }
.overwrite-dialog-body { display: grid; align-content: start; gap: 12px; overflow: auto; padding: 18px 22px 22px; background: var(--bg); }
.overwrite-message { margin: 0; color: var(--muted); font-size: 13px; }
.overwrite-script { min-width: 0; overflow: hidden; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface-solid); }
.overwrite-script-summary { display: flex; align-items: center; gap: 10px; min-height: 50px; padding: 12px 14px; cursor: pointer; list-style: none; color: var(--text); }
.overwrite-script-summary::-webkit-details-marker { display: none; }
.overwrite-script-summary strong { font-size: 13px; }
.overwrite-script:not([open]) .overwrite-chevron { transform: rotate(-90deg); }
.overwrite-filename { overflow: hidden; padding: 3px 6px; font-family: ui-monospace, monospace; text-overflow: ellipsis; white-space: nowrap; }
.overwrite-script-body { border-top: 1px solid var(--line); }
.overwrite-code-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 12px; }
.overwrite-path { min-width: 0; color: var(--muted); font-family: ui-monospace, monospace; font-size: 12px; overflow-wrap: anywhere; }
.overwrite-script pre { max-height: 360px; overflow: auto; margin: 0; padding: 16px; background: #0c1220; color: #e2e8f0; font: 12px/1.65 ui-monospace, "SFMono-Regular", Consolas, monospace; white-space: pre; }
.overwrite-script-body > .overwrite-message { padding: 14px; }
@media (max-width: 600px) {
  .overwrite-dialog-header, .overwrite-dialog-body { padding: 16px; }
  .overwrite-script-summary { flex-wrap: wrap; }
  .overwrite-filename { max-width: 100%; }
}
</style>
