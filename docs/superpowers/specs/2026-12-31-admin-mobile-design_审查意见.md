# 管理端手机小屏独立移动版设计方案：审查意见

- **审查对象**：`docs/superpowers/specs/2026-12-31-admin-mobile-design.md`（2026-12-31，状态：待审阅规格）
- **审查日期**：2026-12-31
- **审查结论**：**有条件通过。** 同端口 `/m/*` 镜像路由、13 个高频页深度重构 + 长尾页通用适配、零后端改动，这三条主线可以保留。开工前须先修订规格中的路径冲突、判定规则、部署前缀与登录回跳；第 1～4 条不改就实施，本地 8001 外链、`/models` 误伤、子路径部署和开放重定向都会出问题。
- **审查依据**：当前工作区 `admin/` 路由、布局、认证与 Vite 中间件；用户端 `frontend/js/viewport-router.js` 与 `frontend/m/`；`publicStockLinks.ts`；仓库根目录 `nginx.conf`、`docs/prod/nginx.conf`、`scripts/deploy/linux/nginx.ubuntu.conf`；现有 Playwright 移动端分流用例。未启动管理端服务，也未做真机验收。

---

## 1. 总体评价

方案把约束写清楚了：不新增端口、复用现有 `8001` SPA、对齐用户端分流阈值、手机进移动壳、iPad 与 PC 留在桌面。Wave 1 先通全站、再按页替换，交付节奏合理。`api.ts` 401 写死 `/login`、Vite 把 `../frontend` 挂在 8001、`index.html` 目前没有防闪脚本，这三项工程债点得准。高频页覆盖了手机上最常碰的运维与审计动作，危险操作也写了二次确认。

主要缺口在真实部署路径、本地 8001 静态冲突、路径判定写法和工作量低估，不是视觉或组件命名问题。规格通篇按根路径 `/m/*` 书写，但现网同时存在 `base=/` 子域和 `/admin/` 子路径两种入口；本地 8001 还同时托管用户站静态页。这些条件不写进规格，实现时很容易按字面做出错误行为。

| 编号 | 级别 | 问题 | 影响阶段 |
|---|---|---|---|
| 1 | 阻断 | 不能整段跳过 Vite 中间件的 `/m/*`，否则本地用户站外链闭环断开 | Wave 1 |
| 2 | 阻断 | 路径判定写成“包含 `/m`”，会把桌面路由 `/models` 误判为移动页 | Wave 1 |
| 3 | 阻断 | 路径互转、401、主题预置未统一处理 `BASE_URL`，`/admin/` 子路径会跳错 | Wave 1 |
| 4 | 阻断 | 登录 `redirect` 缺少站内白名单，存在开放重定向风险 | Wave 1 |
| 5 | 高 | SPA 首屏会先闪桌面壳，规格只写了深色防闪 | Wave 1 |
| 6 | 高 | `resize` 未限定仅在 `auto` 模式生效，手动锁定会被旋转屏幕抢走 | Wave 1 |
| 7 | 高 | Playwright 横屏用例必须同时设置 `screen`；现有配置默认打用户站 3000 | Wave 1、Wave 4 |
| 8 | 高 | 「全部」入口数、侧栏、档案短码与现网路由不一致，PVFRS 两页可能搜不到 | Wave 1 |
| 9 | 高 | 401 修复只覆盖 Axios，`/api/screening/*` 等 `fetch` 不会跳登录 | Wave 1、Wave 4 |
| 10 | 高 | 仪表板与采集页工作量被低估，未要求抽出共用 composable | Wave 2、Wave 3 |
| 11 | 高 | 一级页导航层过多，360px 宽度上内容区会被顶栏/子导航/底栏挤占 | Wave 1～Wave 4 |
| 12 | 中 | 长尾页“手机可用”承诺过满，权限树、回测对比等应降为可浏览 | Wave 1 |
| 13 | 中 | 移动样式必须挂在 `html[data-m-admin]` 下，且不得进入 `main.ts` 全局引入 | Wave 1 |
| 14 | 中 | 分包验收口径不准：Element Plus 已在桌面入口全量引入 | Wave 1 |
| 15 | 中 | 二级详情 `router.back()`、iOS 导出、桌面登录回跳、短码剥 `/m` 前缀未写清 | Wave 1～Wave 4 |
| 16 | 低 | Wave 1 与 13 个专属页目录表述容易歧义；E2E 未写管理端登录夹具 | Wave 1、Wave 4 |

