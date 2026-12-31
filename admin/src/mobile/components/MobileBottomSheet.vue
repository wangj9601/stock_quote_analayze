<script lang="ts">
let activeSheetLockCount = 0
let savedBodyOverflow: string | null = null

function lockBodyScroll(): void {
  if (typeof document === 'undefined' || !document.body) return
  if (activeSheetLockCount === 0) {
    savedBodyOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
  }
  activeSheetLockCount += 1
}

function unlockBodyScroll(): void {
  if (typeof document === 'undefined' || !document.body) return
  if (activeSheetLockCount <= 0) return
  activeSheetLockCount -= 1
  if (activeSheetLockCount === 0) {
    document.body.style.overflow = savedBodyOverflow ?? ''
    savedBodyOverflow = null
  }
}
</script>

<script setup lang="ts">
import { onBeforeUnmount, useSlots, watch } from 'vue'

interface Props {
  modelValue: boolean
  title: string
  fullHeight?: boolean
  closeOnMask?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  fullHeight: false,
  closeOnMask: true,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
}>()

const slots = useSlots()

let isScrollLockedBySelf = false
let isKeyListenerBound = false

function close(): void {
  emit('update:modelValue', false)
}

function handleMaskClick(): void {
  if (props.closeOnMask) {
    close()
  }
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.modelValue) {
    event.stopPropagation()
    close()
  }
}

function activateOverlayEffects(): void {
  if (!isScrollLockedBySelf) {
    lockBodyScroll()
    isScrollLockedBySelf = true
  }
  if (!isKeyListenerBound && typeof window !== 'undefined') {
    window.addEventListener('keydown', handleKeydown)
    isKeyListenerBound = true
  }
}

function deactivateOverlayEffects(): void {
  if (isScrollLockedBySelf) {
    unlockBodyScroll()
    isScrollLockedBySelf = false
  }
  if (isKeyListenerBound && typeof window !== 'undefined') {
    window.removeEventListener('keydown', handleKeydown)
    isKeyListenerBound = false
  }
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      activateOverlayEffects()
    } else {
      deactivateOverlayEffects()
    }
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  deactivateOverlayEffects()
})
</script>

<template>
  <Teleport to="body">
    <Transition name="m-sheet-fade">
      <div
        v-if="modelValue"
        class="m-sheet-overlay"
        role="presentation"
        @click.self="handleMaskClick"
      >
        <section
          class="m-sheet-panel"
          :class="{ 'is-full-height': fullHeight }"
          role="dialog"
          aria-modal="true"
          :aria-label="title"
        >
          <div class="m-sheet-handle" aria-hidden="true">
            <span class="m-sheet-handle-bar" />
          </div>

          <header class="m-sheet-header">
            <h2 class="m-sheet-title">{{ title }}</h2>
            <button
              type="button"
              class="m-sheet-close"
              aria-label="关闭"
              @click="close"
            >
              <span aria-hidden="true">&times;</span>
            </button>
          </header>

          <div class="m-sheet-body" :class="{ 'has-footer': Boolean(slots.footer) }">
            <slot />
          </div>

          <footer v-if="slots.footer" class="m-sheet-footer">
            <slot name="footer" />
          </footer>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.m-sheet-overlay {
  position: fixed;
  inset: 0;
  z-index: var(--m-z-sheet-mask, 1200);
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  background: var(--m-mask, rgba(26, 35, 50, 0.48));
  padding-left: var(--m-safe-left, env(safe-area-inset-left, 0px));
  padding-right: var(--m-safe-right, env(safe-area-inset-right, 0px));
}

.m-sheet-panel {
  position: relative;
  z-index: var(--m-z-sheet, 1210);
  width: 100%;
  max-height: 88dvh;
  display: flex;
  flex-direction: column;
  background: var(--m-surface, #ffffff);
  color: var(--m-ink, #1a2332);
  border-top: 1px solid var(--m-border, #d8d2c7);
  border-radius: var(--m-radius-lg, 14px) var(--m-radius-lg, 14px) 0 0;
  box-shadow: var(--m-shadow-md, 0 8px 24px rgba(26, 35, 50, 0.14));
  overflow: hidden;
}

.m-sheet-panel.is-full-height {
  height: 92dvh;
  max-height: 92dvh;
}

.m-sheet-handle {
  display: flex;
  justify-content: center;
  padding: 8px 0 2px;
  flex-shrink: 0;
}

.m-sheet-handle-bar {
  width: 36px;
  height: 4px;
  border-radius: 999px;
  background: var(--m-border, #d8d2c7);
}

.m-sheet-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 8px 8px 16px;
  border-bottom: 1px solid var(--m-divider, #e7e2d9);
  flex-shrink: 0;
}

.m-sheet-title {
  margin: 0;
  flex: 1 1 auto;
  min-width: 0;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.3;
  color: var(--m-ink, #1a2332);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.m-sheet-close {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  min-height: 44px;
  padding: 0;
  border: none;
  border-radius: var(--m-radius-sm, 6px);
  background: transparent;
  color: var(--m-muted, #4b5866);
  font-size: 24px;
  line-height: 1;
  cursor: pointer;
}

.m-sheet-close:active {
  background: var(--m-surface-2, #f7f4ee);
}

.m-sheet-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  padding: 12px 16px calc(16px + var(--m-safe-bottom, env(safe-area-inset-bottom, 0px)));
}

.m-sheet-body.has-footer {
  padding-bottom: 12px;
}

.m-sheet-footer {
  flex-shrink: 0;
  padding: 10px 16px calc(12px + var(--m-safe-bottom, env(safe-area-inset-bottom, 0px)));
  border-top: 1px solid var(--m-divider, #e7e2d9);
  background: var(--m-surface, #ffffff);
}

.m-sheet-fade-enter-active,
.m-sheet-fade-leave-active {
  transition: opacity 0.2s ease;
}

.m-sheet-fade-enter-active .m-sheet-panel,
.m-sheet-fade-leave-active .m-sheet-panel {
  transition: transform 0.22s ease;
}

.m-sheet-fade-enter-from,
.m-sheet-fade-leave-to {
  opacity: 0;
}

.m-sheet-fade-enter-from .m-sheet-panel,
.m-sheet-fade-leave-to .m-sheet-panel {
  transform: translateY(100%);
}

@media (prefers-reduced-motion: reduce) {
  .m-sheet-fade-enter-active,
  .m-sheet-fade-leave-active,
  .m-sheet-fade-enter-active .m-sheet-panel,
  .m-sheet-fade-leave-active .m-sheet-panel {
    transition: none;
  }
}
</style>
