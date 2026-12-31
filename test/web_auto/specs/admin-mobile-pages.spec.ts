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

const DEDICATED_AUTH_MOBILE_ROUTES = [
  '/m/dashboard',
  '/m/recommend-brief',
  '/m/scheduled-jobs',
  '/m/monitoring',
  '/m/datacollect',
  '/m/collection-workflows',
  '/m/logs',
  '/m/agent-monitor',
  '/m/selection-results',
  '/m/gms-watchlist',
  '/m/access-management',
  '/m/watchlist-management',
  '/m/report-management',
] as const

const SAMPLED_LEGACY_MOBILE_ROUTES = [
  '/m/models',
  '/m/gms-management',
  '/m/quotes',
  '/m/roles/1/permissions',
  '/m/reports/1',
] as const

async function setupAdminApiMocks(page: Page): Promise<void> {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = req.url()

    if (url.includes('/api/admin/auth/verify')) {
      const authHeader = req.headers()['authorization'] ?? ''
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ valid: authHeader.includes('mock-token') }),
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
        watchlist: [],
        records: [],
        summary: {},
        stats: {},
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

async function assertCleanMobileRender(page: Page, routePath: string): Promise<void> {
  const pageErrors: string[] = []
  const onErr = (err: Error) => pageErrors.push(err.message)
  page.on('pageerror', onErr)

  await page.goto(routePath, { waitUntil: 'load' })
  await page.waitForLoadState('networkidle').catch(() => {})
  await page.waitForTimeout(150)

  expect(pageErrors, `页面 ${routePath} 存在未捕获异常: ${pageErrors.join('; ')}`).toEqual([])

  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    hasMobileAttr: document.documentElement.getAttribute('data-m-admin'),
  }))

  expect(overflow.hasMobileAttr, `页面 ${routePath} 缺少 data-m-admin="1"`).toBe('1')
  expect(
    overflow.scrollWidth,
    `页面 ${routePath} 存在横向溢出 (${overflow.scrollWidth} > ${overflow.innerWidth})`
  ).toBeLessThanOrEqual(overflow.innerWidth + 1)

  page.off('pageerror', onErr)
}

test.describe('管理端移动端 14 个专属页与 5 个抽样旧页巡检及主题/全局入口回归', () => {
  for (const vp of [
    { width: 360, height: 800 },
    { width: 390, height: 844 },
  ]) {
    test(`在 ${vp.width}x${vp.height} 视口巡检全部 14 个专属页面与 5 个旧页面兼容路由`, async ({
      browser,
    }) => {
      // 1. /m/login（未登录状态）
      {
        const loginContext = await browser.newContext({ viewport: vp, screen: vp })
        const loginPage = await loginContext.newPage()
        await setupAdminApiMocks(loginPage)
        await assertCleanMobileRender(loginPage, '/m/login')
        await expect(loginPage.locator('.m-login-card')).toBeVisible()
        await loginContext.close()
      }

      // 2. 其余 13 个专属移动页 + 5 个旧版适配路由（已登录）
      const context = await browser.newContext({ viewport: vp, screen: vp })
      await injectAuthenticatedSession(context)
      const page = await context.newPage()
      await setupAdminApiMocks(page)

      for (const routePath of [...DEDICATED_AUTH_MOBILE_ROUTES, ...SAMPLED_LEGACY_MOBILE_ROUTES]) {
        await assertCleanMobileRender(page, routePath)

        if (vp.width === 360 && routePath === '/m/dashboard') {
          const mainTop = await page.locator('#m-admin-main').boundingBox()
          expect(mainTop, '未找到 #m-admin-main 容器').not.toBeNull()
          expect(
            mainTop!.y,
            `360x800 下 /m/dashboard 主内容区顶部位置过高 (${mainTop!.y}px >= 200px)`
          ).toBeLessThan(200)
        }
      }

      await context.close()
    })
  }

  test('浅色/深色主题切换更新 html[data-m-theme] 并在刷新后持久化', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      screen: { width: 390, height: 844 },
    })
    await injectAuthenticatedSession(context)
    const page = await context.newPage()
    await setupAdminApiMocks(page)

    await page.goto('/m/dashboard', { waitUntil: 'load' })
    await expect(page.locator('html')).toHaveAttribute('data-m-theme', 'light')

    // 切换为深色主题
    await page.click('button[aria-label="切换深色主题"]')
    await expect(page.locator('html')).toHaveAttribute('data-m-theme', 'dark')
    expect(await page.evaluate(() => localStorage.getItem('admin_mobile_theme'))).toBe('dark')

    // 刷新页面后依然保持 dark
    await page.reload({ waitUntil: 'load' })
    await expect(page.locator('html')).toHaveAttribute('data-m-theme', 'dark')

    // 切回浅色主题
    await page.click('button[aria-label="切换浅色主题"]')
    await expect(page.locator('html')).toHaveAttribute('data-m-theme', 'light')
    expect(await page.evaluate(() => localStorage.getItem('admin_mobile_theme'))).toBe('light')

    await context.close()
  })

  test('AllModulesSheet 可打开并搜索 PVFRS 命中对应策略入口', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      screen: { width: 390, height: 844 },
    })
    await injectAuthenticatedSession(context)
    const page = await context.newPage()
    await setupAdminApiMocks(page)

    await page.goto('/m/dashboard', { waitUntil: 'load' })
    await page.click('nav.m-tabbar button:has-text("全部")')

    const searchInput = page.locator('.m-all-search-input')
    await expect(searchInput).toBeVisible()
    await searchInput.fill('PVFRS')

    const entries = page.locator('.m-all-entry')
    await expect(entries).toHaveCount(2)
    await expect(entries.nth(0)).toContainText('PVFRS 交易策略')
    await expect(entries.nth(1)).toContainText('PVFRS 策略管理')

    await context.close()
  })

  test('桌面端 1440x900 与 768x1024 零回归：渲染 .admin-sidebar 且无 data-m-admin', async ({
    browser,
  }) => {
    for (const vp of [
      { width: 1440, height: 900 },
      { width: 768, height: 1024 },
    ]) {
      const context = await browser.newContext({ viewport: vp, screen: vp })
      await injectAuthenticatedSession(context)
      const page = await context.newPage()
      await setupAdminApiMocks(page)

      const pageErrors: string[] = []
      page.on('pageerror', (err) => pageErrors.push(err.message))

      for (const routePath of ['/dashboard', '/models']) {
        await page.goto(routePath, { waitUntil: 'load' })
        await page.waitForLoadState('networkidle').catch(() => {})
        await expect(page).toHaveURL(new RegExp(`${routePath}$`))
        await expect(page.locator('.admin-sidebar')).toBeAttached()
        if (vp.width === 1440) {
          await expect(page.locator('.admin-sidebar')).toBeVisible()
        }
        const hasMobileAttr = await page.evaluate(() =>
          document.documentElement.hasAttribute('data-m-admin')
        )
        expect(hasMobileAttr).toBe(false)
      }

      expect(pageErrors).toEqual([])
      await context.close()
    }
  })
})
