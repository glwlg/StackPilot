<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { Save } from 'lucide-vue-next'
import PageHeader from '@/components/shared/PageHeader.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'

const router = useRouter()
const form = ref({
  key: '',
  name: '',
  category: '自定义',
  description: '',
  image: '',
  version: 'latest',
  default_port: 32120,
  container_port: 80,
  risk_level: 'medium',
  capabilities: '',
  volumes: '/data',
})
const error = ref('')
const saving = ref(false)

function lines(value: string) {
  return value
    .split('\n')
    .map((item) => item.trim())
    .filter(Boolean)
}

async function save() {
  error.value = ''
  saving.value = true
  try {
    await stackpilotApi.createAppTemplate({
      ...form.value,
      capabilities: lines(form.value.capabilities),
      volumes: lines(form.value.volumes),
    })
    await router.push('/marketplace')
  } catch (err) {
    error.value = formatError(err)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section class="page">
    <PageHeader title="自定义模板" description="创建可安装的自托管应用模板。" />
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <section class="panel">
      <div class="panel-header"><h2 class="panel-title">模板信息</h2></div>
      <div class="panel-body">
        <div class="form-grid">
          <div class="field">
            <label>模板标识</label>
            <input v-model="form.key" class="input" placeholder="my-app" />
          </div>
          <div class="field">
            <label>应用名称</label>
            <input v-model="form.name" class="input" placeholder="My App" />
          </div>
          <div class="field">
            <label>分类</label>
            <input v-model="form.category" class="input" />
          </div>
          <div class="field">
            <label>风险等级</label>
            <select v-model="form.risk_level" class="select">
              <option value="low">低</option>
              <option value="medium">中</option>
              <option value="high">高</option>
            </select>
          </div>
          <div class="field">
            <label>镜像</label>
            <input v-model="form.image" class="input" placeholder="nginx:latest" />
          </div>
          <div class="field">
            <label>版本</label>
            <input v-model="form.version" class="input" />
          </div>
          <div class="field">
            <label>默认宿主端口</label>
            <input v-model.number="form.default_port" class="input" type="number" min="1024" max="65535" />
          </div>
          <div class="field">
            <label>容器端口</label>
            <input v-model.number="form.container_port" class="input" type="number" min="1" max="65535" />
          </div>
        </div>
        <div class="field" style="margin-top: 16px">
          <label>描述</label>
          <textarea v-model="form.description" class="textarea" style="min-height: 96px"></textarea>
        </div>
        <div class="form-grid" style="margin-top: 16px">
          <div class="field">
            <label>能力</label>
            <textarea v-model="form.capabilities" class="textarea" style="min-height: 120px" placeholder="Web 控制台"></textarea>
          </div>
          <div class="field">
            <label>数据目录</label>
            <textarea v-model="form.volumes" class="textarea mono" style="min-height: 120px" placeholder="/data"></textarea>
          </div>
        </div>
        <button class="btn btn-primary" style="margin-top: 16px" :disabled="saving" @click="save">
          <Save :size="17" />
          {{ saving ? '保存中' : '保存模板' }}
        </button>
      </div>
    </section>
  </section>
</template>
