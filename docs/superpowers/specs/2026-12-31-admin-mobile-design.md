# 股票分析系统管理端手机小屏独立移动版设计文档

- **日期**：2026-12-31
- **状态**：待审阅规格
- **适用范围**：`admin/` Vue 3 + Vite 单页应用（同端口 `8001`、同域零构建增量，不新增端口，不影响现有 PC 与 iPad 桌面端体验）

---

## 1. 背景、目标与约束

### 1.1 背景
当前管理端位于 `admin/`，采用 Vue 3 + TypeScript + Pinia + Vue Router + Element Plus 单页应用架构（开发环境由 Vite 提供在 `8001` 端口，生产环境由 `start_admin.py` 托管 `admin/dist` 在 `8001` 端口并通过 Nginx `/admin/` 或独立子域 `admin.*` 反代）。现有管理端虽然在 `AdminLayout.vue` 中做过 `<= 768px` 的抽屉式侧栏响应式折叠，但页面主内容区仍沿用桌面宽表、多列复合筛选与重型居中弹窗，在手机小屏访问时依然存在表格横向挤压、弹窗操作困难、菜单层级深等体验问题。

### 1.2 核心目标
1. **不新增端口、不改 Nginx 端口映射**：在现有管理端 `8001` 端口及同一 SPA 内部通过 `/m/*` 独立路由树承载管理端移动版（例如 `/m/login`、`/m/dashboard`、`/m/scheduled-jobs`），生产 Nginx 现有 `@admin_fallback` 无需改动即可支持 `/m/*` 深链刷新。
2. **完全对齐用户端移动端分流思路**：手机竖屏与横屏自动进入 `/m/*` 移动版，iPad（含 iPad mini）与 PC 保持现有桌面版不动；支持 `?view=desktop|mobile|auto` 强参与手动切换记忆（`localStorage['admin_ui_mode']`），完整保留 `query` 与 `hash`。
3. **独立移动壳层覆盖全站 + 13 个高频页深度重构 + 长尾页通用移动适配**：
   - 构建独立移动壳层 `MobileAdminLayout.vue` 与独立移动登录页 `MobileLoginView.vue`，覆盖全站全部路由；
   - 第一期对 **13 个高频管理业务页**做卡片流/底部抽屉/触控优先的专属移动端视图重构；
   - 其余约 **29 个低频/重型页**（各策略回测与参数配置、数据源、基础信息等）通过统一的 `MobileLegacyAdapter.vue` + `m-legacy.css` 适配层复用原有桌面视图并保证手机端可用，后续可逐页无痛替换为专属移动视图。
4. **默认冰枫堂档案浅色 + 一键切换深色模式**：默认延续管理端档案风浅色视觉（暖米纸 `#f3f1ec` + 藏蓝 `#234e70` + 牛皮金 `#d7b56d`），支持一键切换护眼深色模式并持久化至 `localStorage['admin_mobile_theme']`，且通过属性作用域隔离，100% 不污染桌面端。
5. **零后端改动、共享认证与服务层**：100% 复用现有 `/api/admin/*`、`/api/screening/*` 等后端接口、`Pinia` stores 与 `admin/src/services/*`。

---

## 2. 整体架构与目录规划

### 2.1 技术架构选型
采用**同 SPA 内 `/m/*` 镜像路由树 + `src/mobile/` 按需懒加载模块**方案：
- 保持单一 `admin/index.html` 与单次构建产物 `admin/dist`，与现有 `start_admin.py`、`vitePluginEmitVersionFile`（`version.json` 热升级检测）及生产 `nginx.conf` 的 SPA 回退逻辑完全兼容；
- 所有移动版组件、样式与专属页面收敛于 `admin/src/mobile/`，通过 Vue Router 动态 `import()` 独立分包，不拖慢桌面端首包加载；
- 将菜单分组、页面名称与档案短码元数据从 `AdminLayout.vue` 抽取至共享模块 `admin/src/navigation/adminMenu.ts`，桌面侧栏与移动「全部」目录及全局搜页共用同一份菜单源。

