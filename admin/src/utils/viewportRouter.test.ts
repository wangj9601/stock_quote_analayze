import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  UI_MODE_STORAGE_KEY,
  detectPhoneViewport,
  getStoredUiMode,
  isInputFocused,
  isMobileAppPath,
  normalizeBasePrefix,
  parseViewQueryOverride,
  sanitizeAdminRedirect,
  setStoredUiMode,
  shouldUseMobileMode,
  stripBasePrefix,
  toDesktopAppPath,
  toMobileAppPath,
  withBasePrefix,
} from './viewportRouter'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('viewportRouter - base prefix & path helpers', () => {
  it('normalizes base prefixes for root and subpath deployments', () => {
    expect(normalizeBasePrefix('/')).toBe('')
    expect(normalizeBasePrefix('')).toBe('')
    expect(normalizeBasePrefix('/admin/')).toBe('/admin')
    expect(normalizeBasePrefix('/admin')).toBe('/admin')
    expect(normalizeBasePrefix('/sub/admin/')).toBe('/sub/admin')
  })

  it('strips base prefix only on exact segment boundaries', () => {
    expect(stripBasePrefix('/dashboard', '/')).toBe('/dashboard')
    expect(stripBasePrefix('/models', '/')).toBe('/models')
    expect(stripBasePrefix('/admin/models', '/admin/')).toBe('/models')
    expect(stripBasePrefix('/admin/m/logs', '/admin/')).toBe('/m/logs')
    expect(stripBasePrefix('/admin', '/admin/')).toBe('/')
    expect(stripBasePrefix('/admin/', '/admin/')).toBe('/')
    // Boundary safety: /admin2 must NOT be stripped by /admin/
    expect(stripBasePrefix('/admin2/models', '/admin/')).toBe('/admin2/models')
  })

  it('prepends base prefix cleanly for root and /admin/', () => {
    expect(withBasePrefix('/login', '/')).toBe('/login')
    expect(withBasePrefix('/m/login', '/')).toBe('/m/login')
    expect(withBasePrefix('/login', '/admin/')).toBe('/admin/login')
    expect(withBasePrefix('/m/login', '/admin/')).toBe('/admin/m/login')
    expect(withBasePrefix('/', '/admin/')).toBe('/admin/')
    expect(withBasePrefix('logs', '/admin/')).toBe('/admin/logs')
  })

  it('detects mobile app paths strictly by /m prefix without misclassifying /models', () => {
    expect(isMobileAppPath('/m')).toBe(true)
    expect(isMobileAppPath('/m/')).toBe(true)
    expect(isMobileAppPath('/m/dashboard')).toBe(true)
    expect(isMobileAppPath('/m/models')).toBe(true)

    expect(isMobileAppPath('/models')).toBe(false)
    expect(isMobileAppPath('/model-config')).toBe(false)
    expect(isMobileAppPath('/admin/models')).toBe(false)
    expect(isMobileAppPath('/dashboard')).toBe(false)
    expect(isMobileAppPath('/m-preview')).toBe(false)
    expect(isMobileAppPath(stripBasePrefix('/admin/models', '/admin/'))).toBe(false)
  })

  it('converts between desktop and mobile app paths idempotently', () => {
    expect(toMobileAppPath('/')).toBe('/m')
    expect(toMobileAppPath('/dashboard')).toBe('/m/dashboard')
    expect(toMobileAppPath('/models')).toBe('/m/models')
    expect(toMobileAppPath('/m')).toBe('/m')
    expect(toMobileAppPath('/m/')).toBe('/m')
    expect(toMobileAppPath('/m/dashboard')).toBe('/m/dashboard')
    expect(toMobileAppPath(toMobileAppPath('/models'))).toBe('/m/models')

    expect(toDesktopAppPath('/m')).toBe('/')
    expect(toDesktopAppPath('/m/')).toBe('/')
    expect(toDesktopAppPath('/m/dashboard')).toBe('/dashboard')
    expect(toDesktopAppPath('/m/models')).toBe('/models')
    expect(toDesktopAppPath('/models')).toBe('/models')
    expect(toDesktopAppPath('/dashboard')).toBe('/dashboard')
    expect(toDesktopAppPath(toDesktopAppPath('/m/models'))).toBe('/models')
  })
})

