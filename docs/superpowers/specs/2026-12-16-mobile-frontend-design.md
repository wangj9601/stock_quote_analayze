# 股票分析系统手机小屏独立前端设计文档

- **日期**：2026-12-16
- **状态**：已确认设计，待审阅规格
- **适用范围**：`frontend/` 静态多页前端（同域零构建，不新增域名，不影响 PC 与 iPad 现有体验）

---

## 1. 背景、目标与约束

### 1.1 背景
当前用户端前端位于 `frontend/`，采用原生 HTML + CSS + JS 多页面架构（由 `start_frontend.py` 与生产 `nginx.conf` 在同一域名下静态托管）。现有页面在 PC 与 iPad 端展示效果良好，但手机小屏幕访问时存在信息过密、宽表挤压、复杂操作区拥挤等问题。

### 1.2 核心目标
1. **不新增域名**：在现有同域路径下通过 `frontend/m/` 提供独立的手机版前端（如 `/m/index.html`、`/m/stock.html`）。
2. **分辨率自动分流 + 手动切换**：手机竖屏与横屏统一进入手机版，iPad（竖屏与横屏）和 PC 保持现有桌面版不动；支持用户在“我的”及页脚手动切换桌面版/手机版并持久化记忆。
3. **主流券商 App 暗色风格**：参考东方财富/同花顺暗色版，重做移动端视觉与交互排版；核心功能 100% 保留，复杂参数、宽表与低频明细收纳进二级抽屉。
4. **全站业务页面全覆盖**：覆盖全站 28 个正式业务页面（含 7 大主频道、登录、推荐与资讯、个股/指数/板块/指标/历史详情、10 个策略追溯与评分页及 2 个工具页），排除 5 个测试/预览/占位文件。
5. **零后端改动、零构建回归**：100% 复用现有 `/api/*`、`frontend/js/config.js`、`frontend/js/permission*.js`、`frontend/js/echarts.min.js` 及同域登录态；对现有桌面/iPad 页面仅做最小化分流接入（`<head>` 顶部增加一行同步分流脚本）。

---

## 2. 架构与目录结构

### 2.1 目录规划
```text
frontend/
├── js/
│   ├── viewport-router.js          # 新增：首屏分辨率判定与同域无损分流脚本（~1.5KB）
│   ├── config.js                   # 复用：同源 /api/* 地址策略
│   ├── permission-registry.js      # 复用：权限注册表
│   ├── permission.js               # 复用：权限引擎
│   └── echarts.min.js              # 复用：ECharts 图表引擎
├── *.html                          # 现有桌面/iPad 页（28 个正式业务页 <head> 顶部引入 viewport-router.js）
└── m/                              # 新增：独立手机版前端根目录
    ├── css/
    │   ├── m-tokens.css            # 券商暗色设计令牌（色板、字号、安全区、间距）
    │   ├── m-shell.css             # 顶栏、底部 5-Tab、抽屉、搜索层、卡片、骨架屏、Toast
    │   └── m-pages.css             # 各业务页专用布局与组件样式
    ├── components/
    │   ├── m-shell.js              # 移动端公共壳层（一级顶栏/底栏、二级返回顶栏、全局搜股、更多宫格、SMC 提示、叠层条）
    │   ├── m-drawer.js             # 通用底部/侧边二级抽屉（支持手势下拉关闭与背景滚动锁定）
    │   ├── m-chart.js              # 移动端 ECharts 封装（吸顶十字线读数、周期切换、横屏全屏看图）
    │   ├── m-ui.js                 # 骨架屏、Toast、空态/错误重试占位、分批加载控制器
    │   └── m-trace-shell.js        # 10 个策略追溯/评分详情页的统一移动端渲染框架
    ├── js/
    │   ├── m-api.js                # 统一请求封装（自动鉴权、抖动重试、401 跳转 /m/login.html）
    │   └── <page>.js               # 各业务页移动端控制器（调用现有 /api/*）
    └── <page>.html                 # 与桌面端一一对应的 28 个手机版业务页面
```

