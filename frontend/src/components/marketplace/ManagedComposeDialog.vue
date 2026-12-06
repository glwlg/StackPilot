<script setup lang="ts">
import { ref, watch } from 'vue'
import ActionConfirmDialog from '@/components/shared/ActionConfirmDialog.vue'
import { containerStatusLabel } from '@/components/docker/containerStatus'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppInstance, ComposeStoragePreview, ManagedComposePreview } from '@/types'

type Action = 'accept' | 'up' | 'pull' | 'pull_up' | 'stop' | 'restart' | 'down'
const props = defineProps<{ instance: AppInstance | null }>()
const emit = defineEmits<{ close: []; updated: [message: string]; editContext: [instance: AppInstance]; editEnvironment: [instance: AppInstance] }>()
const preview = ref<ManagedComposePreview | null>(null)
const pending = ref<Action | null>(null)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const storage = ref<ComposeStoragePreview | null>(null)
const storageLoading = ref(false)
const selectedVolumes = ref<string[]>([])
const selectedBinds = ref<string[]>([])
const removalErrors = ref<Array<{ type: string; name: string; message: string }> | null>(null)
let requestVersion = 0
const labels: Record<Action, string> = {
  accept: '确认当前配置',
  up: '启动或应用配置',
  pull: '拉取镜像',
  pull_up: '拉取并更新',
  stop: '停止服务',
  restart: '重启服务',
  down: '卸载应用',
}
const busyLabels: Record<Action, string> = {
  accept: '正在确认…',
  up: '正在应用配置…',
  pull: '正在拉取镜像…',
  pull_up: '正在拉取并更新…',
  stop: '正在停止…',
  restart: '正在重启…',
  down: '正在卸载…',
}
const descriptions: Record<Action, string> = {
  accept: '确认后可使用当前文件执行项目操作。',
  up: '将按当前配置启动或更新服务，可能造成服务中断。',
  pull: '仅拉取最新镜像（遵循 pull_policy），不重启当前运行中的容器。',
  pull_up: '将先拉取最新镜像，再按当前配置重建发生变化的容器，可能造成短暂服务中断。',
  stop: '将停止项目服务，保留容器和数据。',
  restart: '将重启项目服务，可能造成服务中断。',
  down: '将移除项目容器和网络。未勾选的数据卷、宿主目录和配置文件会保留。',
}
async function load(preserveNotice = false) {
  const instance = props.instance
  const version = ++requestVersion
  preview.value = null
  pending.value = null
  storage.value = null
  selectedVolumes.value = []
  selectedBinds.value = []
  removalErrors.value = null
  error.value = ''
  if (!preserveNotice) notice.value = ''
  if (!instance) return
  loading.value = true
  try {
    const data = await stackpilotApi.managedComposePreview(instance.id)
    if (version === requestVersion) preview.value = data
  } catch (err) { if (version === requestVersion) error.value = formatError(err) }
  finally { if (version === requestVersion) loading.value = false }
}
function close() {
  if (busy.value) return
  if (removalErrors.value) emit('close')
  else if (pending.value) pending.value = null
  else emit('close')
}
async function openUninstall() {
  if (!props.instance) return
  pending.value = 'down'
  storage.value = null
  selectedVolumes.value = []
  selectedBinds.value = []
  storageLoading.value = true
  error.value = ''
  notice.value = ''
  try { storage.value = await stackpilotApi.managedComposeStorage(props.instance.id) }
  catch (err) { error.value = formatError(err) }
  finally { storageLoading.value = false }
}
async function execute() {
  if (!props.instance || !preview.value || !pending.value || busy.value) return
  const action = pending.value
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    if (action === 'accept') await stackpilotApi.acceptManagedComposeConfiguration(props.instance.id, preview.value.revision)
    else if (action === 'down') {
      if (!storage.value) return
      const result = await stackpilotApi.uninstallManagedCompose(props.instance.id, {
        revision: preview.value.revision,
        runtime_revision: preview.value.runtime_revision,
        volumes: storage.value.volumes.filter((item) => selectedVolumes.value.includes(item.name)).map(({ name, fingerprint }) => ({ name, fingerprint })),
        binds: storage.value.binds.filter((item) => selectedBinds.value.includes(item.path)).map(({ path, fingerprint }) => ({ path, fingerprint })),
      })
      emit('updated', result.errors.length ? `${props.instance.name} 已卸载，部分资源未能处理` : `${props.instance.name} 已卸载`)
      if (result.errors.length) {
        removalErrors.value = result.errors
        pending.value = null
      } else emit('close')
      return
    } else await stackpilotApi.managedComposeAction(props.instance.id, action, preview.value.revision, preview.value.runtime_revision)
    const message = `${props.instance.name}：${labels[action]}已完成`
    notice.value = message
    emit('updated', message)
    await load(true)
  } catch (err) { error.value = formatError(err) }
  finally { busy.value = false }
}
watch(() => props.instance?.id, () => { load(false) }, { immediate: true })
</script>