### 2.2 目录结构
```text
admin/
├── index.html                           # 调整：<head> 增加极简同步主题预置脚本防深色闪白
├── vite.config.ts                       # 调整：createFrontendStaticMiddleware 放行管理端 /m/* 路由
└── src/
    ├── navigation/
    │   └── adminMenu.ts                 # 新增：桌面与移动共用的导航分组、标题与档案短码元数据
    ├── utils/
    │   └── viewportRouter.ts            # 新增：分辨率判定、UI模式持久化、/m/* 路径无损互转、悬浮返回胶囊
    ├── router/
    │   └── index.ts                     # 改造：挂载 /m/login 与 /m/* 镜像路由树 + 统一分流/鉴权守卫
    ├── services/
    │   └── api.ts                       # 修复：401 未授权跳转兼容 BASE_URL、/m/login 与 redirect 参数
    └── mobile/                          # 新增：独立管理端移动版根目录
        ├── styles/
        │   ├── m-tokens.css             # 浅色（默认）/深色 CSS 变量与 Element Plus 令牌映射
        │   ├── m-shell.css              # 移动壳层顶栏、底栏、全部功能抽屉、安全区样式
        │   └── m-legacy.css             # 复用长尾页通用移动端样式覆盖（宽表横滑、表单竖排、弹窗全宽）
        ├── composables/
        │   └── useMobileTheme.ts        # 浅/深色主题状态、localStorage 同步与 html 属性作用域管理
        ├── components/
        │   ├── MobileBottomSheet.vue    # 通用底部抽屉（遮罩关闭、滚动锁定、底部操作区）
        │   ├── MobileFilterBar.vue      # 吸顶轻量筛选栏（快捷胶囊 + 筛选抽屉触发器）
        │   ├── MobileStatStrip.vue      # 2x2/横向 KPI 概览条（骨架态、点击联动筛选）
        │   ├── MobileCardList.vue       # 卡片流列表容器（骨架屏、空态、错误重试、精简分页）
        │   ├── MobileSubNavTabs.vue     # 频道内同组高频页横向快速切换条
        │   ├── AllModulesSheet.vue      # 「全部」功能目录抽屉 + 即时搜页 + 系统设置（主题/切桌面/退出）
        │   └── MobileLegacyAdapter.vue  # 低频/重型桌面视图的通用移动适配包裹器
        ├── layouts/
        │   └── MobileAdminLayout.vue    # 独立移动主壳层（一级频道壳层 + 二级详情返回壳层）
        └── views/
            ├── MobileLoginView.vue              # 独立移动登录页
            ├── MobileDashboardView.vue          # 今-01 仪表板
            ├── MobileRecommendBriefView.vue     # 今-02 策略推荐
            ├── MobileScheduledJobsView.vue      # 审-定时任务
            ├── MobileMonitoringView.vue         # 审-02 系统监控
            ├── MobileLogsView.vue               # 审-04 系统日志
            ├── MobileAgentMonitorView.vue       # 审-AI助手监控
            ├── MobileDataCollectView.vue        # 采-06 数据采集
            ├── MobileCollectionWorkflowView.vue # 采-07 采集流程
            ├── MobileSelectionResultsView.vue   # 策-选股 选股管理
            ├── MobileGmsWatchlistView.vue       # 策-GMS 策略版本
            ├── MobileAccessManagementView.vue   # 审-01 用户管理（用户/角色/权限/登录日志）
            ├── MobileWatchlistManagementView.vue# 审-06 自选股管理
            └── MobileReportManagementView.vue   # 审-05 报告管理（日志/推送/发件邮箱）
```

---

## 3. 分辨率分流路由与工程兼容改造

### 3.1 分辨率判定与路径映射（`admin/src/utils/viewportRouter.ts`）
完全对齐用户端 `frontend/js/viewport-router.js` 的判定口径与操作体验：

1. **判定优先级**：
   - **URL 强参（最高优先级）**：解析 `?view=desktop|mobile|auto`。命中时写入 `localStorage['admin_ui_mode']`，并通过路由重定向剥离 `view` 参数（完整保留其余 `query` 与 `hash`）。
   - **用户手动偏好**：
     - `admin_ui_mode === 'desktop'`：锁定桌面路由（如当前位于 `/m/*`，无损去除 `/m` 前缀并保留 `query`/`hash`）。
     - `admin_ui_mode === 'mobile'`：锁定移动路由（如当前位于桌面路由，无损加上 `/m` 前缀并保留 `query`/`hash`）。
   - **自动判定（默认 `'auto'`）**：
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
     | 设备/场景 | 视口尺寸 | 判定结果 |
     |---|---|---|
     | 常见手机竖屏 | 360×800 / 390×844 / 430×932 | 移动版 (`/m/*`) |
     | 常见手机横屏 | 844×390 / 932×430 | 移动版 (`/m/*`) |
     | iPad mini 竖屏 | 744×1133（短边 > 540） | 桌面版 |
     | 标准 iPad 竖/横屏 | 768×1024 / 1024×768 | 桌面版 |
     | PC 浏览器 | >= 1280×720 | 桌面版 |