### 2.2 静态服务与缓存策略
- `start_frontend.py` 与 `nginx.conf` 默认将 `frontend/` 作为静态根路径托管，`/m/` 无需新增域名或代理规则。
- `start_frontend.py` 已针对 `.html` 输出 `Cache-Control: no-cache`，针对 `.js`/`.css` 输出 `Cache-Control: public, max-age=604800`，移动端静态资源天然生效；发布变更时通过 `?v=` 查询参数刷新缓存。

---

## 3. 分辨率判定与分流路由（`frontend/js/viewport-router.js`）

### 3.1 执行时机
在 28 个桌面端正式业务页与 28 个 `/m/` 手机版页面的 `<head>` 最顶部（所有 CSS 和业务 JS 之前）以同步 `<script>` 标签加载，确保首屏渲染前完成跳转，避免白屏或桌面布局闪烁。

### 3.2 判定优先级与阈值
1. **URL 强制参数（最高优先级）**：
   - 支持 `?view=desktop` 或 `?view=mobile` 或 `?view=auto`。
   - 命中时写入 `localStorage['bf_ui_mode']`（值为 `'desktop'` / `'mobile'` / `'auto'`），并清理 URL 中的 `view` 参数（`history.replaceState`），避免刷新重复触发。
2. **用户手动偏好**：
   - 若 `localStorage['bf_ui_mode'] === 'desktop'`：锁定桌面端，不跳转 `/m/`；若当前位于 `/m/` 则跳转至桌面对应页。
   - 若 `localStorage['bf_ui_mode'] === 'mobile'`：锁定手机版；若当前位于桌面端则跳转至 `/m/` 对应页。
3. **自动分辨率判定（默认 `'auto'`）**：
   - 设 `vw = window.innerWidth`，`vh = window.innerHeight`，`screenShort = Math.min(window.screen.width || vw, window.screen.height || vh)`，`viewportShort = Math.min(vw, vh)`。
   - 判定为**手机小屏**的条件：`vw < 768 && (screenShort <= 540 || viewportShort <= 540)`（同时兼容真实手机横屏如 `844×390` 与桌面 DevTools 手机模拟；当真实手机横屏时 `screenShort <= 540` 且 `viewportShort <= 540`，即使 `vw` 达 `844`，只要 `viewportShort <= 540 && Math.max(vw, vh) <= 960` 也保持手机版）。
   - 精确判定公式：
     ```js
     const isPhoneLandscape = viewportShort <= 540 && Math.max(vw, vh) <= 960 && screenShort <= 540;
     const isPhonePortrait = vw < 768 && (screenShort <= 540 || vw <= 540);
     const shouldUseMobile = isPhonePortrait || isPhoneLandscape;
     ```
   - **设备边界矩阵**：
     | 设备/场景 | 视口尺寸 | 判定结果 |
     |---|---|---|
     | 常见手机竖屏 | 360×800 / 390×844 / 430×932 | 手机版 (`/m/`) |
     | 常见手机横屏 | 844×390 / 932×430 | 手机版 (`/m/`) |
     | iPad mini 竖屏 | 744×1133（短边 744 > 540） | 桌面版 |
     | 标准 iPad 竖/横屏 | 768×1024 / 1024×768 | 桌面版 |
     | PC 浏览器 | ≥ 1280×720 | 桌面版 |

### 3.3 路径映射与防死循环
- **白名单映射**：内置 28 个正式业务页白名单（见第 5 节）。未在白名单内的测试/预览页（`animation-test.html`、`test_news.html`、`_auction_preview.html`、`index_new.html`、`clear_cache_instructions.html`）不执行自动跳转。
- **无损路径转换**：
  - `/` 或 `/index.html` ↔ `/m/index.html`
  - `/<page>.html?a=1#b` ↔ `/m/<page>.html?a=1#b`（完整保留 `location.search` 与 `location.hash`）
