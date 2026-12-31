export type UiMode = 'auto' | 'mobile' | 'desktop'

export const UI_MODE_STORAGE_KEY = 'admin_ui_mode'

export interface ViewportMetrics {
  vw: number
  vh: number
  sw?: number
  sh?: number
}

const VALID_UI_MODES: ReadonlySet<string> = new Set<UiMode>(['auto', 'mobile', 'desktop'])
const MAX_REDIRECT_LENGTH = 1024
const CONTROL_CHAR_RE = /[\u0000-\u001f\u007f]/
const SCHEME_PREFIX_RE = /^[a-zA-Z][a-zA-Z0-9+.-]*:/
const SLASH_SCHEME_PREFIX_RE = /^\/+[a-zA-Z][a-zA-Z0-9+.-]*:/

function getDefaultBaseUrl(): string {
  try {
    const envBase = (import.meta as { env?: { BASE_URL?: string } })?.env?.BASE_URL
    if (typeof envBase === 'string' && envBase.length > 0) {
      return envBase
    }
  } catch {
    // Fallback for non-Vite runtime
  }
  return '/'
}

function normalizeAppPath(appPath: string): string {
  if (!appPath) return '/'
  return appPath.startsWith('/') ? appPath : `/${appPath}`
}

export function normalizeBasePrefix(baseUrl?: string): string {
  const raw = (baseUrl ?? getDefaultBaseUrl()).trim()
  if (!raw || raw === '/') return ''
  const trimmed = raw.replace(/^\/+|\/+$/g, '')
  return trimmed ? `/${trimmed}` : ''
}

export function stripBasePrefix(pathname: string, baseUrl?: string): string {
  const normalizedPath = normalizeAppPath(pathname)
  const prefix = normalizeBasePrefix(baseUrl)
  if (!prefix) return normalizedPath
  if (normalizedPath === prefix) return '/'
  if (normalizedPath.startsWith(`${prefix}/`)) {
    const rest = normalizedPath.slice(prefix.length)
    return rest || '/'
  }
  return normalizedPath
}

export function withBasePrefix(appPath: string, baseUrl?: string): string {
  const normalized = normalizeAppPath(appPath)
  const prefix = normalizeBasePrefix(baseUrl)
  return `${prefix}${normalized}`
}

export function isMobileAppPath(appPath: string): boolean {
  return appPath === '/m' || appPath.startsWith('/m/')
}

export function toMobileAppPath(appPath: string): string {
  const normalized = normalizeAppPath(appPath)
  if (normalized === '/m' || normalized === '/m/') return '/m'
  if (normalized.startsWith('/m/')) return normalized
  if (normalized === '/') return '/m'
  return `/m${normalized}`
}

export function toDesktopAppPath(appPath: string): string {
  const normalized = normalizeAppPath(appPath)
  if (normalized === '/m' || normalized === '/m/') return '/'
  if (normalized.startsWith('/m/')) return normalized.slice(2)
  return normalized
}

export function detectPhoneViewport(metrics?: ViewportMetrics): boolean {
  const vw =
    metrics?.vw ??
    (typeof window !== 'undefined'
      ? window.innerWidth ||
        (typeof document !== 'undefined' ? document.documentElement?.clientWidth : 0) ||
        0
      : 0)
  const vh =
    metrics?.vh ??
    (typeof window !== 'undefined'
      ? window.innerHeight ||
        (typeof document !== 'undefined' ? document.documentElement?.clientHeight : 0) ||
        0
      : 0)
  if (!vw || !vh) return false

  const sw =
    metrics?.sw ?? (typeof window !== 'undefined' && window.screen?.width ? window.screen.width : vw)
  const sh =
    metrics?.sh ?? (typeof window !== 'undefined' && window.screen?.height ? window.screen.height : vh)
  const screenShort = Math.min(sw, sh)
  const viewportShort = Math.min(vw, vh)
  const isPhoneLandscape = viewportShort <= 540 && Math.max(vw, vh) <= 960 && screenShort <= 540
  const isPhonePortrait = vw < 768 && (screenShort <= 540 || vw <= 540)
  return isPhonePortrait || isPhoneLandscape
}

export function getStoredUiMode(): UiMode {
  try {
    if (typeof localStorage === 'undefined') return 'auto'
    const stored = localStorage.getItem(UI_MODE_STORAGE_KEY)
    if (stored && VALID_UI_MODES.has(stored)) {
      return stored as UiMode
    }
  } catch {
    // Ignore storage access errors
  }
  return 'auto'
}