2. **无损路径互转规则**：
   - `/login` ↔ `/m/login`
   - `/` ↔ `/m`（内部重定向到 `/m/dashboard`）
   - `/<subpath>` ↔ `/m/<subpath>`（覆盖全部静态路径、别名重定向如 `/users` -> `/m/access-management?tab=users`、`/triple-volume-observe` -> `/m/selection-results?tab=triple-volume`，以及带参路由 `/roles/:id/permissions`、`/users/:id/permissions`、`/reports/:id`）。
   - **自动兜底长尾页内部跳转**：当在 `/m/*` 模式下通过 `MobileLegacyAdapter` 渲染桌面原组件时，若其内部调用 `router.push('/reports/12')` 或 `<router-link to="/gms-management">`，`beforeEach` 全局守卫会识别当前处于移动态，自动将目标路由改写为 `/m/reports/12` 或 `/m/gms-management`，无需修改原桌面组件代码。

3. **防死循环与交互细节**：
   - 仅当计算出的归一化目标路径与 `to.path` 不同且需要切换时，才返回重定向目标（`replace: true`）；
   - 在 `App.vue` 中注册 `resize` 监听（300ms 防抖），当焦点位于 `INPUT` / `TEXTAREA` / `SELECT` / `contenteditable` 元素时忽略，防止手机软键盘弹出引发误切换；
   - 当手机小屏用户手动切换为桌面版（`admin_ui_mode === 'desktop'` 且当前仍处于手机视口）时，在桌面端右下角挂载悬浮胶囊按钮「切换手机版」，支持一键回到 `/m/*`；
   - 将 `viewportRouter` 挂入 `router/index.ts` 全局守卫，与 `authStore.initAuth()` 及鉴权守卫协同执行：
     - 未登录访问受保护 `/m/*` → 跳转 `/m/login?redirect=<encodedFullPath>`；
     - 未登录访问受保护桌面路由 → 跳转 `/login?redirect=<encodedFullPath>`；
     - 已登录访问 `/m/login` → 跳转有效的 `/m/*` `redirect` 参数或 `/m/dashboard`（若 `redirect` 为桌面路径且当前处于移动态，自动转为 `/m` 版本）。

### 3.2 工程兼容改造（3 项关键修复）
1. **`admin/vite.config.ts` 中间件放行**：
   现有 `createFrontendStaticMiddleware` 将 `../frontend` 挂载在同端口开发/预览服务器上，而 `../frontend/m/` 恰好存在用户端移动端目录。必须在中间件跳过列表中加入 `pathname === '/m' || pathname.startsWith('/m/')`，避免本地开发或预览访问管理端 `/m/dashboard`、`/m/login` 时被用户端静态文件误拦截或产生路径冲突。
2. **`admin/src/services/api.ts` 401 重定向修复**：
   现有响应拦截器在 401 时硬编码 `window.location.href = '/login'`，在子路径部署（`BASE_URL=/admin/`）与移动路由（`/m/*`）下都会跳错地址。改造为：
   - 基于 `import.meta.env.BASE_URL` 规范化基础前缀；
   - 根据当前 `window.location.pathname` 是否属于 `/m` 路径选择目标登录页 `/login` 或 `/m/login`；
   - 携带 `?redirect=<当前应用内完整路径>` 后使用 `window.location.replace(...)` 跳转。
3. **`admin/index.html` 首屏防闪烁**：
   在 `<head>` 顶部增加轻量内联脚本：仅当当前路径已包含 `/m` 或处于移动态且已记忆 `admin_mobile_theme === 'dark'` 时，在 Vue 挂载前预先在 `<html>` 上设置 `data-m-admin="1"` 与 `data-m-theme="dark"`，消除深色模式首屏闪白。

---

## 4. 双主题视觉体系与独立移动壳层