---

## 2. 做得好的地方

1. **约束清楚**：同 SPA、懒加载 `admin/src/mobile/`、复用 Pinia 与 `/api/admin/*`，桌面端零污染的目标明确。
2. **分流口径对齐用户端**：`360×800` / `844×390` / iPad mini `744×1133` 矩阵与现网 `frontend/js/viewport-router.js` 一致。
3. **偏好键隔离正确**：管理端使用 `admin_ui_mode`，不与用户站 `bf_ui_mode` 抢同一把钥匙。本地 8001 与用户站可能同域，这一点必须保持。
4. **工程债点得准**：`admin/src/services/api.ts` 在 401 时硬编码 `window.location.href = '/login'`；`admin/vite.config.ts` 把 `../frontend` 挂到 8001；`admin/index.html` 没有主题预置脚本。这三项确实该修。
5. **高频页选择合理**：仪表板、定时任务、监控、日志、采集、选股、权限、自选、报告，覆盖手机运维主路径。
6. **危险操作有护栏**：强制终止、强制覆盖、按代码删除、退出登录都写了二次确认。
7. **测试分层方向对**：Vitest 覆盖分流与 401 拼装，Playwright 覆盖多视口，并要求桌面零回归。仓库已有 `test/web_auto` 的用户端移动端分流用例，可复用矩阵写法。

---

## 3. 必须先改的问题（阻断）

### 3.1 本地 8001 上不能整段跳过 `/m/*`

规格 3.2 要求在 `createFrontendStaticMiddleware` 跳过列表中加入 `pathname === '/m' || pathname.startsWith('/m/')`，理由是避免管理端 `/m/dashboard`、`/m/login` 被用户站静态文件抢走。

这个判断过宽，也和现网行为对不上。当前中间件是“文件存在才托管”：

```43:55:admin/vite.config.ts
    const pathname = rawUrl.split('?')[0] || ''
    if (!pathname || pathname === '/') return next()
    // 避免与 Vite 提供的管理端入口冲突（仓库 frontend 也有 index.html）
    if (pathname === '/index.html') return next()
    const rel = pathname.replace(/^\//, '')
    const filePath = path.normalize(path.join(FRONTEND_STATIC_ROOT, rel))
    if (!filePath.startsWith(rootNorm)) return next()
    let st: fs.Stats
    try {
      st = fs.statSync(filePath)
    } catch {
      return next()
    }
    if (!st.isFile()) return next()
```

`frontend/m/` 里有 `login.html`、`stock.html`、`board_detail.html` 等，**没有** `dashboard`、`login` 这种无后缀文件。因此：

- `/m/dashboard`、`/m/login` 现在就不会被用户站文件拦截；
- 真正会被误伤的是：整段跳过之后，手机在 8001 上打开用户站页面会失败。

`admin/src/utils/publicStockLinks.ts` 在 `localhost` / `127.0.0.1` 返回相对路径 `/stock.html`。手机打开后，用户站 `viewport-router.js` 会再跳到同域 `/m/stock.html`。8001 目前靠 Vite 中间件提供这些文件。若按规格整段跳过 `/m/*`，本地闭环会变成管理端 SPA 回退，个股页打不开。局域网 IP 访问 8001 时，`publicSiteOrigin()` 同样返回空串，问题相同。

生产管理端子域会把外链指到 `www.*`，这条冲突主要出在本地开发和局域网预览。

**修改建议：**

- 只把“无后缀的管理端 SPA 路径”交给 Vue Router。
- `/m/*.html` 以及用户站 `/m/` 下已有静态文件继续走 `frontend/`。
- 规格补一条本地验收：手机视口在 8001 打开管理端选股/仪表板外链后，应能进入用户站 `/m/stock.html` 或 `/m/board_detail.html`，页面不得回落到管理端 `index.html`。

### 3.2 路径判定不能写成“包含 `/m`”

规格 3.2 第 3 项写的是：当前路径**已包含** `/m` 时，预置深色属性。现网有桌面路由 `/models`，`'/models'.includes('/m')` 为真。按这句话实现，打开预测模型页就会误挂 `data-m-admin`。

