# 股票分析系统管理端手机小屏独立移动版设计文档

- **日期**：2026-12-31
- **状态**：已吸收审查意见，待最终审阅
- **适用范围**：`admin/` Vue 3 + Vite 单页应用（同端口 `8001`、同域零构建增量，不新增端口，不影响现有 PC 与 iPad 桌面端体验）

---

## 1. 背景、目标与约束

### 1.1 背景
当前管理端位于 `admin/`，采用 Vue 3 + TypeScript + Pinia + Vue Router + Element Plus 单页应用架构（开发环境由 Vite 提供在 `8001` 端口，生产环境由 `start_admin.py` 托管 `admin/dist` 在 `8001` 端口）。现网存在两种公开入口形态：
1. **独立子域部署**（`docs/prod/nginx.conf` 中的 `admin.icemaplecity.com`）：`Vite base = '/'`，路径形态为 `/dashboard`、`/m/dashboard`。
2. **子路径反代部署**（仓库根 `nginx.conf` 与 `scripts/deploy/linux/nginx.ubuntu.conf` 中的 `location /admin/`）：`Vite base = '/admin/'`，浏览器地址形态为 `/admin/dashboard`、`/admin/m/dashboard`。

现有管理端虽在 `AdminLayout.vue` 做过 `<= 768px` 的抽屉式侧栏响应式折叠，但页面主内容区仍沿用桌面宽表、多列复合筛选与重型居中弹窗，手机小屏访问时存在表格横向挤压、弹窗操作困难、菜单层级深等体验问题。

### 1.2 核心目标
1. **不新增端口、不改 Nginx 端口映射**：在现有管理端 `8001` 端口及同一 SPA 内部通过 `/m/*` 独立路由树承载管理端移动版，兼容 `BASE_URL=/`（子域/本地开发）与 `BASE_URL=/admin/`（子路径反代）两种部署前缀，生产 Nginx 现有 SPA 回退（`@admin_spa` / `@admin_fallback`）无需改端口或新加服务即可支持 `/m/*` 深链刷新。
2. **完全对齐用户端移动端分流思路**：仅手机竖屏与横屏自动进入 `/m/*` 移动版，iPad（含 iPad mini）与 PC 保持现有桌面版不动；支持 `?view=desktop|mobile|auto` 强参及手动切换记忆（`localStorage['admin_ui_mode']`），完整保留 `query` 与 `hash`，并消除首屏桌面壳闪现。
3. **独立移动壳层覆盖全站 + 13 个高频页深度重构 + 长尾页通用移动适配**：
   - 构建独立移动壳层 `MobileAdminLayout.vue` 与独立移动登录页 `MobileLoginView.vue`，Wave 1 结束即可实现全站路由在手机端同端口可达；
   - 分波次对 **13 个高频管理业务页**做卡片流/底部抽屉/触控优先的专属移动端视图重构（复杂页面抽离共用 composable，避免逻辑双份维护）；
   - 其余约 **29 个低频/重型页**通过 `MobileLegacyAdapter.vue` + `m-legacy.css` 承载原有桌面视图，达到**可打开、可浏览、关键操作按钮可点、无整页横向撑破**的适配目标，复杂参数对比引导切回桌面版。
4. **默认冰枫堂档案浅色 + 一键切换深色模式**：默认延续管理端档案风浅色视觉（暖米纸 `#f3f1ec` + 藏蓝 `#234e70` + 牛皮金 `#d7b56d`），支持一键切换护眼深色模式并持久化至 `localStorage['admin_mobile_theme']`，所有移动样式仅通过 `html[data-m-admin="1"]` 作用域生效且按需加载，100% 不污染桌面端。
5. **零后端改动、统一认证与异常跳转**：100% 复用现有 `/api/admin/*`、`/api/screening/*` 等后端接口；同时统一 Axios 与原生 `fetch()` 的 401 登录跳转及站内安全 `redirect` 校验。

---

## 2. 整体架构与目录规划

### 2.1 技术架构选型
采用**同 SPA 内 `/m/*` 镜像路由树 + `src/mobile/` 按需懒加载模块**方案：
- 保持单一 `admin/index.html` 与单次构建产物 `admin/dist`，与 `start_admin.py`、`vitePluginEmitVersionFile`（`version.json` 热升级检测）及 Nginx SPA 回退完全兼容；
- 所有移动版布局、组件、专属页面与移动样式收敛在 `admin/src/mobile/` 下，由移动路由懒加载按需引入，**严禁在 `main.ts` 或 `style.css` 全局引入移动样式**，确保桌面端主入口与桌面页面 chunk 不受污染；
- 抽出 `admin/src/navigation/adminMenu.ts` 作为全站路由目录单源，以 `router/index.ts` 全量业务路由为全集（含侧栏未收入的 PVFRS 两页），并补齐所有档案短码。

