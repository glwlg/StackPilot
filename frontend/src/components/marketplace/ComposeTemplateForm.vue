<script setup lang="ts">
import { ref } from 'vue'
import { Save } from 'lucide-vue-next'
import TemplateEnvironmentFields from '@/components/marketplace/TemplateEnvironmentFields.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppTemplate, ComposeTemplatePayload } from '@/types'

const props = defineProps<{ initial?: AppTemplate }>()
const emit = defineEmits<{ saved: [template: AppTemplate] }>()
const initial = props.initial
const riskLevels = ['low', 'medium', 'high'] as const
const form = ref<ComposeTemplatePayload>({
  key: initial?.key ?? '',
  name: initial?.name ?? '',
  category: initial?.category ?? '自定义',
  description: initial?.description ?? '',
  version: initial?.version ?? '1',
  risk_level: riskLevels.find((item) => item === initial?.risk_level) ?? 'medium',
  capabilities: [...(initial?.capabilities ?? [])],
  environment_fields: (initial?.environment_fields ?? []).map((field) => ({
    key: field.key, label: field.label, type: field.type ?? 'text', required: field.required ?? false,
  })),
  compose_content: initial?.compose_content ?? '',
})
const capabilities = ref(form.value.capabilities.join('\n'))
const error = ref('')
const saving = ref(false)

async function save() {
  if (saving.value) return
  saving.value = true
  error.value = ''
  try {
    const payload: ComposeTemplatePayload = {
      ...form.value,
      key: form.value.key.trim(),
      name: form.value.name.trim(),
      category: form.value.category.trim(),
      description: form.value.description.trim(),
      version: form.value.version.trim(),
      capabilities: capabilities.value.split('\n').map((item) => item.trim()).filter(Boolean),
      environment_fields: form.value.environment_fields.map((field) => ({ ...field, key: field.key.trim(), label: field.label.trim() })),
    }
    if (!payload.name || !payload.category || !payload.description || !payload.version || !payload.compose_content.trim()) {
      throw new Error('请填写完整的模板信息和 Compose 配置')
    }
    if (payload.environment_fields.some((field) => !field.label)) throw new Error('请填写每个环境变量的显示名称')
    const result = initial
      ? await stackpilotApi.updateComposeTemplate(initial.key, { ...payload, revision: initial.template_revision })
      : await stackpilotApi.createComposeTemplate(payload)
    emit('saved', result)
  } catch (err) {
    error.value = formatError(err)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <form class="compose-template-form" @submit.prevent="save">
    <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
    <div v-if="initial" class="alert">模板修改后适用于后续安装，已有实例的配置保持不变。</div>
    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">模板信息</h2></div>
      <div class="panel-body">
        <div class="form-grid">
          <label class="field">模板标识<input v-model.trim="form.key" class="input mono" required minlength="2" maxlength="80" pattern="[a-z0-9][a-z0-9-]*" :readonly="Boolean(initial)" /></label>
          <label class="field">应用名称<input v-model.trim="form.name" class="input" required maxlength="160" /></label>
          <label class="field">分类<input v-model.trim="form.category" class="input" required maxlength="80" /></label>
          <label class="field">版本<input v-model.trim="form.version" class="input" required maxlength="80" /></label>
          <label class="field">风险等级<select v-model="form.risk_level" class="select"><option value="low">低</option><option value="medium">中</option><option value="high">高</option></select></label>
        </div>
        <label class="field mt-16">描述<textarea v-model.trim="form.description" class="textarea min-h-96" required maxlength="1000"></textarea></label>
        <label class="field mt-16">功能标签（每行一个）<textarea v-model="capabilities" class="textarea" rows="3"></textarea></label>
      </div>
    </section>
    <TemplateEnvironmentFields v-model="form.environment_fields" />
    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">Compose 配置</h2></div>
      <div class="panel-body">
        <p class="muted">可用 Compose 变量引用上方声明的安装变量。密码等密文请在安装时填写。</p>
        <label class="field">Compose YAML<textarea v-model="form.compose_content" class="textarea mono compose-editor" required spellcheck="false"></textarea></label>
      </div>
    </section>
    <div class="toolbar">
      <button class="btn btn-primary" type="submit" :disabled="saving"><Save :size="17" />{{ saving ? '保存中' : '保存模板' }}</button>
      <RouterLink class="btn" to="/marketplace">取消</RouterLink>
    </div>
  </form>
</template>

<style scoped>
.compose-template-form { display: grid; gap: 16px; }
.compose-editor { min-height: 320px; line-height: 1.5; resize: vertical; }
</style>
