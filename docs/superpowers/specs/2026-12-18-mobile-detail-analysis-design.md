# 移动端指数 / 板块 / 个股详情页深度投研补齐设计

- **日期**：2026-12-18
- **状态**：设计已确认，待审阅规格
- **范围**：`frontend/m/index_detail.html`、`frontend/m/board_detail.html`、`frontend/m/stock.html` 及其控制器与公共组件
- **不在范围**：桌面/iPad 页面、后端接口契约、新域名、构建链路

---

## 1. 目标与约束

### 1.1 目标

手机详情页补齐桌面端已有的深度投研内容与图形。当前移动端只接了基础行情、K 线和成分股；桌面端已统一接入 4 个 `*-analysis-bundle` 及对应图形。

成功标准：

1. 指数、板块、个股三页都能看到本规格列出的结论、图形和明细。
2. 三页价格行为共用一个移动端组件，不各自复制一套渲染。
3. 内容与桌面对齐；OB/FVG/SMC/成分贡献等长列表默认折叠，点开看全部。
4. 桌面/iPad 页面保持不动。
5. 继续使用移动端暗色券商风格与 `m-chart.js`。

### 1.2 约束

- 零后端改动：100% 复用现有 `/api/*`。
- 不把桌面 `PaAnalysisView`、`MarketStructureTool`、`PatternTool`、`KdeLevelsTool`、`GannTrendTool`、`margin_ui.js` 直接搬进 `/m/`。
- `/api/analysis/*` 继续走登录态；`m-api.js` 已将 `/api/analysis/` 列为需鉴权前缀。
- 测试文件放在 `.\test`。
- 缓存刷新沿用 `?v=` 查询参数。

### 1.3 已确认展示口径

内容与桌面对齐：结论、图形、列表都有。长列表默认只露前 5 条，并提供「展开全部」。

---

## 2. 方案选择

采用移动端原生公共组件：

- 新建 `frontend/m/components/m-pa-view.js`，消费四个 bundle 的同一套价格行为字段。
- 三页控制器只负责拉数、挂载和页面特有区块。
- 不采用「直接复用桌面分析 JS」或「内嵌桌面详情页」。

---

## 3. 架构

```text
frontend/m/
├── components/
│   ├── m-pa-view.js          # 新增：环境研判 + 广度/贡献 + 波段/SMC 图 + 形态 + 关位/江恩
│   ├── m-chart.js            # 复用：ECharts 封装
│   └── m-ui.js               # 复用：骨架/空态/错误
├── js/
│   ├── index_detail.js       # 改：基准日工具条 + index-analysis-bundle
│   ├── board_detail.js       # 改：detail/斜率/资金/门控 + 行业或概念 bundle
│   └── stock.js              # 改：交易计划/四策略/RS/PA + 资金图 + 两融
├── index_detail.html
├── board_detail.html
└── stock.html
```

数据流：

1. 页面读取 URL 参数（代码、名称、板块类型）。
2. 先渲染现有报价/K 线，避免首屏空白。
3. 并行请求页面特有接口与对应 bundle。
4. 页面特有区块自行渲染；价格行为交给 `MPaView.render(container, data, options)`。
5. 任一请求失败只影响对应卡片。

`MPaView` 对外接口：

```js
window.MPaView.render(containerEl, bundleData, {
  assetType: 'index' | 'industry_index' | 'concept_index' | 'stock',
  showSectorContrib: boolean,  // 仅大盘指数为 true
  foldLimit: 5
})
```

`bundleData` 使用接口 `data` 对象，不要求页面先拆字段。组件内部兼容：

- 指数/板块 bundle：`market_view`、`breadth`、`leaders`、`sector_contrib`、`levels`、`pattern`、`swing`、`gann`
- 个股 bundle：同样读取 `levels`、`pattern`、`swing`、`gann`；个股页不渲染 `market_view` / `breadth`（个股 bundle 本身不含这两块）

子块成功判定：`section.ok === true`。失败时显示 `section.error`，缺省文案为「该分析暂不可用」。

---

## 4. 公共价格行为组件

### 4.1 渲染顺序

1. 环境研判卡（仅当 `market_view` 存在）
2. 成分广度与贡献（仅当 `breadth` 存在；`showSectorContrib` 为 true 时再渲染行业贡献）
3. 波段与趋势（含 SMC）
4. 形态识别
5. 关位定攻防（KDE 支撑/阻力 + 江恩）

### 4.2 环境研判

读取 `market_view`：

- `ok`、`bias`、`bias_label`、`summary`、`bullets`
- 展示结论：偏多 / 中性 / 偏空
- `bullets` 覆盖日线结构、形态短线偏向、江恩、近端支撑与阻力
- 页脚保留桌面口径说明：环境对照结论，非买卖或仓位建议

### 4.3 广度与贡献

