# 管理端手机小屏独立移动版实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不新增端口、不改后端 API、不影响 PC 与 iPad 桌面端体验的前提下，为 `admin/` 构建同 SPA `/m/*` 独立移动版布局（含独立移动壳层、移动登录页、浅/深双主题、13 个高频页专属重构及长尾页通用适配）。

**Architecture:** 在现有 `admin/`（Vue 3 + Vite + Pinia + Vue Router + Element Plus）中挂载 `/m/login` 与 `/m/*` 镜像路由树，所有移动端视图、组件、composable 与样式收敛于 `admin/src/mobile/` 并通过路由懒加载分包；通过 `index.html` 同步预分流脚本 + `viewportRouter.ts` + Router 守卫对齐用户端手机竖/横屏分流阈值并兼容 `BASE_URL=/` 与 `/admin/`；通过抽取仪表板、采集共用 composable 与统一 401 处理避免逻辑分裂。

**Tech Stack:** Vue 3.4, TypeScript 5.2, Vite 4.5, Vue Router 4.2, Pinia 2.1, Element Plus 2.4, ECharts 5.6, Vitest 0.34, Playwright (`test/web_auto`).

**Spec:** `docs/superpowers/specs/2026-12-31-admin-mobile-design.md`

---

## Global Constraints

- **零新增端口与零后端改动**：所有移动路由运行在现有管理端 `8001` 端口与同一 SPA 产物的 `/m/*` 路径下，100% 复用现有 `/api/admin/*`、`/api/screening/*`、`/api/market_review/*`、`/api/market/*` 等接口。
- **双 `BASE_URL` 兼容**：所有路由互转、401 跳转、首屏预分流、短码识别与 `redirect` 解析必须统一剥离 `import.meta.env.BASE_URL`（同时支持 `/` 与 `/admin/`）。
- **前缀判定禁止子串匹配**：移动路径判断统一使用 `appPath === '/m' || appPath.startsWith('/m/')`，严禁使用 `includes('/m')`（防止误判 `/models`）。
- **样式作用域与分包严格隔离**：`m-tokens.css`、`m-shell.css`、`m-legacy.css` 严禁在 `main.ts` 或 `style.css` 全局引入；所有移动样式和 Element Plus 令牌覆盖必须限定在 `html[data-m-admin="1"]` 下，离开 `/m/*` 立即移除该属性；`src/mobile/*` 不得打入桌面入口或桌面页面 chunk。
- **触控与防缩放基线**：交互热区 `>= 44×44px`，表单控件字号 `>= 16px`，数值/代码启用 `tabular-nums`，固定顶底栏叠加 `env(safe-area-inset-*)`。
- **导航叠层互斥**：同一页面最多保留一层页内横向胶囊；360×800 首屏必须能看到主任务内容区。
- **危险操作二次确认**：强删、强覆、强停、删除、取消运行、退出登录均需显式二次确认。

## Review Focus

1. **桌面 `/models` 误伤**：无论 `BASE_URL=/` 还是 `BASE_URL=/admin/`，访问 `/models` 或 `/admin/models` 在 PC/iPad 视口绝不能被判为移动版或挂载 `data-m-admin="1"`（Test in Task 1, Task 2, Task 3）。
2. **开放重定向绕过**：`?redirect=` 传入 `//evil.com`、`https://evil.com`、`javascript:alert(1)`、`/%5cevil.com`、`/%2f%2fevil.com`、`/other-app/x`（超出 `/admin` base）、`/login`、`/m/login` 时，必须被拦截并回退默认首页（Test in Task 2, Task 14）。
3. **本地 `8001` 外链静态闭环**：`admin/vite.config.ts` 不得跳过 `/m/*.html`，手机视口在 `8001` 打开 `/stock.html` / `/m/stock.html` / `/m/board_detail.html` 必须继续返回用户站静态页面，同时管理端无后缀 `/m/dashboard` 等路由不与 `frontend/` 冲突（Test in Task 3, Task 14）。
4. **手动锁桌面不被 `resize` 抢路由 + 横屏 `screen` 判定**：手机锁定 `desktop` 后触发 `resize`（含旋转屏幕与输入框聚焦软键盘弹出）不得跳回 `/m/*`；`auto` 模式下 `viewport: 844×390` + `screen: 390×844` 必须进入 `/m/*`（Test in Task 2, Task 14）。
5. **非 Axios `fetch` 401 失灵与主题残留**：`screeningPublicApi.ts` 等 `fetch` 接口返回 401 时必须触发同口径登录跳转；路由从 `/m/*` 切回桌面路由后 `html` 上的 `data-m-admin` 与 `data-m-theme` 必须彻底清除（Test in Task 2, Task 3）。

---

## File Structure

### 基础配置、导航、工具与服务改造（Wave 1）
- Create: `admin/src/navigation/adminMenu.ts` — 全站固定业务路由目录单源（含 PVFRS 与分组、关键字、桌面侧栏展示标记）
- Modify: `admin/src/archive/catalog.ts` — 补齐缺失短码并支持剥离 `/m` 前缀与 `BASE_URL`
- Create: `admin/src/utils/viewportRouter.ts` — `BASE_URL` 规范化、前缀判定、视口公式、UI 模式持久化、`sanitizeAdminRedirect`、路径互转
- Create: `admin/src/utils/authRedirect.ts` — Axios 与 `fetch` 共用的 401 清态跳转登录辅助
- Modify: `admin/src/services/api.ts` — 401 拦截改用 `redirectToAdminLogin()`
- Modify: `admin/src/services/screeningPublicApi.ts`、`admin/src/services/boardFundFlow.service.ts`、`admin/src/services/boardSectorTrend.service.ts`、`admin/src/services/stockFundFlowRank.service.ts`、`admin/src/services/marketReview.service.ts`、`admin/src/services/dragonTiger.service.ts`、`admin/src/services/gmsApi.ts`、`admin/src/services/csbApi.ts`、`admin/src/services/envSyncApi.ts`、`admin/src/views/PVFRSStrategyView.vue` — `fetch` 响应 `res.status === 401` 时调用 `redirectToAdminLogin()`
- Modify: `admin/vite.config.ts` — 引入 `frontendStaticGuard` 放行管理端无后缀 `/m/*` SPA 路由，同时保留 `frontend/m/*.html` 静态托管
- Create: `admin/src/utils/frontendStaticGuard.ts` — `shouldSkipFrontendStatic` 纯函数（供 `vite.config.ts` 与 Vitest 共用）
- Modify: `admin/index.html` — `<head>` 同步预分流 + 深/浅色属性预置脚本
- Create: `admin/src/mobile/composables/useMobileTheme.ts` — 浅/深色主题管理与 `html[data-m-admin]` 作用域清理
- Create: `admin/src/mobile/styles/m-tokens.css`、`m-shell.css`、`m-legacy.css`
- Create: `admin/src/mobile/components/MobileBottomSheet.vue`、`MobileFilterBar.vue`、`MobileStatStrip.vue`、`MobileCardList.vue`、`MobileSubNavTabs.vue`、`AllModulesSheet.vue`、`MobileLegacyAdapter.vue`
- Create: `admin/src/mobile/layouts/MobileAdminLayout.vue`
- Create: `admin/src/mobile/views/MobileLoginView.vue`
- Modify: `admin/src/views/LoginView.vue` — 支持安全 `?redirect=` 回跳
- Modify: `admin/src/views/AdminLayout.vue` — 复用 `adminMenu.ts` 菜单配置，在手机强制桌面态右下角挂载「切换手机版」悬浮胶囊
- Modify: `admin/src/App.vue` — 全局 `resize` 监听（仅 `auto` 模式且非输入态触发分流）
- Modify: `admin/src/router/index.ts` — 挂载 `/m/login` 与 `/m/*` 镜像路由树（显式继承 `meta.requiresAuth`）、整合分流守卫与鉴权守卫

