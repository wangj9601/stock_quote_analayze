# 股票分析系统手机小屏独立前端实施计划（Implementation Plan）

- **日期**：2026-12-16
- **对应设计文档**：`docs/superpowers/specs/2026-12-16-mobile-frontend-design.md`
- **适用范围**：`frontend/` 原生多页静态前端（同域零构建，新增 `frontend/m/`，对桌面/iPad 仅做最小化分流接入）
- **后端影响**：零后端改动，100% 复用现有 `/api/*` 与登录态

---

## 1. 目标与全局约束

### 1.1 实施目标
在不新增域名、不引入构建链、不破坏 PC/iPad 现有体验的前提下，于 `frontend/m/` 构建面向手机竖屏/横屏的独立暗色券商风格前端，完整覆盖全站 **28 个正式业务页面**，并通过 Playwright 完成多视口自动分流与全站巡检验收。

### 1.2 全局约束（不可违反）
1. **同域零构建**：全部使用原生 HTML / CSS / ES6+ JS，复用 `frontend/js/config.js`、`permission-registry.js`、`permission.js`、`echarts.min.js`，不新增打包构建步骤或新域名。
2. **设备边界严格**：仅手机竖屏与手机横屏进入 `/m/`；iPad mini 竖屏（744×1133）、标准 iPad 竖/横屏及 PC 保持桌面版不动。
3. **桌面零回归**：除在 28 个桌面正式业务页 `<head>` 顶部引入一行同步分流脚本 `js/viewport-router.js`（以及在桌面导航/用户菜单增加可选「切回手机版」入口）外，不修改桌面端业务逻辑与样式。
4. **排除非正式页**：`animation-test.html`、`test_news.html`、`_auction_preview.html`、`index_new.html`、`clear_cache_instructions.html` 共 5 个测试/预览页不纳入白名单、不做自动跳转。
5. **代码现状兼容要点（核查代码后明确）**：
   - **权限引擎兼容**：`frontend/js/permission.js` 依赖全局 `smartFetch`，且无权限时跳转相对路径 `'index.html?denied=1'`（在 `/m/` 下天然跳至 `/m/index.html?denied=1`）。因此 `m/js/m-api.js` 需在 `window` 上桥接暴露 `smartFetch` / `authFetch`（401 时跳 `/m/login.html?redirect=...`），且移动端 Tab 按钮保留 `data-perm` 与 `data-tab` 属性。
   - **桌面跳转页衔接**：桌面端 `recommend.html`（跳 `analysis.html?channel=trade&tab=recommend`）、`trade.html`（跳 `analysis.html?tab=trade-observe&channel=trade`）、`triple_volume_observe.html`（跳 `screening.html#vsb-observe-daily`）本身是轻量跳转页。移动端 `m/trade.html` 建成独立交易工作台（含持仓/计划/观察/记录与策略推荐入口），`m/recommend.html` 与 `m/triple_volume_observe.html` 保持同域无损跳转到对应移动端频道/锚点，同时兼容深度链接参数。
   - **重页拆解**：桌面端 `analysis.html`（192KB）与 `screening.js`（394KB，含 `partials/screening/` 下 18 个策略模板）不可整包照搬，移动端必须按模块/策略**懒加载**，列表超过 50 条启用触底分批渲染。

---

## 2. 分波次实施总览

| 波次 | 主题 | 核心交付物 | 验收里程碑 |
|---|---|---|---|
| **Wave 1** | 底座、分流与视觉壳层 | `viewport-router.js` + 桌面 28 页接入 + 3 个 CSS + 4 个基础组件 + `m-api.js` | 分流矩阵自动化测试全绿；空壳页在 390×844 / 844×390 无溢出 |
| **Wave 2** | 高频核心看盘 6 页 | `m/login`、`m/index`、`m/watchlist`、`m/markets`、`m/stock`、`m/profile` | 登录→首页→自选→个股K线→视图切换核心闭环跑通 |
| **Wave 3** | 核心投研工作台 5 页 | `m/screening`、`m/analysis`（懒加载）、`m/trade`、`m/recommend`、`m/news` | 选股抽屉筛选、分析按需加载、交易计划抽屉、权限隐藏生效 |
| **Wave 4** | 详情/追溯/工具 17 页 + 全量验收 | 5 个详情历史页 + `m-trace-shell.js` 驱动的 10 个追溯评分页 + 2 个工具页 + Playwright 套件 | 28 页手机端巡检 + 桌面/iPad 零回归全绿 |

