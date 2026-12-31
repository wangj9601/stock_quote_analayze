import { test, expect, type BrowserContext, type Page } from '@playwright/test'

const ADMIN_BASE_URL = process.env.ADMIN_BASE_URL ?? 'http://127.0.0.1:8001'

test.use({ baseURL: ADMIN_BASE_URL })

const MOCK_USER = {
  id: 1,
  username: 'admin',
  role: 'admin',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

async function setupAdminApiMocks(page: Page): Promise<void> {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = req.url()

    if (url.includes('/api/admin/auth/verify')) {
      const authHeader = req.headers()['authorization'] ?? ''
      const valid = authHeader.includes('mock-token')
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ valid }),
      })
      return
    }

    if (url.includes('/api/admin/auth/login')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          access_token: 'mock-token',
          user: MOCK_USER,
        }),
      })
      return
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        success: true,
        data: [],
        items: [],
        total: 0,
        list: [],
        logs: [],
        users: [],
        roles: [],
        permissions: [],
        jobs: [],
        workflows: [],
        reports: [],
        models: [],
        results: [],
      }),
    })
  })
}

async function injectAuthenticatedSession(context: BrowserContext): Promise<void> {
  await context.addInitScript((userJson) => {
    localStorage.setItem('admin_token', 'mock-token')
    localStorage.setItem('admin_user', userJson)
  }, JSON.stringify(MOCK_USER))
}