### 4.1 浅色（默认）/深色双主题令牌与零污染隔离（`m-tokens.css`）
- **作用域隔离**：`useMobileTheme.ts` 监听路由变化：仅当 `route.path === '/m' || route.path.startsWith('/m/')` 时，在 `document.documentElement` 写入 `data-m-admin="1"` 与 `data-m-theme="light|dark"`；离开 `/m/*` 回到桌面端时立即移除这两个属性，保证桌面端样式与 Element Plus 默认主题 100% 不受任何影响。
- **Teleport 浮层同步**：因为 `data-m-admin` 与 `data-m-theme` 挂载在 `<html>` 根元素上，Element Plus 挂载在 `<body>` 下的 `el-dialog`、`el-select-dropdown`、`el-date-picker`、`el-message-box` 均能自动响应浅/深色切换。
- **主题色板定义**：
  | 语义令牌 | 浅色默认（冰枫堂档案风） | 深色模式（运维护眼风） |
  |---|---|---|
  | `--m-bg` 画布背景 | `#f3f1ec` | `#0f141c` |
  | `--m-surface` 卡片表面 | `#ffffff` | `#171e29` |
  | `--m-surface-2` 次级/表头表面 | `#f7f4ee` | `#1f2836` |
  | `--m-topbar-bg` 顶栏背景 | `#234e70` | `#131922` |
  | `--m-brand` 主品牌色 | `#234e70` | `#5b9bd5` |
  | `--m-accent` 强调色（牛皮金） | `#d7b56d` | `#e0be76` |
  | `--m-ink` 主文本 | `#1a2332` | `#edf2f7` |
  | `--m-muted` 次级文本 | `#4b5866` | `#9aa6b5` |
  | `--m-border` 边框分割线 | `#d8d2c7` | `rgba(255, 255, 255, 0.12)` |
  | `--m-rise` 涨 / 告警红 | `#c23b3b` | `#f2555a` |
  | `--m-fall` 跌 / 成功绿 | `#2f9e6b` | `#2ec486` |
- **触控与排版基准**：所有按钮、Tab、胶囊、列表行操作最小热区 `44×44px`；表单 `input/select/textarea` 在移动端字号不低于 `16px`（防止 iOS 自动缩放）；关键数值、时间、代码启用 `font-variant-numeric: tabular-nums`；固定顶/底栏叠加 `env(safe-area-inset-top)` 与 `env(safe-area-inset-bottom)`。

### 4.2 独立移动主壳层（`MobileAdminLayout.vue`）
移动壳层区分**一级频道页**与**二级详情页**两种顶底栏形态：

1. **一级频道页壳层**（覆盖除二级详情页外的全部 `/m/*` 路由）：
   - **顶部导航栏（48px + 安全区）**：
     - 左侧：档案短码徽章（如 `今-01`、`策-选股`）；
     - 中间：当前页面主标题（单行省略）；
     - 右侧：2 个快捷icon按钮——**浅/深色切换**按钮 + **功能搜页**按钮（点击直接打开 `AllModulesSheet` 并自动聚焦搜索框）。
   - **底部 5-Tab 导航栏（56px + 安全区）**：
     | Tab | 图标/标签 | 默认落点路径 | 高亮命中路由归属 |
     |---|---|---|---|
     | 1 | `今日` | `/m/dashboard` | `/m/dashboard`、`/m/recommend-brief` |
     | 2 | `运维` | `/m/scheduled-jobs` | `/m/scheduled-jobs`、`/m/monitoring`、`/m/logs`、`/m/agent-monitor` |
     | 3 | `采集` | `/m/datacollect` | `/m/datacollect`、`/m/collection-workflows` |
     | 4 | `策略` | `/m/selection-results` | `/m/selection-results`、`/m/gms-watchlist` |
     | 5 | `全部` | 打开 `AllModulesSheet` | 其余页面（或高亮当前打开状态） |
   - **频道内快捷条（`MobileSubNavTabs`）**：在 `今日`（仪表板 / 策略推荐）、`运维`（定时任务 / 系统监控 / 系统日志 / AI 监控）、`采集`（数据采集 / 采集流程）、`策略`（选股管理 / GMS 策略版本）、`审计高频`（用户管理 / 自选股管理 / 报告管理）顶部提供单行横向可滑动胶囊，支持在同组高频页面间一键切换。
2. **二级详情页壳层**（`/m/roles/:id/permissions`、`/m/users/:id/permissions`、`/m/reports/:id`）：
   - **顶部返回栏（48px + 安全区）**：左侧返回按钮（优先 `router.back()`，无站内历史则回所属频道页如 `/m/access-management` 或 `/m/report-management`），中间详情标题，右侧保留浅/深色切换；
   - 隐藏底部 5-Tab 栏，释放底部空间。
