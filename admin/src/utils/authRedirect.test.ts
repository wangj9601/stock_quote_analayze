import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  buildAdminLoginHref,
  handleFetchUnauthorized,
  redirectToAdminLogin,
  resetAuthRedirectThrottle,
} from './authRedirect'

describe('authRedirect - buildAdminLoginHref', () => {
  it('builds desktop and mobile login URLs for BASE_URL=/', () => {
    expect(
      buildAdminLoginHref({
        currentPathname: '/logs',
        currentSearch: '?tab=app',
        currentHash: '#top',
        baseUrl: '/',
      })
    ).toBe('/login?redirect=%2Flogs%3Ftab%3Dapp%23top')

    expect(
      buildAdminLoginHref({
        currentPathname: '/m/logs',
        currentSearch: '?tab=app',
        baseUrl: '/',
      })
    ).toBe('/m/login?redirect=%2Fm%2Flogs%3Ftab%3Dapp')

    // /models is desktop, NOT mobile
    expect(
      buildAdminLoginHref({
        currentPathname: '/models',
        baseUrl: '/',
      })
    ).toBe('/login?redirect=%2Fmodels')
  })

  it('builds desktop and mobile login URLs for BASE_URL=/admin/', () => {
    expect(
      buildAdminLoginHref({
        currentPathname: '/admin/logs',
        currentSearch: '?tab=app',
        baseUrl: '/admin/',
      })
    ).toBe('/admin/login?redirect=%2Flogs%3Ftab%3Dapp')

    expect(
      buildAdminLoginHref({
        currentPathname: '/admin/m/logs',
        currentSearch: '?tab=app',
        baseUrl: '/admin/',
      })
    ).toBe('/admin/m/login?redirect=%2Fm%2Flogs%3Ftab%3Dapp')

    expect(
      buildAdminLoginHref({
        currentPathname: '/admin/models',
        baseUrl: '/admin/',
      })
    ).toBe('/admin/login?redirect=%2Fmodels')
  })

  it('omits redirect query when already on /login or /m/login', () => {
    expect(
      buildAdminLoginHref({
        currentPathname: '/login',
        currentSearch: '?redirect=%2Flogs',
        baseUrl: '/',
      })
    ).toBe('/login')

    expect(
      buildAdminLoginHref({
        currentPathname: '/m/login',
        currentSearch: '?redirect=%2Fm%2Flogs',
        baseUrl: '/',
      })
    ).toBe('/m/login')

    expect(
      buildAdminLoginHref({
        currentPathname: '/admin/login',
        baseUrl: '/admin/',
      })
    ).toBe('/admin/login')

    expect(
      buildAdminLoginHref({
        currentPathname: '/admin/m/login',
        baseUrl: '/admin/',
      })
    ).toBe('/admin/m/login')
  })
})

describe('authRedirect - redirectToAdminLogin & handleFetchUnauthorized', () => {
  const storage = new Map<string, string>()
  const replaceMock = vi.fn()

  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-31T04:00:00Z'))
    resetAuthRedirectThrottle()
    storage.clear()
    storage.set('admin_token', 'jwt-token')
    storage.set('admin_user', '{"username":"admin"}')
    replaceMock.mockReset()

    vi.stubGlobal('localStorage', {
      getItem: (k: string) => storage.get(k) ?? null,
      setItem: (k: string, v: string) => {
        storage.set(k, v)
      },
      removeItem: (k: string) => {
        storage.delete(k)
      },
    })

    vi.stubGlobal('window', {
      location: {
        pathname: '/m/logs',
        search: '?tab=app',
        hash: '',
        replace: replaceMock,
      },
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('clears auth storage, redirects via location.replace, and throttles parallel 401 storms', () => {
    redirectToAdminLogin('/')
    expect(storage.has('admin_token')).toBe(false)
    expect(storage.has('admin_user')).toBe(false)
    expect(replaceMock).toHaveBeenCalledTimes(1)
    expect(replaceMock).toHaveBeenCalledWith('/m/login?redirect=%2Fm%2Flogs%3Ftab%3Dapp')

    // Second call within 2000ms is throttled
    redirectToAdminLogin('/')
    expect(replaceMock).toHaveBeenCalledTimes(1)

    // After 2000ms window, redirect is allowed again
    vi.advanceTimersByTime(2001)
    redirectToAdminLogin('/admin/')
    expect(replaceMock).toHaveBeenCalledTimes(2)
  })

  it('handleFetchUnauthorized returns true and redirects on 401, false otherwise', () => {
    const res403 = new Response(null, { status: 403 })
    expect(handleFetchUnauthorized(res403)).toBe(false)
    expect(replaceMock).not.toHaveBeenCalled()
    expect(storage.has('admin_token')).toBe(true)

    const res401 = new Response(null, { status: 401 })
    expect(handleFetchUnauthorized(res401)).toBe(true)
    expect(storage.has('admin_token')).toBe(false)
    expect(storage.has('admin_user')).toBe(false)
    expect(replaceMock).toHaveBeenCalledTimes(1)
  })
})