describe('viewportRouter - detectPhoneViewport boundary cases', () => {
  it('returns true for phone portrait 360x800', () => {
    expect(detectPhoneViewport({ vw: 360, vh: 800, sw: 360, sh: 800 })).toBe(true)
  })

  it('returns true for phone portrait 390x844', () => {
    expect(detectPhoneViewport({ vw: 390, vh: 844, sw: 390, sh: 844 })).toBe(true)
  })

  it('returns true for phone landscape 844x390 with screen 390x844', () => {
    expect(detectPhoneViewport({ vw: 844, vh: 390, sw: 390, sh: 844 })).toBe(true)
  })

  it('returns false for iPad mini 744x1133', () => {
    expect(detectPhoneViewport({ vw: 744, vh: 1133, sw: 744, sh: 1133 })).toBe(false)
  })

  it('returns false for tablet/desktop 1024x768', () => {
    expect(detectPhoneViewport({ vw: 1024, vh: 768, sw: 1024, sh: 768 })).toBe(false)
  })

  it('returns false for desktop 1440x900', () => {
    expect(detectPhoneViewport({ vw: 1440, vh: 900, sw: 1440, sh: 900 })).toBe(false)
  })

  it('returns false when viewport metrics are zero or unavailable in Node', () => {
    expect(detectPhoneViewport({ vw: 0, vh: 800 })).toBe(false)
    expect(detectPhoneViewport()).toBe(false)
  })
})

describe('viewportRouter - UI mode storage & view query override', () => {
  it('falls back to auto when localStorage is unavailable or invalid', () => {
    expect(getStoredUiMode()).toBe('auto')

    const store = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => {
        store.set(k, v)
      },
      removeItem: (k: string) => {
        store.delete(k)
      },
    })

    store.set(UI_MODE_STORAGE_KEY, 'unknown')
    expect(getStoredUiMode()).toBe('auto')

    setStoredUiMode('mobile')
    expect(store.get(UI_MODE_STORAGE_KEY)).toBe('mobile')
    expect(getStoredUiMode()).toBe('mobile')
    expect(shouldUseMobileMode(undefined, { vw: 1440, vh: 900 })).toBe(true)

    setStoredUiMode('desktop')
    expect(shouldUseMobileMode(undefined, { vw: 390, vh: 844 })).toBe(false)

    setStoredUiMode('auto')
    expect(shouldUseMobileMode(undefined, { vw: 390, vh: 844 })).toBe(true)
    expect(shouldUseMobileMode(undefined, { vw: 1440, vh: 900 })).toBe(false)
  })

  it('parses query.view override (string and array) and strips view while preserving other params', () => {
    expect(parseViewQueryOverride({ view: 'desktop', tab: 'app', page: '2' })).toEqual({
      mode: 'desktop',
      cleanedQuery: { tab: 'app', page: '2' },
    })

    expect(parseViewQueryOverride({ view: ['mobile', 'desktop'], q: '600519' })).toEqual({
      mode: 'mobile',
      cleanedQuery: { q: '600519' },
    })

    expect(parseViewQueryOverride({ view: 'auto' })).toEqual({
      mode: 'auto',
      cleanedQuery: {},
    })

    expect(parseViewQueryOverride({ view: 'invalid', tab: 'sys' })).toEqual({
      mode: null,
      cleanedQuery: { tab: 'sys' },
    })

    expect(parseViewQueryOverride({ tab: 'sys' })).toEqual({
      mode: null,
      cleanedQuery: { tab: 'sys' },
    })
  })
})