export function setStoredUiMode(mode: UiMode): void {
  if (!VALID_UI_MODES.has(mode)) return
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(UI_MODE_STORAGE_KEY, mode)
    }
  } catch {
    // Ignore storage access errors
  }
}

export function shouldUseMobileMode(mode?: UiMode, metrics?: ViewportMetrics): boolean {
  const resolvedMode = mode ?? getStoredUiMode()
  if (resolvedMode === 'mobile') return true
  if (resolvedMode === 'desktop') return false
  return detectPhoneViewport(metrics)
}

export function parseViewQueryOverride(query: Record<string, unknown>): {
  mode: UiMode | null
  cleanedQuery: Record<string, unknown>
} {
  const { view, ...cleanedQuery } = query
  const candidate = Array.isArray(view) ? view[0] : view
  const mode: UiMode | null =
    typeof candidate === 'string' && VALID_UI_MODES.has(candidate) ? (candidate as UiMode) : null
  return { mode, cleanedQuery }
}

export function sanitizeAdminRedirect(
  raw: string | null | undefined,
  opts: { mobile: boolean; baseUrl?: string }
): string {
  const fallback = opts.mobile ? '/m/dashboard' : '/dashboard'
  if (!raw || typeof raw !== 'string') return fallback
  if (raw.length > MAX_REDIRECT_LENGTH) return fallback
  if (CONTROL_CHAR_RE.test(raw) || raw.includes('\\')) return fallback
  if (!raw.startsWith('/') || raw.startsWith('//')) return fallback
  if (SCHEME_PREFIX_RE.test(raw) || SLASH_SCHEME_PREFIX_RE.test(raw)) return fallback

  let decoded: string
  try {
    decoded = decodeURIComponent(raw)
  } catch {
    return fallback
  }

  if (
    CONTROL_CHAR_RE.test(decoded) ||
    decoded.includes('\\') ||
    decoded.includes('//') ||
    SCHEME_PREFIX_RE.test(decoded) ||
    SLASH_SCHEME_PREFIX_RE.test(decoded)
  ) {
    return fallback
  }

  // Split pathname / search / hash cleanly (hash before query per RFC 3986)
  let rest = raw
  let hash = ''
  const hashIdx = rest.indexOf('#')
  if (hashIdx !== -1) {
    hash = rest.slice(hashIdx)
    rest = rest.slice(0, hashIdx)
  }

  let search = ''
  const queryIdx = rest.indexOf('?')
  if (queryIdx !== -1) {
    search = rest.slice(queryIdx)
    rest = rest.slice(0, queryIdx)
  }

  const rawPathname = rest || '/'
  let decodedPathname: string
  try {
    decodedPathname = decodeURIComponent(rawPathname)
  } catch {
    return fallback
  }

  if (
    rawPathname.includes('//') ||
    rawPathname.split('/').includes('..') ||
    decodedPathname.includes('//') ||
    decodedPathname.split('/').includes('..')
  ) {
    return fallback
  }

  const appPath = stripBasePrefix(rawPathname, opts.baseUrl)
  const decodedAppPath = stripBasePrefix(decodedPathname, opts.baseUrl)
  const stripRepeatedMobilePrefix = (p: string): string => {
    let cur = p
    while (isMobileAppPath(cur)) {
      const next = toDesktopAppPath(cur)
      if (next === cur) break
      cur = next
    }
    return cur.length > 1 ? cur.replace(/\/+$/, '') : cur
  }

  const desktopNormalized = stripRepeatedMobilePrefix(appPath)
  const decodedDesktopNormalized = stripRepeatedMobilePrefix(decodedAppPath)
  if (desktopNormalized === '/login' || decodedDesktopNormalized === '/login') {
    return fallback
  }

  const targetAppPath = opts.mobile ? toMobileAppPath(desktopNormalized) : desktopNormalized
  return `${targetAppPath}${search}${hash}`
}

export function isInputFocused(): boolean {
  if (typeof document === 'undefined') return false
  const el = document.activeElement as HTMLElement | null
  if (!el || !el.tagName) return false
  const tag = el.tagName.toUpperCase()
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || Boolean(el.isContentEditable)
}
