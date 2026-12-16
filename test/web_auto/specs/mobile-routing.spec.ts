import { test, expect } from '@playwright/test'

test.describe('移动端分辨率自动分流与强参切换矩阵', () => {
  test('手机竖屏 390x844 自动分流至 /m/ 并保留 query 与 hash', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      screen: { width: 390, height: 844 },
    })
    const page = await context.newPage()
    await page.goto('/stock.html?code=600519#kline', { waitUntil: 'domcontentloaded' })
    await expect(page).toHaveURL(/\/m\/stock\.html\?code=600519#kline$/)
    await context.close()
  })

  test('安卓小屏 360x800 自动分流至 /m/index.html', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 360, height: 800 },
      screen: { width: 360, height: 800 },
    })
    const page = await context.newPage()
    await page.goto('/index.html', { waitUntil: 'domcontentloaded' })
    await expect(page).toHaveURL(/\/m\/index\.html$/)
    await context.close()
  })

  test('手机横屏 844x390 保持在 /m/', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 844, height: 390 },
      screen: { width: 390, height: 844 },
    })
    const page = await context.newPage()
    await page.goto('/index.html', { waitUntil: 'domcontentloaded' })
    await expect(page).toHaveURL(/\/m\/index\.html$/)
    await context.close()
  })

  test('iPad mini 竖屏 744x1133 保持桌面版不误跳 /m/', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 744, height: 1133 },
      screen: { width: 744, height: 1133 },
    })
    const page = await context.newPage()
    await page.goto('/index.html', { waitUntil: 'domcontentloaded' })
    await expect(page).toHaveURL(/\/index\.html$/)
    expect(page.url()).not.toContain('/m/')
    await context.close()
  })

  test('标准 iPad 横屏 1024x768 与 PC 1440x900 保持桌面版', async ({ browser }) => {
    for (const vp of [
      { width: 1024, height: 768 },
      { width: 1440, height: 900 },
    ]) {
      const context = await browser.newContext({ viewport: vp, screen: vp })
      const page = await context.newPage()
      await page.goto('/index.html', { waitUntil: 'domcontentloaded' })
      expect(page.url()).not.toContain('/m/')
      await context.close()
    }
  })

  test('?view=desktop 与 ?view=mobile 强制切换、持久化记忆且无死循环', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      screen: { width: 390, height: 844 },
    })
    const page = await context.newPage()
    await page.route('**/api/**', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ success: true, data: [] }),
      })
    })
    // 手机访问 ?view=desktop 强制回桌面并清理 view 参数
    await page.goto('/m/login.html?view=desktop', { waitUntil: 'load' })
    await expect(page).toHaveURL(/\/login\.html$/)
    expect(await page.evaluate(() => localStorage.getItem('bf_ui_mode'))).toBe('desktop')

    // 再次访问 /login.html 依然锁定桌面版
    await page.goto('/login.html', { waitUntil: 'load' })
    expect(page.url()).not.toContain('/m/')

    // ?view=mobile 切回手机版
    await page.goto('/login.html?view=mobile', { waitUntil: 'load' })
    await expect(page).toHaveURL(/\/m\/login\.html$/)
    expect(await page.evaluate(() => localStorage.getItem('bf_ui_mode'))).toBe('mobile')
    await context.close()
  })

  test('排除的测试/预览页在手机端不触发自动跳转', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      screen: { width: 390, height: 844 },
    })
    const page = await context.newPage()
    for (const excluded of ['animation-test.html', 'clear_cache_instructions.html']) {
      await page.goto(`/${excluded}`, { waitUntil: 'domcontentloaded' })
      expect(page.url()).toContain(`/${excluded}`)
      expect(page.url()).not.toContain('/m/')
    }
    await context.close()
  })
})