3. **「全部」全功能抽屉（`AllModulesSheet.vue`）**：
   - 顶部即时关键词搜页框，支持按中文名称、路由关键字或档案短码（如 `GMS`、`URT`、`SMC`、`CSB`、`BVF`）实时过滤全站 43 个入口；
   - 按管理端 4 大分组（`今日`、`策略`、`采集`、`审计`）平铺全部菜单项，标注当前所在页，点击即跳转并关闭抽屉；
   - 底部系统操作区：展示当前登录管理员用户名、**浅/深色切换开关**、**切换桌面版**（调用 `viewportRouter.switchToDesktop()` 保留当前路由并记住偏好）、**退出登录**（二次确认后调用 `authStore.logout()` 并回 `/m/login`）。

### 4.3 独立移动登录页（`MobileLoginView.vue`）
- 延续冰枫堂档案风居中单列卡片（并支持右上角切换浅/深色主题与「切换桌面版」）；
- 输入框高度 `>= 48px`、`font-size: 16px`，支持 `autocomplete` 与错误即时提示；
- 登录成功后优先回跳 URL query 中的有效 `redirect`（并确保在 `/m/` 路径空间内），无 `redirect` 则进入 `/m/dashboard`。

### 4.4 移动端通用组件（`admin/src/mobile/components/`）
1. **`MobileBottomSheet.vue`**：支持半屏/高屏（`max-height: 88dvh`）、点击遮罩关闭、ESC 关闭、`body` 背景滚动锁定与安全区底部按钮槽，用于承载筛选表单、详情查看、编辑/新建与任务日志。
2. **`MobileFilterBar.vue`**：吸顶轻量条，左侧为横向快筛胶囊，右侧为「筛选」按钮（带已选条件数量角标），点击打开 `MobileBottomSheet`。
3. **`MobileStatStrip.vue`**：支持 2×2 网格或横向紧凑 KPI 卡，提供加载骨架屏、语义色与点击卡片联动过滤能力。
4. **`MobileCardList.vue`**：封装列表加载骨架、空状态提示、失败局部重试按钮与移动端精简翻页器（上一页 / 页码 / 下一页 / 总数）。
5. **`MobileSubNavTabs.vue`**：同频道横向子页面胶囊条，激活项自动平滑滚动进视口。
6. **`AllModulesSheet.vue`**：移动壳层专属的「全部」全功能抽屉与即时搜页组件（按 `adminMenu.ts` 4 大分组展示全站入口，底部集成主题切换、切桌面版与退出登录）。
7. **`MobileLegacyAdapter.vue` + `m-legacy.css`**：
   - 用于挂载全部约 29 个暂未独立重构的长尾桌面路由组件；
   - 顶部提供可关闭的轻提示条：「当前为兼容适配视图 · 如需复杂表格/参数对比可切换桌面版」（一键保留路径切桌面版）；
   - `m-legacy.css` 统一处理：`.el-table` 容器横向平滑滚动且防止表头文字竖排折断、筛选工具栏/表单 `flex-wrap` 与单列化、`.el-dialog` 宽度约束为 `min(94vw, 560px)` 且内容区可独立滚动、`.el-pagination` 窄屏精简化。

---

## 5. 全站路由覆盖与 13 个高频专属页面设计

### 5.1 全站路由清单与承接方式
`admin/src/router/index.ts` 中 `/m` 子树完整镜像全部桌面路由（含别名重定向与动态参数路由）：

| 分组 | 专属移动重构页（第一期 13 页 + 登录） | 通用移动适配页（`MobileLegacyAdapter`，第一期 29 页） |
|---|---|---|
| 认证 | `/m/login`（`MobileLoginView`） | — |
| 今日 | `/m/dashboard`、`/m/recommend-brief` | — |
| 策略 | `/m/selection-results`、`/m/gms-watchlist` | `/m/gms-management`、`/m/indicators`、`/m/pvfrs-strategy`、`/m/pvfrs-management`、`/m/sbbr-management`、`/m/dblb-management`、`/m/cupb-management`、`/m/turnaround-veto`、`/m/kgt-management`、`/m/bvf-management`、`/m/lds-management`、`/m/rpe-management`、`/m/urt-management`、`/m/csb-management`、`/m/smc-strategy-management`、`/m/smc-events`、`/m/smc-monthly-observe`、`/m/smc-liquidity`、`/m/smc-events-thirdparty`、`/m/smc-liquidity-thirdparty` |
| 采集 | `/m/datacollect`、`/m/collection-workflows` | `/m/quotes`、`/m/stock-basic`、`/m/board-constituents`、`/m/datasource`、`/m/env-sync` |
| 审计与运维 | `/m/scheduled-jobs`、`/m/monitoring`、`/m/logs`、`/m/agent-monitor`、`/m/access-management`、`/m/watchlist-management`、`/m/report-management` | `/m/models`、`/m/roles/:id/permissions`、`/m/users/:id/permissions`、`/m/reports/:id`（后三者为二级详情返回壳层） |