### 2.2 目录结构
```text
admin/
├── index.html                           # 调整：<head> 同步预分流脚本 + 深/浅色属性预置（支持 BASE_URL）
├── vite.config.ts                       # 核验/保护：仅物理文件存在时托管 frontend 静态资源，放行管理端无后缀 /m/* 路由
└── src/
    ├── navigation/
    │   └── adminMenu.ts                 # 新增：全站业务入口清单、分组及档案短码（单源维护）
    ├── archive/
    │   └── catalog.ts                   # 调整：补齐缺失短码，支持自动剥离 /m 前缀与 BASE_URL
    ├── utils/
    │   ├── viewportRouter.ts            # 新增：分辨率判定、BASE_URL 规范化、/m/* 互转、sanitizeAdminRedirect、悬浮返回胶囊
    │   └── authRedirect.ts              # 新增：Axios 与 fetch 共用的统一 401 跳转登录助手（含 redirect 校验）
    ├── router/
    │   └── index.ts                     # 改造：挂载 /m/login 与 /m/* 镜像路由树（显式继承 meta.requiresAuth）+ 全局分流/鉴权守卫
    ├── services/
    │   ├── api.ts                       # 改造：401 改用统一 redirectToAdminLogin()
    │   └── screeningPublicApi.ts        # 改造：补充 401 触发 redirectToAdminLogin()（其余核心 fetch 服务同步接入）
    ├── composables/                     # 新增：抽取桌面与移动共用的业务状态/数据层（Dashboard、DataCollect 等）
    └── mobile/                          # 新增：独立管理端移动版根目录（按路由懒加载）
        ├── styles/
        │   ├── m-tokens.css             # 限定 html[data-m-admin="1"] 的浅/深色双主题变量 + Element Plus 令牌映射
        │   ├── m-shell.css              # 移动壳层顶栏、底栏、全部功能抽屉、安全区样式
        │   └── m-legacy.css             # 限定 html[data-m-admin="1"] 的长尾页通用适配覆盖样式
        ├── composables/
        │   └── useMobileTheme.ts        # 浅/深色主题状态、localStorage 同步与 html[data-m-admin] 生命周期管理
        ├── components/
        │   ├── MobileBottomSheet.vue    # 通用底部抽屉（遮罩关闭、ESC 关闭、滚动锁定、底部操作区）
        │   ├── MobileFilterBar.vue      # 吸顶轻量筛选栏（快捷胶囊 + 筛选抽屉触发器）
        │   ├── MobileStatStrip.vue      # 2x2/横向 KPI 概览条（骨架态、点击联动筛选）
        │   ├── MobileCardList.vue       # 卡片流列表容器（骨架屏、空态、局部错误重试、精简翻页）
        │   ├── MobileSubNavTabs.vue     # 频道内同组高频页横向快速切换条
        │   ├── AllModulesSheet.vue      # 「全部」全功能目录抽屉 + 即时搜页 + 系统设置
        │   └── MobileLegacyAdapter.vue  # 低频/重型桌面视图通用适配包裹器（含可折叠桌面引导条）
        ├── layouts/
        │   └── MobileAdminLayout.vue    # 独立移动主壳层（一级频道壳层 + 二级详情返回壳层）
        └── views/
            ├── MobileLoginView.vue              # 独立移动登录页
            ├── MobileDashboardView.vue          # 今-01 仪表板
            ├── MobileRecommendBriefView.vue     # 今-02 策略推荐
            ├── MobileScheduledJobsView.vue      # 审-定时 定时任务
            ├── MobileMonitoringView.vue         # 审-02 系统监控
            ├── MobileLogsView.vue               # 审-04 系统日志
            ├── MobileAgentMonitorView.vue       # 审-AI AI助手监控
            ├── MobileDataCollectView.vue        # 采-06 数据采集
            ├── MobileCollectionWorkflowView.vue # 采-07 采集流程
            ├── MobileSelectionResultsView.vue   # 策-选股 选股管理
            ├── MobileGmsWatchlistView.vue       # 策-GMS 策略版本
            ├── MobileAccessManagementView.vue   # 审-01 用户管理（用户/角色/权限/登录日志）
            ├── MobileWatchlistManagementView.vue# 审-06 自选股管理
            └── MobileReportManagementView.vue   # 审-05 报告管理（日志/推送/发件邮箱）
```

---

## 3. 分辨率分流、BASE_URL 规范化与工程兼容改造

### 3.1 `BASE_URL` 统一规范化与前缀判定规则
全系统（包括 `index.html` 内联脚本、`viewportRouter.ts`、`authRedirect.ts`、`catalog.ts`）必须遵循同一套路径规范化函数，**禁止使用 `includes('/m')`**（否则会把桌面路由 `/models` 误判为移动路由）：

1. **剥离 `BASE_URL`**：
   - 将 `import.meta.env.BASE_URL`（如 `'/'` 或 `'/admin/'`）规范化为无尾斜杠前缀 `basePrefix`（`''` 或 `'/admin'`）；
   - 将浏览器路径剥去 `basePrefix` 后得到应用内逻辑路径 `appPath`（始终以 `'/'` 开头，例如 `'/models'`、`'/m/dashboard'`）。
2. **移动路径前缀判定（唯一合法写法）**：
   ```ts
   export function isMobileAppPath(appPath: string): boolean {
     return appPath === '/m' || appPath.startsWith('/m/')
   }
   ```
