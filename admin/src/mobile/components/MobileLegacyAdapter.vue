<script setup lang="ts">
import { getCurrentInstance, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { setStoredUiMode, toDesktopAppPath } from '@/utils/viewportRouter'

interface Props {
  onSwitchDesktop?: () => void
}

const props = defineProps<Props>()

const emit = defineEmits<{
  (e: 'switch-desktop'): void
}>()

const instance = getCurrentInstance()
const route = useRoute()
const router = useRouter()
const dismissed = ref(false)

function handleSwitchDesktop(): void {
  const rawProps = instance?.vnode.props
  if (rawProps && 'onSwitchDesktop' in rawProps) {
    emit('switch-desktop')
    return
  }

  if (props.onSwitchDesktop) {
    props.onSwitchDesktop()
    return
  }

  emit('switch-desktop')
  setStoredUiMode('desktop')
  void router.replace({
    path: toDesktopAppPath(route.path),
    query: route.query,
    hash: route.hash,
  })
}
</script>

<template>
  <div class="m-legacy-shell">
    <div v-if="!dismissed" class="m-legacy-banner" role="note">
      <p class="m-legacy-banner-text">
        当前为兼容适配视图 · 复杂参数或对照分析建议切换桌面版
      </p>
      <div class="m-legacy-banner-actions">
        <button
          type="button"
          class="m-legacy-switch-btn"
          @click="handleSwitchDesktop"
        >
          切换桌面版
        </button>
        <button
          type="button"
          class="m-legacy-close-btn"
          aria-label="关闭提示"
          @click="dismissed = true"
        >
          &times;
        </button>
      </div>
    </div>

    <div class="m-legacy-wrap">
      <slot />
    </div>
  </div>
</template>

<style scoped>
.m-legacy-shell {
  width: 100%;
  max-width: 100%;
  overflow-x: clip;
}

.m-legacy-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px 6px 12px;
  background: var(--m-accent-soft, rgba(215, 181, 109, 0.2));
  border-bottom: 1px solid var(--m-border, #d8d2c7);
  color: var(--m-ink, #1a2332);
}

.m-legacy-banner-text {
  margin: 0;
  flex: 1 1 auto;
  min-width: 0;
  font-size: 12px;
  line-height: 1.4;
}

.m-legacy-banner-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.m-legacy-switch-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--m-radius-sm, 6px);
  border: 1px solid var(--m-brand, #234e70);
  background: var(--m-surface, #ffffff);
  color: var(--m-brand, #234e70);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}

.m-legacy-close-btn {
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
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
}
</style>