- **防死循环与历史栈保护**：
  - 仅在 `targetPathname !== currentPathname` 时使用 `window.location.replace(targetUrl)`，不污染浏览器返回栈。
  - 监听 `resize`（300ms 防抖）时，排除软键盘弹出场景（`document.activeElement` 为 `INPUT`/`TEXTAREA`/`SELECT` 时忽略）。
- **暴露全局 API**：`window.BFViewportRouter = { getMode(), setMode(mode), switchToDesktop(), switchToMobile(), isMobilePath() }`，供手机版「我的」/页脚及桌面版用户菜单调用。

---

## 4. 主流券商 App 暗色视觉体系与全局壳层

### 4.1 设计令牌（`m/css/m-tokens.css`）
- **色彩体系**：
  - 画布背景 `--m-bg: #0b0e14`
  - 卡片表面 `--m-surface: #131822`
  - 浮层/抽屉表面 `--m-surface-elevated: #1b2230`
  - 细分割线 `--m-border: rgba(255, 255, 255, 0.07)`
  - 文字层级：主文 `#edf2f7`、次文 `#9aa5b5`、弱文 `#637083`
  - 行情语义色：**红涨** `#f23645`、**绿跌** `#089981`、**平盘** `#8c98a9`
  - 强调色：券商金 `#e5b342`、功能蓝 `#3b82f6`
- **排版与触控**：
  - 价格、涨跌幅、成交量、评分强制 `font-variant-numeric: tabular-nums`。
  - 所有可交互控件最小点击热区 `44×44px`。
  - 顶部与底部固定栏严格叠加 `env(safe-area-inset-top)` / `env(safe-area-inset-bottom)`。

### 4.2 全局导航壳层（`m/components/m-shell.js`）
1. **一级频道页壳层**（首页、自选、行情、选股、分析、交易、我的）：
   - **顶部导航栏（48px）**：左为当前频道标题，中为胶囊式全局搜股触发器（点击打开全屏搜股浮层，支持代码/名称搜索与历史记录），右为个人中心头像/登录态入口。
   - **底部 5-Tab 栏（56px）**：`首页` | `自选` | `行情` | `选股` | `更多`。
   - **「更多」底部九宫格面板**：集中收纳 `分析`、`交易`、`我的`、`五日涨跌计算器`、`三倍量观察`、`资讯`（受权限控制）以及「切换桌面版」按钮。
   - **按需全局条**：SMC 自选股通知条（单行可关闭轻提示）、策略叠层选择条（横向可滑动胶囊，仅在相关频道挂载）。
2. **二级详情页壳层**（个股、指数、板块、指标、历史行情、10 个策略追溯页、工具页）：
   - **顶部返回栏（48px）**：左返回按钮（优先 `history.back()`，无历史回 `/m/index.html`），中双行标题（名称 + 代码/市场标签），右快捷操作（加自选/搜股/更多）。
   - 不显示底部 5-Tab 栏，将底部空间留给内容或专属底部操作条。

### 4.3 通用基础组件
- **`m-drawer.js`**：底部半屏/全屏抽屉组件，支持标题栏、遮罩点击关闭、下拉手势关闭、背景滚动锁定。用于承载筛选条件、策略参数、单行明细与说明文档。
- **`m-chart.js`**：基于 `echarts.min.js` 封装的移动端图表组件，具备：触摸十字线、顶部吸顶数值条（避免手指遮挡读数）、捏合/滑块缩放、横屏全屏看图切换及页面卸载自动 `dispose()`。
- **`m-ui.js`**：卡片骨架屏、顶部 Toast、空数据/错误重试占位、触底分批加载（每批 30–50 条）。

---

## 5. 全站 28 个正式业务页面设计清单