`breadth.available === true` 时展示：

- 成分 / 有行情、上涨、下跌、平盘、上涨占比、涨跌中位数
- 若有 `official_up_count` / `official_down_count`，一并展示

`leaders.available === true` 时展示涨幅前列、跌幅前列。默认各 5 条，可展开。点击跳转 `m/stock.html?code=`。

`sector_contrib.available === true` 时展示行业、家数、额权涨跌、近似贡献。默认 5 条，可展开。保留「非官方指数权重」免责声明。

广度不可用时显示 `breadth.reason`，不隐藏后续价格行为。

### 4.4 波段与 SMC 图

读取 `swing.payload` 或 `swing.data`：

- `market_structure`：日线趋势
- `weekly`：周线趋势
- `market_structure.smc`：`summary`、`order_blocks`、`fvgs`、事件链

图形：

- 用结构结果中的收盘序列画折线；若 payload 无独立 bars，则回退页面已加载的日 K 收盘价
- 在图上用水平带标出活跃 OB / 未补 FVG 的 `[low, high]`
- 图表走 `m-chart.js`，高度约 240px，支持读数与全屏

列表默认折叠到 5 条：

- SMC 事件链
- 活跃 OB
- FVG
- 日线 / 周线 SMC 事件记录

事件文案使用中文：CHOCH / BOS / 看涨 / 看跌，不直接把英文键作为主文案。

### 4.5 形态识别

读取 `pattern.items`（或 `pattern.payload.items`）与 `pattern.tactical`。

展示：

- 形态结论与短线偏向
- 关键价位
- 命中条数、失效条数、基准日

形态列表默认 5 条，可展开。

### 4.6 关位与江恩

`levels.data`（或 `levels.payload.data`）：

- 近端支撑 `nearest_support`
- 近端阻力 `nearest_resistance`
- `support_levels` / `resistance_levels` 默认各 5 条

`gann.payload` 或 `gann.data`：

- 江恩偏向、摘要、关键角度/扇区说明
- 下行扇结论进入环境研判 bullets，关位区再给可读摘要

---

## 5. 指数详情页

保留现有报价卡、日 K、关键指标表。

页面自上而下：

1. 报价卡
2. 工具条：基准日（可选日期）、刷新、实时分析
3. 日 K
4. `MPaView`（`assetType=index`，`showSectorContrib=true`）
5. 关键指标表

接口：

```text
GET /api/analysis/index-analysis-bundle?code={code}&date={YYYY-MM-DD}&use_realtime={true|false}
```

规则：

- 未选基准日且未开实时：不传 `date`，`use_realtime=false`
- 选了基准日：传 `date`，强制 `use_realtime=false`
- 点「实时分析」：`use_realtime=true`，不传历史 `date`
- 刷新：按当前工具条状态重拉 bundle

权限失败（401/403）时，工具条下方显示「无指数分析权限或未登录」，报价和 K 线仍保留。

---

## 6. 板块详情页

当前页只有名称、估算涨跌、文字资金流和成分股，整页无图形。补齐后自上而下：

1. 名称与真实行情（优先 `detail.change_percent`，否则保留估算涨跌）
2. 短线角色：龙头、中军；斜率走弱判断（读取 detail 中的斜率/环境字段，如 `sector_slope`、短窗斜率、走弱说明；有则展示，无则显示「暂无斜率结论」）
3. 斜率走势图：`GET /api/market/{industry|concept}_board/{code}/sector_slope_series?days=60&windows=5,10,20,60,120`
4. 资金流向：`GET /api/board_fund_flow/daily?board_code=&board_kind=&board_code_source=&days=20`  
   近 20 日 `main_net_inflow` 柱状图 + 可展开明细（日期、主力净流入）
5. 门控：`GET /api/board_gate/daily?board_code=&board_kind=&board_code_source=`  
   展示短线状态、中长线状态、冲突动作、资金阶段、走势、板 RS、估值分位；无快照时提示日终闸门尚未生成
6. 价格行为：行业 `GET /api/analysis/industry-index-analysis-bundle?board_code=`，概念 `GET /api/analysis/concept-index-analysis-bundle?board_code=`，再交给 `MPaView`（`showSectorContrib=false`）
7. 成分股列表（保留现有分批加载）

`kind` 仍从 URL 的 `kind` / `board_kind` / `board_type` 读取，非 `concept` 一律按行业。

板块页需引入 `echarts.min.js` 与 `m-chart.js`（当前板块 HTML 未引入）。

detail 接口：

```text
GET /api/market/{industry|concept}_board/{code}/detail?include_roles=true&board_code_source=tonghuashun
```

角色字段：`leaders`、`mids`、`leader`、`mid`。龙头/中军默认展示名称、代码、涨跌幅；超过 5 条可展开。

---

## 7. 个股详情页