### 共享 Composable 与 13 个高频专属视图（Wave 2～4）
- Wave 2: `admin/src/composables/useFundFlowDashboard.ts`、`admin/src/mobile/views/MobileDashboardView.vue`、`MobileRecommendBriefView.vue`、`MobileScheduledJobsView.vue`、`MobileMonitoringView.vue`
- Wave 3: `admin/src/composables/useDataCollect.ts`、`admin/src/mobile/views/MobileDataCollectView.vue`、`MobileCollectionWorkflowView.vue`、`MobileLogsView.vue`、`MobileAgentMonitorView.vue`
- Wave 4: `admin/src/mobile/views/MobileSelectionResultsView.vue`、`MobileGmsWatchlistView.vue`、`MobileAccessManagementView.vue`、`MobileWatchlistManagementView.vue`、`MobileReportManagementView.vue`

### 测试文件
- Unit tests (`admin/src/**/*.test.ts`): `adminMenu.test.ts`、`viewportRouter.test.ts`、`authRedirect.test.ts`、`useMobileTheme.test.ts`、`frontendStaticGuard.test.ts`、`useFundFlowDashboard.test.ts`、`useDataCollect.test.ts`
- E2E tests (`test/web_auto/specs/`): `admin-mobile-routing.spec.ts`、`admin-mobile-pages.spec.ts`

---

## Wave 1: 底座、分流、安全跳转与全站通达

### Task 1: 全站路由目录单源 (`adminMenu.ts`) 与短码补全 (`catalog.ts`)

**Files:**
- Create: `admin/src/navigation/adminMenu.ts`
- Modify: `admin/src/archive/catalog.ts`
- Test: `admin/src/navigation/adminMenu.test.ts`

**Interfaces:**
- Produces in `admin/src/navigation/adminMenu.ts`:
  - `export type AdminChannelGroup = 'today' | 'strategy' | 'collect' | 'audit'`
  - `export interface AdminMenuEntry { path: string; name: string; group: AdminChannelGroup; keywords?: string[]; showInDesktopSidebar?: boolean }`
  - `export interface AdminMenuSection { group: AdminChannelGroup; name: string; iconKey: AdminChannelGroup; items: AdminMenuEntry[] }`
  - `export const ADMIN_MENU_SECTIONS: AdminMenuSection[]`
  - `export function getAllAdminMenuEntries(): AdminMenuEntry[]`
  - `export function getDesktopSidebarSections(): AdminMenuSection[]`
  - `export function searchAdminMenuEntries(query: string): AdminMenuEntry[]`
- Produces in `admin/src/archive/catalog.ts`:
  - `export function archiveForPath(path: string, baseUrl?: string): ArchiveRecord` — 自动剥离 `baseUrl` 及 `/m` 前缀，含 `/turnaround-veto` (`策-排雷`)、`/smc-monthly-observe` (`策-SMC月`)、`/scheduled-jobs` (`审-定时`)、`/agent-monitor` (`审-AI`)，且 `/models` 保持 `审-03`。

- [ ] **Step 1: Write failing tests in `admin/src/navigation/adminMenu.test.ts`**

```ts
import { describe, it, expect } from 'vitest'
import { getAllAdminMenuEntries, getDesktopSidebarSections, searchAdminMenuEntries } from './adminMenu'
import { archiveForPath } from '@/archive/catalog'

describe('adminMenu & catalog', () => {
  it('includes PVFRS routes in full entries while preserving desktop sidebar 39 items', () => {
    const allPaths = getAllAdminMenuEntries().map((x) => x.path)
    expect(allPaths).toContain('/pvfrs-strategy')
    expect(allPaths).toContain('/pvfrs-management')
    expect(allPaths).toContain('/scheduled-jobs')
    expect(allPaths).toContain('/agent-monitor')
    const desktopCount = getDesktopSidebarSections().reduce((n, s) => n + s.items.length, 0)
    expect(desktopCount).toBe(39)
  })

  it('resolves archive codes for /m/* paths, BASE_URL prefixes, and newly added codes', () => {
    expect(archiveForPath('/scheduled-jobs').code).toBe('审-定时')
    expect(archiveForPath('/m/scheduled-jobs').code).toBe('审-定时')
    expect(archiveForPath('/admin/m/agent-monitor', '/admin/').code).toBe('审-AI')
    expect(archiveForPath('/m/turnaround-veto').code).toBe('策-排雷')
    expect(archiveForPath('/m/smc-monthly-observe').code).toBe('策-SMC月')
    expect(archiveForPath('/models').code).toBe('审-03')
    expect(archiveForPath('/m/models').code).toBe('审-03')
  })

  it('searches entries by Chinese name, short code, or route keyword', () => {
    expect(searchAdminMenuEntries('PVFRS').map((x) => x.path)).toEqual(
      expect.arrayContaining(['/pvfrs-strategy', '/pvfrs-management'])
    )
    expect(searchAdminMenuEntries('审-定时').map((x) => x.path)).toContain('/scheduled-jobs')
  })
})
```

- [ ] **Step 2: Run Vitest to verify failure**

Run: `cd admin && npx vitest run src/navigation/adminMenu.test.ts`
Expected: FAIL (cannot find module `./adminMenu`).

- [ ] **Step 3: Implement `admin/src/navigation/adminMenu.ts` and update `admin/src/archive/catalog.ts`**