### 5.1 高频核心看盘与账号（6 页）
| 桌面页面 | 手机版页面 | 核心排版与交互要点 |
|---|---|---|
| `login.html` | `m/login.html` | 居中极简暗色登录卡，软键盘防遮挡；支持 `redirect` 回跳原目标页，与桌面端共享登录态 |
| `index.html` | `m/index.html` | 顶部 A股/港股胶囊切换 + 2×2 核心指数卡 + 「其他指数」抽屉 + 4 列快捷功能宫格 + 市场概览卡片流 |
| `watchlist.html` | `m/watchlist.html` | 顶部分组横向胶囊 + 排序条 + 券商经典三列列表（名称代码策略标 / 现价量比 / 红绿涨跌幅色块，点色块切涨跌额）；单行操作抽屉（移组/删自选/看历史/策略追溯） |
| `markets.html` | `m/markets.html` | 顶部 A股/港股/板块/排行 Tab + 指数条 + 领涨板块 2×3 热力卡 + 涨跌/换手/成交额精简排行列表 |
| `stock.html` | `m/stock.html` | ① 大号现价+涨跌与 2×3 紧凑盘口（更多盘口进抽屉）；② 分时/日周月K/复权 + `m-chart.js` + 副图指标切换 + 横屏全屏；③ 策略诊断/资金筹码/财务/交易计划分段 Tab；④ 底部固定栏（自选/历史/策略追溯抽屉/记计划） |
| `profile.html` | `m/profile.html` | 用户信息与权限卡、修改密码抽屉、**视图模式切换（自动/始终手机版/始终桌面版）**、退出登录 |

### 5.2 投研核心工作台（5 页）
| 桌面页面 | 手机版页面 | 核心排版与交互要点 |
|---|---|---|
| `screening.html` | `m/screening.html` | 顶部策略横向滚动 Tab（受权限控制）+ 吸顶「筛选条件 / 排序」双按钮条（参数全部进 `m-drawer`）+ 结果卡片流（首屏展示名称代码、现价涨跌幅、总分与信号标签，点开看明细或直达个股/策略追溯） |
| `analysis.html` | `m/analysis.html` | 重构为**轻量级模块路由壳**：顶部大类 Tab（大盘 / 板块 / 指数 / 轮动 / 复盘 / 领涨中军）+ 子功能胶囊，**按需懒加载对应模块 JS 与接口**，避免桌面端 192KB 一次性渲染卡顿；图表走 `m-chart.js`，宽表转卡片+抽屉 |
| `trade.html` | `m/trade.html` | 顶部 持仓/计划/观察/记录 Tab + 资产盈亏汇总卡 + 持仓卡片流；新增/编辑交易计划用全屏底部抽屉表单 |
| `recommend.html` | `m/recommend.html` | 保持轻量入口/策略推荐跳转能力，与移动端导航衔接 |
| `news.html` | `m/news.html` | 单列资讯卡片流 + 正文阅读抽屉（继续受 `channel.news` 权限控制） |

### 5.3 详情与历史数据（5 页）
| 桌面页面 | 手机版页面 | 核心排版与交互要点 |
|---|---|---|
| `stock_history.html` | `m/stock_history.html` | 顶部日期区间胶囊 + 4 列紧凑吸顶表（日期/收盘/涨跌幅/成交额），点击行弹出底部抽屉查看当日全量字段与指标 |
| `index_detail.html` | `m/index_detail.html` | 复用个股详情骨架：指数报价头 + K 线图 + 成分股/关联榜单精简列表 |
| `board_detail.html` | `m/board_detail.html` | 板块报价头 + 板块走势图 + 领涨股与成分股卡片列表 |
| `indicator_data.html` | `m/indicator_data.html` | 顶部指标分类胶囊 + 关键指标卡片 + 趋势图 + 明细抽屉 |
| `indicator_details.html` | `m/indicator_details.html` | 单个指标详细数值卡 + 历史走势图 + 逐期明细折叠列表 |

