<script setup lang="ts">
import Sidebar from './Sidebar.vue'
import TargetSelector from '@/components/target/TargetSelector.vue'
</script>

<template>
  <div class="app-shell">
    <Sidebar />
    <main class="main">
      <div class="main-topbar">
        <TargetSelector />
      </div>
      <slot />
    </main>
  </div>
</template>