<template>
  <ActionConfirmDialog
    :open="Boolean(instance)" :title="removalErrors ? '卸载结果' : pending ? labels[pending] : 'Compose 应用'"
    :message="removalErrors ? '应用已卸载，以下项目未能处理。' : pending ? descriptions[pending] : instance?.name || ''"
    :show-confirm="Boolean(pending)" :confirm-label="pending ? labels[pending] : ''"
    :busy-label="pending ? busyLabels[pending] : '处理中'"
    :cancel-label="pending ? '返回' : '关闭'" :busy="busy" :danger="pending === 'down'"
    :confirm-disabled="pending === 'down' && (storageLoading || !storage)"
    @close="close" @confirm="execute"
  >
    <div class="compose-manage-content">
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="notice && !pending && !error" class="alert" role="status">{{ notice }}</div>
      <div v-if="removalErrors" class="alert alert-warning">
        <div v-for="item in removalErrors" :key="`${item.type}:${item.name}`">{{ item.type }} {{ item.name }}：{{ item.message }}</div>
      </div>
      <div v-if="loading" class="muted">正在检查 Compose 配置…</div>
      <template v-else-if="pending === 'down'">
        <div v-if="storageLoading" class="muted">正在检查数据卷和挂载目录…</div>
        <template v-else-if="storage">
          <div v-if="!storage.volumes.length && !storage.binds.length" class="muted">没有数据卷或挂载目录。</div>
          <label v-for="volume in storage.volumes" :key="volume.name" class="storage-resource">
            <input v-model="selectedVolumes" type="checkbox" :value="volume.name" :disabled="!volume.removable" />
            <span>
              数据卷 · {{ volume.name }}
              <small v-for="mount in volume.mounts" :key="`${mount.container}:${mount.destination}`">{{ mount.container }} → {{ mount.destination }}</small>
              <small v-if="!volume.removable">{{ volume.reason }}</small>
            </span>
          </label>
          <label v-for="bind in storage.binds" :key="bind.path" class="storage-resource">
            <input v-model="selectedBinds" type="checkbox" :value="bind.path" :disabled="!bind.removable" />
            <span>
              宿主目录 · {{ bind.path }}
              <small v-for="mount in bind.mounts" :key="`${mount.container}:${mount.destination}`">{{ mount.container }} → {{ mount.destination }}</small>
              <small v-if="!bind.removable">{{ bind.reason }}</small>
            </span>
          </label>
          <div v-if="selectedBinds.length" class="alert alert-warning">所选宿主目录及其内容将被删除，请确认已不再需要。</div>
        </template>
      </template>
      <template v-else-if="preview && !pending && !removalErrors">
        <div v-if="preview.drift" class="alert alert-warning">配置文件或解析结果已变化。请核对当前服务和挂载，确认后才能操作。</div>
        <div v-for="build in preview.builds" :key="build.service" class="alert alert-warning">
          服务 {{ build.service }} 将从 {{ build.context }} 构建镜像，Dockerfile：{{ build.dockerfile }}。
        </div>
        <div>工作目录：<span class="mono">{{ preview.context.working_dir }}</span></div>
        <div v-for="file in preview.context.files" :key="file" class="mono">{{ file }}</div>
        <div>环境文件：{{ preview.context.env_files.join('、') || '无' }}</div>
        <div>Profiles：{{ preview.context.profiles.join('、') || '无' }}</div>
        <div v-if="preview.containers.length" class="compose-service">
          <strong>项目容器</strong>
          <div v-for="container in preview.containers" :key="container.id">
            {{ container.name }} · {{ container.service }} · {{ containerStatusLabel({ status: container.status }) }}{{ container.drift ? ' · 与当前配置不同' : '' }}
          </div>
        </div>
        <div v-if="preview.drift && preview.previous_services?.length" class="compose-service">
          <strong>上次确认</strong>
          <div v-for="service in preview.previous_services" :key="service.name">
            <div>{{ service.name }} · {{ service.image }}</div>
            <div v-if="service.network_mode">网络模式：{{ service.network_mode }}</div>
            <div v-if="service.pid">PID 模式：{{ service.pid }}</div>
            <div v-if="service.privileged || service.cap_add.length">特权：{{ service.privileged ? 'privileged' : '' }} {{ service.cap_add.join('、') }}</div>
            <div v-for="port in service.ports" :key="`${port.published}:${port.target}`">端口：{{ port.published || '自动' }} → {{ port.target }}/{{ port.protocol }}</div>
            <div v-for="mount in service.mounts" :key="`${mount.source}:${mount.target}`">{{ mount.type }}：{{ mount.source }} → {{ mount.target }}</div>
          </div>
          <div v-for="volume in preview.previous_volumes || []" :key="volume.key">数据卷：{{ volume.name }}{{ volume.external ? '（外部）' : '' }}</div>
          <div v-for="network in preview.previous_networks || []" :key="network.key">网络：{{ network.name }}{{ network.external ? '（外部）' : '' }}</div>
        </div>
        <div v-for="service in preview.services" :key="service.name" class="compose-service">
          <strong>{{ service.name }}</strong> · <span class="mono">{{ service.image }}</span>
          <div v-if="service.container_name">容器名称：{{ service.container_name }}</div>
          <div v-if="service.network_mode">网络模式：{{ service.network_mode }}</div>
          <div v-if="service.pid">PID 模式：{{ service.pid }}</div>
          <div v-if="service.privileged || service.cap_add.length">特权：{{ service.privileged ? 'privileged' : '' }} {{ service.cap_add.join('、') }}</div>
          <div v-for="port in service.ports" :key="`${port.published}:${port.target}`">端口：{{ port.published || '自动' }} → {{ port.target }}/{{ port.protocol }}</div>
          <div v-for="mount in service.mounts" :key="`${mount.source}:${mount.target}`">{{ mount.type }}：{{ mount.source }} → {{ mount.target }}</div>
          <div v-if="service.mounts.some((mount) => mount.source === '/var/run/docker.sock' || mount.target === '/var/run/docker.sock')" class="alert alert-warning">
            Docker socket 可控制宿主 Docker；只读挂载也不能限制 Docker API 权限。
          </div>
        </div>
        <div v-for="volume in preview.volumes" :key="volume.key">数据卷：{{ volume.name }}{{ volume.external ? '（外部）' : '' }}</div>
        <div v-for="network in preview.networks" :key="network.key">网络：{{ network.name }}{{ network.external ? '（外部）' : '' }}</div>
        <div class="toolbar">
          <button v-if="preview.drift" class="btn btn-primary" @click="pending = 'accept'">确认当前配置</button>
          <template v-else>
            <button class="btn btn-primary" @click="pending = 'up'">启动或应用配置</button>
            <button class="btn" @click="pending = 'pull'">拉取镜像</button>
            <button class="btn" @click="pending = 'pull_up'">拉取并更新</button>
            <button class="btn" @click="pending = 'stop'">停止</button>
            <button class="btn" @click="pending = 'restart'">重启</button>
            <button class="btn btn-ghost-danger" @click="openUninstall">卸载</button>
          </template>
          <RouterLink class="btn" :to="{ name: 'ComposeConfig', params: { name: preview.project } }">查看配置文件</RouterLink>
          <button v-if="!preview.drift && instance" class="btn" @click="emit('editContext', instance)">修改执行配置</button>
          <button v-if="!preview.drift && preview.context.env_files.length && instance" class="btn" @click="emit('editEnvironment', instance)">
            管理环境变量
          </button>
        </div>
      </template>
    </div>
  </ActionConfirmDialog>
</template>

<style scoped>
.compose-manage-content { display: grid; gap: 12px; max-height: 60vh; overflow: auto; overflow-wrap: anywhere; }
.compose-service { padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
.storage-resource { display: flex; gap: 10px; padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
.storage-resource span { display: grid; gap: 4px; }
.storage-resource small { color: var(--muted); }
</style>
