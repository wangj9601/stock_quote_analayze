# 移动端指数 / 板块 / 个股详情页深度投研补齐 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让手机端指数、板块、个股详情页补齐桌面端已有的深度投研结论、图形和明细。

**Architecture:** 新建 `frontend/m/components/m-pa-view.js`，统一消费四个 `*-analysis-bundle` 的价格行为字段。三页控制器只负责拉数、挂载页面特有区块，并把 bundle `data` 交给 `MPaView.render`。图表继续走 `m-chart.js`。不改后端，不改桌面页。

**Tech Stack:** 原生 HTML/CSS/JS、现有 `/api/*`、ECharts、`m-chart.js`、`m-api.js`、Node 绑定测试。

**Spec:** `docs/superpowers/specs/2026-12-18-mobile-detail-analysis-design.md`

## Global Constraints

- 零后端改动：100% 复用现有 `/api/*`。
- 不把桌面 `PaAnalysisView`、`MarketStructureTool`、`PatternTool`、`KdeLevelsTool`、`GannTrendTool`、`margin_ui.js` 直接搬进 `/m/`。
- `/api/analysis/*` 继续走登录态；`m-api.js` 已将 `/api/analysis/` 列为需鉴权前缀。
- 测试文件放在 `.\test`。
- 缓存刷新沿用 `?v=` 查询参数。本轮统一升到 `20261218d`。
- 内容与桌面对齐：结论、图形、列表都有。长列表默认只露前 5 条，并提供「展开全部」。
- 桌面/iPad 页面保持不动。
- 不在移动端新增管理端采集、导入、重算按钮。
- 启动完整应用做浏览器验收前，必须先征得用户同意。
- 仅在用户明确要求时才执行计划中的 git commit 步骤。

## Review Focus

1. 分析 bundle 返回 401/403 时，报价和已成功区块仍在，价格行为区显示「无指数分析权限或未登录」或对应权限失败文案，不能整页空白。Task 2 / Task 4 覆盖。
2. 板块 URL `kind=concept` 必须走概念 detail、斜率、`concept-index-analysis-bundle`；漏判会打到行业接口并得到空分析。Task 3 覆盖。
3. 港股主力分档接口声明仅支持 A 股时，资金 Tab 显示该说明，不画空图。Task 5 覆盖。
4. 个股 bundle 成功但 `trade_plan.ok !== true` 时，必须再 `POST /api/analysis/stock-integrated-trade-plan`，不能把诊断 Tab 停在空计划。Task 4 覆盖。
5. 板块页当前未引入 ECharts；若不补 `echarts.min.js` 与 `m-chart.js`，斜率图和资金柱状图不会画出。Task 3 覆盖。

## File Structure

| 文件 | 职责 |
|---|---|
| Create: `frontend/m/components/m-pa-view.js` | 环境研判、广度/贡献、波段/SMC 图、形态、关位/江恩；折叠列表 |
| Create: `test/test_m_pa_view.js` | PA 组件夹具渲染、折叠、子块失败 |
| Create: `test/test_m_detail_analysis_bind.js` | 三页 HTML/JS 接口绑定、参数拼接、脚本引入 |
| Modify: `frontend/m/index_detail.html` | 工具条、PA 挂载点、引入 `m-pa-view.js` |
| Modify: `frontend/m/js/index_detail.js` | 基准日/刷新/实时分析 + `index-analysis-bundle` |
| Modify: `frontend/m/board_detail.html` | 角色/斜率/资金/门控/PA 挂载点；引入 ECharts、`m-chart.js`、`m-pa-view.js` |
| Modify: `frontend/m/js/board_detail.js` | detail、斜率图、资金柱状图、门控、行业/概念 bundle |
| Modify: `frontend/m/stock.html` | 引入 `m-pa-view.js` |
| Modify: `frontend/m/js/stock.js` | 诊断 Tab 与资金 Tab 补齐 |
| Modify: `frontend/m/css/m-pages.css` | PA 卡片、折叠按钮、策略/RS/资金四卡、工具条 |
| Modify: 上述 HTML 的 `?v=` | 缓存刷新 |

