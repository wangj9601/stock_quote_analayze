import { computed, ref, type ComputedRef, type Ref } from 'vue'

export type MobileTheme = 'light' | 'dark'

export const MOBILE_THEME_STORAGE_KEY = 'admin_mobile_theme'

export type ThemeRootElement = Pick<HTMLElement, 'setAttribute' | 'removeAttribute'>

const sharedTheme = ref<MobileTheme>(getStoredMobileTheme())
let activeMobileRoute = false

export function getStoredMobileTheme(): MobileTheme {
  try {
    if (typeof localStorage === 'undefined') return 'light'
    return localStorage.getItem(MOBILE_THEME_STORAGE_KEY) === 'dark' ? 'dark' : 'light'
  } catch {
    return 'light'
  }
}

function resolveRootElement(rootEl?: ThemeRootElement | null): ThemeRootElement | null {
  if (rootEl !== undefined) return rootEl
  if (typeof document !== 'undefined' && document.documentElement) {
    return document.documentElement
  }
  return null
}

export function syncMobileThemeDom(
  isMobileRoute: boolean,
  theme: MobileTheme,
  rootEl?: ThemeRootElement | null
): void {
  const target = resolveRootElement(rootEl)
  if (!target) return

  if (isMobileRoute) {
    target.setAttribute('data-m-admin', '1')
    target.setAttribute('data-m-theme', theme)
  } else {
    target.removeAttribute('data-m-admin')
    target.removeAttribute('data-m-theme')
  }
}

export interface UseMobileThemeReturn {
  theme: Ref<MobileTheme>
  isDark: ComputedRef<boolean>
  setTheme: (t: MobileTheme) => void
  toggleTheme: () => void
  applyForRoute: (isMobile: boolean, rootEl?: ThemeRootElement | null) => void
}

export function useMobileTheme(): UseMobileThemeReturn {
  const isDark = computed(() => sharedTheme.value === 'dark')

  function setTheme(t: MobileTheme): void {
    if (t !== 'light' && t !== 'dark') return
    sharedTheme.value = t
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(MOBILE_THEME_STORAGE_KEY, t)
      }
    } catch {
      // Ignore storage access errors
    }
    if (activeMobileRoute) {
      syncMobileThemeDom(true, t)
    }
  }

  function toggleTheme(): void {
    setTheme(sharedTheme.value === 'dark' ? 'light' : 'dark')
  }

  function applyForRoute(isMobile: boolean, rootEl?: ThemeRootElement | null): void {
    activeMobileRoute = isMobile
    syncMobileThemeDom(isMobile, sharedTheme.value, rootEl)
  }

  return {
    theme: sharedTheme,
    isDark,
    setTheme,
    toggleTheme,
    applyForRoute,
  }
}
