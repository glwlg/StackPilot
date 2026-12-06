<script setup lang="ts">
import type { ManagedComposePreview } from '@/types'
defineProps<{ preview: ManagedComposePreview }>()
</script>

<template>
  <div class="compose-plan">
    <div>工作目录：<span class="mono">{{ preview.context.working_dir }}</span></div>
    <div v-for="file in preview.context.files" :key="file" class="mono">{{ file }}</div>
    <div>环境文件：{{ preview.context.env_files.join('、') || '无' }}</div>
    <div>Profiles：{{ preview.context.profiles.join('、') || '无' }}</div>
    <div v-if="preview.context.registry_config_dir">Docker 凭据目录：{{ preview.context.registry_config_dir }}</div>
    <div v-for="build in preview.builds" :key="build.service" class="alert alert-warning">
      服务 {{ build.service }} 将从 {{ build.context }} 构建镜像，Dockerfile：{{ build.dockerfile }}。请确认构建内容可信。
    </div>
    <div v-for="service in preview.services" :key="service.name" class="compose-service">
      <strong>{{ service.name }}</strong><span v-if="service.image"> · <span class="mono">{{ service.image }}</span></span>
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
  </div>
</template>

<style scoped>
.compose-plan { display: grid; gap: 12px; }
.compose-service { padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
</style>
