<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps<{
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
}>()

const emit = defineEmits<{
  close: []
  confirm: []
}>()

const dialogRef = ref<HTMLElement | null>(null)
const cancelButtonRef = ref<HTMLButtonElement | null>(null)
const previouslyFocused = ref<HTMLElement | null>(null)

function focusableElements() {
  if (!dialogRef.value) return []
  return Array.from(
    dialogRef.value.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => !element.hasAttribute('aria-hidden'))
}

function closeDialog() {
  if (!props.busy) emit('close')
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    closeDialog()
    return
  }
  if (event.key !== 'Tab') return
  const focusables = focusableElements()
  if (!focusables.length) {
    event.preventDefault()
    return
  }
  const first = focusables[0]
  const last = focusables[focusables.length - 1]
  if (!first || !last) return
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

watch(
  () => props.open,
  async (open) => {
    if (open) {
      previouslyFocused.value = document.activeElement instanceof HTMLElement ? document.activeElement : null
      await nextTick()
      ;(cancelButtonRef.value || focusableElements()[0] || dialogRef.value)?.focus()
      return
    }
    await nextTick()
    previouslyFocused.value?.focus()
    previouslyFocused.value = null
  },
)

onBeforeUnmount(() => {
  previouslyFocused.value?.focus()
})
</script>

<template>
  <div v-if="open" class="modal-mask" @click.self="closeDialog" @keydown="handleKeydown">
    <div ref="dialogRef" class="modal" role="dialog" aria-modal="true" :aria-label="title" tabindex="-1">
      <h2>{{ title }}</h2>
      <p>{{ message }}</p>
      <slot />
      <div class="modal-actions">
        <button ref="cancelButtonRef" class="btn" type="button" :disabled="busy" @click="closeDialog">{{ cancelLabel || '取消' }}</button>
        <button v-if="showConfirm !== false" class="btn" :class="danger ? 'btn-danger' : 'btn-primary'" type="button" :disabled="busy || confirmDisabled" @click="$emit('confirm')">
          <span v-if="busy" class="btn-spinner" aria-hidden="true"></span>
          {{ busy ? busyLabel || '处理中' : confirmLabel || '确认' }}
        </button>
      </div>
    </div>
  </div>
</template>