保留：报价头、分时/日周月 K、财务 Tab、资讯 Tab、底部操作栏。

### 7.1 策略诊断 Tab

改为按顺序渲染：

1. **综合交易计划**  
   优先使用 `GET /api/analysis/stock-analysis-bundle` 返回的 `trade_plan.plan`。  
   若 bundle 成功但 `trade_plan.ok !== true`，再 `POST /api/analysis/stock-integrated-trade-plan`，body 为 `{ code, date }`。  
   展示：短线立场、中长线立场、交易资格/主策略、观察区 `short_term.entry_zone`、失效参考 `short_term.stop_zone`、压力/止盈 `short_term.take_profit`、盈亏比 `plan_rr` 或 `structure_rr`、信心 `confidence`、`smc_notes` 软增强/降级提示、免责声明。

2. **四策略卡片**  
   读取 bundle `strategy`。固定顺序：RPE、SBBR、GMS、URT。  
   每张卡展示策略名、得分/信号、一句结论，并链到：
   - `stock_rpe_trace.html`
   - `stock_sbbr_trace.html`
   - `stock_gms_trace.html`
   - `stock_urt_trace.html`  
   链接带当前 `code`、`name`。

3. **RS Rating**  
   读取 bundle `rs.data`：大号 `rs_rating`、`strength_label`、`coverage_ratio`、`universe_size`，以及 `roc_63` / `roc_126` / `roc_189` / `roc_252` 四宫格。入口：`stock_rs_trace.html`。  
   `rs.ok !== true` 时显示 `rs.error`。

4. **价格行为**  
   `MPaView.render(..., { assetType: 'stock', showSectorContrib: false })`。

原简化「技术面与交易建议 / 多策略命中一览」不再作为诊断 Tab 主内容。底部「策略追溯」抽屉保留。

bundle 请求：

```text
GET /api/analysis/stock-analysis-bundle?code={code}&use_realtime=false
```

港股：RS 仍可由 bundle 返回；主力分档若接口声明仅支持 A 股，资金 Tab 显示该说明，不画空图。

### 7.2 资金流向 Tab

1. 主力分档  
   优先 bundle `main_force_entry.data`；不足时再请求：
   - `GET /api/stock_fund_flow/em/daily?code=&days=60`
   - `GET /api/stock_fund_flow/main_force_entry?code=&days=60`  
   展示 4 卡：最新主力净流入、超大单、大单、近 10 日主力合计。  
   图形：主力净流入柱状图 + 大单净流入折线图。

2. 个股资金  
   继续使用 `/api/stock_fund_flow/daily?code=&days=20` 的 `data.series`。  
   补 20 日净流入柱状图；明细默认 5 条，展开后显示流入、流出、净流入。字段优先 `net_amount`，兼容 `main_net_inflow` / `net_inflow`。

3. 两融  
   - `GET /api/stock/{code}/margin`
   - `GET /api/stock/{code}/margin/signal`  
   展示风险徽章（未见踩踏旁证 / 偏低 / 中等 / 偏高）和双轴图：融资余额、融资净买入。无数据时显示空态，不影响其他资金卡片。

---

## 8. 失败、空态与加载

- 每个新区块独立骨架屏。
- 网络失败：该卡片显示错误和「重试」，重试只重拉该卡片数据源。
- bundle 整体失败：价格行为区域显示错误；页面其他已成功区块保留。
- 子分析失败：只替换该子块。
- 列表为空：显示「暂无」，不渲染空图。
- 不在移动端新增管理端采集、导入、重算按钮。

---

## 9. 测试

在 `.\test` 新增前端绑定测试，至少覆盖：

1. `m-pa-view.js` 能从指数 bundle 夹具渲染环境结论、广度、SMC 折叠列表。
2. 折叠默认 5 条，展开后条数等于完整列表。
3. 指数页请求 `index-analysis-bundle`，并包含基准日/实时参数拼接。
4. 板块页按 `kind=concept` 走概念 detail、斜率、bundle；行业走行业对应接口；请求 `include_roles=true`、`board_fund_flow/daily`、`board_gate/daily`。
5. 个股诊断 Tab 请求 `stock-analysis-bundle`，渲染交易计划、四策略、RS、PA 挂载点。
6. 个股资金 Tab 请求主力分档与两融接口，并包含柱状/折线挂载点。
7. 子块 `ok=false` 时只出现该块错误文案。

有本地服务时，再用手机视口检查三页首屏、折叠展开和图表是否画出。启动完整应用前需先征得同意。

---

## 10. 非目标

- 不改桌面 `index_detail.html` / `board_detail.html` / `stock.html` / `analysis.html`
- 不新增后端聚合接口
- 不在本轮做 PDF 导出、桌面端「加入观察」全套操作
- 不把移动端分析频道 `m/analysis.html` 一并重做