3. **部署入口路径对照表**：
   | 场景 | `VITE_BASE` (`BASE_URL`) | 桌面浏览器 URL 示例 | 移动浏览器 URL 示例 | Vue `route.path` |
   |---|---|---|---|---|
   | 本地 Vite 开发 / `admin.*` 独立子域 | `/` | `/dashboard?tab=fund-flow` | `/m/dashboard?tab=fund-flow` | `/m/dashboard` |
   | 生产 `/admin/` 子路径反代 | `/admin/` | `/admin/dashboard?tab=fund-flow` | `/admin/m/dashboard?tab=fund-flow` | `/m/dashboard` |
   | 桌面预测模型页（反误判示例） | `/` 或 `/admin/` | `/models` 或 `/admin/models` | `/m/models` 或 `/admin/m/models` | `/models` / `/m/models` |

### 3.2 分辨率判定、首屏同步分流与防抢占规则
1. **判定优先级**：
   - **URL 强参（最高）**：`?view=desktop|mobile|auto`。命中时写入 `localStorage['admin_ui_mode']`，并剥离 `view` 参数（完整保留其余 `query` 与 `hash`）。
   - **手动偏好**：`'desktop'` 锁定桌面路由；`'mobile'` 锁定 `/m/*` 移动路由。
   - **自动判定（默认 `'auto'`）**：与用户端 `frontend/js/viewport-router.js` 完全一致——
     ```ts
     const vw = window.innerWidth
     const vh = window.innerHeight
     const sw = window.screen?.width || vw
     const sh = window.screen?.height || vh
     const screenShort = Math.min(sw, sh)
     const viewportShort = Math.min(vw, vh)
     const isPhoneLandscape = viewportShort <= 540 && Math.max(vw, vh) <= 960 && screenShort <= 540
     const isPhonePortrait = vw < 768 && (screenShort <= 540 || vw <= 540)
     const shouldUseMobile = isPhonePortrait || isPhoneLandscape
     ```
   - **设备边界矩阵**：
     | 设备/场景 | 视口尺寸 | 屏幕尺寸 (`screen`) | 判定结果 |
     |---|---|---|---|
     | 常见手机竖屏 | 360×800 / 390×844 / 430×932 | 360×800 / 390×844 / 430×932 | 移动版 (`/m/*`) |
     | 常见手机横屏 | 844×390 / 932×430 | 390×844 / 430×932 | 移动版 (`/m/*`) |
     | iPad mini 竖屏 | 744×1133 | 744×1133 | 桌面版 |
     | 标准 iPad 竖/横屏 | 768×1024 / 1024×768 | 768×1024 / 1024×768 | 桌面版 |
     | PC 浏览器 | >= 1280×720 | >= 1280×720 | 桌面版 |

2. **`admin/index.html` 首屏同步分流与主题预置（消除桌面壳闪现与深色闪白）**：
   - 在 `<head>` 顶部运行极简同步内联脚本（使用与运行时完全一致的 `BASE_URL` 剥离与 `isMobileAppPath` 前缀判定，**不用 `includes('/m')`**）：
     - 先读取 `?view=` 强参并写入 `admin_ui_mode`，清理 URL 中的 `view`；
     - 根据 `admin_ui_mode` 与上述视口公式判定目标端（`shouldUseMobile`）；
     - 若目标路径与当前 `appPath` 所属端不一致，在 Vue 启动前直接通过 `history.replaceState(null, '', targetFullUrl)` 无感修正当前地址，使得 Vue Router 首跳即直接命中 `/m/*` 或桌面端，**彻底避免先下载/渲染桌面 `AdminLayout.vue` 再跳走的闪现**；
     - 若修正后的路径属于 `/m` 前缀（`appPath === '/m' || appPath.startsWith('/m/')`），同步在 `<html>` 设置 `data-m-admin="1"` 与 `data-m-theme`（默认 `'light'`，读 `localStorage['admin_mobile_theme'] === 'dark'` 则为 `'dark'`），避免深色首屏闪白。

3. **无损互转、`resize` 守卫与安全重定向校验**：
   - **路径互转**：`/login` ↔ `/m/login`、`/` ↔ `/m`（重定向 `/m/dashboard`）、`/<subpath>` ↔ `/m/<subpath>`（含动态路由 `/roles/:id/permissions`、`/users/:id/permissions`、`/reports/:id` 与所有别名重定向）。当长尾复用页在 `/m/*` 下触发内部 `router.push('/reports/12')` 时，全局守卫在移动态下自动归一到 `/m/reports/12`。
   - **`resize` 严格仅在 `auto` 模式触发**：`App.vue` 注册的 `resize` 监听（300ms 防抖）必须同时满足 `!isInputFocused()` 且 `getUiMode() === 'auto'` 才重新判定分流；手动锁定 `desktop` 或 `mobile` 后旋转屏幕不会被强行切回。
   - **悬浮返回胶囊**：手机视口且 `admin_ui_mode === 'desktop'` 时，在桌面壳右下角显示「切换手机版」悬浮胶囊按钮。
   - **开放重定向白名单 `sanitizeAdminRedirect(raw, { mobile, baseUrl })`**：
     - 登录页（桌面 `/login` 与移动 `/m/login` 统一支持 `?redirect=`）仅接受**当前管理端站内相对应用路径**：
       1. 先拒绝空值、超长字符串、包含 `\r\n`、`\`（反斜杠）、协议头（`http:`/`https:`/`javascript:`/`data:`等）或 `//` 协议相对路径的值；
       2. 对 URI 解码后再次检查，防止 `%2f%2f`、`/%5c` 等编码绕过；
       3. 若传入带 `basePrefix`（如 `/admin/logs`），剥离为应用内逻辑路径 `/logs`；若明显不属于当前应用内合法路由前缀（或企图跳出 `BASE_URL`），降级返回默认首页（`/dashboard` 或 `/m/dashboard`）；
       4. 禁止 `redirect` 指向登录页自身（`/login` 或 `/m/login`），防止登录死循环；
       5. 当 `{ mobile: true }` 时，将合规桌面目标自动归一至 `/m/*`（如 `/logs?tab=app` -> `/m/logs?tab=app`）；`{ mobile: false }` 时保留桌面路径。

