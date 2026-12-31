<template>
  <router-view />
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  getStoredUiMode,
  isInputFocused,
  isMobileAppPath,
  shouldUseMobileMode,
  toDesktopAppPath,
  toMobileAppPath,
} from '@/utils/viewportRouter'
import { getStoredMobileTheme, syncMobileThemeDom } from '@/mobile/composables/useMobileTheme'

const route = useRoute()
const router = useRouter()

// 仅同步 DOM 主题属性，不引入任何移动端 CSS，保证桌面端 chunk 零污染
watch(
  () => route.path,
  (path) => {
    syncMobileThemeDom(isMobileAppPath(path), getStoredMobileTheme())
  },
  { immediate: true }
)

let resizeTimer: ReturnType<typeof setTimeout> | null = null

function handleWindowResize(): void {
  if (resizeTimer) {
    clearTimeout(resizeTimer)
  }
  resizeTimer = setTimeout(() => {
    resizeTimer = null
    if (isInputFocused() || getStoredUiMode() !== 'auto') return

    const shouldUseMobile = shouldUseMobileMode('auto')
    const currentlyMobile = isMobileAppPath(route.path)
    if (shouldUseMobile !== currentlyMobile) {
      void router.replace({
        path: shouldUseMobile ? toMobileAppPath(route.path) : toDesktopAppPath(route.path),
        query: route.query,
        hash: route.hash,
      })
    }
  }, 300)
}

onMounted(() => {
  window.addEventListener('resize', handleWindowResize)
})

onUnmounted(() => {
  window.removeEventListener('resize', handleWindowResize)
  if (resizeTimer) {
    clearTimeout(resizeTimer)
    resizeTimer = null
  }
})
</script>

<style scoped>
/* Main app styles */
</style>