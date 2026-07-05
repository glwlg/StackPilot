<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref } from 'vue'
import { MoreHorizontal } from 'lucide-vue-next'

defineProps<{
  label?: string
}>()

const open = ref(false)
const root = ref<HTMLElement | null>(null)
const trigger = ref<HTMLElement | null>(null)
const content = ref<HTMLElement | null>(null)
const menuStyle = ref<Record<string, string>>({})

async function toggle() {
  open.value = !open.value
  if (open.value) {
    updateMenuPosition()
    await nextTick()
    updateMenuPosition()
  }
}

function close() {
  open.value = false
}

function onPointerDown(event: PointerEvent) {
  const target = event.target as Node
  if (root.value?.contains(target) || content.value?.contains(target)) return
  close()
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') close()
}

function onScroll() {
  close()
}

function onResize() {
  if (open.value) updateMenuPosition()
}

function updateMenuPosition() {
  const triggerEl = trigger.value
  if (!triggerEl || typeof window === 'undefined') return
  const compact = window.matchMedia('(max-width: 560px)').matches
  if (compact) {
    menuStyle.value = {
      position: 'fixed',
      right: '10px',
      bottom: '12px',
      left: '10px',
      top: 'auto',
      zIndex: '60',
      minWidth: '0',
    }
    return
  }
  const rect = triggerEl.getBoundingClientRect()
  const gap = 6
  const right = Math.max(10, window.innerWidth - rect.right)
  const spaceBelow = window.innerHeight - rect.bottom
  const placeAbove = spaceBelow < 190 && rect.top > spaceBelow
  menuStyle.value = {
    position: 'fixed',
    right: `${right}px`,
    top: placeAbove ? 'auto' : `${Math.max(10, rect.bottom + gap)}px`,
    bottom: placeAbove ? `${Math.max(10, window.innerHeight - rect.top + gap)}px` : 'auto',
    zIndex: '60',
    minWidth: '190px',
  }
}

if (typeof window !== 'undefined') {
  window.addEventListener('pointerdown', onPointerDown)
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('resize', onResize)
  window.addEventListener('scroll', onScroll, true)
}

onBeforeUnmount(() => {
  window.removeEventListener('pointerdown', onPointerDown)
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('resize', onResize)
  window.removeEventListener('scroll', onScroll, true)
})
</script>

<template>
  <div ref="root" class="action-menu">
    <button ref="trigger" class="btn action-menu-trigger" type="button" :aria-expanded="open" @click="toggle">
      <MoreHorizontal :size="17" />
      <span v-if="label">{{ label }}</span>
    </button>
    <Teleport to="body">
      <div v-if="open" ref="content" class="action-menu-content" :style="menuStyle" role="menu" @click="close">
        <slot />
      </div>
    </Teleport>
  </div>
</template>
