<script setup lang="ts">
import { onBeforeUnmount, watch } from 'vue'
import { X } from 'lucide-vue-next'

const props = defineProps<{
  open: boolean
  title: string
  description?: string
  size?: 'default' | 'wide'
}>()

const emit = defineEmits<{
  close: []
}>()

function close() {
  emit('close')
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && props.open) close()
}

watch(
  () => props.open,
  (open) => {
    if (open) window.addEventListener('keydown', onKeydown)
    else window.removeEventListener('keydown', onKeydown)
  },
  { immediate: true },
)

onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="drawer-mask" @click.self="close">
      <aside class="detail-drawer" :class="{ 'detail-drawer-wide': size === 'wide' }" role="dialog" aria-modal="true" :aria-label="title">
        <header class="drawer-header">
          <div class="min-w-0">
            <h2>{{ title }}</h2>
            <p v-if="description">{{ description }}</p>
          </div>
          <button class="btn drawer-close" type="button" aria-label="关闭" @click="close">
            <X :size="18" />
          </button>
        </header>
        <div v-if="$slots.meta" class="drawer-meta">
          <slot name="meta" />
        </div>
        <div class="drawer-body">
          <slot />
        </div>
        <footer v-if="$slots.footer" class="drawer-footer">
          <slot name="footer" />
        </footer>
      </aside>
    </div>
  </Teleport>
</template>
