<script setup lang="ts">
import { computed } from 'vue'
import { Moon, Sun } from 'lucide-vue-next'
import { useColorScheme } from '@/composables/useColorScheme'

const { effectiveScheme, preference, toggleScheme } = useColorScheme()

const buttonTitle = computed(() => {
  const modeNote = preference.value === 'system' ? '跟随系统' : '手动固定'
  return effectiveScheme.value === 'dark'
    ? `深色模式（${modeNote}）· 点击切换到浅色`
    : `浅色模式（${modeNote}）· 点击切换到深色`
})
</script>

<template>
  <button
    class="theme-toggle-btn"
    type="button"
    :title="buttonTitle"
    :aria-label="effectiveScheme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
    @click="toggleScheme"
  >
    <span class="theme-option-to-dark">
      <Moon :size="16" aria-hidden="true" />
      <span class="sr-only">切换到深色模式</span>
    </span>
    <span class="theme-option-to-light">
      <Sun :size="16" aria-hidden="true" />
      <span class="sr-only">切换到浅色模式</span>
    </span>
  </button>
</template>