### 3.3 Vite 中间件冲突核实与本地外链闭环保护
1. **现状核实与策略调整**：`admin/vite.config.ts` 的 `createFrontendStaticMiddleware` 仅在 `../frontend` 下存在真实文件（`st.isFile()`）时才响应，否则 `next()` 交给 Vite。用户端 `frontend/m/` 下只有 `.html`/`.js`/`.css`，不存在 `dashboard`、`login`、`scheduled-jobs` 等无后缀管理端路由。若整段跳过 `/m/*`，则手机在本地/局域网 `8001` 通过 `publicStockLinks.ts` 打开 `/stock.html` 后，用户端跳转 `/m/stock.html` 会被管理端 SPA 劫持成空白/回退页，导致本地闭环断开。
2. **明确改造规则**：
   - **不跳过 `/m/*` 静态文件**，继续允许 `frontend/m/*.html`、`frontend/m/js/*`、`frontend/m/css/*`、`frontend/m/components/*` 正常由中间件提供；
   - 仅当请求为无文件扩展名的管理端 SPA 路由（如 `/m`、`/m/login`、`/m/dashboard` 等，或扩展名为空且非静态目录）时显式 `next()` 放行给 Vue SPA，彻底杜绝哪怕未来 `frontend/m/` 新增同名目录/无后缀文件带来的误拦截。
   - **附注（生产子域说明）**：在 `docs/prod/nginx.conf` 的 `admin.icemaplecity.com` server 块中，`publicStockLinks.ts` 已在 `admin.*` 域下将外链指向 `www.*`，同时 Nginx 已有 `location ~ ^/(stock[^/]*|board_detail|screening)\.html$` 兜底；本地开发/局域网 8001 预览场景则依赖上述 Vite 中间件闭环。

### 3.4 Axios 与原生 `fetch()` 统一 401 处理（`authRedirect.ts`）
现网不仅 `api.ts`（Axios）在 401 时硬编码 `/login`，`screeningPublicApi.ts`、`PVFRSStrategyView.vue`、`boardFundFlow.service.ts`、`gmsApi.ts`、`csbApi.ts` 等多处 `fetch()` 均未处理 401 跳转。因此：
- 新增 `admin/src/utils/authRedirect.ts`，提供统一的 `redirectToAdminLogin()`：
  - 清除 `admin_token` / `admin_user`；
  - 结合 `import.meta.env.BASE_URL` 与当前 `isMobileAppPath()` 决定跳转到 `<base>/login` 或 `<base>/m/login`；
  - 附带经过 `sanitizeAdminRedirect` 校验的 `?redirect=<当前应用内完整路径>`，通过 `window.location.replace(...)` 跳转（含并发防抖避免多请求同时 401 连续触发）。
- `api.ts` 与 `screeningPublicApi.ts` 接入该 helper（并在核心策略/看板 `fetch` 服务出现 401 时统一调用 `redirectToAdminLogin()`）。

---

## 4. 双主题视觉体系、导航单源与独立移动壳层

### 4.1 双主题隔离与 CSS 引入约束（`m-tokens.css`）
- **严格隔离约束**：
  - `m-tokens.css`、`m-shell.css`、`m-legacy.css` **严禁**在 `admin/src/main.ts` 或 `admin/src/style.css` 中全局导入；仅由 `MobileAdminLayout.vue` 和 `MobileLoginView.vue` 异步引入；
  - 三份 CSS 中所有选择器与 Element Plus 变量覆盖均必须挂在 `html[data-m-admin="1"]`（及 `[data-m-theme="light"]` / `[data-m-theme="dark"]`）作用域下；
  - `useMobileTheme.ts` 监听路由：仅当 `isMobileAppPath(appPath)` 为真时挂载 `data-m-admin="1"` 与 `data-m-theme`；切回桌面路由时立即 `removeAttribute('data-m-admin')` 与 `removeAttribute('data-m-theme')`。Teleport 挂载于 `<body>` 的 `el-dialog`/`el-select-dropdown` 等浮层在移动态自动继承主题，回到桌面端零残留。