> 别名重定向同样镜像：`/m/users`、`/m/roles`、`/m/permissions`、`/m/login-logs` 重定向至 `/m/access-management?tab=...`；`/m/triple-volume-observe` 重定向至 `/m/selection-results?tab=triple-volume`；`/m/email-sender-config`、`/m/push-config`、`/m/email-logs` 重定向至 `/m/report-management?tab=...`；`/m/content`、`/m/announcements` 重定向至 `/m/dashboard`。

### 5.2 13 个高频专属页面交互与布局规范
所有专属页面**100% 复用现有 `admin/src/services/*` 与 `Pinia` store**，不更改后端 API 契约；核心指标与高频动作前置至卡片首屏，复杂筛选项、详情 JSON 与编辑表单收纳进 `MobileBottomSheet`：

1. **`MobileDashboardView` (`/m/dashboard`)**：
   - 顶部大类胶囊切换（`资金流向` / `每日复盘` / `周月复盘` / `龙虎榜`，`v-if` 懒激活防首次卡顿）；
   - `资金流向`：增加行业/概念板块分段切换（单列展示取代桌面双列并排）、周期胶囊（日/周/月）与视图切换（排行/趋势/结构/列表），ECharts 图表绑定 `ResizeObserver`，点击板块行或柱条在底部抽屉弹出成分股或外链跳转用户站详情；
   - `复盘`与`龙虎榜`：复用原有接口与子面板数据能力，通过移动端容器单列卡片化呈现。
2. **`MobileRecommendBriefView` (`/m/recommend-brief`)**：
   - 顶部日期选择胶囊 + 快捷操作条（`刷新` / `重跑生成` / `导出 Excel` / `导出 PDF`）；
   - 重跑表单（日期、策略范围等）置于 `MobileBottomSheet`；
   - 推荐股票卡片流展示代码名称、推荐策略标签、价格与涨跌，顶部或独立卡片区提供触达 KPI 计算与展示。
3. **`MobileScheduledJobsView` (`/m/scheduled-jobs`)**：
   - 顶部 `MobileStatStrip`（运行中 / 已启用 / 在线节点 / 冲突，点击卡片直接筛选对应列表）；
   - `任务列表` / `执行历史` / `处理器目录` 三段切换；
   - 任务卡片显示名称、调度表达式、状态徽章、节点/绑定信息及当前运行态；卡片操作区提供**启停开关、立即执行、强制终止（运行中时高亮显示，带危险确认）、日志抽屉、编辑/新建抽屉、历史跳转**；
   - 执行日志抽屉支持展示 stdout/stderr 文本、手动刷新与停止按钮；新建/编辑表单（含处理器、脚本白名单选择与测试告警）在底部抽屉单列填写。
4. **`MobileMonitoringView` (`/m/monitoring`)**：
   - 顶部监控开关（自动刷新启停）与手动刷新按钮；
   - 2×2 核心系统指标卡 + 服务健康状态卡片网格（API 服务、数据库等）；
   - 指标趋势采用单列全宽自适应 ECharts（横屏或容器变化自动 resize）；
   - 活跃告警卡片流直接提供**确认**与**解决**操作按钮（带二次确认）。
5. **`MobileLogsView` (`/m/logs`)**：
   - 复用 `useLogsStore`；顶部 4 类日志胶囊（`历史采集` / `实时行情` / `操作日志` / `应用日志`）；
   - 摘要统计条 + `MobileFilterBar`（级别、日期范围、关键词收进筛选抽屉）；
   - 日志卡片流首屏展示时间、级别徽章、摘要信息，点击卡片在抽屉中展开完整堆栈/上下文并支持一键复制。