### 5.4 策略追溯与工具页（12 页）
- **10 个策略追溯/评分详情页**（`stock_csb_trace.html`、`stock_cupb_trace.html`、`stock_gms_trace.html`、`stock_rpe_trace.html`、`stock_rs_trace.html`、`stock_sbbr_trace.html`、`stock_smc_trace.html`、`stock_urt_trace.html`、`stock_urt_score_detail.html`、`stock_vsb_trace.html`）：
  - 统一由 **`m/components/m-trace-shell.js`** 驱动，各页仅需轻量数据适配层。
  - 统一页面结构：顶部股票与策略徽章 → 回溯日期选择条 → **结论摘要卡**（综合分/信号状态/触发条件命中）→ **核心指标走势图**（`m-chart.js`）→ **分项/逐日评分卡片流**（点击单项弹出抽屉看完整原始因子与说明）。
- **2 个工具页**：
  - `m/five_day_change_calculator.html`：单列大输入框 + 实时计算结果高亮卡 + 阶梯测算表。
  - `m/triple_volume_observe.html`：顶部筛选抽屉 + 观察标的卡片流（点击直达个股详情）。

> **说明**：以上总计 6 + 5 + 5 + 12 = 28 项（其中 `stock_urt_score_detail.html` 与 9 个 `*_trace.html` 共同构成 10 个策略追溯/评分页，加上其余 18 页，共覆盖全站 28 个非测试业务页；测试/预览页 `animation-test.html`、`test_news.html`、`_auction_preview.html`、`index_new.html`、`clear_cache_instructions.html` 不纳入分流白名单）。

---

## 6. 数据复用、权限与异常处理

1. **统一请求层（`m/js/m-api.js`）**：
   - 基于 `Config.getApiUrl()` 拼装同源 `/api/*` 请求。
   - 自动附加 `Authorization` 头；遇到网络抖动自动重试（最多 2 次指数退避）；遇到 `401` 自动记录当前地址并跳转 `/m/login.html?redirect=...`。
2. **权限一致性**：
   - 页面初始化时加载 `../js/permission-registry.js` 与 `../js/permission.js`，先用本地缓存渲染再后台刷新，隐藏无权限的底部 Tab、宫格入口、选股策略与分析子模块。
3. **慢接口与长列表保护**：
   - 耗时选股（如 URT 全市场）展示带取消/重试能力的加载态。
   - 列表超过 50 条默认启用触底分批加载，防止低端手机浏览器卡顿或 OOM。
4. **错误兜底**：
   - 任意模块接口异常仅在当前卡片/面板内渲染重试占位，不阻断页面其它区域和底部导航。

---

## 7. 测试验证与交付波次

### 7.1 自动化验收（Playwright）
在现有 `playwright.config.ts` 体系下新增移动端测试套件：
1. **分流路由矩阵测试**：覆盖 390×844（手机竖屏）、360×800（安卓小屏）、844×390（手机横屏）、744×1133（iPad mini 竖屏）、1024×768（iPad 横屏）、1440×900（PC），以及 `?view=desktop` / `?view=mobile` 强制切换与防死循环测试。
2. **全站 28 页手机端巡检**：逐页校验无 `pageerror`/未捕获异常、无横向溢出（`document.documentElement.scrollWidth <= window.innerWidth`）、顶栏底栏与核心内容区域渲染正常。
3. **桌面/iPad 零回归测试**：在 PC 与 iPad 视口访问核心桌面页面，验证不误跳 `/m/` 且页面功能完整。

### 7.2 分波次实施顺序
- **Wave 1（底座与分流）**：`viewport-router.js` + 桌面端接入 + `m-tokens.css` / `m-shell.css` / `m-pages.css` + `m-shell.js` / `m-drawer.js` / `m-chart.js` / `m-ui.js` / `m-api.js`。
- **Wave 2（核心看盘 6 页）**：`login`、`index`、`watchlist`、`markets`、`stock`、`profile`。
- **Wave 3（核心投研 5 页）**：`screening`、`analysis`（按模块懒加载）、`trade`、`recommend`、`news`。
- **Wave 4（详情、追溯与工具 17 页 + 全量回归）**：`stock_history`、`index_detail`、`board_detail`、`indicator_data`、`indicator_details` + `m-trace-shell.js` 驱动的 10 个策略追溯/评分页 + 2 个工具页 + Playwright 全量视口回归验证。