- **核心色板**：
  | 语义令牌 | 浅色默认（冰枫堂档案风） | 深色模式（运维护眼风） |
  |---|---|---|
  | `--m-bg` / `--m-surface` / `--m-surface-2` | `#f3f1ec` / `#ffffff` / `#f7f4ee` | `#0f141c` / `#171e29` / `#1f2836` |
  | `--m-topbar-bg` / `--m-brand` | `#234e70` / `#234e70` | `#131922` / `#5b9bd5` |
  | `--m-accent`（牛皮金） | `#d7b56d` | `#e0be76` |
  | `--m-ink` / `--m-muted` / `--m-border` | `#1a2332` / `#4b5866` / `#d8d2c7` | `#edf2f7` / `#9aa6b5` / `rgba(255,255,255,0.12)` |
  | `--m-rise` / `--m-fall` | `#c23b3b` / `#2f9e6b` | `#f2555a` / `#2ec486` |
- **触控与排版基线**：最小热区 `44×44px`；移动端表单控件字号 `>= 16px`（防止 iOS 自动缩放）；关键数值、耗时、代码启用 `font-variant-numeric: tabular-nums`；固定顶底栏叠加 `env(safe-area-inset-*)`。

### 4.2 全站菜单单源与短码补全（`adminMenu.ts` + `catalog.ts`）
对照现网代码核实：`AdminLayout.vue` 侧栏原有 **39** 项叶子，遗漏了路由表中存在的 `/pvfrs-strategy` 和 `/pvfrs-management`；同时 `catalog.ts` 缺少 `/scheduled-jobs`、`/agent-monitor`、`/smc-monthly-observe`、`/turnaround-veto` 4 项短码。本次同步修正：
- **`adminMenu.ts` 以路由表为全集**：
  - 完整收录全站所有非动态参数业务入口（包含原有 39 项 + `PVFRS 交易策略` `/pvfrs-strategy` + `PVFRS 策略管理` `/pvfrs-management`，共 **41 个固定入口**；不写死总数，抽屉内按清单动态统计，其中可标记 `showInDesktopSidebar: false` 保持桌面侧栏原貌不变，或在「全部」抽屉中完整可见可搜）。
- **`catalog.ts` 补齐缺失短码并兼容 `/m` 前缀**：
  - 补全 `/turnaround-veto` -> `策-排雷`（`strategy`）、`/smc-monthly-observe` -> `策-SMC月`（`strategy`）、`/scheduled-jobs` -> `审-定时`（`audit`）、`/agent-monitor` -> `审-AI`（`audit`）；
  - `archiveForPath(path)` 自动剥离 `BASE_URL` 与 `/m` 前缀后再匹配短码（如 `/m/scheduled-jobs` 命中 `审-定时`）。

### 4.3 独立移动壳层与导航叠层控制（`MobileAdminLayout.vue`）
为避免 `360×800` 小屏被多层导航挤压到首屏看不到核心内容，**明确叠层上限与优先级**：
1. **一级频道页壳层**：
   - **顶部栏（48px + 安全区，横屏高度 `vh <= 450` 时压缩至 40px）**：左为档案短码徽章，中为当前页标题，右为「浅/深色切换」+「搜页/全部」按钮；
   - **底部 5-Tab 栏（56px + 安全区，横屏高度 `vh <= 450` 时压缩至 44px）**：`今日`（`/m/dashboard`）| `运维`（`/m/scheduled-jobs`）| `采集`（`/m/datacollect`）| `策略`（`/m/selection-results`）| `全部`（打开 `AllModulesSheet`）；
   - **叠层互斥原则**：单页内**最多只保留一层页内横向胶囊切换**。对于自身已有内部顶层 Tab 的页面（如 `仪表板` 的 4 大类、`数据采集` 的 6 大市场、`选股管理` 的策略/3倍量、`用户管理` 的 4 Tab、`报告管理` 的 3 Tab），页面内部主 Tab 仅用单行精简分段条呈现，同频道兄弟页面切换可通过顶栏标题旁下拉快速切换或「全部」抽屉触发，**禁止出现“顶栏 + 频道子导航 + 页面主 Tab + 页面次 Tab”四层叠加**；无内部重型 Tab 的单视图页（如 `定时任务 / 系统监控 / 系统日志 / AI监控`、`策略推荐`）则在顶栏下方展示单行 `MobileSubNavTabs`；
   - **固定动作条避让**：底部需要固定主操作按钮（如 `MobileDataCollectView` 的执行按钮）时，采用内容流内吸底操作栏（置于滚动画布底部）或保留底部 `padding-bottom: calc(56px + env(safe-area-inset-bottom) + 64px)` 的明确避让空间，确保 360×800 首屏可见表单核心输入区或数据卡片。
2. **二级详情页壳层**（`/m/roles/:id/permissions`、`/m/users/:id/permissions`、`/m/reports/:id`）：
   - 顶部返回栏（48px + 安全区）：左返回键通过 `Boolean(window.history.state?.back)` 判断是否存在站内历史（不可仅看 `window.history.length`），存在则 `router.back()`，外链直达或无站内历史则按当前所属分组精确回退至 `/m/access-management` 或 `/m/report-management`；
   - 隐藏底部 5-Tab 栏，释放垂直空间。
3. **「全部」抽屉（`AllModulesSheet.vue`）**：
   - 支持中文名称、路由关键词与档案短码实时搜索过滤（覆盖全站固定业务入口，含 PVFRS）；
   - 按 `今日 / 策略 / 采集 / 审计` 四大分组展示，动态显示已收录功能总数；
   - 底部系统操作区：管理员用户名、浅/深色切换、切换桌面版、退出登录（带二次确认）。