6. **`MobileAgentMonitorView` (`/m/agent-monitor`)**：
   - 顶部时间窗口胶囊（1 天 / 7 天 / 30 天）与刷新按钮；
   - 2×2 KPI 卡（总调用数、成功率、平均耗时、异常数）；
   - 调用记录卡片流展示用户、意图/模型、耗时与状态，点击卡片在抽屉中查看完整请求参数、响应摘要与错误信息。
7. **`MobileDataCollectView` (`/m/datacollect`)**：
   - 针对原 2817 行桌面超长表单进行模块化重构：顶部市场频道胶囊（`A股历史` / `A股实时` / `港股历史` / `港股实时` / `ETF基金` / `采集日历`）+ 对应数据源子胶囊（如 AkShare / TuShare / 实时行情表 / 文件）；
   - 单列分组表单卡片，指标多选采用紧凑标签网格；
   - 底部固定操作栏执行采集，**100% 保留 `confirmForceOverwrite` 强制覆盖危险确认**；任务进度/历史记录以可折叠底部抽屉或状态卡呈现。
8. **`MobileCollectionWorkflowView` (`/m/collection-workflows`)**：
   - `流程列表` 与 `运行监控` 双 Tab（流程复杂 DAG 编排提示「复杂编排建议切桌面版」，并保留基础查看能力）；
   - 流程卡片支持**启停切换、立即运行、复制、删除**；
   - `运行监控` 卡片流点击后打开节点时间线抽屉，按顺序列出每个节点的执行状态、耗时与报错，支持手机上一键**取消运行、重跑失败节点、重启指定节点**。
9. **`MobileSelectionResultsView` (`/m/selection-results`)**：
   - 顶部双模式胶囊（`策略选股` / `3倍量观察股`，同步 `query.tab`）；
   - 策略切换横向胶囊 + 筛选条件抽屉（复用 `screeningPublicApi` 与现有参数结构）；
   - 结果卡片流展示股票名称/代码、现价涨跌幅、命中信号/综合评分，点击卡片打开因子明细抽屉或外链打开用户站个股/策略追溯页（通过 `publicStockLinks.ts` 自动适配移动/桌面域名）。
10. **`MobileGmsWatchlistView` (`/m/gms-watchlist`)**：
    - 顶部 GMS 版本/策略切换胶囊 + 观察池统计 KPI；
    - 标的卡片流展示代码名称、入池日期、最新信号分与状态，筛选/排序与详情说明收纳进抽屉。
11. **`MobileAccessManagementView` (`/m/access-management`)**：
    - 4-Tab 胶囊（`用户管理` / `角色管理` / `权限资源` / `登录日志`，与 `query.tab` 双向同步）；
    - 用户卡片支持启停、重置/编辑抽屉及跳转 `/m/users/:id/permissions`；
    - 角色卡片支持编辑抽屉及跳转 `/m/roles/:id/permissions`；
    - 权限资源与登录日志以单列信息卡展示关键字段，明细收进抽屉。
12. **`MobileWatchlistManagementView` (`/m/watchlist-management`)**：
    - `按股票汇总` 与 `用户自选明细` 双 Tab + 筛选抽屉（用户筛选、股票代码关键词）；
    - 顶部显著但防误触的「按代码强制删除」入口，弹出底部确认抽屉（100% 保留强制删除二次确认）；
    - 股票汇总卡支持「查看持有人明细」联动切到明细 Tab 过滤或展开抽屉，支持单条删除与单股强制删除。
13. **`MobileReportManagementView` (`/m/report-management`)**：
    - 3-Tab 胶囊（`发送日志` / `推送配置` / `发件邮箱`，兼容 `query.tab`，未指定 `query.tab` 时默认选中 `发送日志`）；
    - 发送日志卡片展示收件人、主题、状态与发送时间，点击抽屉查看失败堆栈或报告详情；
    - 推送配置与发件邮箱配置以单列开关卡 + 编辑抽屉形式呈现。

---

## 6. 异常处理、安全护栏与性能控制

1. **危险操作防触屏误点**：
   - `定时任务`（强制终止运行、删除任务）、`采集流程`（取消运行、重跑节点、删除流程）、`数据采集`（`confirmForceOverwrite` 强制覆盖）、`自选股管理`（按代码强制删除）、`用户/角色`（删除、禁用）、`退出登录`均保留显式二次确认弹窗/底部确认面板。
2. **模块级异常隔离**：
   - 每个卡片区、KPI 条与图表容器独立 `try/catch` 捕获异步请求错误，在局部展示可读错误提示与「重试」按钮，不中断页面其余区块与底部导航切换。