---

### Task 1: 公共价格行为组件 `MPaView`

**Files:**
- Create: `frontend/m/components/m-pa-view.js`
- Create: `test/test_m_pa_view.js`
- Modify: `frontend/m/css/m-pages.css`

**Interfaces:**
- Consumes: `window.MChart.create`、`window.MFormat`、`window.MUI`；bundle `data` 对象
- Produces:
  - `window.MPaView.render(containerEl, bundleData, options)`
  - `options.assetType`: `'index' | 'industry_index' | 'concept_index' | 'stock'`
  - `options.showSectorContrib`: boolean
  - `options.foldLimit`: number，默认 `5`
  - `options.fallbackCloses`: `[{date, close}]`，swing 无 bars 时使用
  - `window.MPaView.foldItems(items, expanded, foldLimit)` → 可见数组
  - `window.MPaView.buildIndexBundleQuery({code, date, useRealtime})` → `URLSearchParams`

- [ ] **Step 1: Write the failing test**

创建 `test/test_m_pa_view.js`，用 `vm` 加载组件，并提供最小 `document` 桩：`createElement`、`getElementById` 可省略，渲染目标用 `{ innerHTML: '', querySelectorAll() { return []; } }`。

夹具要点：

```js
const bundle = {
  market_view: { ok: true, bias: 'bullish', bias_label: '偏多', summary: '结构偏多', bullets: ['日线结构偏多'] },
  breadth: { available: true, member_count: 300, quoted_count: 298, up_count: 180, down_count: 110, flat_count: 8, up_ratio: 0.6, median_change_percent: 0.4 },
  leaders: { available: true, gainers: [{ code: '000001', name: '平安银行', change_percent: 2.1 }], losers: [] },
  sector_contrib: { available: true, disclaimer: '行业贡献按成分成交额加权近似，非官方指数权重，仅供对照。', items: Array.from({ length: 7 }, (_, i) => ({ board_name: '行业' + i, member_count: 3, weighted_change_percent: 1, approx_contribution: 0.1 })) },
  swing: { ok: true, payload: { market_structure: { trend: 'up', smc: { summary: '看涨', order_blocks: Array.from({ length: 6 }, (_, i) => ({ direction: 'bullish', low: 10, high: 11, status: 'active', label: 'OB' + i })), fvgs: [], events: [] } }, weekly: { trend: 'up' } } },
  pattern: { ok: false, error: '形态识别失败' },
  levels: { ok: true, data: { nearest_support: 10.2, nearest_resistance: 12.4, support_levels: [], resistance_levels: [] } },
  gann: { ok: true, payload: { gann_trend: { verdict: { bias: 'bullish', summary: '江恩偏多' } } } }
};
```

断言：

- `MPaView.foldItems([1,2,3,4,5,6,7], false, 5).length === 5`
- `MPaView.foldItems([1,2,3,4,5,6,7], true, 5).length === 7`
- `render` 后 HTML 含 `偏多`、`环境对照结论，非买卖或仓位建议`、`非官方指数权重`
- 默认 HTML 含 `行业0` 到 `行业4`，不含 `行业5`；点击或调用展开后含 `行业5`、`行业6`
- 默认 OB 列表不含 `OB5`，展开后含 `OB5`
- HTML 含 `形态识别失败`，同时仍含 `近端支撑` 或 `10.2`
- `buildIndexBundleQuery({ code: '000001' })` 不含 `date`，`use_realtime=false`
- `buildIndexBundleQuery({ code: '000001', date: '2026-12-17' })` 含 `date=2026-12-17` 且 `use_realtime=false`
- `buildIndexBundleQuery({ code: '000001', useRealtime: true, date: '2026-12-17' })` 含 `use_realtime=true` 且不含 `date`

- [ ] **Step 2: Run test to verify it fails**