4. **独立移动登录页（`MobileLoginView.vue`）与桌面登录同步改造**：
   - 移动登录页与桌面 `LoginView.vue` 共用 `sanitizeAdminRedirect()`，登录后按 `redirect` 安全回跳（移动端默认 `/m/dashboard`，桌面端默认 `/dashboard`）；
   - 移动登录页右上角提供浅/深色切换与「切换桌面版」按钮。

### 4.4 移动端通用组件（`admin/src/mobile/components/`）
1. **`MobileBottomSheet.vue`**：半屏/高屏底部抽屉（`max-height: 88dvh`），支持遮罩关闭、ESC 关闭、滚动锁定与底部操作区。
2. **`MobileFilterBar.vue`**：吸顶轻量条（快捷胶囊 + 筛选数量角标触发器）。
3. **`MobileStatStrip.vue`**：2×2 / 横向 KPI 概览条（骨架态、语义色、点击联动筛选）。
4. **`MobileCardList.vue`**：骨架屏、空态、局部错误重试与移动端精简翻页器。
5. **`MobileSubNavTabs.vue`**：同频道高频页面单行横向快速切换胶囊（仅在页面无多层内嵌 Tab 时展示）。
6. **`AllModulesSheet.vue`**：全功能目录抽屉 + 即时搜页 + 主题/视图/登出控制。
7. **`MobileLegacyAdapter.vue` + `m-legacy.css`**：
   - 挂载约 29 个长尾桌面组件；
   - 顶部提供可关闭轻提示条：「当前为兼容适配视图 · 复杂参数或对照分析建议切换桌面版」；
   - `m-legacy.css`（仅在 `html[data-m-admin="1"]` 生效）统一处理 `.el-table` 横滑不换行、筛选区竖排折行、`.el-dialog` 约束至 `min(94vw, 560px)` 且可滚动、`.el-pagination` 窄屏精简。

---

## 5. 全站路由覆盖与 13 个高频专属页面设计

### 5.1 全站路由承接矩阵与 `requiresAuth` 继承
`admin/src/router/index.ts` 中 `/m` 子树完整镜像全部桌面路由（含动态参数与别名重定向），且**每条 `/m/*` 路由显式继承与桌面端一致的 `meta: { requiresAuth: true }`**（仅 `/m/login` 为 `meta: { requiresAuth: false }`）：

| 分组 | 第一期专属移动重构页（13 页 + 登录） | 通用移动适配页（`MobileLegacyAdapter`，29 页；Wave 1 时 13 个高频页亦先由此承载） |
|---|---|---|
| 认证 | `/m/login`（`MobileLoginView`） | — |
| 今日 | `/m/dashboard`、`/m/recommend-brief` | — |
| 策略 | `/m/selection-results`、`/m/gms-watchlist` | `/m/gms-management`、`/m/indicators`、`/m/pvfrs-strategy`、`/m/pvfrs-management`、`/m/sbbr-management`、`/m/dblb-management`、`/m/cupb-management`、`/m/turnaround-veto`、`/m/kgt-management`、`/m/bvf-management`、`/m/lds-management`、`/m/rpe-management`、`/m/urt-management`、`/m/csb-management`、`/m/smc-strategy-management`、`/m/smc-events`、`/m/smc-monthly-observe`、`/m/smc-liquidity`、`/m/smc-events-thirdparty`、`/m/smc-liquidity-thirdparty` |
| 采集 | `/m/datacollect`、`/m/collection-workflows` | `/m/quotes`、`/m/stock-basic`、`/m/board-constituents`、`/m/datasource`、`/m/env-sync` |
| 审计与运维 | `/m/scheduled-jobs`、`/m/monitoring`、`/m/logs`、`/m/agent-monitor`、`/m/access-management`、`/m/watchlist-management`、`/m/report-management` | `/m/models`、`/m/roles/:id/permissions`、`/m/users/:id/permissions`、`/m/reports/:id`（后三者使用二级详情返回壳层） |

> 注：Wave 1 交付时，尚在 Wave 2～4 排期中的专属重构路由统一先指向 `MobileLegacyAdapter`，实现 Wave 1 即全站路由通达；Wave 2～4 按批替换为专属视图。长尾 29 页在 `MobileLegacyAdapter` 下的验收标准定位为：**可正常打开浏览、无横向撑破、核心按钮可点击，复杂参数/对比操作引导切桌面版**。

### 5.2 13 个高频专属页面设计要点与 Composable 抽离
针对 `DashboardView.vue`（2089 行）与 `DataCollectView.vue`（2817 行）等重型页面，**明确抽取桌面与移动共用的业务/状态 composable**，避免复制粘贴两套逻辑造成后续双倍维护：

1. **`MobileDashboardView` (`/m/dashboard`)**：
   - 抽取共用数据 composable（承载板块/个股资金流向请求、日/周/月周期计算与复盘/龙虎榜状态管理）；
   - 保证四大类（`资金流向` / `每日复盘` / `周月复盘` / `龙虎榜`）全部具备可验收的移动端最小可用能力：
     - `资金流向`：行业/概念单列分段切换 + 周期胶囊 + 排行/趋势/结构/列表切换 + `ResizeObserver` 自适应图表，点击查看成分股抽屉或外链用户站详情；
     - `每日复盘` / `周月复盘`：以移动端摘要卡 + 涨跌统计/异动列表卡片流呈现核心复盘结论，复杂多维宽表支持抽屉查看或引导切桌面；
     - `龙虎榜`：日期选择 + 龙虎榜标的卡片流，点开抽屉查看营业部买卖明细。
