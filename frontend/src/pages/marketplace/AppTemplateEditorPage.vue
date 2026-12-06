<script setup lang="ts">
import { useRouter } from 'vue-router'
import AppTemplateForm from '@/components/marketplace/AppTemplateForm.vue'
import PageHeader from '@/components/shared/PageHeader.vue'

const router = useRouter()
</script>

<template>
  <section class="page">
    <PageHeader title="自定义模板" description="创建可安装的自托管应用模板。" />
    <AppTemplateForm @saved="router.push('/marketplace')" />
  </section>
</template>
