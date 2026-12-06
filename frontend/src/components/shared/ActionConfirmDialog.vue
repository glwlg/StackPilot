<script setup lang="ts">
import ConfirmDialog from './ConfirmDialog.vue'

withDefaults(defineProps<{
  open: boolean
  title: string
  message: string
  confirmLabel?: string
  cancelLabel?: string
  showConfirm?: boolean
  busyLabel?: string
  danger?: boolean
  busy?: boolean
  confirmDisabled?: boolean
}>(), { showConfirm: true })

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
    :cancel-label="cancelLabel"
    :show-confirm="showConfirm"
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