2. **`MobileRecommendBriefView` (`/m/recommend-brief`)**：
   - 日期胶囊 + 快捷动作条（刷新 / 重跑生成抽屉 / 导出 Excel & PDF）+ 推荐卡片流与触达 KPI 摘要卡；
   - **移动端导出兜底**：Excel/PDF 导出在移动端检测 Blob 下载兼容性，对 iOS Safari 等不支持隐式 `<a download>` 的环境提供新窗口预览/提示或导出状态反馈并单独纳入验收。
3. **`MobileScheduledJobsView` (`/m/scheduled-jobs`)**：
   - 顶部 KPI 条（点击过滤）+ `任务列表 / 执行历史 / 处理器目录`；卡片支持启停、立即执行、强制终止（二次确认）、实时日志抽屉、新建/编辑抽屉。
4. **`MobileMonitoringView` (`/m/monitoring`)**：
   - 监控总开关 + 2×2 系统指标卡 + 服务健康网格 + 自适应 ECharts 趋势图 + 活跃告警卡片流（单卡确认/解决）。
5. **`MobileLogsView` (`/m/logs`)**：
   - 复用 `useLogsStore`；4 类日志切换 + 统计条 + 筛选抽屉 + 卡片流（点击抽屉查看完整日志并一键复制）。
6. **`MobileAgentMonitorView` (`/m/agent-monitor`)**：
   - 1/7/30 天窗口胶囊 + 2×2 调用/成功率/耗时 KPI 卡 + 明细卡片流（抽屉看入参、响应与报错）。
7. **`MobileDataCollectView` (`/m/datacollect`)**：
   - 抽取核心采集状态与表单提交 composable 供桌面与移动共用；
   - 按 6 大市场频道（A股历史/A股实时/港股历史/港股实时/ETF/采集日历）与数据源子标签拆分单列分组表单卡；
   - **文件上传最小可用能力**：对文件采集（如历史文件、港股文件/资金流向文件）在移动端保留标准原生文件选择（兼容 iOS/Android `el-upload` / `<input type="file">`）、上传进度提示与失败重试；
   - 100% 保留 `confirmForceOverwrite` 强制覆盖危险确认与任务状态折叠抽屉；定位为主路径清晰可操作，全参数对比可切换桌面版。
8. **`MobileCollectionWorkflowView` (`/m/collection-workflows`)**：
   - `流程列表`（启停/执行/复制/删除）与 `运行监控`（节点时间线抽屉，支持手机端一键取消运行、重跑失败节点、重启指定节点）；复杂 DAG 编排提示可切桌面版。
9. **`MobileSelectionResultsView` (`/m/selection-results`)**：
   - `策略选股` / `3倍量观察股` 切换 + 策略胶囊 + 筛选抽屉 + 结果卡片流，点击查看因子明细或外链跳转用户站个股/策略追溯页（`screeningPublicApi` 401 自动回跳 `/m/login`）。
10. **`MobileGmsWatchlistView` (`/m/gms-watchlist`)**：
    - 版本切换 + 汇总 KPI + 观察池卡片流，筛选排序与明细进抽屉。
11. **`MobileAccessManagementView` (`/m/access-management`)**：
    - 4-Tab（用户/角色/权限资源/登录日志，同步 `query.tab`）；支持用户启停/编辑及跳 `/m/users/:id/permissions`、`/m/roles/:id/permissions`。
12. **`MobileWatchlistManagementView` (`/m/watchlist-management`)**：
    - `按股票汇总` / `用户自选明细` + 筛选抽屉 + 保留「按代码强制删除」二次确认抽屉。
13. **`MobileReportManagementView` (`/m/report-management`)**：
    - 3-Tab（`发送日志` / `推送配置` / `发件邮箱`，兼容 `query.tab`，未指定时默认 `发送日志`）。

---

## 6. 异常处理、安全护栏与性能控制

1. **危险操作二次确认**：定时任务强制终止/删除、采集强制覆盖、自选股强制删除、工作流取消/重跑、用户/角色删除禁用、退出登录均保留显式确认。
2. **模块级异常隔离**：各 KPI 条、图表与列表独立捕获异常并渲染局部重试占位，不阻断其它区块与底部导航。
3. **图表生命周期**：ECharts 实例均绑定 `ResizeObserver` 并在 `onBeforeUnmount` 中 `dispose()`。
4. **用户站外链闭环**：`publicStockLinks.ts` 在本地/局域网 `8001` 下走同域 Vite 中间件（已保护 `/m/*.html` 放行），在 `admin.*` 生产子域走 `www.*` 用户站，手机端统一进入用户端 `/m/*` 页面。

---

## 7. 测试与验收计划