Run: `node test/test_m_pa_view.js`  
Expected: FAIL，提示缺少 `frontend/m/components/m-pa-view.js` 或 `MPaView` 未定义。

- [ ] **Step 3: Implement `MPaView`**

在 `frontend/m/components/m-pa-view.js` 实现上述接口。渲染顺序固定为：环境研判 → 广度/贡献 → 波段与 SMC → 形态 → 关位/江恩。`assetType==='stock'` 时跳过 `market_view` 与 `breadth`。子块 `ok !== true` 时只替换该子块，缺省文案「该分析暂不可用」。SMC 事件主文案用中文：CHOCH / BOS / 看涨 / 看跌。图表容器交给 `MChart.create`，高度 240。长列表按钮文案为「展开全部」/「收起」。同步在 `m-pages.css` 增加 `.m-pa-*` 卡片、徽章、折叠按钮样式，沿用 `--m-*` 令牌。

- [ ] **Step 4: Run test to verify it passes**

Run: `node test/test_m_pa_view.js`  
Expected: PASS，打印 `test_m_pa_view: ok`

- [ ] **Step 5: Commit**

仅在用户明确要求提交时执行：

```bash
git add frontend/m/components/m-pa-view.js frontend/m/css/m-pages.css test/test_m_pa_view.js
git commit -m "feat(m): add shared mobile price-action view"
```

---

### Task 2: 指数详情页接入 bundle 与工具条

**Files:**
- Modify: `frontend/m/index_detail.html`
- Modify: `frontend/m/js/index_detail.js`
- Modify: `test/test_m_detail_analysis_bind.js`（本任务创建）

**Interfaces:**
- Consumes: `MPaView.render`、`MPaView.buildIndexBundleQuery`、`MApi.get`
- Produces: 指数页工具条状态 `{ date: string, useRealtime: boolean }`；挂载点 `#mIdxPaBox`

- [ ] **Step 1: Write the failing test**

创建 `test/test_m_detail_analysis_bind.js`。本任务先写指数断言，后续任务往同一文件追加。

```js
assert(idxHtml.includes('id="mIdxPaBox"'), '指数页应有价格行为挂载点');
assert(idxHtml.includes('m-pa-view.js'), '指数页应引入 m-pa-view.js');
assert(idxHtml.includes('id="mIdxTradeDate"'), '指数页应有基准日选择');
assert(idxHtml.includes('id="mIdxRefreshBtn"'), '指数页应有刷新');
assert(idxHtml.includes('id="mIdxRealtimeBtn"'), '指数页应有实时分析');
assert(idxJs.includes('/api/analysis/index-analysis-bundle'), '指数页应请求 index-analysis-bundle');
assert(idxJs.includes('MPaView.render'), '指数页应挂载 MPaView');
assert(idxJs.includes("assetType: 'index'") || idxJs.includes('assetType:"index"'), '指数页 assetType 应为 index');
assert(idxJs.includes('showSectorContrib: true') || idxJs.includes('showSectorContrib:true'), '指数页应展示行业贡献');
assert(idxJs.includes('无指数分析权限或未登录'), '指数页应处理分析权限失败');
```

- [ ] **Step 2: Run test to verify it fails**

Run: `node test/test_m_detail_analysis_bind.js`  
Expected: FAIL，指数页尚未包含上述挂载点或请求。

- [ ] **Step 3: Implement index detail wiring**

`index_detail.html` 在日 K 上方加入工具条，日 K 下方加入 `#mIdxPaBox`，在 `index_detail.js` 前引入 `components/m-pa-view.js?v=20261218d`，并把本页脚本升到 `20261218d`。

`index_detail.js` 保持现有报价、K 线、指标表。随后按工具条状态请求：

`/api/analysis/index-analysis-bundle?` + `MPaView.buildIndexBundleQuery(...)`

