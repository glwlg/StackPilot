<script setup lang="ts">
import { ref } from 'vue'
import type { AppAdvancedChanges, AppConfiguration, AppPortMapping } from '@/types'

const props = defineProps<{ config: AppConfiguration; networkMode: string }>()
const hostPid = defineModel<boolean>('hostPid', { required: true })
type RestartName = NonNullable<AppAdvancedChanges['restart_policy']>['name']
type MountDraft = AppAdvancedChanges['add_mounts'][number]
type PortDraft = { container_port: number | null; protocol: 'tcp' | 'udp'; host_ip: string; host_port: number | null }

const editCommand = ref(false)
const command = ref('')
const editRestart = ref(false)
const restartNames: RestartName[] = ['no', 'always', 'unless-stopped', 'on-failure']
const initialRestart = props.config.advanced.restart_policy as RestartName
const restartName = ref<RestartName>(restartNames.includes(initialRestart) ? initialRestart : 'no')
const restartRetries = ref(props.config.advanced.restart_maximum_retry_count)
const editMemory = ref(false)
const memoryMb = ref<number | null>(null)
const editCpu = ref(false)
const cpus = ref<number | null>(null)
const addPorts = ref<PortDraft[]>([])
const removedPorts = ref<string[]>([])
const addMounts = ref<MountDraft[]>([])
const removedMounts = ref<string[]>([])

function portId(port: { container_port: number | null; protocol: string; host_ip: string; host_port: number | null }) {
  return `${port.container_port}/${port.protocol}|${port.host_ip}|${port.host_port}`
}

function changes(): AppAdvancedChanges | null {
  let parsedCommand: string[] | null = null
  if (editCommand.value) {
    try {
      const value: unknown = JSON.parse(command.value)
      if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) throw new Error()
      parsedCommand = value
    } catch {
      throw new Error('启动命令必须是 JSON 字符串数组')
    }
  }
  let memoryBytes: number | null = null
  if (editMemory.value) {
    if (memoryMb.value === null || !Number.isFinite(memoryMb.value) || memoryMb.value < 0) throw new Error('请填写有效的内存限制')
    memoryBytes = Math.round(memoryMb.value * 1024 * 1024)
    if (!Number.isSafeInteger(memoryBytes)) throw new Error('内存限制超出范围')
  }
  let nanoCpus: number | null = null
  if (editCpu.value) {
    if (cpus.value === null || !Number.isFinite(cpus.value) || cpus.value < 0) throw new Error('请填写有效的 CPU 限制')
    nanoCpus = Math.round(cpus.value * 1_000_000_000)
    if (!Number.isSafeInteger(nanoCpus)) throw new Error('CPU 限制超出范围')
  }
  const additions: AppPortMapping[] = addPorts.value.map((item) => {
    if (!Number.isInteger(item.host_port) || !Number.isInteger(item.container_port) || !item.host_port || !item.container_port) {
      throw new Error('请填写完整的端口映射')
    }
    return { container_port: item.container_port, protocol: item.protocol, host_ip: item.host_ip.trim(), host_port: item.host_port }
  })
  const removals: AppPortMapping[] = props.config.advanced.ports
    .filter((item) => removedPorts.value.includes(portId(item)))
    .map((item) => {
      if (!item.container_port || !item.host_port || (item.protocol !== 'tcp' && item.protocol !== 'udp')) throw new Error('端口映射不可编辑')
      return { container_port: item.container_port, protocol: item.protocol, host_ip: item.host_ip, host_port: item.host_port }
    })
  const mounts = addMounts.value.map((item) => ({ ...item, source: item.source.trim(), destination: item.destination.trim() }))
  if (mounts.some((item) => !item.source || !item.destination)) throw new Error('请填写完整的挂载来源和目标')
  const restart = editRestart.value
    ? { name: restartName.value, maximum_retry_count: restartName.value === 'on-failure' ? Number(restartRetries.value) : 0 }
    : null
  if (restart && (!Number.isInteger(restart.maximum_retry_count) || restart.maximum_retry_count < 0)) throw new Error('请填写有效的重试次数')
  if (!editCommand.value && !editRestart.value && !editMemory.value && !editCpu.value && !additions.length && !removals.length && !mounts.length && !removedMounts.value.length) return null
  return {
    command: parsedCommand, restart_policy: restart, memory_bytes: memoryBytes, nano_cpus: nanoCpus,
    add_ports: additions, remove_ports: removals, add_mounts: mounts, remove_mounts: [...removedMounts.value],
  }
}

defineExpose({ changes })
</script>

