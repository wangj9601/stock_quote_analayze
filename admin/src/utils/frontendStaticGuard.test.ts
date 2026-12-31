import { describe, expect, it } from 'vitest'
import { shouldSkipFrontendStatic } from './frontendStaticGuard'

describe('shouldSkipFrontendStatic', () => {
  it('skips API, Vite internal, source, node_modules, and asset paths', () => {
    expect(shouldSkipFrontendStatic('/api/auth/login')).toBe(true)
    expect(shouldSkipFrontendStatic('/api/admin/users?page=1')).toBe(true)
    expect(shouldSkipFrontendStatic('/@vite/client')).toBe(true)
    expect(shouldSkipFrontendStatic('/@fs/e:/app/src/main.ts')).toBe(true)
    expect(shouldSkipFrontendStatic('/src/main.ts')).toBe(true)
    expect(shouldSkipFrontendStatic('/node_modules/vue/dist/vue.mjs')).toBe(true)
    expect(shouldSkipFrontendStatic('/assets/index-abc123.js')).toBe(true)
  })

  it('skips empty, root, admin index.html, and version.json paths', () => {
    expect(shouldSkipFrontendStatic('')).toBe(true)
    expect(shouldSkipFrontendStatic('?view=mobile')).toBe(true)
    expect(shouldSkipFrontendStatic('/')).toBe(true)
    expect(shouldSkipFrontendStatic('/index.html')).toBe(true)
    expect(shouldSkipFrontendStatic('/index.html?v=1')).toBe(true)
    expect(shouldSkipFrontendStatic('/version.json')).toBe(true)
    expect(shouldSkipFrontendStatic('/admin/version.json')).toBe(true)
    expect(shouldSkipFrontendStatic('/version.json?t=123')).toBe(true)
  })

  it('skips SPA routes without a file extension in the last segment', () => {
    expect(shouldSkipFrontendStatic('/m')).toBe(true)
    expect(shouldSkipFrontendStatic('/m/')).toBe(true)
    expect(shouldSkipFrontendStatic('/m/dashboard')).toBe(true)
    expect(shouldSkipFrontendStatic('/m/login')).toBe(true)
    expect(shouldSkipFrontendStatic('/m/models')).toBe(true)
    expect(shouldSkipFrontendStatic('/models')).toBe(true)
    expect(shouldSkipFrontendStatic('/dashboard')).toBe(true)
    expect(shouldSkipFrontendStatic('/login?redirect=%2Fm%2Flogs')).toBe(true)
    expect(shouldSkipFrontendStatic('/admin/m/dashboard')).toBe(true)
    expect(shouldSkipFrontendStatic('/admin/models')).toBe(true)
    expect(shouldSkipFrontendStatic('/m/dashboard?tab=1.2')).toBe(true)
    expect(shouldSkipFrontendStatic('/m/v1.0/logs')).toBe(true)
    expect(shouldSkipFrontendStatic('/.hidden')).toBe(true)
  })

  it('allows real frontend static files with extensions (including /m/*.html and /m/* assets)', () => {
    expect(shouldSkipFrontendStatic('/stock.html')).toBe(false)
    expect(shouldSkipFrontendStatic('/m/stock.html')).toBe(false)
    expect(shouldSkipFrontendStatic('/m/stock.html?code=600519')).toBe(false)
    expect(shouldSkipFrontendStatic('/m/board_detail.html')).toBe(false)
    expect(shouldSkipFrontendStatic('/m/index.html')).toBe(false)
    expect(shouldSkipFrontendStatic('/m/css/m-tokens.css')).toBe(false)
    expect(shouldSkipFrontendStatic('/m/js/m-api.js')).toBe(false)
    expect(shouldSkipFrontendStatic('/js/viewport-router.js')).toBe(false)
    expect(shouldSkipFrontendStatic('/css/style.css')).toBe(false)
    expect(shouldSkipFrontendStatic('/favicon.ico')).toBe(false)
  })
})