成功则 `MPaView.render(document.getElementById('mIdxPaBox'), data, { assetType: 'index', showSectorContrib: true, foldLimit: 5, fallbackCloses: klineRows })`。  
HTTP 401/403 或 `success=false` 且消息含权限/登录时，`#mIdxPaBox` 显示「无指数分析权限或未登录」。其他失败显示错误和「重试」，重试只重拉 bundle。刷新按当前日期/实时状态重拉。选了基准日后点实时分析，以实时规则为准。

- [ ] **Step 4: Run tests to verify they pass**

Run: `node test/test_m_pa_view.js`  
Run: `node test/test_m_detail_analysis_bind.js`  
Expected: 两个都 PASS。此时绑定测试只要求指数断言通过；板块/个股断言若已写入，可先用同样失败信息，但本任务结束前至少指数断言必须通过。更干净的做法是本任务只保留指数断言，Task 3/4/5 再追加。

- [ ] **Step 5: Commit**

仅在用户明确要求提交时执行：

```bash
git add frontend/m/index_detail.html frontend/m/js/index_detail.js test/test_m_detail_analysis_bind.js
git commit -m "feat(m): load index analysis bundle on mobile index detail"
```

---

### Task 3: 板块详情页补齐角色、斜率、资金、门控和价格行为

**Files:**
- Modify: `frontend/m/board_detail.html`
- Modify: `frontend/m/js/board_detail.js`
- Modify: `frontend/m/css/m-pages.css`
- Modify: `test/test_m_detail_analysis_bind.js`

**Interfaces:**
- Consumes: `MPaView.render`、`MChart.create`、`MApi.get`
- Produces:
  - `boardKind()` → `'industry' | 'concept'`
  - 挂载点：`#mBoardRoles` `#mBoardSlopeChart` `#mBoardFlowChart` `#mBoardGate` `#mBoardPaBox`

- [ ] **Step 1: Write the failing test**

向 `test/test_m_detail_analysis_bind.js` 追加：

```js
assert(boardHtml.includes('echarts.min.js'), '板块页应引入 ECharts');
assert(boardHtml.includes('m-chart.js'), '板块页应引入 m-chart.js');
assert(boardHtml.includes('m-pa-view.js'), '板块页应引入 m-pa-view.js');
assert(boardHtml.includes('id="mBoardSlopeChart"'), '板块页应有斜率图挂载点');
assert(boardHtml.includes('id="mBoardFlowChart"'), '板块页应有资金柱状图挂载点');
assert(boardHtml.includes('id="mBoardPaBox"'), '板块页应有价格行为挂载点');
assert(boardJs.includes('/detail?'), '板块页应请求 detail');
assert(boardJs.includes('include_roles=true') || boardJs.includes("include_roles', 'true'") || boardJs.includes('include_roles: true'), '板块 detail 应带 include_roles');
assert(boardJs.includes('/sector_slope_series'), '板块页应请求斜率序列');
assert(boardJs.includes('/api/board_fund_flow/daily'), '板块页应请求板块资金流');
assert(boardJs.includes('days=20') || boardJs.includes("days: '20'") || boardJs.includes('days: 20'), '板块资金流应取近 20 日');
assert(boardJs.includes('/api/board_gate/daily'), '板块页应请求门控');
assert(boardJs.includes('industry-index-analysis-bundle'), '行业板块应请求行业指数 bundle');
assert(boardJs.includes('concept-index-analysis-bundle'), '概念板块应请求概念指数 bundle');
assert(boardJs.includes("kind === 'concept'") || boardJs.includes('kind === "concept"'), '板块页应按 kind 分流');
```

- [ ] **Step 2: Run test to verify it fails**

Run: `node test/test_m_detail_analysis_bind.js`  
Expected: FAIL，板块页仍缺图形脚本或新接口。

- [ ] **Step 3: Implement board detail wiring**

更新 `board_detail.html`：按规格顺序插入角色、斜率图、资金图、门控、PA、成分股区块；引入 `../js/echarts.min.js`、`components/m-chart.js`、`components/m-pa-view.js`，版本 `20261218d`。

`board_detail.js`：