在 `adminMenu.ts` 收录 `AdminLayout.vue` 原有 39 项（`showInDesktopSidebar: true`）加上 `/pvfrs-strategy` 和 `/pvfrs-management`（`showInDesktopSidebar: false`），并支持按名称/短码/路由关键字模糊匹配；在 `catalog.ts` 补齐 4 个短码，剥离 `baseUrl` 后仅当 `p === '/m' || p.startsWith('/m/')` 时去掉 `/m` 前缀再查表。

- [ ] **Step 4: Run Vitest to verify pass**

Run: `cd admin && npx vitest run src/navigation/adminMenu.test.ts`
Expected: PASS (3 tests passed).

- [ ] **Step 5: Commit**

```bash
git add admin/src/navigation/adminMenu.ts admin/src/navigation/adminMenu.test.ts admin/src/archive/catalog.ts
git commit -m "feat(admin): unify menu catalog and complete mobile archive codes"
```

---

### Task 2: 视口分流核心 (`viewportRouter.ts`) 与全栈 401 统一安全跳转 (`authRedirect.ts`)

**Files:**
- Create: `admin/src/utils/viewportRouter.ts`
- Create: `admin/src/utils/authRedirect.ts`
- Modify: `admin/src/services/api.ts`
- Modify: `admin/src/services/screeningPublicApi.ts`
- Modify: `admin/src/services/boardFundFlow.service.ts`、`boardSectorTrend.service.ts`、`stockFundFlowRank.service.ts`、`marketReview.service.ts`、`dragonTiger.service.ts`、`gmsApi.ts`、`csbApi.ts`、`envSyncApi.ts`
- Modify: `admin/src/views/PVFRSStrategyView.vue` (fetch 401 calls)
- Test: `admin/src/utils/viewportRouter.test.ts`
- Test: `admin/src/utils/authRedirect.test.ts`

**Interfaces:**
- Produces in `admin/src/utils/viewportRouter.ts`:
  - `export type UiMode = 'auto' | 'mobile' | 'desktop'`
  - `export const UI_MODE_STORAGE_KEY = 'admin_ui_mode'`
  - `export function normalizeBasePrefix(baseUrl?: string): string`
  - `export function stripBasePrefix(pathname: string, baseUrl?: string): string`
  - `export function withBasePrefix(appPath: string, baseUrl?: string): string`
  - `export function isMobileAppPath(appPath: string): boolean` (`appPath === '/m' || appPath.startsWith('/m/')`)
  - `export function toMobileAppPath(appPath: string): string`
  - `export function toDesktopAppPath(appPath: string): string`
  - `export function detectPhoneViewport(metrics?: { vw: number; vh: number; sw?: number; sh?: number }): boolean`
  - `export function sanitizeAdminRedirect(raw: string | null | undefined, opts: { mobile: boolean; baseUrl?: string }): string`
  - `export function parseViewQueryOverride(query: Record<string, unknown>): { mode: UiMode | null; cleanedQuery: Record<string, unknown> }`
  - `export function getStoredUiMode(): UiMode`
  - `export function setStoredUiMode(mode: UiMode): void`
  - `export function shouldUseMobileMode(mode: UiMode, metrics?: { vw: number; vh: number; sw?: number; sh?: number }): boolean`
- Produces in `admin/src/utils/authRedirect.ts`:
  - `export function buildAdminLoginHref(opts: { currentPathname: string; currentSearch?: string; currentHash?: string; baseUrl?: string }): string`
  - `export function redirectToAdminLogin(): void`
  - `export async function handleFetchUnauthorized(res: Response): Promise<boolean>`

- [ ] **Step 1: Write failing tests in `viewportRouter.test.ts` and `authRedirect.test.ts`**

测试覆盖：
1. `detectPhoneViewport`: `360×800` -> `true`、`390×844` -> `true`、`844×390 (screen 390×844)` -> `true`、`744×1133` -> `false`、`1024×768` -> `false`、`1440×900` -> `false`。
2. `isMobileAppPath` / `toMobileAppPath` / `toDesktopAppPath` + `BASE_URL=/admin/`: `/models` 与 `/admin/models` 判为非移动并正确转 `/m/models`；`/m/dashboard` 去前缀得 `/dashboard`；重复调用 `toMobileAppPath('/m/dashboard')` 不产生 `/m/m/dashboard`。
3. `sanitizeAdminRedirect`: 合法 `/logs?tab=app#top`、`/admin/logs`、桌面->移动归一 `/m/logs?tab=app`；恶意 `//evil.com`、`https://evil.com`、`javascript:alert(1)`、`/%5cevil.com`、`/%2f%2fevil.com`、`/other/x`（当 `baseUrl='/admin/'` 且传入不属于 `/admin` 的绝对意图或协议绕过时校验规则：若带 `/admin/` 前缀剥离，若原始含协议/双斜杠/反斜杠拒绝）、`/login`、`/m/login` 全部返回默认页 `/dashboard` 或 `/m/dashboard`。
4. `buildAdminLoginHref`: `BASE_URL=/` 桌面 `/logs?tab=app` -> `/login?redirect=%2Flogs%3Ftab%3Dapp`；移动 `/m/selection-results?tab=gms` -> `/m/login?redirect=%2Fm%2Fselection-results%3Ftab%3Dgms`；`BASE_URL=/admin/` 移动 `/admin/m/logs` -> `/admin/m/login?redirect=%2Fm%2Flogs`。

- [ ] **Step 2: Run Vitest to verify failures**

Run: `cd admin && npx vitest run src/utils/viewportRouter.test.ts src/utils/authRedirect.test.ts`
Expected: FAIL (modules do not exist).

- [ ] **Step 3: Implement `viewportRouter.ts` and `authRedirect.ts`**

在 `viewportRouter.ts` 实现规范化 `BASE_URL` 辅助函数、严格正则校验的 `sanitizeAdminRedirect`（解耦 DOM 依赖以便纯 Node 环境 Vitest 运行，内部读取 `window`/`localStorage` 时安全判断 `typeof window !== 'undefined'`）；在 `authRedirect.ts` 实现 `buildAdminLoginHref` 与带 2 秒节流防并发的 `redirectToAdminLogin()`（清除 `admin_token`/`admin_user` 后 `window.location.replace(...)`）。

- [ ] **Step 4: Wire Axios (`api.ts`) and `fetch` services to `authRedirect.ts`**