---

## 3. 详细任务拆解

### Wave 1：底座、分流路由与公共视觉壳层

#### Task 1.1：实现首屏同步分流路由 `frontend/js/viewport-router.js`
- **新建文件**：`frontend/js/viewport-router.js`
- **实现要点**：
  1. 同步 IIFE，体积控制在 ~1.5–2KB，无任何外部依赖，供 `<head>` 最顶部加载。
  2. 实现三级判定优先级：
     - URL 参数 `?view=desktop|mobile|auto` → 写入 `localStorage['bf_ui_mode']`，用 `history.replaceState` 清理 `view` 参数。
     - `localStorage['bf_ui_mode']` 强锁 `'desktop'` 或 `'mobile'`。
     - 自动判定公式：
       ```js
       const vw = window.innerWidth, vh = window.innerHeight;
       const screenShort = Math.min(window.screen.width || vw, window.screen.height || vh);
       const viewportShort = Math.min(vw, vh);
       const isPhoneLandscape = viewportShort <= 540 && Math.max(vw, vh) <= 960 && screenShort <= 540;
       const isPhonePortrait = vw < 768 && (screenShort <= 540 || vw <= 540);
       const shouldUseMobile = isPhonePortrait || isPhoneLandscape;
       ```
  3. 内置 28 个正式业务页白名单，`/` 与 `/index.html` 归一化映射到 `/m/index.html`；完整保留 `location.search` 与 `location.hash`。
  4. 防死循环与历史栈保护：仅在 `targetPathname !== currentPathname` 时调用 `window.location.replace(targetUrl)`；监听 `resize`（300ms 防抖）时，若 `document.activeElement` 为 `INPUT`/`TEXTAREA`/`SELECT` 则忽略（防软键盘误触）。
  5. 暴露全局对象 `window.BFViewportRouter = { getMode, setMode, switchToDesktop, switchToMobile, isMobilePath }`。
- **验收标准**：通过单元测试/Playwright 验证 6 种视口（390×844、360×800、844×390、744×1133、1024×768、1440×900）及 `?view=` 参数切换无死循环。

#### Task 1.2：桌面端 28 个正式业务页最小化分流接入
- **修改文件**：28 个桌面正式 `.html` 页面 + `frontend/js/common.js`（可选：桌面导航/页脚「切换手机版」按钮钩子）。
- **实现要点**：
  1. 在 28 个正式页面 `<head>` 中 `<meta charset>` / `<meta viewport>` 之后、所有 CSS/JS 之前插入 `<script src="js/viewport-router.js?v=1"></script>`。
  2. **灰度安全阀**：在 Wave 1–3 未全部交付前，可在 `viewport-router.js` 中支持 `READY_PAGES` 集合（只对已完成的移动端页面启用自动跳转，未完成页保留在桌面端），待 Wave 4 完成后开放全部 28 页，避免开发期间线上或本地访问未完成页面出现 404。
  3. 明确不修改 5 个排除页（`animation-test.html`、`test_news.html`、`_auction_preview.html`、`index_new.html`、`clear_cache_instructions.html`）。
- **验收标准**：脚本批量核查 28 个正式页均已引入且 5 个排除页未引入；PC 与 iPad 访问零闪烁、零跳转。

#### Task 1.3：暗色券商设计令牌与移动端基础样式体系
- **新建文件**：
  - `frontend/m/css/m-tokens.css`：暗色色板（`#0b0e14` / `#131822` / `#1b2230`、红涨 `#f23645`、绿跌 `#089981`、金 `#e5b342`、蓝 `#3b82f6`）、字号阶梯、安全区变量（`env(safe-area-inset-*)`）、`tabular-nums` 数字类、44×44px 触控热区规范。
  - `frontend/m/css/m-shell.css`：一级顶栏（48px）、二级返回顶栏（48px）、底部 5-Tab 栏（56px + 安全区）、「更多」九宫格抽屉、全屏搜股浮层、SMC 轻提示条、策略叠层横向胶囊条、卡片、骨架屏、Toast、底部抽屉样式。
  - `frontend/m/css/m-pages.css`：业务页通用排版工具类（2×2 指数网格、三列行情列表、吸顶表头、分段控件、表单抽屉等）。
- **验收标准**：在 360px 极窄屏下所有基础组件无横向滚动条、文字无截断重叠。

