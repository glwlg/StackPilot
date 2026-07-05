<script setup lang="ts">
import { X } from 'lucide-vue-next'
import { useNotificationStore } from '@/stores/notifications'

const notifications = useNotificationStore()
</script>

<template>
  <Teleport to="body">
    <div v-if="notifications.items.length" class="global-notifications" aria-live="polite">
      <article v-for="item in notifications.items" :key="item.id" class="global-notification" :class="`global-notification-${item.tone}`">
        <div>
          <strong>{{ item.title }}</strong>
          <span>{{ item.message }}</span>
        </div>
        <button class="icon-btn" type="button" aria-label="关闭提示" @click="notifications.remove(item.id)">
          <X :size="16" />
        </button>
      </article>
    </div>
  </Teleport>
</template>