- 修改 `admin/src/services/api.ts`: 在 401 分支调用 `redirectToAdminLogin()` 替换硬编码 `/login`。
- 修改 `screeningPublicApi.ts` 及核心 `fetch` 服务（`boardFundFlow.service.ts`、`boardSectorTrend.service.ts`、`stockFundFlowRank.service.ts`、`marketReview.service.ts`、`dragonTiger.service.ts`、`gmsApi.ts`、`csbApi.ts`、`envSyncApi.ts`、`PVFRSStrategyView.vue`）：遇到 `res.status === 401` 时调用 `redirectToAdminLogin()`（登录提交请求本身除外）。

- [ ] **Step 5: Run Vitest & type-check to verify pass**

Run: `cd admin && npx vitest run src/utils/viewportRouter.test.ts src/utils/authRedirect.test.ts && npm run type-check`
Expected: PASS, 0 TS errors.

- [ ] **Step 6: Commit**

```bash
git add admin/src/utils/ admin/src/services/ admin/src/views/PVFRSStrategyView.vue
git commit -m "feat(admin): add viewport router, redirect sanitizer and unified 401 redirect"
```

---

### Task 3: Vite 中间件保护、`index.html` 首屏预分流与双主题隔离 (`useMobileTheme.ts`)

**Files:**
- Create: `admin/src/utils/frontendStaticGuard.ts`
- Modify: `admin/vite.config.ts`
- Modify: `admin/index.html`
- Create: `admin/src/mobile/composables/useMobileTheme.ts`
- Test: `admin/src/mobile/composables/useMobileTheme.test.ts`
- Test: `admin/src/utils/frontendStaticGuard.test.ts`

**Interfaces:**
- Produces in `admin/src/utils/frontendStaticGuard.ts` (consumed by `admin/vite.config.ts` & tests):
  - `export function shouldSkipFrontendStatic(pathname: string): boolean` — 跳过 `/api`, `/@`, `/src/`, `/node_modules/`, `/assets/`, `/`, `/index.html`, `/version.json`，以及**无文件扩展名的路径**（如 `/m`、`/m/login`、`/m/dashboard`、`/dashboard`），**继续允许 `/m/*.html` 及 `/m/js/*`、`/m/css/*`、`/m/components/*` 走 `frontend/` 物理文件托管**。
- Produces in `admin/index.html`:
  - 同步 `<script>`：读取 `import.meta.env.BASE_URL`（Vite 自动替换 `%BASE_URL%`），处理 `?view=` 强参、`admin_ui_mode` 与视口阈值；若需端切换则先 `history.replaceState` 更新 URL 再根据是否命中 `/m` 前缀决定是否预置 `data-m-admin="1"` 和 `data-m-theme="light|dark"`。
- Produces in `admin/src/mobile/composables/useMobileTheme.ts`:
  - `export type MobileTheme = 'light' | 'dark'`
  - `export const MOBILE_THEME_STORAGE_KEY = 'admin_mobile_theme'`
  - `export function syncMobileThemeDom(isMobileRoute: boolean, theme: MobileTheme, rootEl?: HTMLElement): void`
  - `export function useMobileTheme(): { theme: Ref<MobileTheme>; isDark: ComputedRef<boolean>; setTheme: (t: MobileTheme) => void; toggleTheme: () => void; applyForRoute: (isMobile: boolean) => void }`

- [ ] **Step 1: Write failing tests in `useMobileTheme.test.ts` and `frontendStaticGuard.test.ts`**

测试覆盖：
1. `shouldSkipFrontendStatic('/m/dashboard') === true`、`shouldSkipFrontendStatic('/m/login') === true`、`shouldSkipFrontendStatic('/models') === true`；
2. `shouldSkipFrontendStatic('/stock.html') === false`、`shouldSkipFrontendStatic('/m/stock.html') === false`、`shouldSkipFrontendStatic('/m/board_detail.html') === false`、`shouldSkipFrontendStatic('/m/css/m-tokens.css') === false`、`shouldSkipFrontendStatic('/m/js/m-api.js') === false`；
3. `syncMobileThemeDom(true, 'dark', fakeHtml)` 设置 `data-m-admin="1"` 和 `data-m-theme="dark"`；随后 `syncMobileThemeDom(false, 'dark', fakeHtml)` 彻底删除两个属性。

- [ ] **Step 2: Run Vitest to verify failures**

Run: `cd admin && npx vitest run src/mobile/composables/useMobileTheme.test.ts src/utils/frontendStaticGuard.test.ts`
Expected: FAIL.

- [ ] **Step 3: Implement `frontendStaticGuard.ts`, wire `vite.config.ts`, update `index.html` pre-boot script, and implement `useMobileTheme.ts`**

注意在 `admin/index.html` 中使用 `%BASE_URL%`（Vite HTML 内置替换），确保同步脚本在 `BASE_URL=/` 和 `BASE_URL=/admin/` 下都能正确剥离 base、用 `p === '/m' || p.startsWith('/m/')` 判断并写入 `history.replaceState`。

- [ ] **Step 4: Run Vitest & `npm run build` dry check**

Run: `cd admin && npx vitest run src/mobile/composables/useMobileTheme.test.ts src/utils/frontendStaticGuard.test.ts && npm run type-check`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add admin/vite.config.ts admin/index.html admin/src/utils/frontendStaticGuard.ts admin/src/utils/frontendStaticGuard.test.ts admin/src/mobile/composables/useMobileTheme.ts admin/src/mobile/composables/useMobileTheme.test.ts
git commit -m "feat(admin): add pre-boot mobile routing, theme isolation and vite static guard"
```

---

### Task 4: 双主题 CSS 与 7 个移动通用组件

**Files:**
- Create: `admin/src/mobile/styles/m-tokens.css`
- Create: `admin/src/mobile/styles/m-shell.css`
- Create: `admin/src/mobile/styles/m-legacy.css`
- Create: `admin/src/mobile/components/MobileBottomSheet.vue`
- Create: `admin/src/mobile/components/MobileFilterBar.vue`
- Create: `admin/src/mobile/components/MobileStatStrip.vue`
- Create: `admin/src/mobile/components/MobileCardList.vue`
- Create: `admin/src/mobile/components/MobileSubNavTabs.vue`
- Create: `admin/src/mobile/components/AllModulesSheet.vue`
- Create: `admin/src/mobile/components/MobileLegacyAdapter.vue`

**Interfaces:**
- `MobileBottomSheet.vue`: props `{ modelValue: boolean; title: string; fullHeight?: boolean }`, emits `['update:modelValue']`, slots `default`, `footer`.
- `MobileFilterBar.vue`: props `{ quickItems?: Array<{ value: string; label: string }>; modelValue?: string; filterCount?: number }`, emits `['update:modelValue', 'open-filter']`.
- `MobileStatStrip.vue`: props `{ items: Array<{ key: string; label: string; value: string | number; tone?: 'neutral' | 'rise' | 'fall' | 'brand'; active?: boolean }>; loading?: boolean; columns?: 2 | 4 }`, emits `['select']`.
- `MobileCardList.vue`: props `{ loading?: boolean; empty?: boolean; emptyText?: string; error?: string; page?: number; pageSize?: number; total?: number }`, emits `['retry', 'page-change']`.
- `MobileSubNavTabs.vue`: props `{ items: Array<{ path: string; label: string }> }`.
- `AllModulesSheet.vue`: props `{ modelValue: boolean; username?: string; isDark?: boolean }`, emits `['update:modelValue', 'toggle-theme', 'switch-desktop', 'logout']`.
- `MobileLegacyAdapter.vue`: renders `<slot />` inside `.m-legacy-wrap` with a dismissible top banner offering one-click `switchToDesktop()`.

- [ ] **Step 1: Author scoped CSS (`m-tokens.css`, `m-shell.css`, `m-legacy.css`)**

所有规则严格包裹在 `html[data-m-admin="1"]`（及 `[data-m-theme="light"]` / `[data-m-theme="dark"]`）下；定义浅色（暖米纸 `#f3f1ec` + 藏蓝 `#234e70` + 牛皮金 `#d7b56d`）与深色双变量体系并覆盖 Element Plus `--el-*`；`m-legacy.css` 统一处理 `.el-table` 横滑、`.el-dialog` `min(94vw, 560px)`、`el-form` 单列堆叠、输入框 `font-size: 16px`、热区 `44px` 与横屏 `vh <= 450` 顶底栏紧凑高度。