test.describe('管理端移动端分辨率自动分流与强参切换矩阵', () => {
  test('手机竖屏 390x844 与 360x800 访问 /dashboard 保留 query/hash 并跳至 /m/dashboard', async ({
    browser,
  }) => {
    for (const vp of [
      { width: 390, height: 844 },
      { width: 360, height: 800 },
    ]) {
      const context = await browser.newContext({ viewport: vp, screen: vp })
      await injectAuthenticatedSession(context)
      const page = await context.newPage()
      await setupAdminApiMocks(page)

      await page.goto('/dashboard?tab=fund-flow#top', { waitUntil: 'load' })
      await expect(page).toHaveURL(/\/m\/dashboard\?tab=fund-flow#top$/)
      await expect(page.locator('html')).toHaveAttribute('data-m-admin', '1')

      await context.close()
    }
  })

  test('手机横屏 844x390（screen 390x844）访问 /dashboard 自动分流至 /m/dashboard', async ({
    browser,
  }) => {
    const context = await browser.newContext({
      viewport: { width: 844, height: 390 },
      screen: { width: 390, height: 844 },
    })
    await injectAuthenticatedSession(context)
    const page = await context.newPage()
    await setupAdminApiMocks(page)

    await page.goto('/dashboard', { waitUntil: 'load' })
    await expect(page).toHaveURL(/\/m\/dashboard$/)
    await expect(page.locator('html')).toHaveAttribute('data-m-admin', '1')

    await context.close()
  })

  test('iPad mini 744x1133、1024x768 与 PC 1440x900 保持桌面路由且无 data-m-admin', async ({
    browser,
  }) => {
    const viewports = [
      { width: 744, height: 1133 },
      { width: 1024, height: 768 },
      { width: 1440, height: 900 },
    ]

    for (const vp of viewports) {
      const context = await browser.newContext({ viewport: vp, screen: vp })
      await injectAuthenticatedSession(context)
      const page = await context.newPage()
      await setupAdminApiMocks(page)

      for (const routePath of ['/dashboard', '/models']) {
        await page.goto(routePath, { waitUntil: 'load' })
        await expect(page).toHaveURL(new RegExp(`${routePath}$`))
        expect(page.url()).not.toContain('/m/')
        const hasMobileAttr = await page.evaluate(() =>
          document.documentElement.hasAttribute('data-m-admin')
        )
        expect(hasMobileAttr).toBe(false)
      }

      await context.close()
    }
  })

  test('手机 ?view=desktop 锁定桌面端、忽略 resize 且点击 #adminReturnMobilePill 返回 /m/*', async ({
    browser,
  }) => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      screen: { width: 390, height: 844 },
    })
    await injectAuthenticatedSession(context)
    const page = await context.newPage()
    await setupAdminApiMocks(page)

    await page.goto('/m/dashboard?view=desktop', { waitUntil: 'load' })
    await expect(page).toHaveURL(/\/dashboard$/)
    expect(page.url()).not.toContain('view=')
    expect(await page.evaluate(() => localStorage.getItem('admin_ui_mode'))).toBe('desktop')
    expect(await page.evaluate(() => document.documentElement.hasAttribute('data-m-admin'))).toBe(
      false
    )

    // 模拟窗口 resize，因已锁定 desktop 模式，不得被拉回 /m/*
    await page.setViewportSize({ width: 360, height: 800 })
    await page.evaluate(() => window.dispatchEvent(new Event('resize')))
    await page.waitForTimeout(450)
    await expect(page).toHaveURL(/\/dashboard$/)
    expect(page.url()).not.toContain('/m/')

    // 点击底部浮动胶囊按钮回到手机版
    const returnPill = page.locator('#adminReturnMobilePill')
    await expect(returnPill).toBeVisible()
    await returnPill.click()
    await expect(page).toHaveURL(/\/m\/dashboard$/)
    await expect(page.locator('html')).toHaveAttribute('data-m-admin', '1')
    expect(await page.evaluate(() => localStorage.getItem('admin_ui_mode'))).toBe('mobile')

    await context.close()
  })

  test('未登录回跳与 Open Redirect 恶意跳转拦截', async ({ browser }) => {
    // 1. 未登录访问 /m/logs?tab=app -> 跳到 /m/login?redirect=... -> 登录后回到 /m/logs?tab=app
    {
      const context = await browser.newContext({
        viewport: { width: 390, height: 844 },
        screen: { width: 390, height: 844 },
      })
      const page = await context.newPage()
      await setupAdminApiMocks(page)

      await page.goto('/m/logs?tab=app', { waitUntil: 'load' })
      await expect(page).toHaveURL(/\/m\/login\?redirect=/)

      await page.fill('#m-username', 'admin')
      await page.fill('#m-password', 'admin123')
      await page.click('.m-login-submit')

      await expect(page).toHaveURL(/\/m\/logs\?tab=app$/)
      await context.close()
    }

    // 2. 恶意 redirect=//evil.com 与 https://evil.com 被拦截，登录后安全落回 /m/dashboard
    for (const evilRedirect of ['//evil.com', 'https://evil.com']) {
      const context = await browser.newContext({
        viewport: { width: 390, height: 844 },
        screen: { width: 390, height: 844 },
      })
      const page = await context.newPage()
      await setupAdminApiMocks(page)

      await page.goto(`/m/login?redirect=${encodeURIComponent(evilRedirect)}`, {
        waitUntil: 'load',
      })
      await expect(page).toHaveURL(/\/m\/login/)

      await page.fill('#m-username', 'admin')
      await page.fill('#m-password', 'admin123')
      await page.click('.m-login-submit')

      await expect(page).toHaveURL(/\/m\/dashboard$/)
      expect(new URL(page.url()).origin).toBe(new URL(ADMIN_BASE_URL).origin)
      expect(new URL(page.url()).pathname.endsWith('/m/dashboard')).toBe(true)

      await context.close()
    }
  })

  test('同端口 8001 用户端静态资源 /m/stock.html?code=600519 正常返回用户端页面而非管理端 SPA', async ({
    browser,
  }) => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      screen: { width: 390, height: 844 },
    })
    const page = await context.newPage()
    await setupAdminApiMocks(page)

    const response = await page.goto('/m/stock.html?code=600519', { waitUntil: 'domcontentloaded' })
    expect(response?.status()).toBe(200)
    await expect(page).toHaveURL(/\/m\/stock\.html\?code=600519$/)
    await expect(page).toHaveTitle(/个股详情/)
    await expect(page.locator('#app')).toHaveCount(0)

    await context.close()
  })
})