- `kind === 'concept'` 时 boardPath=`concept_board`，bundle=`/api/analysis/concept-index-analysis-bundle?board_code=`
- 否则 boardPath=`industry_board`，bundle=`/api/analysis/industry-index-analysis-bundle?board_code=`
- 先请求现有成分股接口，保证列表仍可用
- 再并行请求 detail(`include_roles=true`)、`sector_slope_series?days=60&windows=5,10,20,60,120`、`board_fund_flow/daily`(`days=20`)、`board_gate/daily`、对应 bundle
- 行情优先 `detail.change_percent`，否则保留估算涨跌
- 龙头/中军默认 5 条，可展开
- 斜率图用多窗口折线；资金图用近 20 日 `main_net_inflow` 柱状图
- 门控展示短线、中长线、冲突动作、资金阶段、走势、板 RS、PE/PB 分位；无快照文案：「暂无闸门快照。跑完日终「板块入场闸门」节点后再看。」
- PA：`MPaView.render(..., { assetType: kind === 'concept' ? 'concept_index' : 'industry_index', showSectorContrib: false, foldLimit: 5 })`
- 单接口失败只替换对应卡片，并提供「重试」且只重拉该卡片数据源

- [ ] **Step 4: Run tests to verify they pass**

Run: `node test/test_m_detail_analysis_bind.js`  
Expected: PASS

- [ ] **Step 5: Commit**

仅在用户明确要求提交时执行：

```bash
git add frontend/m/board_detail.html frontend/m/js/board_detail.js frontend/m/css/m-pages.css test/test_m_detail_analysis_bind.js
git commit -m "feat(m): add board roles, slope, flow, gate and price action"
```

---

### Task 4: 个股诊断 Tab 补齐交易计划、四策略、RS 和价格行为

**Files:**
- Modify: `frontend/m/stock.html`
- Modify: `frontend/m/js/stock.js`
- Modify: `frontend/m/css/m-pages.css`
- Modify: `test/test_m_detail_analysis_bind.js`

**Interfaces:**
- Consumes: `MPaView.render`、`MApi.get`、`MApi.post`
- Produces: 诊断 Tab 渲染函数 `renderDiagFromBundle(bundleData)`；策略顺序 `['rpe','sbbr','gms','urt']`

- [ ] **Step 1: Write the failing test**

追加：

```js
assert(stockHtml.includes('m-pa-view.js'), '个股页应引入 m-pa-view.js');
assert(stockJs.includes('/api/analysis/stock-analysis-bundle'), '诊断 Tab 应请求 stock-analysis-bundle');
assert(stockJs.includes('/api/analysis/stock-integrated-trade-plan'), '交易计划失败时应回退综合计划接口');
assert(stockJs.includes('trade_plan'), '诊断 Tab 应读取 trade_plan');
assert(stockJs.includes("'rpe'") && stockJs.includes("'sbbr'") && stockJs.includes("'gms'") && stockJs.includes("'urt'"), '四策略顺序应为 RPE/SBBR/GMS/URT');
assert(stockJs.includes('stock_rpe_trace.html') && stockJs.includes('stock_rs_trace.html'), '应保留策略与 RS 追溯入口');
assert(stockJs.includes('roc_63') && stockJs.includes('roc_252'), 'RS 应展示 63/252 日分项');
assert(stockJs.includes("assetType: 'stock'") || stockJs.includes('assetType:"stock"'), '个股 PA 的 assetType 应为 stock');
assert(!/tab === 'diag'[\s\S]*multi-strategy-check/.test(stockJs), '诊断 Tab 主路径不再依赖 multi-strategy-check');
```

- [ ] **Step 2: Run test to verify it fails**

Run: `node test/test_m_detail_analysis_bind.js`  
Expected: FAIL，诊断 Tab 仍走旧接口。

- [ ] **Step 3: Implement stock diag tab**

`stock.html` 引入 `m-pa-view.js?v=20261218d`，`stock.js` 升到 `20261218d`。