<template>
  <details class="advanced-section">
    <summary>更多运行参数</summary>
    <div class="advanced-fields">
      <label v-if="config.pid_editable" class="field">PID 命名空间
        <select v-model="hostPid" class="select">
          <option :value="false">容器独立</option>
          <option :value="true">共享宿主机（--pid=host）</option>
        </select>
      </label>
      <div v-else class="field">PID 命名空间：<span class="mono">{{ config.pid_mode }}</span></div>
      <div class="field">
        <label class="toolbar"><input v-model="editCommand" type="checkbox" />替换启动命令</label>
        <div class="muted">{{ config.advanced.command_set ? '当前命令已设置' : '当前未设置命令' }}</div>
        <textarea v-if="editCommand" v-model="command" class="input mono" rows="2" placeholder='例如 ["server", "--port", "8080"]'></textarea>
      </div>
      <div class="field">
        <label class="toolbar"><input v-model="editRestart" type="checkbox" />修改重启策略</label>
        <div class="muted">当前：{{ config.advanced.restart_policy }}</div>
        <div v-if="editRestart" class="form-grid">
          <select v-model="restartName" class="select" aria-label="重启策略">
            <option value="no">不自动重启</option>
            <option value="always">始终重启</option>
            <option value="unless-stopped">手动停止前重启</option>
            <option value="on-failure">失败时重启</option>
          </select>
          <input v-if="restartName === 'on-failure'" v-model.number="restartRetries" class="input" type="number" min="0" max="10000" aria-label="最大重试次数" />
        </div>
      </div>
      <div class="form-grid">
        <div class="field">
          <label class="toolbar"><input v-model="editMemory" type="checkbox" />修改内存限制</label>
          <div class="muted">当前：{{ config.advanced.memory_bytes ? `${config.advanced.memory_bytes} 字节` : '不限制' }}</div>
          <input v-if="editMemory" v-model.number="memoryMb" class="input" type="number" min="0" step="0.01" placeholder="MiB，0 表示不限制" />
        </div>
        <div class="field">
          <label class="toolbar"><input v-model="editCpu" type="checkbox" :disabled="!config.advanced.cpu_editable" />修改 CPU 限制</label>
          <div class="muted">当前：{{ config.advanced.nano_cpus ? `${config.advanced.nano_cpus / 1000000000} 核` : '不限制' }}</div>
          <div v-if="!config.advanced.cpu_editable" class="muted">当前 CPU 配额不能在此修改。</div>
          <input v-if="editCpu" v-model.number="cpus" class="input" type="number" min="0" step="0.1" placeholder="CPU 核数，0 表示不限制" />
        </div>
      </div>

      <div class="field">
        <div class="advanced-heading"><label>端口映射</label><button class="btn" type="button" :disabled="networkMode !== 'bridge'" @click="addPorts.push({ container_port: null, protocol: 'tcp', host_ip: '', host_port: null })">添加端口</button></div>
        <div v-if="!config.advanced.ports.length && !addPorts.length" class="muted">无端口映射</div>
        <label v-for="port in config.advanced.ports" :key="portId(port)" class="advanced-row">
          <input v-model="removedPorts" type="checkbox" :value="portId(port)" :disabled="!port.editable || port.primary || networkMode !== 'bridge'" />
          <span class="mono">{{ port.host_ip || '0.0.0.0' }}:{{ port.host_port || '自动' }} → {{ port.container_port || '未知' }}/{{ port.protocol }}</span>
          <span class="muted">{{ port.primary ? '访问端口' : port.editable ? '勾选移除' : '不可编辑' }}</span>
        </label>
        <div v-for="(port, index) in addPorts" :key="index" class="advanced-port">
          <input v-model="port.host_ip" class="input mono" placeholder="宿主 IP（可选）" aria-label="宿主 IP" />
          <input v-model.number="port.host_port" class="input" type="number" min="1" max="65535" placeholder="宿主端口" aria-label="宿主端口" />
          <input v-model.number="port.container_port" class="input" type="number" min="1" max="65535" placeholder="容器端口" aria-label="容器端口" />
          <select v-model="port.protocol" class="select" aria-label="端口协议"><option value="tcp">TCP</option><option value="udp">UDP</option></select>
          <button class="btn" type="button" @click="addPorts.splice(index, 1)">移除</button>
        </div>
      </div>

      <div class="field">
        <div class="advanced-heading"><label>挂载</label><button class="btn" type="button" @click="addMounts.push({ type: 'bind', source: '', destination: '', read_only: false })">添加挂载</button></div>
        <div v-if="!config.mounts.length && !addMounts.length" class="muted">无挂载</div>
        <label v-for="mount in config.mounts" :key="`${mount.source}:${mount.destination}`" class="advanced-row">
          <input v-model="removedMounts" type="checkbox" :value="mount.destination" :disabled="!mount.editable" />
          <span class="mono">{{ mount.source }} → {{ mount.destination }}（{{ mount.read_only ? '只读' : '读写' }}）</span>
          <span class="muted">{{ mount.editable ? '勾选移除' : mount.edit_reason }}</span>
        </label>
        <div v-for="(mount, index) in addMounts" :key="index" class="advanced-mount">
          <select v-model="mount.type" class="select" aria-label="挂载类型"><option value="bind">宿主路径</option><option value="volume">已有数据卷</option></select>
          <input v-model="mount.source" class="input mono" placeholder="来源" aria-label="挂载来源" />
          <input v-model="mount.destination" class="input mono" placeholder="容器路径" aria-label="容器路径" />
          <label class="toolbar"><input v-model="mount.read_only" type="checkbox" />只读</label>
          <button class="btn" type="button" @click="addMounts.splice(index, 1)">移除</button>
        </div>
        <div v-if="addMounts.some((item) => item.type === 'bind')" class="alert alert-warning">宿主路径可能包含敏感数据或控制接口，请确认应用可信。</div>
      </div>
    </div>
  </details>
</template>

<style scoped>
.advanced-section { border-top: 1px solid var(--border); padding-top: 12px; }
.advanced-section summary { cursor: pointer; font-weight: 600; }
.advanced-fields { display: grid; gap: 14px; padding-top: 12px; }
.advanced-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.advanced-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 8px; overflow-wrap: anywhere; }
.advanced-port, .advanced-mount { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
.advanced-port .input, .advanced-mount .input { flex: 1 1 110px; width: auto; }
.advanced-port .select, .advanced-mount .select { width: auto; }
</style>
