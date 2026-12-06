<script setup lang="ts">
import { useRouter } from 'vue-router'
import ComposeTemplateForm from '@/components/marketplace/ComposeTemplateForm.vue'
import PageHeader from '@/components/shared/PageHeader.vue'

const router = useRouter()
</script>

<template>
  <section class="page">
    <PageHeader title="创建 Compose 模板" description="配置多服务应用及安装变量。" />
    <ComposeTemplateForm @saved="router.push('/marketplace')" />
  </section>
</template>