`loadDeepTab('diag')` 改为请求 `/api/analysis/stock-analysis-bundle?code=`。渲染顺序：交易计划 → 四策略卡 → RS → `#mStockPaBox`。

交易计划读取 `data.trade_plan.plan`。若 `data.trade_plan.ok !== true`，再 `MApi.post('/api/analysis/stock-integrated-trade-plan', { code: stockCode })`。展示短线/中长线立场、主策略、`entry_zone`、`stop_zone`、`take_profit`、`plan_rr` 或 `structure_rr`、`confidence`、`smc_notes`、disclaimer。

四策略从 `data.strategy.results` 或 `data.strategy.summaries` 取，按 `rpe/sbbr/gms/urt` 输出名称、`score_display`、命中/信号、`reason`，链接到对应 `m/stock_*_trace.html?code=&name=`。

RS 读取 `data.rs.data`：`rs_rating`、`strength_label`、`coverage_ratio`、`universe_size`、`roc_63/126/189/252`，入口 `stock_rs_trace.html`。`rs.ok !== true` 显示 `rs.error`。

PA 调用 `MPaView.render(..., { assetType: 'stock', showSectorContrib: false, foldLimit: 5, fallbackCloses: state.klineRows })`。

bundle 401/403 时诊断区显示权限失败，报价和 K 线保留。其他失败显示错误和「重试」。底部策略追溯抽屉不删。

- [ ] **Step 4: Run tests to verify they pass**

Run: `node test/test_m_detail_analysis_bind.js`  
Expected: PASS

- [ ] **Step 5: Commit**

仅在用户明确要求提交时执行：

```bash
git add frontend/m/stock.html frontend/m/js/stock.js frontend/m/css/m-pages.css test/test_m_detail_analysis_bind.js
git commit -m "feat(m): show stock trade plan, strategies, RS and price action"
```

---

### Task 5: 个股资金 Tab 补齐主力分档图、资金柱状图和两融

**Files:**
- Modify: `frontend/m/js/stock.js`
- Modify: `frontend/m/css/m-pages.css`
- Modify: `test/test_m_detail_analysis_bind.js`
- Modify: `test/test_m_stock_analysis_api_bind.js`（若其中仍断言旧资金解析，保持其通过）

**Interfaces:**
- Consumes: `MChart.create`、`MApi.get`、Task 4 已缓存的 bundle（可选）
- Produces: 资金 Tab 挂载点 `#mStockMainForceChart` `#mStockFlowChart` `#mStockMarginChart`

- [ ] **Step 1: Write the failing test**

追加：

```js
assert(stockJs.includes('/api/stock_fund_flow/em/daily'), '资金 Tab 应能请求东财分档日序列');
assert(stockJs.includes('/api/stock_fund_flow/main_force_entry'), '资金 Tab 应能请求主力入场');
assert(stockJs.includes('/api/stock_fund_flow/daily'), '资金 Tab 应继续请求个股资金日序列');
assert(stockJs.includes('/margin/signal') && stockJs.includes('/margin'), '资金 Tab 应请求两融与信号');
assert(stockJs.includes('main_net_inflow') && stockJs.includes('super_large_net_inflow') && stockJs.includes('large_net_inflow'), '主力分档应读取主力/超大单/大单字段');
assert(stockJs.includes('mStockMainForceChart') && stockJs.includes('mStockFlowChart') && stockJs.includes('mStockMarginChart'), '资金 Tab 应有三类图挂载点');
assert(stockJs.includes('主力入场判定一期仅支持 A 股') || stockJs.includes('仅支持 A 股'), '港股主力分档应显示仅支持 A 股说明');
assert(stockJs.includes('net_amount'), '个股资金净额仍优先 net_amount');
```

- [ ] **Step 2: Run test to verify it fails**

Run: `node test/test_m_detail_analysis_bind.js`  
Expected: FAIL，资金 Tab 仍只有文字列表。

- [ ] **Step 3: Implement stock flow tab**