#### Task 1.4：统一请求层与通用基础组件
- **新建文件**：
  - `frontend/m/js/m-api.js`：
    - 复用 `Config.getApiUrl()`，读取 `localStorage['access_token']` 附加 `Authorization: Bearer ...`。
    - 支持网络抖动指数退避重试（GET 请求最多 2 次）、超时中止（`AbortController`，支持慢接口手动取消）。
    - 遇到 `401` 清理本地登录态并跳转 `/m/login.html?redirect=<当前路径含参数>`。
    - 桥接导出 `window.authFetch` 与 `window.smartFetch`，确保 `../js/permission.js` 无缝工作。
  - `frontend/m/components/m-drawer.js`：半屏/全屏底部抽屉，支持标题栏、遮罩关闭、下拉手势关闭、背景滚动锁（`overflow: hidden` + 滚动位置恢复）。
  - `frontend/m/components/m-ui.js`：骨架屏模板、顶部 Toast、空态/错误重试占位卡片、触底 `IntersectionObserver` 分批加载控制器（每批 30–50 条）。
  - `frontend/m/components/m-chart.js`：基于 `../js/echarts.min.js` 封装移动端图表（暗色主题、触摸十字线、顶部吸顶数值条防手指遮挡、周期/复权切换钩子、横屏全屏看图、页面卸载自动 `dispose()`）。
  - `frontend/m/components/m-shell.js`：
    - 一级壳层：48px 顶栏（频道标题 + 胶囊搜股触发器 + 登录头像）+ 56px 底部 5-Tab（首页/自选/行情/选股/更多）+ 「更多」九宫格（分析、交易、我的、五日涨跌计算器、三倍量观察、资讯、切换桌面版）。
    - 二级壳层：48px 返回顶栏（`history.back()` 兜底 `/m/index.html` + 双行标题 + 快捷操作），不挂底部 5-Tab。
    - 全局搜股浮层（复用 `/api/stock/search` 或现有搜索接口 + 本地搜索历史）与按需挂载的 SMC 轻提示条。
    - 初始化时调用 `PermissionEngine.loadFromCache()` 先渲染，再异步 `PermissionEngine.init()` 刷新权限。
- **验收标准**：搭建最小验证页测试抽屉手势、搜股浮层、401 跳转、权限隐藏、图表渲染与销毁无内存泄漏。

---

### Wave 2：高频核心看盘与账号（6 页）

#### Task 2.1：`m/login.html` + `m/js/login.js`
- **功能要点**：居中暗色登录卡，软键盘弹出防遮挡；调用现有登录 API，写入与桌面端一致的 `access_token` / `userInfo`；支持 `?redirect=` 回跳（自动校验同源防开放重定向）；登录成功后拉取权限缓存。
- **验收标准**：手机端登录成功跳回原页，切桌面版登录态无缝共享。

#### Task 2.2：`m/index.html` + `m/js/index.js`
- **功能要点**：
  - 顶部 A股/港股胶囊切换。
  - 2×2 核心指数卡（上证/深证/创业板/科创50 或 恒指/恒科等）+ 「其他指数」抽屉入口。
  - 4 列快捷功能宫格（受权限过滤）。
  - 市场概览卡片流（涨跌家数分布、成交额、领涨板块摘要），单卡异常独立降级重试。
- **验收标准**：A/H 切换数据正常，点击指数直达 `m/index_detail.html`。

#### Task 2.3：`m/watchlist.html` + `m/js/watchlist.js`
- **功能要点**：
  - 顶部分组横向滚动胶囊 + 吸顶排序条（现价/涨跌幅/成交额/自定义）。
  - 券商经典三列列表：左（名称 + 代码 + 策略标签）、中（现价 + 量比/换手）、右（红绿涨跌幅色块，点击色块全局切换「涨跌幅 % / 涨跌额」）。
  - 单行长按或「…」弹出底部操作抽屉（移组、删自选、看历史行情、直达策略追溯）。
  - 写操作同步失效缓存，支持触底分批加载。
- **验收标准**：分组切换、排序、色块切换、增删移组全链路可用。

#### Task 2.4：`m/markets.html` + `m/js/markets.js`
- **功能要点**：
  - 顶部 A股 / 港股 / 板块 / 排行分段 Tab。
  - 精简指数条 + 领涨板块 2×3 热力卡片（点击进 `m/board_detail.html`）。
  - 涨幅榜 / 跌幅榜 / 换手榜 / 成交额榜精简排行列表，触底分页加载。