规格 4.1 对 `useMobileTheme.ts` 的写法是正确的：`route.path === '/m' || route.path.startsWith('/m/')`。两处必须统一。

**修改建议：**

- 全文统一为前缀匹配：`path === '/m' || path.startsWith('/m/')`。
- 若 `import.meta.env.BASE_URL` 不是 `/`，先剥掉 base，再判断。
- `index.html` 内联脚本与 Vue 运行时使用同一套规范化函数，避免首屏脚本和路由守卫口径分裂。

### 3.3 必须写清 `BASE_URL`，不能假定路径永远是 `/m/dashboard`

规格目标写“生产 Nginx 现有 `@admin_fallback` 无需改动即可支持 `/m/*` 深链刷新”，并通篇按根路径举例。现网并不统一：

| 入口 | 配置位置 | 实际路径形态 |
|---|---|---|
| 开发 Vite / 生产子域 `admin.*` | `admin/vite.config.ts` 默认 `base: '/'`；`docs/prod/nginx.conf` 的 `admin.icemaplecity.com` | `/m/dashboard` |
| 仓库根 `nginx.conf`、Linux `nginx.ubuntu.conf` | `location /admin/`，注释写明 `Vite base=/admin/` | `/admin/m/dashboard` |
| 生产 www 旧书签 | `docs/prod/nginx.conf` 将 `/admin/` 301 到子域根路径 | 最终仍是子域 `/m/dashboard` |

`admin/src/router/index.ts` 已使用 `createWebHistory(import.meta.env.BASE_URL)`。子路径部署时，浏览器地址是 `/admin/m/dashboard`，Vue 内部 `route.path` 仍是 `/m/dashboard`。路径互转、401 跳转、主题预置、中间件判断、登录 `redirect` 都必须先规范化 `BASE_URL`。

现网 401 已经会在 `/admin/` 部署下跳错，因为写死了 `/login`：

```71:72:admin/src/services/api.ts
          // 重定向到登录页面
          window.location.href = '/login'
```

规格要求修 401 是对的，但 7.1 只把 `BASE_URL=/admin/` 写进了 401 单测，3.1 的路径互转仍按根路径描述，前后不一致。

**修改建议：**

- 规格增加“根路径子域 / `/admin/` 子路径”对照表。
- 所有示例同时给出 `BASE_URL=/` 与 `BASE_URL=/admin/` 的浏览器地址。
- 验收分别覆盖：`http://127.0.0.1:8001/m/dashboard`、生产 `https://admin.*/m/dashboard`；若仍维护 `/admin/` 反代，再覆盖 `/admin/m/dashboard` 深链刷新。

### 3.4 登录回跳缺少开放重定向校验

规格 3.1 要求未登录跳 `/m/login?redirect=...`，登录后再跳回。现网桌面登录成功固定 `router.push('/dashboard')`，路由守卫也不带 `redirect`：

```292:297:admin/src/router/index.ts
  if (to.meta.requiresAuth && !authStore.isAuthenticated) {
    console.log('❌ 需要认证但未登录，重定向到登录页面')
    next('/login')
  } else if (to.path === '/login' && authStore.isAuthenticated) {
    console.log('✅ 已登录用户访问登录页面，重定向到dashboard')
    next('/dashboard')
```

这是新增能力，必须限定：

- 只接受站内相对路径；
- 拒绝 `//evil.example`、`https://...`、`javascript:`、带反斜杠或未解码二次跳转的值；
- 移动态下把桌面 `redirect` 归一到 `/m/*`；
- `redirect` 只能指向当前管理端应用内路径，不能跳出 `BASE_URL`。

否则管理端登录页会变成开放重定向入口。

**修改建议：** 在规格中单列 `sanitizeAdminRedirect(raw, { mobile })` 的规则与单测，覆盖合法深链、桌面路径归一、外部 URL、协议相对 URL。

---

## 4. 重要问题（实施前应补进规格）

### 4.1 首屏会先闪桌面壳

用户站靠 `<head>` 同步脚本在首屏前跳转。管理端是 Vue SPA，手机打开 `/dashboard` 会先下载并渲染桌面 `AdminLayout.vue`，再被守卫改到 `/m/dashboard`。规格只写了深色防闪，没写桌面壳闪现。

