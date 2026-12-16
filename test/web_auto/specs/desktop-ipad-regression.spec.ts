import { test, expect } from '@playwright/test'

const DESKTOP_CORE_PAGES = [
  '/index.html',
  '/login.html',
  '/markets.html',
  '/stock.html?code=600519',
  '/screening.html',
  '/profile.html',
]

test.describe('桌面与 iPad 端零回归验证', () => {
  for (const vp of [
    { name: 'PC-1440x900', width: 1440, height: 900 },
    { name: 'iPadMini-744x1133', width: 744, height: 1133 },
    { name: 'iPad-1024x768', width: 1024, height: 768 },
  ]) {
    test(`${vp.name} 访问核心桌面页不误跳 /m/ 且无路由脚本报错`, async ({ browser }) => {
      const context = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
        screen: { width: vp.width, height: vp.height },
      })
      const page = await context.newPage()
      await page.route('**/api/**', async (route) => {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ success: true, data: [] }),
        })
      })

      for (const path of DESKTOP_CORE_PAGES) {
        const routerErrors: string[] = []
        const onErr = (e: Error) => {
          if (String(e.stack || e.message).includes('viewport-router')) {
            routerErrors.push(e.message)
          }
        }
        page.on('pageerror', onErr)
        await page.goto(path, { waitUntil: 'domcontentloaded' })
        expect(page.url(), `${vp.name} 访问 ${path} 不应误跳 /m/`).not.toContain('/m/')
        expect(routerErrors).toEqual([])
        page.off('pageerror', onErr)
      }

      await context.close()
    })
  }
})