- **验收标准**：四类 Tab 切换流畅，无桌面端 `markets.js`（183KB）的宽表溢出问题。

#### Task 2.5：`m/stock.html` + `m/js/stock.js`
- **功能要点**（手机端最核心页面，按 4 段式纵向流组织）：
  1. **报价头**：大号现价 + 涨跌额/涨跌幅 + 2×3 紧凑盘口（今开/最高/最低/成交量/成交额/换手率）；「更多盘口」弹出 `m-drawer` 展示量比/市盈/总市值/流通市值等全量字段。
  2. **图表区**：分时 / 日K / 周K / 月K + 复权切换（前复权/不复权）+ `m-chart.js`（顶部吸顶十字线读数）+ 副图指标切换（VOL/MACD/KDJ/RSI 等）+ 横屏全屏看图按钮。
  3. **深度分段 Tab**：策略诊断（多策略信号摘要与评分） / 资金筹码 / 财务 / 交易计划，按 Tab 懒加载对应接口。
  4. **底部固定操作栏**：加/删自选、历史行情（`m/stock_history.html`）、策略追溯抽屉（聚合 10 个策略追溯入口，一键直达）、记交易计划（弹窗/抽屉）。
  - 同时兼容 A 股与港股（按 `code` / `market` 参数复用现有 A 股与港股接口）。
- **验收标准**：A 股与港股均可正常看盘、十字线读数无手指遮挡、横屏全屏看图正常、底部 4 个快捷操作闭环可用。

#### Task 2.6：`m/profile.html` + `m/js/profile.js`
- **功能要点**：
  - 用户信息与角色权限卡。
  - 修改密码抽屉表单。
  - **视图模式切换器**：分段控件「自动识别 / 始终手机版 / 始终桌面版」，调用 `window.BFViewportRouter.setMode(...)`（选「始终桌面版」立即切回桌面 `/profile.html`）。
  - 退出登录（清空 token 与权限缓存并跳 `/m/login.html`）。
- **验收标准**：视图模式切换持久化生效，退出登录后访问受保护页正确跳 `/m/login.html`。

---

### Wave 3：投研核心工作台（5 页）

#### Task 3.1：`m/screening.html` + `m/js/screening.js` + `m/js/screening/*.js`
- **功能要点**：
  - 顶部策略横向滚动 Tab（按 `data-perm="channel.screening.tab.*"` 权限过滤，覆盖 URT、SBBR、RPE、CSB、SMC、CANSLIM、SEPA、CUPB、GMS、VSB 等核心策略）。
  - 吸顶「筛选条件 / 排序」双按钮条：所有复杂参数表单全部收纳至 `m-drawer`，抽屉底部固定「重置 / 应用筛选」。
  - 策略适配器按需懒加载（`m/js/screening/<strategy>.js`），避免一次性加载桌面端 394KB `screening.js`。
  - 耗时选股（如 URT 全市场）展示带进度提示与「取消 / 重试」按钮的加载态。
  - 结果卡片流（首屏展示名称代码、现价涨跌幅、综合分、信号标签；点开抽屉查看全量因子明细，或直达 `m/stock.html` / 对应 `m/stock_*_trace.html`）。
  - 兼容 `#vsb-observe-daily` 等 hash 深链直达对应策略视图。
- **验收标准**：至少验证 5 个高频策略（URT/CSB/SMC/GMS/VSB）的筛选、取消、分页、进个股与进追溯全链路。

#### Task 3.2：`m/analysis.html` + `m/js/analysis.js` + `m/js/analysis/*.js`
- **功能要点**：
  - 重构为**轻量级模块路由壳**，彻底告别桌面端 192KB 单文件大杂烩。
  - 顶部大类 Tab（大盘 / 板块 / 指数 / 轮动 / 复盘 / 领涨中军 / 个股AI / 报告等，严格对齐 `channel.analyze.tab.*` 权限）+ 二级子功能胶囊。
  - 仅在切换到目标 Tab 时动态加载对应子模块 JS（如 `m/js/analysis/board.js`、`leader_mid.js`、`market.js`、`review.js`、`index_ai.js`、`rs_rating.js` 等）并发起接口请求。
  - 所有宽表转为「摘要卡片 + 详情抽屉」，图表统一走 `m-chart.js`。
  - 兼容 `?channel=trade&tab=...` 与 `?tab=...` 深链（若 `channel=trade` 且指向交易相关 Tab，可平滑引导至 `m/trade.html`）。