- [ ] **Step 2: Author the 7 shared mobile components**

重点保证：`MobileBottomSheet` 锁定 `body` 滚动并在关闭时恢复；`AllModulesSheet` 调用 Task 1 的 `ADMIN_MENU_SECTIONS` 与 `searchAdminMenuEntries` 展示动态统计总数，底部提供主题切换、切桌面版与二次确认退出。

- [ ] **Step 3: Verify TypeScript and component imports via `vue-tsc`**

Run: `cd admin && npm run type-check`
Expected: PASS, 0 errors.

- [ ] **Step 4: Commit**

```bash
git add admin/src/mobile/styles/ admin/src/mobile/components/
git commit -m "feat(admin): add mobile theme tokens and shared mobile UI components"
```

---

### Task 5: 独立移动壳层、双端登录安全回跳、`/m/*` 镜像路由与桌面零回归挂接

**Files:**
- Create: `admin/src/mobile/layouts/MobileAdminLayout.vue`
- Create: `admin/src/mobile/views/MobileLoginView.vue`
- Modify: `admin/src/views/LoginView.vue`
- Modify: `admin/src/views/AdminLayout.vue`
- Modify: `admin/src/App.vue`
- Modify: `admin/src/router/index.ts`

**Interfaces:**
- `MobileAdminLayout.vue`: 引入 `m-tokens.css`、`m-shell.css`、`m-legacy.css`；调用 `useMobileTheme().applyForRoute(true)`；区分一级频道壳层（48px 顶栏 + 56px 5-Tab 底栏，遵守“仅单层页内胶囊”叠层规范）与二级详情壳层（`Boolean(window.history.state?.back)` 返回判断，无历史精确回退 `/m/access-management` 或 `/m/report-management`）。
- `MobileLoginView.vue` & `LoginView.vue`: 登录成功后通过 `sanitizeAdminRedirect(route.query.redirect as string, { mobile })` 跳转。
- `AdminLayout.vue`: 从 `adminMenu.ts` 的 `getDesktopSidebarSections()` 读取菜单（保持桌面原有 39 项与视觉不变）；当 `isPhoneViewport && mode === 'desktop'` 时在右下角显示「切换手机版」悬浮按钮。
- `App.vue`: 注册 300ms 防抖 `resize` 监听，仅在 `!isInputFocused() && getStoredUiMode() === 'auto'` 时触发分流；`watch(() => route.path)` 同步调用 `syncMobileThemeDom(isMobileAppPath(route.path), getStoredMobileTheme())`（不引入 CSS，仅负责离开 `/m/*` 时彻底清理 `html[data-m-admin]` 与 `data-m-theme` 属性）。
- `router/index.ts`:
  - 全部桌面业务路由镜像至 `/m/*` children（全部显式继承 `meta: { requiresAuth: true }`），Wave 1 先将未重构页通过统一的 `legacyRoute` 包装组件（内含 `MobileLegacyAdapter` + 懒加载原桌面 View）挂载；
  - 镜像别名 redirects（`/m/users` -> `/m/access-management?tab=users` 等）；
  - 全局 `beforeEach`：先处理 `?view=` 强参 -> 判定桌面/移动端分流（含移动态内长尾组件跳 `/reports/12` 自动归一 `/m/reports/12`）-> 认证初始化与鉴权（未登录带 `?redirect=` 跳转 `/login` 或 `/m/login`；已登录访问登录页安全跳回）。

- [ ] **Step 1: Implement `MobileAdminLayout.vue` and `MobileLoginView.vue`**

在 `MobileAdminLayout.vue` 与 `MobileLoginView.vue` 引入移动样式，确保 `main.ts` 和 `style.css` 保持完全干净；二级详情路由匹配逻辑明确为 `/m/roles/:id/permissions`、`/m/users/:id/permissions`、`/m/reports/:id`。

- [ ] **Step 2: Update `LoginView.vue`, `AdminLayout.vue`, `App.vue`, and `router/index.ts`**

将桌面菜单与 `adminMenu.ts` 对齐；`AdminLayout.vue` 添加手机强制桌面态悬浮按钮（带 `aria-label="切换回手机版"`）；`router/index.ts` 构建完整 `/m/*` 镜像路由与全局守卫。

- [ ] **Step 3: Run type-check, Vitest, and Vite build chunk inspection**

Run: `cd admin && npm run type-check && npx vitest run && npm run build`
Inspect: 检查 `admin/dist/assets/` 中生成的 JS/CSS，确认 `MobileAdminLayout`、`MobileLoginView` 等打入独立异步 chunk，桌面 `AdminLayout` / `index` 主包未引入 `m-tokens` / `m-shell`。

- [ ] **Step 4: Commit**

```bash
git add admin/src/mobile/layouts/ admin/src/mobile/views/MobileLoginView.vue admin/src/views/LoginView.vue admin/src/views/AdminLayout.vue admin/src/App.vue admin/src/router/index.ts
git commit -m "feat(admin): add independent mobile shell, login redirect and /m/* mirror router"
```

---

## Wave 2: 今日频道与运维监控 4 个高频专属页