3. **图表与内存生命周期**：
   - 所有移动视图中的 ECharts 实例通过 `ResizeObserver` 响应竖横屏切换，并在 `onBeforeUnmount` 中严格执行 `chart.dispose()`；
   - 分页与长列表控制在移动端合理页大小（默认 20 条/页或分批加载），避免低端手机渲染卡顿。
4. **用户站外链一致性**：
   - `publicStockLinks.ts` 输出的用户站页面（如 `/stock.html?code=...`、`/stock_gms_trace.html`）在手机浏览器打开时会自动由用户站自身的 `viewport-router.js` 分流至用户站 `/m/*` 页面，形成管理端手机版 ↔ 用户端手机版的无缝闭环。

---

## 7. 测试与验收计划

### 7.1 单元测试（Vitest）
1. **`viewportRouter.ts` 测试**：
   - 6 组标准设备视口判定矩阵（`360×800`、`390×844`、`844×390`、`744×1133`、`1024×768`、`1440×900`）；
   - `?view=desktop|mobile|auto` 强参优先级、参数清理与 `query`/`hash` 保留；
   - 桌面路径 ↔ `/m/*` 路径互转（含动态参数 `/reports/:id`、`/users/:id/permissions` 与重复 `/m` 防死循环保护）。
2. **`useMobileTheme.ts` 测试**：
   - 默认浅色主题、切换深色持久化；
   - 进入 `/m/*` 挂载 `data-m-admin="1"` 与 `data-m-theme`，离开 `/m/*` 回桌面端时彻底移除属性。
3. **`api.ts` 401 跳转路径辅助函数测试**：
   - 验证桌面/移动路径、`BASE_URL=/` 与 `BASE_URL=/admin/` 下的登录跳转地址与 `redirect` 拼装正确性。

### 7.2 构建与类型检查
- 在 `admin/` 下执行 `npm run type-check`（`vue-tsc --noEmit`）与 `npm run build`（`vite build`），全部零报错；
- 检查构建产物分包情况，确认 `src/mobile/*` 未被错误打包进桌面主入口 chunk。

### 7.3 端到端多视口验收（Playwright）
在 `test/` 下补充管理端移动端回归测试（连接同端口开发/预览服务 `8001`）：
1. **分流矩阵验收**：验证 `390×844`、`360×800`、`844×390` 自动跳 `/m/*`；`744×1133`（iPad mini）、`1024×768`、`1440×900` 保持桌面版；验证手动切桌面版悬浮返回胶囊与「全部」抽屉切回移动版。
2. **全量页面巡检**：覆盖移动登录页、13 个高频专属重构页以及抽样 5+ 个 `MobileLegacyAdapter` 长尾页，校验无未捕获 `pageerror`、无横向溢出（`document.documentElement.scrollWidth <= window.innerWidth`）、底部 5-Tab 与「全部」搜页正常、浅/深色切换视觉令牌生效。
3. **桌面零回归验收**：在 PC（`1440×900`）与 iPad（`768×1024`）视口访问核心桌面页面，验证无 `data-m-admin` 样式污染且原布局、侧栏收起/展开与功能正常。

---

## 8. 分波次交付顺序

- **Wave 1（底座、分流与全站通达）**：`adminMenu.ts`、`viewportRouter.ts`、`vite.config.ts` 放行、`api.ts` 401 修复、`index.html` 防闪白、路由 `/m/*` 镜像树、双主题令牌、`MobileAdminLayout.vue`、`MobileLoginView.vue`、7 个移动组件（含 `AllModulesSheet.vue` 与 `MobileLegacyAdapter.vue`）（Wave 1 完成即实现管理端全部路由在手机同端口可用）。
- **Wave 2（核心今日与运维监控 4 页）**：`MobileDashboardView`、`MobileRecommendBriefView`、`MobileScheduledJobsView`、`MobileMonitoringView`。
- **Wave 3（采集与日志检索 4 页）**：`MobileDataCollectView`、`MobileCollectionWorkflowView`、`MobileLogsView`、`MobileAgentMonitorView`。
- **Wave 4（策略看板、审计管理 5 页与全量测试回归）**：`MobileSelectionResultsView`、`MobileGmsWatchlistView`、`MobileAccessManagementView`、`MobileWatchlistManagementView`、`MobileReportManagementView`，以及 Vitest + Playwright 全量测试验收。