describe('viewportRouter - sanitizeAdminRedirect', () => {
  it('accepts valid deep links and normalizes between desktop and mobile targets', () => {
    expect(sanitizeAdminRedirect('/logs?tab=app#latest', { mobile: false })).toBe(
      '/logs?tab=app#latest'
    )
    expect(sanitizeAdminRedirect('/logs?tab=app#latest', { mobile: true })).toBe(
      '/m/logs?tab=app#latest'
    )
    expect(sanitizeAdminRedirect('/m/models?page=2', { mobile: false })).toBe('/models?page=2')
    expect(sanitizeAdminRedirect('/models?page=2', { mobile: true })).toBe('/m/models?page=2')
  })

  it('strips BASE_URL=/admin/ cleanly while keeping app-internal paths', () => {
    expect(
      sanitizeAdminRedirect('/admin/logs?tab=app', { mobile: false, baseUrl: '/admin/' })
    ).toBe('/logs?tab=app')
    expect(
      sanitizeAdminRedirect('/admin/logs?tab=app', { mobile: true, baseUrl: '/admin/' })
    ).toBe('/m/logs?tab=app')
    expect(
      sanitizeAdminRedirect('/admin/m/models', { mobile: true, baseUrl: '/admin/' })
    ).toBe('/m/models')
    expect(
      sanitizeAdminRedirect('/admin/models', { mobile: false, baseUrl: '/admin/' })
    ).toBe('/models')
    expect(
      sanitizeAdminRedirect('/logs?tab=app', { mobile: false, baseUrl: '/admin/' })
    ).toBe('/logs?tab=app')
  })

  it('rejects open redirects, protocol schemes, encoded bypasses, traversal, and control chars', () => {
    const malicious = [
      '',
      null,
      undefined,
      '//evil.com',
      'https://evil.com',
      'http://evil.com/login',
      'javascript:alert(1)',
      '/%5cevil.com',
      '/%2f%2fevil.com',
      '/\\evil.com',
      '/../secret',
      '/logs/../secret',
      '/%2e%2e/secret',
      '/logs\r\nX-Injected: 1',
      '/logs\0null',
      '/%E0%A4%A',
      `/${'a'.repeat(1025)}`,
    ]

    for (const input of malicious) {
      expect(sanitizeAdminRedirect(input, { mobile: false }), `desktop: ${String(input)}`).toBe(
        '/dashboard'
      )
      expect(sanitizeAdminRedirect(input, { mobile: true }), `mobile: ${String(input)}`).toBe(
        '/m/dashboard'
      )
    }
  })

  it('rejects login paths to prevent redirect loops', () => {
    expect(sanitizeAdminRedirect('/login', { mobile: false })).toBe('/dashboard')
    expect(sanitizeAdminRedirect('/login?redirect=%2Flogs', { mobile: true })).toBe('/m/dashboard')
    expect(sanitizeAdminRedirect('/m/login', { mobile: true })).toBe('/m/dashboard')
    expect(sanitizeAdminRedirect('/m/login', { mobile: false })).toBe('/dashboard')
    expect(
      sanitizeAdminRedirect('/admin/login', { mobile: false, baseUrl: '/admin/' })
    ).toBe('/dashboard')
    expect(
      sanitizeAdminRedirect('/admin/m/login', { mobile: true, baseUrl: '/admin/' })
    ).toBe('/m/dashboard')
    expect(sanitizeAdminRedirect('/%6cogin', { mobile: false })).toBe('/dashboard')
    expect(sanitizeAdminRedirect('/%6cogin', { mobile: true })).toBe('/m/dashboard')
    expect(sanitizeAdminRedirect('/m/m/login', { mobile: false })).toBe('/dashboard')
    expect(sanitizeAdminRedirect('/m/m/login', { mobile: true })).toBe('/m/dashboard')
    expect(sanitizeAdminRedirect('/m/m/logs?tab=app', { mobile: true })).toBe('/m/logs?tab=app')
    expect(sanitizeAdminRedirect('/m/m/logs?tab=app', { mobile: false })).toBe('/logs?tab=app')
  })
})

describe('viewportRouter - isInputFocused', () => {
  it('returns false when document is unavailable and true for editable elements', () => {
    expect(isInputFocused()).toBe(false)

    vi.stubGlobal('document', { activeElement: { tagName: 'INPUT', isContentEditable: false } })
    expect(isInputFocused()).toBe(true)

    vi.stubGlobal('document', { activeElement: { tagName: 'TEXTAREA', isContentEditable: false } })
    expect(isInputFocused()).toBe(true)

    vi.stubGlobal('document', { activeElement: { tagName: 'SELECT', isContentEditable: false } })
    expect(isInputFocused()).toBe(true)

    vi.stubGlobal('document', { activeElement: { tagName: 'DIV', isContentEditable: true } })
    expect(isInputFocused()).toBe(true)

    vi.stubGlobal('document', { activeElement: { tagName: 'BUTTON', isContentEditable: false } })
    expect(isInputFocused()).toBe(false)
  })
})