`loadDeepTab('flow')` 渲染：

1. 主力 4 卡：最新主力、超大单、大单、近 10 日主力合计。优先 bundle `main_force_entry.data`；否则请求 `em/daily?days=60` 与 `main_force_entry?days=60`。图画主力净流入柱 + 大单净流入折线。
2. 个股资金继续解析 `data.series`，补 20 日净流入柱状图；明细默认 5 条，展开后显示流入/流出/净流入。净额优先 `net_amount`。
3. 两融请求 `/api/stock/{code}/margin` 与 `/margin/signal`。风险文案映射：`none` 未见踩踏旁证，`low` 踩踏风险偏低，`mid` 踩踏风险中等，`high` 踩踏风险偏高。双轴图：融资余额、融资净买入。
4. 港股或接口返回「主力入场判定一期仅支持 A 股」时，主力区块显示该说明，不创建空图。
5. 两融失败只影响两融卡片，并提供「重试」。

- [ ] **Step 4: Run tests to verify they pass**

Run: `node test/test_m_pa_view.js`  
Run: `node test/test_m_detail_analysis_bind.js`  
Run: `node test/test_m_stock_analysis_api_bind.js`  
Run: `node test/test_m_mobile_display_parse.js`  
Expected: 全部 PASS

- [ ] **Step 5: Commit**

仅在用户明确要求提交时执行：

```bash
git add frontend/m/js/stock.js frontend/m/css/m-pages.css test/test_m_detail_analysis_bind.js test/test_m_stock_analysis_api_bind.js
git commit -m "feat(m): add stock main-force, fund-flow and margin charts"
```

---

### Task 6: 回归核对与页面验收准备

**Files:**
- Modify: 仅修复本轮测试或三页挂载暴露的问题
- Test: `test/test_m_pa_view.js`、`test/test_m_detail_analysis_bind.js`

**Interfaces:**
- Consumes: Task 1–5 的页面与测试
- Produces: 三页脚本版本均为 `20261218d`；桌面三页无本轮 diff

- [ ] **Step 1: Write the failing test**

在绑定测试末尾追加：

```js
assert(idxHtml.includes('20261218d') && boardHtml.includes('20261218d') && stockHtml.includes('20261218d'), '三页静态资源版本应升到 20261218d');
assert(!idxHtml.includes('PaAnalysisView') && !boardHtml.includes('margin_ui.js'), '移动端不得直接引入桌面分析视图或 margin_ui.js');
```

- [ ] **Step 2: Run test to verify it fails or passes**

Run: `node test/test_m_detail_analysis_bind.js`  
若版本号尚未统一，Expected: FAIL；若 Task 2–5 已升版本，本步可直接进入 Step 4。

- [ ] **Step 3: Align cache versions and remove any desktop script includes**

三页 HTML/JS/CSS 引用统一 `?v=20261218d`。确认未引入桌面 `pa_analysis_view.js`、`market_structure_tool.js`、`margin_ui.js`。

- [ ] **Step 4: Run the mobile test set**

Run: `node test/test_m_pa_view.js`  
Run: `node test/test_m_detail_analysis_bind.js`  
Run: `node test/test_m_stock_analysis_api_bind.js`  
Run: `node test/test_m_mobile_display_parse.js`  
Expected: 全部 PASS

- [ ] **Step 5: Browser check only after user同意启动服务**

若用户同意启动本地前端，用手机视口打开：

- `/m/index_detail.html?code=000001`
- `/m/board_detail.html?code=...&kind=industry`
- `/m/board_detail.html?code=...&kind=concept`
- `/m/stock.html?code=000001`

检查首屏、折叠展开、图表是否画出。未获同意则在完成报告中写明未做浏览器验收。

- [ ] **Step 6: Commit**

仅在用户明确要求提交时执行：

```bash
git add frontend/m test/test_m_pa_view.js test/test_m_detail_analysis_bind.js
git commit -m "chore(m): bump mobile detail analysis asset versions"
```