**修改建议：** 在 `admin/index.html` 增加与用户站同口径的同步分流。至少在 `auto` / `mobile` 时，尽早把桌面路径改写到对应 `/m/*`，并保留 `query` 与 `hash`。该脚本必须处理 `BASE_URL`，且不得用 `includes('/m')` 判断。

### 4.2 `resize` 必须只在 `auto` 下生效

用户端实现是：仅 `safeGetMode() === 'auto'` 才因尺寸变化重新分流。规格 3.1 只写了输入框聚焦时忽略，没写手动锁定 `desktop` / `mobile` 后禁止 `resize` 抢路由。手机上强制桌面版后，旋转屏幕不应被拽回 `/m/*`。

**修改建议：** 与 `frontend/js/viewport-router.js` 对齐：`resize` 防抖回调同时检查焦点和 `admin_ui_mode === 'auto'`。手动切换只走显式 `switchToDesktop()` / `switchToMobile()`。

### 4.3 Playwright 横屏用例必须同时设置 `screen`

判定公式使用了 `window.screen` 短边。现有用户端横屏用例会同时设 `viewport: 844×390` 和 `screen: 390×844`：

```26:31:test/web_auto/specs/mobile-routing.spec.ts
  test('手机横屏 844x390 保持在 /m/', async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: 844, height: 390 },
      screen: { width: 390, height: 844 },
    })
```

若管理端 E2E 只改 viewport、`screen` 仍是桌面尺寸，横屏会被判成非手机。规格 7.3 应写明这一点。

另外，现有 `test/web_auto/playwright.config.ts` 的 `baseURL` 默认是用户站 `http://127.0.0.1:3000`，不是管理端 `8001`，也没有管理端登录夹具。

**修改建议：** 写明新增 `test/web_auto/specs/admin-mobile-*.spec.ts`、独立 `ADMIN_BASE_URL`（默认 `http://127.0.0.1:8001`）、管理端登录方式，以及横屏必须同时设置 `screen`。

### 4.4 「全部」入口清单与现网菜单不一致

对照当前代码：

- `AdminLayout.vue` 侧栏叶子是 **39** 项，不是规格写的 43；
- `/pvfrs-strategy`、`/pvfrs-management` 在 `admin/src/router/index.ts` 和 `admin/src/archive/catalog.ts` 中，但不在侧栏；
- `archive/catalog.ts` 缺少 `/scheduled-jobs`、`/agent-monitor`、`/smc-monthly-observe`、`/turnaround-veto`。侧栏 `leaf()` 会落到「未入档」。规格里的「审-定时任务」「审-AI助手监控」目前对不上现网短码。

若 `adminMenu.ts` 只从侧栏抽取，移动端「全部」和全局搜页会漏掉 PVFRS，定时任务等页也会没有正确短码。

**修改建议：**

- `adminMenu.ts` 以**路由表为全集**，侧栏为展示子集。
- 一次性补齐档案短码，并让 `archiveForPath()` 能识别 `/m/...` 前缀。
- 「全部」抽屉按真实入口计数，不再写死 43。

### 4.5 401 修复覆盖不全

改 `api.ts` 是必要的，但管理端并不只走 Axios：

- `admin/src/services/screeningPublicApi.ts` 使用 `fetch`，失败时只抛错，不清 token、不跳登录；
- PVFRS 若干页面直接 `fetch('/api/admin/pvfrs/...')`，同样不经过 Axios 拦截器。

移动选股页会直接打 `/api/screening/*`。只修 `api.ts`，选股会话过期后会停在错误卡片上，而不会回到 `/m/login`。

**修改建议：** 抽出统一的 `redirectToAdminLogin()`，Axios 与 `fetch` 共用；规格 7.1 增加 screening `fetch` 401 的路径拼装测试。

### 4.6 Wave 工作量被低估

`DashboardView.vue` 超过 2000 行，内含多组 ECharts、成分股弹窗、个股资金流和斜率跟踪。规格对仪表板只写了资金流向主路径，对「复盘 / 龙虎榜」只写了“卡片化呈现”。

`DataCollectView.vue` 规格已点明约 2817 行，但页面含多处 `el-upload` 和 `confirmForceOverwrite`。规格写了市场频道与强制覆盖确认，没有写文件上传在手机上的最小可用能力。

