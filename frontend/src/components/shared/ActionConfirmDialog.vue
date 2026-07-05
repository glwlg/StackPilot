<script setup lang="ts">
import ConfirmDialog from './ConfirmDialog.vue'

defineProps<{
  open: boolean
  title: string
  message: string
  confirmLabel?: string
  busyLabel?: string
  danger?: boolean
  busy?: boolean
  confirmDisabled?: boolean
}>()

defineEmits<{
  close: []
  confirm: []
}>()
</script>

<template>
  <ConfirmDialog
    :open="open"
    :title="title"
    :message="message"
    :confirm-label="confirmLabel"
    :busy-label="busyLabel"
    :danger="danger"
    :busy="busy"
    :confirm-disabled="confirmDisabled"
    @close="$emit('close')"
    @confirm="$emit('confirm')"
  >
    <slot />
  </ConfirmDialog>
</template>