- **验收标准**：首屏 JS/HTML 体积较桌面端下降 80%+，各分析子模块懒加载互不干扰，单模块报错不影响其他 Tab。

#### Task 3.3：`m/trade.html` + `m/js/trade.js`
- **功能要点**：
  - 顶部 `持仓 / 计划 / 观察 / 记录 / 推荐` 分段 Tab（对齐 `channel.trade` 及原 `trade-observe` / `recommend` 权限兼容逻辑）。
  - 资产/盈亏汇总卡 + 持仓与观察标的卡片流（点击直达 `m/stock.html`）。
  - 新增/编辑交易计划与交易记录使用全屏底部抽屉表单（带软键盘避让与表单校验）。
- **验收标准**：持仓/观察列表展示、新增/编辑/删除计划闭环跑通。

#### Task 3.4：`m/recommend.html` 与 `m/news.html` + `m/js/news.js`
- **功能要点**：
  - `m/recommend.html`：保持与桌面端一致的轻量跳转定位，同域无损重定向至 `m/trade.html?tab=recommend`（保留 query/hash），确保历史书签与菜单链接不断链。
  - `m/news.html`：单列资讯卡片流（分类胶囊 + 标题/时间/来源/摘要）+ 点击打开正文阅读抽屉，继续受 `channel.news` 权限控制。
- **验收标准**：无 `channel.news` 权限时自动拦截回首页；有权限时资讯列表与正文阅读抽屉正常。

---

### Wave 4：详情、策略追溯、工具（17 页）与全量回归验收

#### Task 4.1：5 个详情与历史数据页
- **新建文件**：
  - `m/stock_history.html` + `m/js/stock_history.js`：顶部日期区间胶囊 + 4 列紧凑吸顶表（日期/收盘/涨跌幅/成交额），点击行弹出 `m-drawer` 查看当日全量 OHLCV 与技术指标。
  - `m/index_detail.html` + `m/js/index_detail.js`：复用 `m/stock` 头部与 `m-chart.js`，下方展示成分股/关联榜单精简卡片流。
  - `m/board_detail.html` + `m/js/board_detail.js`：板块报价头 + 板块走势图 + 领涨股与成分股卡片列表（支持排序抽屉）。
  - `m/indicator_data.html` + `m/js/indicator_data.js`：顶部指标分类胶囊 + 关键指标卡片 + 趋势图 + 明细抽屉。
  - `m/indicator_details.html` + `m/js/indicator_details.js`：单个指标详细数值卡 + 历史走势图 + 逐期明细折叠列表。
- **验收标准**：从首页/行情/个股/分析跳转至这 5 个详情页，URL 参数解析正确、返回按钮可回到来源页。

#### Task 4.2：统一策略追溯框架 `m-trace-shell.js` + 10 个策略追溯/评分页
- **新建核心框架**：`frontend/m/components/m-trace-shell.js`
  - 统一渲染骨架：
    1. 二级返回顶栏（股票名称/代码 + 策略名称徽章 + 直达个股详情按钮）。
    2. 回溯日期/周期选择条。
    3. **结论摘要卡**（综合评分大字、信号状态徽章、核心触发条件命中标签）。
    4. **核心指标走势图**（基于 `m-chart.js`，支持价格与策略信号叠加）。
    5. **分项/逐日评分卡片流**（点击任意卡片弹出 `m-drawer` 查看完整原始因子、计算明细与规则说明）。
- **新建 10 个页面与轻量适配脚本**（每个适配脚本仅负责调用对应后端接口并将数据映射为 `m-trace-shell` 标准 schema）：
  1. `m/stock_csb_trace.html` + `m/js/trace/csb.js`
  2. `m/stock_cupb_trace.html` + `m/js/trace/cupb.js`
  3. `m/stock_gms_trace.html` + `m/js/trace/gms.js`
  4. `m/stock_rpe_trace.html` + `m/js/trace/rpe.js`
  5. `m/stock_rs_trace.html` + `m/js/trace/rs.js`
  6. `m/stock_sbbr_trace.html` + `m/js/trace/sbbr.js`
  7. `m/stock_smc_trace.html` + `m/js/trace/smc.js`
  8. `m/stock_urt_trace.html` + `m/js/trace/urt.js`
  9. `m/stock_urt_score_detail.html` + `m/js/trace/urt_score.js`
  10. `m/stock_vsb_trace.html` + `m/js/trace/vsb.js`