### 7.1 Vitest 单元测试（`admin/`）
1. **`viewportRouter.ts` 测试**：
   - `BASE_URL=/` 与 `BASE_URL=/admin/` 双前缀路径剥离、无损互转与 `/models` 防误伤测试；
   - 6 组设备矩阵（`360×800`、`390×844`、`844×390`、`744×1133`、`1024×768`、`1440×900`）；
   - `?view=` 强参、`resize` 仅在 `auto` 模式且非输入态生效；
   - **`sanitizeAdminRedirect()` 安全单测**：合法站内路径、桌面->移动路径归一、`//evil.com`、`https://`、`javascript:`、反斜杠、编码绕过、跳出 `BASE_URL` 及防跳回登录页。
2. **`useMobileTheme.ts` 测试**：默认浅色、切换深色持久化、离开 `/m/*` 后彻底清除 `html[data-m-admin]` 与 `data-m-theme`。
3. **`authRedirect.ts` 测试**：Axios 与 `screeningPublicApi`（`fetch`）在 401 时针对 `BASE_URL=/` 与 `BASE_URL=/admin/`、桌面与 `/m/*` 均跳往正确的登录地址并携带安全 `redirect`。

### 7.2 类型、构建与分包检查
- 在 `admin/` 下执行 `npm run type-check` 与 `npm run build` 零报错；
- 校验构建产物 chunk：`src/mobile/*` 代码及移动样式不得打入桌面主入口与桌面页面 chunk（注：Element Plus 现已在 `main.ts` 全局引入，分包验收口径聚焦移动业务与样式隔离，不误报主包体积）。

### 7.3 Playwright 多视口 E2E 回归（`test/web_auto/`）
在 `test/web_auto/specs/` 下新增 `admin-mobile-routing.spec.ts` 与 `admin-mobile-pages.spec.ts`，使用独立 `ADMIN_BASE_URL`（默认 `http://127.0.0.1:8001`）并复用现有 `test/web_auto/src/fixtures/auth.fixture.ts` 管理端登录夹具：
1. **分流矩阵与横屏 `screen` 验收**：
   - `390×844`、`360×800` 自动跳 `/m/*`；
   - **横屏用例显式同时配置 `viewport: { width: 844, height: 390 }` 与 `screen: { width: 390, height: 844 }`**，验证自动进入 `/m/*`；
   - `744×1133`（iPad mini）、`1024×768`、`1440×900` 保持桌面版；
   - 手动锁定桌面版后旋转屏幕不被抢跳，点击悬浮返回胶囊或「全部」抽屉切回移动版；
   - 若维护 `/admin/` 子路径反代，补充验证 `/admin/m/dashboard` 深链刷新正常。
2. **本地 8001 外链闭环与登录回跳验收**：
   - 手机视口在 `8001` 打开选股/仪表板外链跳转 `/stock.html` / `/board_detail.html` 后，应进入用户站 `/m/stock.html` / `/m/board_detail.html` 而非落入管理端回退页；
   - 未登录访问 `/m/logs?tab=app` 跳 `/m/login?redirect=...`，登录后回跳原页；恶意 `?redirect=//evil.com` 被拦截回退 `/m/dashboard`。
3. **页面巡检与小屏可用性验收**：
   - 14 个专属页（含登录）+ 抽样长尾适配页无 `pageerror`、无横向溢出（`scrollWidth <= innerWidth`）、浅/深色切换正常；
   - 在 `360×800` 下验证首屏可视区域可展示主任务内容而非全被多层导航占满；
   - 桌面（`1440×900`）与 iPad（`768×1024`）访问桌面页无 `data-m-admin` 污染且原有功能零回归。

---

## 8. 分波次交付顺序

- **Wave 1（底座、分流与全站通达）**：`adminMenu.ts`、`catalog.ts` 短码补全、`viewportRouter.ts`、`authRedirect.ts`、`api.ts` + `screeningPublicApi.ts` 等 401 修复、`vite.config.ts` 无后缀 SPA 路由放行核验、`index.html` 首屏同步分流与主题预置、`/m/*` 镜像路由（继承 `requiresAuth`）、`MobileAdminLayout.vue`、`MobileLoginView.vue` + `LoginView.vue` 回跳对齐、7 个移动组件（含 `MobileLegacyAdapter`）（Wave 1 结束即全站路由可在手机同端口打开；未轮到专属重构的高频页先走 `MobileLegacyAdapter`）。
- **Wave 2（今日与运维监控 4 页）**：抽离仪表板共用 composable，交付 `MobileDashboardView`（覆盖四大 Tab 最小可用能力）、`MobileRecommendBriefView`（含移动端导出兜底）、`MobileScheduledJobsView`、`MobileMonitoringView`。
- **Wave 3（采集与日志检索 4 页）**：抽离数据采集共用 composable，交付 `MobileDataCollectView`（含手机文件上传最小能力与底部栏避让）、`MobileCollectionWorkflowView`、`MobileLogsView`、`MobileAgentMonitorView`。
- **Wave 4（策略看板、审计管理 5 页与全量回归）**：`MobileSelectionResultsView`、`MobileGmsWatchlistView`、`MobileAccessManagementView`、`MobileWatchlistManagementView`、`MobileReportManagementView`，完成全量 Vitest 单测、构建分包检查与 Playwright 多视口 E2E 回归。
