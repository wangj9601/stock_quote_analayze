import { test, expect } from '@playwright/test'

const MOBILE_PAGES = [
  'login.html',
  'index.html',
  'watchlist.html',
  'markets.html',
  'stock.html?code=600519&name=贵州茅台',
  'profile.html',
  'screening.html',
  'analysis.html',
  'trade.html',
  'recommend.html',
  'news.html',
  'stock_history.html?code=600519',
  'index_detail.html?code=000001',
  'board_detail.html?code=BK0001&name=测试板块',
  'indicator_data.html?code=600519',
  'indicator_details.html?code=600519',
  'stock_csb_score_detail.html?code=600519',
  'stock_csb_trace.html?code=600519',
  'stock_cupb_trace.html?code=600519',
  'stock_gms_score_detail.html?code=600519',
  'stock_gms_trace.html?code=600519',
  'stock_rpe_score_detail.html?code=600519',
  'stock_rpe_trace.html?code=600519',
  'stock_rs_trace.html?code=600519',
  'stock_sbbr_score_detail.html?code=600519',
  'stock_sbbr_trace.html?code=600519',
  'stock_smc_score_detail.html?code=600519',
  'stock_smc_trace.html?code=600519',
  'stock_urt_trace.html?code=600519',
  'stock_urt_score_detail.html?code=600519',
  'stock_vsb_trace.html?code=600519',
  'five_day_change_calculator.html',
  'triple_volume_observe.html',
  'agent.html',
]

test.describe('全站 34 个手机版页面无异常与无横向溢出巡检', () => {
  test('在 390x844 视口逐页巡检全部 34 页', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      screen: { width: 390, height: 844 },
    })
    const page = await context.newPage()

    // 拦截后端 /api/* 返回合法结构，确保离线静态巡检不被 401/500 干扰
    await page.route('**/api/**', async (route) => {
      const url = route.request().url()
      if (url.includes('/api/auth/permissions')) {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            permissions: [
              'channel.home',
              'channel.watchlist',
              'channel.quotes',
              'channel.screening',
              'channel.analyze',
              'channel.trade',
              'channel.news',
              'channel.profile',
            ],
            role: { code: 'tester', name: '测试角色' },
          }),
        })
        return
      }
      if (url.includes('/api/auth/status')) {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ authenticated: true, user: { id: 1, username: 'tester' } }),
        })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ success: true, data: [], items: [], total: 0 }),
      })
    })

    // 预设本地登录态避免受保护页跳回登录页
    await page.addInitScript(() => {
      localStorage.setItem('access_token', 'smoke-test-token')
      localStorage.setItem('userInfo', JSON.stringify({ id: 1, username: 'tester' }))
      localStorage.setItem(
        'userPermissions',
        JSON.stringify([
          'channel.home',
          'channel.watchlist',
          'channel.quotes',
          'channel.screening',
          'channel.analyze',
          'channel.trade',
          'channel.news',
          'channel.profile',
        ])
      )
    })

    for (const target of MOBILE_PAGES) {
      const pageErrors: string[] = []
      const onErr = (err: Error) => pageErrors.push(err.message)
      page.on('pageerror', onErr)

      await page.goto(`/m/${target}`, { waitUntil: 'load' })
      await page.waitForLoadState('networkidle').catch(() => {})
      await page.waitForTimeout(150)

      expect(pageErrors, `页面 /m/${target} 存在未捕获异常: ${pageErrors.join('; ')}`).toEqual([])

      const overflow = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
      }))
      expect(
        overflow.scrollWidth,
        `页面 /m/${target} 存在横向溢出 (${overflow.scrollWidth} > ${overflow.innerWidth})`
      ).toBeLessThanOrEqual(overflow.innerWidth)

      page.off('pageerror', onErr)
    }

    await context.close()
  })
})
