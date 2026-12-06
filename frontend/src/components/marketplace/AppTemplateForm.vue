<script setup lang="ts">
import { ref } from 'vue'
import { Save } from 'lucide-vue-next'
import AppMountEditor from '@/components/marketplace/AppMountEditor.vue'
import TemplateEnvironmentFields from '@/components/marketplace/TemplateEnvironmentFields.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppTemplate, AppTemplatePayload } from '@/types'

const props = defineProps<{ initial?: AppTemplate }>()
const emit = defineEmits<{ saved: [template: AppTemplate] }>()
const initial = props.initial
const riskLevels = ['low', 'medium', 'high'] as const
const form = ref<AppTemplatePayload>({
  key: initial?.key ?? '',
  name: initial?.name ?? '',
  category: initial?.category ?? '自定义',
  description: initial?.description ?? '',
  image: initial?.image ?? '',
  version: initial?.version ?? 'latest',
  default_port: initial?.default_port ?? 32120,
  container_port: initial?.container_port ?? 80,
  risk_level: riskLevels.find((item) => item === initial?.risk_level) ?? 'medium',
  capabilities: [...(initial?.capabilities ?? [])],
  volumes: [...(initial?.volumes ?? [])],
  mounts: (initial?.mounts ?? []).map((mount) => ({ ...mount })),
  environment_fields: (initial?.environment_fields ?? []).map((field) => ({
    key: field.key, label: field.label, type: field.type ?? 'text', required: field.required ?? false,
  })),
  runtime_options: {
    host_pid: initial?.runtime_options?.host_pid ?? false,
    host_network: initial?.runtime_options?.host_network ?? false,
  },
})
const capabilities = ref(form.value.capabilities.join('\n'))
const volumes = ref(form.value.volumes.join('\n'))
const error = ref('')
const saving = ref(false)

function lines(value: string) {
  return value.split('\n').map((item) => item.trim()).filter(Boolean)
}

async function save() {
  if (saving.value) return
  error.value = ''
  saving.value = true
  try {
    const payload: AppTemplatePayload = {
      ...form.value,
      key: form.value.key.trim(),
      name: form.value.name.trim(),
      category: form.value.category.trim(),
      description: form.value.description.trim(),
      image: form.value.image.trim(),
      version: form.value.version.trim(),
      capabilities: lines(capabilities.value),
      volumes: lines(volumes.value),
      environment_fields: form.value.environment_fields.map((field) => ({
        ...field, key: field.key.trim(), label: field.label.trim(),
      })),
    }
    if (!payload.name || !payload.category || !payload.description || !payload.image || !payload.version) {
      throw new Error('请填写完整的模板信息')
    }
    if (payload.environment_fields.some((field) => !field.label)) {
      throw new Error('请填写每个环境变量的显示名称')
    }
    if (payload.mounts.some((mount) => !mount.source.trim() || !mount.destination.trim())) {
      throw new Error('请填写每个挂载的来源和容器路径')
    }
    if (payload.runtime_options.host_network && payload.container_port < 1024) {
      throw new Error('宿主网络的容器端口须为 1024 至 65535')
    }
    const result = initial
      ? await stackpilotApi.updateAppTemplate(initial.key, { ...payload, revision: initial.template_revision })
      : await stackpilotApi.createAppTemplate(payload)
    emit('saved', result)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <form class="template-form" @submit.prevent="save">
    <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
    <div v-if="initial" class="alert">模板修改后适用于后续安装，已有实例的配置保持不变。</div>

    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">模板信息</h2></div>
      <div class="panel-body">
        <div class="form-grid">
          <label class="field">模板标识
            <input v-model.trim="form.key" class="input mono" placeholder="my-app" required minlength="2" maxlength="80" pattern="[a-z0-9][a-z0-9-]*" :readonly="Boolean(initial)" />
          </label>
          <label class="field">应用名称
            <input v-model.trim="form.name" class="input" required maxlength="160" />
          </label>
          <label class="field">分类
            <input v-model.trim="form.category" class="input" required maxlength="80" />
          </label>
          <label class="field">镜像
            <input v-model.trim="form.image" class="input mono" placeholder="nginx:latest" required maxlength="240" />
          </label>
          <label class="field">版本
            <input v-model.trim="form.version" class="input" required maxlength="80" />
          </label>
          <label class="field">风险等级
            <select v-model="form.risk_level" class="select"><option value="low">低</option><option value="medium">中</option><option value="high">高</option></select>
          </label>
          <label class="field">默认宿主端口
            <input v-model.number="form.default_port" class="input" type="number" required min="1024" max="65535" />
          </label>
          <label class="field">容器端口
            <input v-model.number="form.container_port" class="input" type="number" required min="1" max="65535" />
          </label>
        </div>
        <label class="field mt-16">描述
          <textarea v-model.trim="form.description" class="textarea min-h-96" required maxlength="1000"></textarea>
        </label>
        <div class="form-grid mt-16">
          <label class="field">功能标签（每行一个）
            <textarea v-model="capabilities" class="textarea min-h-120" placeholder="Web 控制台"></textarea>
          </label>
          <label class="field">容器内数据目录（每行一个）
            <textarea v-model="volumes" class="textarea mono min-h-120" placeholder="/data"></textarea>
          </label>
        </div>
      </div>
    </section>

    <TemplateEnvironmentFields v-model="form.environment_fields" />

    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">默认挂载</h2></div>
      <div class="panel-body">
        <AppMountEditor v-model="form.mounts" edit-description />
      </div>
    </section>

    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">默认运行参数</h2></div>
      <div class="panel-body template-fields">
        <label class="field">PID 命名空间
          <select v-model="form.runtime_options.host_pid" class="select">
            <option :value="false">容器独立</option>
            <option :value="true">共享宿主机（--pid=host）</option>
          </select>
        </label>
        <label class="template-check"><input v-model="form.runtime_options.host_network" type="checkbox" />使用宿主网络</label>
        <div v-if="form.runtime_options.host_network" class="muted">应用使用容器端口直接监听宿主机，不创建端口映射。</div>
      </div>
    </section>

    <div class="toolbar">
      <button class="btn btn-primary" type="submit" :disabled="saving"><Save :size="17" />{{ saving ? '保存中' : '保存模板' }}</button>
      <RouterLink class="btn" to="/marketplace">取消</RouterLink>
    </div>
  </form>
</template>

<style scoped>
.template-form, .template-fields { display: grid; gap: 16px; }
.template-check { display: flex; align-items: center; gap: 8px; min-height: 36px; }
</style>
