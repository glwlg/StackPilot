<script setup lang="ts">
import { Plus, Trash2 } from 'lucide-vue-next'
import type { AppTemplatePayload } from '@/types'

const fields = defineModel<AppTemplatePayload['environment_fields']>({ required: true })
</script>

<template>
  <section class="panel">
    <div class="panel-header template-section-heading">
      <h2 class="panel-title">安装时填写的环境变量</h2>
      <button class="btn" type="button" @click="fields.push({ key: '', label: '', type: 'text', required: false })"><Plus :size="16" />添加变量</button>
    </div>
    <div class="panel-body template-fields">
      <div v-if="!fields.length" class="muted">暂无安装变量</div>
      <div v-for="(field, index) in fields" :key="index" class="template-env">
        <label class="field">变量名称
          <input v-model.trim="field.key" class="input mono" required maxlength="120" pattern="[A-Za-z_][A-Za-z0-9_]*" placeholder="APP_TOKEN" />
        </label>
        <label class="field">显示名称
          <input v-model.trim="field.label" class="input" required maxlength="160" />
        </label>
        <label class="field">输入类型
          <select v-model="field.type" class="select"><option value="text">文本</option><option value="password">密文</option></select>
        </label>
        <label class="template-check"><input v-model="field.required" type="checkbox" />必填</label>
        <button class="btn btn-ghost-danger" type="button" :aria-label="`移除变量 ${field.key || index + 1}`" @click="fields.splice(index, 1)"><Trash2 :size="16" />移除</button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.template-fields { display: grid; gap: 16px; }
.template-section-heading { display: flex; justify-content: space-between; gap: 12px; align-items: center; }
.template-env { display: grid; grid-template-columns: minmax(130px, 1fr) minmax(130px, 1fr) 120px auto auto; gap: 12px; align-items: end; }
.template-check { display: flex; align-items: center; gap: 8px; min-height: 36px; }
@media (max-width: 900px) { .template-env { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 540px) { .template-env { grid-template-columns: 1fr; } }
</style>