若移动页复制一份桌面逻辑，后续会双倍维护。

**修改建议：**

- 规格明确：抽出桌面/移动共用的数据 composable，移动页只换布局。
- 仪表板四个大类都要有可验收的最小能力，不能只保证资金流向。
- 采集页补文件选择、上传进度、失败重试；`el-upload` 在 iOS / Android 上要能选文件。
- Wave 2、Wave 3 的完成定义改为“主路径可操作”，复杂对比仍允许引导切桌面。

### 4.7 移动壳层信息过密

一级页会叠四层：顶栏、频道子导航、页内胶囊、底栏。360px 宽上，仪表板还要再放行业/概念、周期、排行/趋势。采集页还有市场频道、数据源子胶囊、底部执行栏和 5-Tab。

**修改建议：** 规格规定：

- 子导航与页内大类胶囊的优先级，避免两行胶囊重复；
- 采集页底部“执行采集”条与 5-Tab 的避让高度；
- 横屏时是否收起底栏或改为更矮的工具条；
- 验收时在 `360×800` 上确认首屏能看到主任务，而不是只看到导航。

---

## 5. 次要问题

1. **长尾页验收降级。** `m-legacy.css` 把约 29 个重页（含 GMS 回测、PVFRS、权限树、报告详情）定义成“手机可用”，这个承诺偏满。更稳妥的验收是：可打开、可浏览、关键按钮可点、无整页横向撑破；复杂对比继续引导切桌面。
2. **样式隔离要写进引入方式。** `m-legacy.css` / `m-tokens.css` 只能由移动壳引入，选择器必须挂在 `html[data-m-admin]` 下，禁止进入 `admin/src/main.ts` 或 `style.css` 全局样式。
3. **分包验收口径。** Element Plus 已在 `main.ts` 全量引入。移动分包解决不了首包里的 Element Plus。验收应改为“`src/mobile/*` 不进桌面路由主 chunk”，不要写成移动端首包明显变小。
4. **二级详情返回。** 从外链或新标签进入时没有站内历史。规格已写回退频道页，实现时要按 Vue Router 的 `history.state.back` 判断，不能只看 `history.length`。
5. **iOS 导出。** 策略推荐页的 Excel/PDF 下载与预览和桌面不同，需要单独验收。
6. **桌面登录回跳。** 规格给桌面路由也加了 `?redirect=`。若只给移动端做回跳，两边行为会分叉；建议桌面 `/login` 一并补上，并共用第 3.4 节的校验。
7. **Wave 1 表述。** 目录里已列出 13 个专属页，Wave 1 又写“全部路由在手机可用”。应写明：13 个高频页在专属视图完成前，先走 `MobileLegacyAdapter`。
8. **`requiresAuth` 继承。** `/m/*` 镜像路由必须显式带上与桌面相同的 `meta.requiresAuth`，`/m/login` 为 `false`。现网守卫读的是 `to.meta.requiresAuth`。

---

## 6. 规格修订清单

开工前至少补上这 6 条：

1. 中间件只拦截管理端 SPA 路径，继续提供 `frontend/m/*.html`。
2. 移动路径判断改为 `/m` 前缀匹配，并处理 `BASE_URL`。
3. 增加 `index.html` 同步分流，减少桌面壳闪现。
4. `resize` 仅在 `auto` 模式生效；E2E 同时设置 `screen`，并改用管理端 `8001` 与登录夹具。
5. 登录 `redirect` 做站内白名单；401 处理覆盖 Axios 与 `fetch`。
6. `adminMenu.ts` 以完整路由表为准，补齐短码和 PVFRS 入口。

建议同步修订但不阻塞架构选型的条目：抽出仪表板/采集共用 composable、降低长尾页验收承诺、规定移动壳层导航叠层、统一桌面登录 `redirect`。

---

## 7. 结论

架构选型可以保留：同 SPA `/m/*`、独立移动壳、13 页深改、长尾适配、双主题隔离、零后端改动。  
**当前规格还不能直接作为实施依据。** 第 1～4 条属于阻断项，改完后再进入 Wave 1。其余高优先级项应在对应 Wave 开工前补进规格或实施计划，避免按现稿字面实现后返工。
