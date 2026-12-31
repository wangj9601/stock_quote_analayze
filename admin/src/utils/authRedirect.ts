import {
  isMobileAppPath,
  sanitizeAdminRedirect,
  stripBasePrefix,
  toDesktopAppPath,
  withBasePrefix,
} from './viewportRouter'

const REDIRECT_THROTTLE_MS = 2000
let lastRedirectAt = 0

export function resetAuthRedirectThrottle(): void {
  lastRedirectAt = 0
}

export function buildAdminLoginHref(opts: {
  currentPathname: string
  currentSearch?: string
  currentHash?: string
  baseUrl?: string
}): string {
  const appPath = stripBasePrefix(opts.currentPathname || '/', opts.baseUrl)
  const isMobile = isMobileAppPath(appPath)
  const loginAppPath = isMobile ? '/m/login' : '/login'
  const loginHref = withBasePrefix(loginAppPath, opts.baseUrl)

  const desktopPath = toDesktopAppPath(appPath)
  const desktopNormalized = desktopPath.length > 1 ? desktopPath.replace(/\/+$/, '') : desktopPath
  if (desktopNormalized === '/login') {
    return loginHref
  }

  const rawCurrent = `${appPath}${opts.currentSearch || ''}${opts.currentHash || ''}`
  const safeRedirect = sanitizeAdminRedirect(rawCurrent, {
    mobile: isMobile,
    baseUrl: opts.baseUrl,
  })
  return `${loginHref}?redirect=${encodeURIComponent(safeRedirect)}`
}

export function redirectToAdminLogin(baseUrl?: string): void {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.removeItem('admin_token')
      localStorage.removeItem('admin_user')
    }
  } catch {
    // Ignore storage access errors
  }

  const now = Date.now()
  if (lastRedirectAt > 0 && now - lastRedirectAt < REDIRECT_THROTTLE_MS) {
    return
  }
  lastRedirectAt = now

  if (typeof window === 'undefined' || !window.location) {
    return
  }

  const href = buildAdminLoginHref({
    currentPathname: window.location.pathname || '/',
    currentSearch: window.location.search || '',
    currentHash: window.location.hash || '',
    baseUrl,
  })

  if (typeof window.location.replace === 'function') {
    window.location.replace(href)
  } else {
    window.location.href = href
  }
}

export function handleFetchUnauthorized(res: Pick<Response, 'status'>): boolean {
  if (res.status === 401) {
    redirectToAdminLogin()
    return true
  }
  return false
}