- **验收标准**：10 个页面风格完全统一，均可通过个股详情页「策略追溯抽屉」和选股结果页无损跳转进入，因子明细抽屉无字段缺失。

#### Task 4.3：2 个工具页
- **新建文件**：
  - `m/five_day_change_calculator.html` + `m/js/five_day_change_calculator.js`：单列大输入框（数字键盘 `inputmode="decimal"`）+ 实时计算结果高亮卡 + 阶梯测算卡片表。
  - `m/triple_volume_observe.html`：同域无损重定向至 `m/screening.html#vsb-observe-daily`（与桌面端合并逻辑保持一致），确保「更多」宫格与旧链接畅通。
- **验收标准**：计算器实时计算准确、软键盘不遮挡结果卡；三倍量观察链接正确直达选股页对应视图。

#### Task 4.4：开放全量 28 页分流 + Playwright 自动化测试套件
- **修改/新建文件**：
  - 更新 `frontend/js/viewport-router.js`：放开全部 28 页白名单自动分流。
  - 新建 `test/web_auto/specs/mobile-routing.spec.ts`：分流路由矩阵测试（6 种视口 + `?view=desktop/mobile/auto` + 软键盘 resize 保护 + 5 个排除页不跳转 + 防死循环）。
  - 新建 `test/web_auto/specs/mobile-pages-smoke.spec.ts`：全站 28 个 `/m/*.html` 巡检（无 `pageerror`/未捕获 `console.error`、`scrollWidth <= innerWidth` 无横向溢出、顶栏/底栏/主内容区可见）。
  - 新建 `test/web_auto/specs/desktop-ipad-regression.spec.ts`：在 1440×900 与 744×1133 / 1024×768 视口下验证核心桌面页不误跳 `/m/` 且核心元素完好。
- **执行验证命令**：
  ```powershell
  npx playwright test test/web_auto/specs/mobile-routing.spec.ts test/web_auto/specs/mobile-pages-smoke.spec.ts test/web_auto/specs/desktop-ipad-regression.spec.ts
  ```
- **验收标准**：全部用例 100% 通过，无横向溢出、无未捕获异常、无桌面/iPad 回归。

---

## 4. 风险识别与应对策略

| 风险点 | 影响 | 应对措施 |
|---|---|---|
| 开发过程中桌面页已接入分流但部分 `/m/` 页尚未完成 | 手机访问未完成页面会 404 | Wave 1 在 `viewport-router.js` 内置 `READY_PAGES` 灰度清单，每完成一页/一波次才加入自动分流，Wave 4 全量放开 |
| `permission.js` 依赖 `smartFetch` 且桌面版 401 跳 `login.html` | 移动端权限拉取失败或 401 跳回桌面登录页 | `m-api.js` 显式挂载 `window.smartFetch` / `window.authFetch`，401 统一跳转 `/m/login.html?redirect=...` |
| 桌面端 `analysis.html` / `screening.js` 过于庞大 | 手机端首屏卡顿或内存溢出 | 移动端采用模块化懒加载 + `IntersectionObserver` 分批渲染（每批 30–50 条） |
| 手机软键盘弹出触发 `window.resize` 导致高度骤降 | 误触发分流逻辑重新跳转或丢失表单输入 | `viewport-router.js` 在 `resize` 防抖回调中检测焦点元素为输入控件时直接跳过 |
| 生产环境静态资源强缓存（`max-age=604800`） | 发布更新后手机端仍跑旧 JS/CSS | 所有 `/m/*.html` 及桌面端引入的 `viewport-router.js` 均附带 `?v=YYYYMMDD` 版本查询参数 |
| 上线后如遇突发兼容问题 | 影响手机用户访问 | 一键回滚：仅需在 `viewport-router.js` 顶部加开关直接 `return`（或用户点击「切换桌面版」），零后端影响，秒级生效 |

---

## 5. 推荐执行节奏

1. **先评审确认本实施计划**（重点确认 `m/trade.html` 独立化 vs 跳转、以及是否启用 `READY_PAGES` 渐进式灰度）。
2. **按 Wave 1 → Wave 2 → Wave 3 → Wave 4 顺序推进**，每完成一个 Wave 即在手机视口（390×844 / 844×390）与桌面视口（1440×900）执行一次冒烟验证并提交阶段性 commit。
3. **Wave 4 收尾**：跑通全套 Playwright 自动化回归后，统一刷新静态资源 `?v=` 版本号即可随常规前端部署上线。
