<script setup lang="ts">
defineProps<{
  columns: string[]
  emptyTitle?: string
  emptyDescription?: string
}>()
</script>

<template>
  <div class="data-table">
    <div class="table-shell">
      <table class="table table-compact">
        <thead>
          <tr>
            <th v-for="column in columns" :key="column">{{ column }}</th>
          </tr>
        </thead>
        <tbody>
          <slot />
        </tbody>
      </table>
    </div>
    <div v-if="!$slots.default && emptyTitle" class="empty">
      <strong>{{ emptyTitle }}</strong>
      <div v-if="emptyDescription" class="muted">{{ emptyDescription }}</div>
    </div>
  </div>
</template>
