<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppTemplateForm from '@/components/marketplace/AppTemplateForm.vue'
import PageHeader from '@/components/shared/PageHeader.vue'
import StateBlock from '@/components/shared/StateBlock.vue'
import { formatError } from '@/services/api'
import { stackpilotApi } from '@/services/stackpilot'
import type { AppTemplate } from '@/types'

const route = useRoute()
const router = useRouter()
const template = ref<AppTemplate | null>(null)
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const result = await stackpilotApi.appTemplate(String(route.params.key))
    if (!result.custom || result.runtime !== 'docker') throw new Error('只能编辑自定义 Docker 模板')
    template.value = result
  } catch (err) {
    error.value = formatError(err)
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<template>
  <section class="page">
    <PageHeader title="编辑模板" :description="template?.name">
      <RouterLink class="btn" to="/marketplace">返回应用市场</RouterLink>
    </PageHeader>
    <StateBlock v-if="loading" title="正在读取模板" />
    <div v-else-if="error" class="alert alert-danger" role="alert">{{ error }} <button class="btn" type="button" @click="load">重试</button></div>
    <AppTemplateForm v-else-if="template" :initial="template" @saved="router.push('/marketplace')" />
  </section>
</template>
