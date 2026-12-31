import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  MOBILE_THEME_STORAGE_KEY,
  getStoredMobileTheme,
  syncMobileThemeDom,
  useMobileTheme,
} from './useMobileTheme'

function createFakeRootEl() {
  const attrs = new Map<string, string>()
  return {
    attrs,
    setAttribute(name: string, value: string) {
      attrs.set(name, value)
    },
    removeAttribute(name: string) {
      attrs.delete(name)
    },
  }
}

describe('useMobileTheme - getStoredMobileTheme & syncMobileThemeDom', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('defaults to light when localStorage is unavailable, invalid, or throws', () => {
    expect(MOBILE_THEME_STORAGE_KEY).toBe('admin_mobile_theme')
    expect(getStoredMobileTheme()).toBe('light')

    vi.stubGlobal('localStorage', {
      getItem: () => {
        throw new Error('storage disabled')
      },
      setItem: () => {},
      removeItem: () => {},
    })
    expect(getStoredMobileTheme()).toBe('light')

    const store = new Map<string, string>([[MOBILE_THEME_STORAGE_KEY, 'sepia']])
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => store.set(k, v),
      removeItem: (k: string) => store.delete(k),
    })
    expect(getStoredMobileTheme()).toBe('light')

    store.set(MOBILE_THEME_STORAGE_KEY, 'dark')
    expect(getStoredMobileTheme()).toBe('dark')

    store.set(MOBILE_THEME_STORAGE_KEY, 'light')
    expect(getStoredMobileTheme()).toBe('light')
  })

  it('sets data-m-admin and data-m-theme on mobile routes and removes both off mobile routes', () => {
    const root = createFakeRootEl()

    syncMobileThemeDom(true, 'light', root)
    expect(root.attrs.get('data-m-admin')).toBe('1')
    expect(root.attrs.get('data-m-theme')).toBe('light')

    syncMobileThemeDom(true, 'dark', root)
    expect(root.attrs.get('data-m-admin')).toBe('1')
    expect(root.attrs.get('data-m-theme')).toBe('dark')

    syncMobileThemeDom(false, 'dark', root)
    expect(root.attrs.has('data-m-admin')).toBe(false)
    expect(root.attrs.has('data-m-theme')).toBe(false)

    // Null-safe when no root element is available in Node
    expect(() => syncMobileThemeDom(true, 'dark', null)).not.toThrow()
  })
})

describe('useMobileTheme - reactive state, persistence, and route isolation', () => {
  let store: Map<string, string>
  let fakeRoot: ReturnType<typeof createFakeRootEl>

  beforeEach(() => {
    store = new Map<string, string>()
    fakeRoot = createFakeRootEl()

    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => store.set(k, v),
      removeItem: (k: string) => store.delete(k),
    })

    vi.stubGlobal('document', {
      documentElement: fakeRoot,
    })

    const api = useMobileTheme()
    api.applyForRoute(false)
    api.setTheme('light')
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('shares module-level reactive theme and isDark across callers and toggles cleanly', () => {
    const first = useMobileTheme()
    const second = useMobileTheme()

    expect(first.theme.value).toBe('light')
    expect(first.isDark.value).toBe(false)

    first.setTheme('dark')
    expect(second.theme.value).toBe('dark')
    expect(second.isDark.value).toBe(true)
    expect(store.get(MOBILE_THEME_STORAGE_KEY)).toBe('dark')

    second.toggleTheme()
    expect(first.theme.value).toBe('light')
    expect(first.isDark.value).toBe(false)
    expect(store.get(MOBILE_THEME_STORAGE_KEY)).toBe('light')
  })

  it('isolates DOM attributes strictly to /m/* routes and syncs live toggles on mobile', () => {
    const { setTheme, toggleTheme, applyForRoute } = useMobileTheme()

    // Desktop route: setting theme must NOT leak data-m-admin onto <html>
    setTheme('dark')
    expect(fakeRoot.attrs.has('data-m-admin')).toBe(false)
    expect(fakeRoot.attrs.has('data-m-theme')).toBe(false)

    // Entering /m/* route applies data-m-admin="1" and current theme
    applyForRoute(true)
    expect(fakeRoot.attrs.get('data-m-admin')).toBe('1')
    expect(fakeRoot.attrs.get('data-m-theme')).toBe('dark')

    // Toggling while on /m/* immediately updates DOM attribute
    toggleTheme()
    expect(fakeRoot.attrs.get('data-m-admin')).toBe('1')
    expect(fakeRoot.attrs.get('data-m-theme')).toBe('light')

    // Leaving /m/* removes both attributes immediately
    applyForRoute(false)
    expect(fakeRoot.attrs.has('data-m-admin')).toBe(false)
    expect(fakeRoot.attrs.has('data-m-theme')).toBe(false)
  })

  it('does not throw when localStorage.setItem fails in privacy mode', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => null,
      setItem: () => {
        throw new Error('QuotaExceededError')
      },
      removeItem: () => {},
    })

    const { setTheme, theme } = useMobileTheme()
    expect(() => setTheme('dark')).not.toThrow()
    expect(theme.value).toBe('dark')
  })
})