### Task 6: 抽取资金流向共用 Composable (`useFundFlowDashboard.ts`) 与实现 `MobileDashboardView.vue`

**Files:**
- Create: `admin/src/composables/useFundFlowDashboard.ts`
- Modify: `admin/src/views/DashboardView.vue` (复用 `useFundFlowDashboard.ts` 的数据拉取与格式化函数，保持桌面 UI/行为完全不变)
- Create: `admin/src/mobile/views/MobileDashboardView.vue`
- Modify: `admin/src/router/index.ts` (将 `/m/dashboard` 指向 `MobileDashboardView.vue`)
- Test: `admin/src/composables/useFundFlowDashboard.test.ts`

**Interfaces:**
- Produces in `useFundFlowDashboard.ts`:
  - 导出周期常量、板块与个股资金流向状态与请求方法（`loadBoardKind`、`loadBoardTrend`、`loadSlopeKind`、`openBoardConstituents`、`loadStockFlowRank`、`loadStockTrend`）、金额/涨跌格式化工具（`formatYi`、`formatPct`、`netClass`）。
- `MobileDashboardView.vue`:
  - 遵循单层页内分段原则：顶部单行主胶囊切换 `资金流向` | `每日复盘` | `周月复盘` | `龙虎榜`（`v-if` 懒挂载）；
  - `资金流向`：行业/概念分段切换 + 周期/视图筛选收进胶囊或抽屉 + 单列 `ResizeObserver` ECharts 图表（卸载 `dispose()`）+ 点击成分股弹出 `MobileBottomSheet` 及外链 [boardDetailUrl](file:///e:/wangxw/股票分析软件/编码/stock_quote_analayze/admin/src/utils/publicStockLinks.ts)；
  - `每日复盘` / `周月复盘`：基于 `marketReview.service.ts` 提供交易日选择、加载/重算与核心大盘/宽广度/TRIN 摘要卡片流；
  - `龙虎榜`：基于 `dragonTiger.service.ts` 提供全部/机构/游资切换、日期查询、4 格净额 KPI 与上榜个股卡片流（点击弹抽屉看买卖额与理由）。

- [ ] **Step 1: Write unit test `useFundFlowDashboard.test.ts` for formatting and data helpers**

测试 `formatYi`、`formatPct`、`netClass` 边界值（`null`、`undefined`、`0`、正负亿值）。

- [ ] **Step 2: Run test to verify failure, then extract `useFundFlowDashboard.ts` and refactor `DashboardView.vue` to consume it**

Run: `cd admin && npx vitest run src/composables/useFundFlowDashboard.test.ts`

- [ ] **Step 3: Implement `MobileDashboardView.vue` covering all 4 dashboard tabs and wire route**

确保每个异步板块独立错误重试、ECharts 绑定 `ResizeObserver` 且在 `onBeforeUnmount` `dispose()`。

- [ ] **Step 4: Run type-check and Vitest**

Run: `cd admin && npm run type-check && npx vitest run`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add admin/src/composables/useFundFlowDashboard.ts admin/src/composables/useFundFlowDashboard.test.ts admin/src/views/DashboardView.vue admin/src/mobile/views/MobileDashboardView.vue admin/src/router/index.ts
git commit -m "feat(admin): extract fund-flow composable and add mobile dashboard view"
```

---

### Task 7: 实现 `MobileRecommendBriefView.vue`（含移动端导出兜底）

**Files:**
- Create: `admin/src/mobile/views/MobileRecommendBriefView.vue`
- Modify: `admin/src/router/index.ts` (`/m/recommend-brief`)

**Interfaces:**
- 复用 `/recommend/*` 接口（`GET /recommend/dates`、`GET /recommend/brief`、`POST /recommend/rerun`、`GET /recommend/export/xlsx`、`GET /recommend/export/pdf`、`GET /recommend/touch-kpi`）。
- 导出兜底逻辑：移动端导出 Blob 后，若检测到 iOS Safari（`navigator.userAgent` 含 iPhone/iPad/iPod 且支持 `URL.createObjectURL`）或 `<a download>` 不受支持场景，PDF 改用新标签预览（降级提示可保存），Excel 触发下载并给出明确状态 Toast 提示。

- [ ] **Step 1: Implement `MobileRecommendBriefView.vue` and update route**

包含日期选择胶囊、顶部操作条（刷新、重跑生成 `MobileBottomSheet`、导出 Excel/PDF）、触达 KPI 计算卡与推荐标的卡片流（支持跳转到用户站 `stockDetailUrl`）。

- [ ] **Step 2: Run type-check & build check**

Run: `cd admin && npm run type-check`
Expected: PASS.

- [ ] **Step 3: Commit**

```bash
git add admin/src/mobile/views/MobileRecommendBriefView.vue admin/src/router/index.ts
git commit -m "feat(admin): add mobile recommend brief view with mobile export fallback"
```

---

### Task 8: 实现 `MobileScheduledJobsView.vue` 与 `MobileMonitoringView.vue`

**Files:**
- Create: `admin/src/mobile/views/MobileScheduledJobsView.vue`
- Create: `admin/src/mobile/views/MobileMonitoringView.vue`
- Modify: `admin/src/router/index.ts` (`/m/scheduled-jobs`, `/m/monitoring`)

**Interfaces:**
- `MobileScheduledJobsView.vue`: 复用 `scheduledJobsService` (`getSummary`, `getNodes`, `getHandlers`, `listJobs`, `listRuns`, `getRunDetail`, `runNow`, `cancelRun`, `createJob`, `updateJob`, `deleteJob`, `testAlert`)。含 `MobileStatStrip` 联动筛选、`任务列表 / 执行历史 / 处理器目录` 切换、任务卡片启停与立即执行、强制终止及删除二次确认、日志流全屏抽屉与编辑抽屉。
- `MobileMonitoringView.vue`: 复用 `systemMonitoringApi`。含监控开关、2×2 指标卡、服务健康网格、单列 `ResizeObserver` ECharts 趋势图、活跃告警卡片流（含确认/解决二次确认）。

- [ ] **Step 1: Implement `MobileScheduledJobsView.vue` and `MobileMonitoringView.vue`**
- [ ] **Step 2: Update `admin/src/router/index.ts` routes**
- [ ] **Step 3: Verify type-check**

Run: `cd admin && npm run type-check`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add admin/src/mobile/views/MobileScheduledJobsView.vue admin/src/mobile/views/MobileMonitoringView.vue admin/src/router/index.ts
git commit -m "feat(admin): add mobile scheduled jobs and system monitoring views"
```

---

## Wave 3: 采集运维与日志检索 4 个高频专属页

### Task 9: 抽取采集共用 Composable (`useDataCollect.ts`) 与实现 `MobileDataCollectView.vue`

**Files:**
- Create: `admin/src/composables/useDataCollect.ts`
- Modify: `admin/src/views/DataCollectView.vue` (复用公共表单默认结构、任务轮询与请求提交逻辑，保持桌面 UI 不变)
- Create: `admin/src/mobile/views/MobileDataCollectView.vue`
- Modify: `admin/src/router/index.ts` (`/m/datacollect`)
- Test: `admin/src/composables/useDataCollect.test.ts`

**Interfaces:**
- Produces in `useDataCollect.ts`:
  - 导出市场/数据源常量、默认表单工厂函数、代码列表解析与校验（`parseStockCodes`）、`withAuth` 请求封装、任务进度轮询控制器、以及带 `confirmForceOverwrite` 的安全提交包装器。
- `MobileDataCollectView.vue`:
  - 顶部单行市场频道胶囊（`A股历史` / `A股实时` / `港股历史` / `港股实时` / `ETF` / `采集日历`），内部数据源子切换采用紧凑下拉或二级短胶囊（严格遵守不超一层页内胶囊叠层约束，防止挤压 360×800 首屏）；
  - 文件采集（历史文件 / 港股文件 / 港股资金流向文件）使用原生兼容的文件选择器（`<input type="file">` / `el-upload`）、展示文件名/大小、上传进度条与失败重试按钮；
  - 底部执行操作区位于流式表单结尾或正确预留底栏避让高度（`padding-bottom >= 120px`），完整保留 `confirmForceOverwrite` 确认；任务状态与历史收进可折叠 `MobileBottomSheet`。

- [ ] **Step 1: Write unit tests in `useDataCollect.test.ts` for stock code parsing and payload building**

测试空串、逗号/换行/空格分隔股票代码去重格式化与强制更新参数构建。

- [ ] **Step 2: Run test to verify failure, implement `useDataCollect.ts` and refactor `DataCollectView.vue` to reuse it**

Run: `cd admin && npx vitest run src/composables/useDataCollect.test.ts`

- [ ] **Step 3: Implement `MobileDataCollectView.vue` with mobile file upload and route update**
- [ ] **Step 4: Run type-check and Vitest**

Run: `cd admin && npm run type-check && npx vitest run`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add admin/src/composables/useDataCollect.ts admin/src/composables/useDataCollect.test.ts admin/src/views/DataCollectView.vue admin/src/mobile/views/MobileDataCollectView.vue admin/src/router/index.ts
git commit -m "feat(admin): extract data collect composable and add mobile data collect view"
```

---

### Task 10: 实现 `MobileCollectionWorkflowView.vue`

**Files:**
- Create: `admin/src/mobile/views/MobileCollectionWorkflowView.vue`
- Modify: `admin/src/router/index.ts` (`/m/collection-workflows`)

**Interfaces:**
- 复用 `collectionWorkflowService` (`listNodes`, `listWorkflows`, `getWorkflow`, `updateWorkflow`, `deleteWorkflow`, `runWorkflow`, `duplicateWorkflow`, `listRuns`, `getRunDetail`, `cancelRun`, `rerunFailedNode`, `restartNode`)。
- `流程列表` 与 `运行监控` 双 Tab；卡片支持启停、立即执行、复制、删除（二次确认）；运行监控点击打开节点时间线 `MobileBottomSheet`，展示逐节点状态、进度、耗时与错误信息，支持手机端一键取消运行、重跑失败节点、重启指定节点（带确认）；顶部可折叠轻提示提示复杂 DAG 编排可一键切桌面版。

- [ ] **Step 1: Implement `MobileCollectionWorkflowView.vue` and update route**
- [ ] **Step 2: Verify type-check**

Run: `cd admin && npm run type-check`
Expected: PASS.

- [ ] **Step 3: Commit**

```bash
git add admin/src/mobile/views/MobileCollectionWorkflowView.vue admin/src/router/index.ts
git commit -m "feat(admin): add mobile collection workflow view"
```

---

### Task 11: 实现 `MobileLogsView.vue` 与 `MobileAgentMonitorView.vue`

**Files:**
- Create: `admin/src/mobile/views/MobileLogsView.vue`
- Create: `admin/src/mobile/views/MobileAgentMonitorView.vue`
- Modify: `admin/src/router/index.ts` (`/m/logs`, `/m/agent-monitor`)

**Interfaces:**
- `MobileLogsView.vue`: 直接复用 `useLogsStore`；4 类日志胶囊 + 统计摘要 + `MobileFilterBar`（级别、日期范围、关键词收进筛选抽屉）+ 卡片流（点击卡片打开详情 `MobileBottomSheet` 查看完整内容并支持 `navigator.clipboard.writeText` 一键复制）。
- `MobileAgentMonitorView.vue`: 复用 `/agent/stats` 与 `/agent/logs`；1/7/30 天切换 + 2×2 KPI 卡 + 调用明细卡片流 + 详情抽屉。

- [ ] **Step 1: Implement `MobileLogsView.vue` and `MobileAgentMonitorView.vue`**
- [ ] **Step 2: Update `admin/src/router/index.ts` routes**
- [ ] **Step 3: Verify type-check**

Run: `cd admin && npm run type-check`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add admin/src/mobile/views/MobileLogsView.vue admin/src/mobile/views/MobileAgentMonitorView.vue admin/src/router/index.ts
git commit -m "feat(admin): add mobile system logs and agent monitor views"
```

---

## Wave 4: 策略看板、审计管理 5 页与全量回归验收

### Task 12: 实现 `MobileSelectionResultsView.vue` 与 `MobileGmsWatchlistView.vue`

**Files:**
- Create: `admin/src/mobile/views/MobileSelectionResultsView.vue`
- Create: `admin/src/mobile/views/MobileGmsWatchlistView.vue`
- Modify: `admin/src/router/index.ts` (`/m/selection-results`, `/m/gms-watchlist`)

**Interfaces:**
- `MobileSelectionResultsView.vue`: 同步 `query.tab`（`strategies` / `triple-volume`）；策略选股支持 GMS / 创业板中线 / 一阳穿三线切换，参数收进筛选抽屉，复用 `screeningPublicApi` 与 `gmsApi`；结果卡片支持因子详情抽屉与跳转 `stockDetailUrl` / `stockGmsTraceUrl`（401 自动回 `/m/login`）；3倍量观察股复用 `triple_volume_observe.service.ts`。
- `MobileGmsWatchlistView.vue`: 复用 `gmsApi`（策略版本列表、观察股增删改、状态/审核切换）；版本切换卡片 + 市场/关键词筛选抽屉 + 观察股卡片流。

- [ ] **Step 1: Implement `MobileSelectionResultsView.vue` and `MobileGmsWatchlistView.vue`**
- [ ] **Step 2: Update `admin/src/router/index.ts` routes**
- [ ] **Step 3: Verify type-check**

Run: `cd admin && npm run type-check`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add admin/src/mobile/views/MobileSelectionResultsView.vue admin/src/mobile/views/MobileGmsWatchlistView.vue admin/src/router/index.ts
git commit -m "feat(admin): add mobile selection results and GMS watchlist views"
```

---

### Task 13: 实现用户权限、自选股与报告管理 3 个专属页

**Files:**
- Create: `admin/src/mobile/views/MobileAccessManagementView.vue`
- Create: `admin/src/mobile/views/MobileWatchlistManagementView.vue`
- Create: `admin/src/mobile/views/MobileReportManagementView.vue`
- Modify: `admin/src/router/index.ts` (`/m/access-management`, `/m/watchlist-management`, `/m/report-management`)

**Interfaces:**
- `MobileAccessManagementView.vue`: 4-Tab（`users` / `roles` / `permissions` / `login-logs`，双向同步 `query.tab`）；复用 `users.service.ts`、`roles.service.ts`、`loginLogs.service.ts`；用户与角色卡片支持跳转二级页 `/m/users/:id/permissions`、`/m/roles/:id/permissions`（由二级详情返回壳层承载）。
- `MobileWatchlistManagementView.vue`: 复用 `watchlistAdminService`；`按股票汇总` / `用户自选明细` 切换 + 筛选抽屉 + 显著但带二次确认的「按代码强制删除」抽屉，支持从汇总卡一键筛出持有人明细。
- `MobileReportManagementView.vue`: 复用 `pushService`、`usersService`；3-Tab（`logs` / `push` / `sender`，兼容 `query.tab`，无参时默认 `logs`）；发送日志卡片点击查看详情/错误抽屉，推送与发件配置支持单列卡片编辑。

- [ ] **Step 1: Implement `MobileAccessManagementView.vue`, `MobileWatchlistManagementView.vue`, and `MobileReportManagementView.vue`**
- [ ] **Step 2: Update `admin/src/router/index.ts` routes**
- [ ] **Step 3: Verify type-check, Vitest, and Vite build**

Run: `cd admin && npm run type-check && npx vitest run && npm run build`
Expected: PASS, 0 errors.

- [ ] **Step 4: Commit**

```bash
git add admin/src/mobile/views/MobileAccessManagementView.vue admin/src/mobile/views/MobileWatchlistManagementView.vue admin/src/mobile/views/MobileReportManagementView.vue admin/src/router/index.ts
git commit -m "feat(admin): add mobile access, watchlist and report management views"
```

---

### Task 14: 自动化分包校验与 Playwright 多视口 E2E 回归验收

**Files:**
- Create: `test/web_auto/specs/admin-mobile-routing.spec.ts`
- Create: `test/web_auto/specs/admin-mobile-pages.spec.ts`
- Modify: `test/web_auto/playwright.config.ts` (或通过环境变量 `ADMIN_BASE_URL` 默认 `http://127.0.0.1:8001` 在 spec 中 `test.use({ baseURL })` 隔离配置，不影响现有用户端 `3000` 用例)

**Acceptance Checks:**
1. **构建与分包检验**：`admin/dist` 构建产物中，桌面入口及 `AdminLayout` chunk 不包含 `src/mobile/` 业务代码和 `m-tokens`/`m-shell` 样式。
2. **`admin-mobile-routing.spec.ts`**（`baseURL = process.env.ADMIN_BASE_URL ?? 'http://127.0.0.1:8001'`）：
   - `390×844`、`360×800` 访问 `/dashboard` 自动进入 `/m/dashboard`；
   - `844×390` + **`screen: { width: 390, height: 844 }`** 访问 `/dashboard` 自动进入 `/m/dashboard`；
   - `744×1133`（iPad mini）、`1024×768`、`1440×900` 访问 `/dashboard` 与 `/models` 保持桌面版且 `document.documentElement.hasAttribute('data-m-admin') === false`；
   - 手机锁定 `?view=desktop` 后触发 `resize`（竖横屏或模拟尺寸微调）不被强行拽回 `/m/*`，且右下角「切换手机版」胶囊点击可切回 `/m/*`；
   - 安全重定向：未登录访问 `/m/logs?tab=app` 跳 `/m/login?redirect=...` 登录后回跳 `/m/logs?tab=app`；恶意 `?redirect=//evil.com` 登录后回退 `/m/dashboard`；
   - 本地 `8001` 外链闭环：手机视口访问 `/stock.html`（或 `/m/stock.html`）由 `frontend/` 托管返回真实用户端页而非管理端 SPA 回退。
3. **`admin-mobile-pages.spec.ts`**：
   - 使用管理端登录夹具或 mock 认证 API，在 `360×800` 与 `390×844` 下逐一巡检 `/m/login`、全部 13 个专属重构页及抽样 5 个长尾适配页（含 `/m/models`、`/m/gms-management`、`/m/quotes`、`/m/roles/1/permissions`、`/m/reports/1`）：
     - 无未捕获 `pageerror`；
     - 无横向溢出（`document.documentElement.scrollWidth <= window.innerWidth`）；
     - 浅/深色切换时 `html[data-m-theme]` 在 `light`/`dark` 间正常切换；
     - `360×800` 首屏主体内容容器 `getBoundingClientRect().top < 200`（未被多层导航挤出首屏）；
     - 切回 PC（`1440×900`）访问 `/dashboard` 与 `/models`，确认桌面布局正常且 `html[data-m-admin]` 已清理。

- [ ] **Step 1: Write `test/web_auto/specs/admin-mobile-routing.spec.ts` and `admin-mobile-pages.spec.ts`**
- [ ] **Step 2: Start local admin server (`8001`) and execute Vitest + build + Playwright verification**

Run:
```bash
cd admin && npm run type-check && npx vitest run && npm run build
```
And run Playwright against `ADMIN_BASE_URL=http://127.0.0.1:8001`:
```bash
cd test/web_auto && npx playwright test specs/admin-mobile-routing.spec.ts specs/admin-mobile-pages.spec.ts
```
Expected: All Vitest suites, build checks, and Playwright specs PASS.

- [ ] **Step 3: Commit tests and verify clean git status**

```bash
git add test/web_auto/specs/admin-mobile-routing.spec.ts test/web_auto/specs/admin-mobile-pages.spec.ts
git commit -m "test(admin): add Playwright multi-viewport and mobile page regression suite"
```
