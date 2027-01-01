# SMC 结构事件列表 — 字段与取值说明

> **页面**：管理端 `/smc-events`（`admin/src/views/SmcEventsView.vue`）  
> **数据表**：`smc_structure_events`  
> **父文档**：`docs/features/SMC结构事件每日采集与查询_业务规则与设计.md`  
> **算法口径**：`docs/features/支撑阻力与形态识别_算法说明.md` §1.3；实现 `backend_core/analysis/smc_engine.py`  
> **用途**：对照列表列 / 详情抽屉解释含义、底层字段与枚举取值；不替代批算与入库规则全文。

---

## 1. 列表列对照（主表）

| 列表列名 | 展示内容 | 底层字段 | 说明 |
| :--- | :--- | :--- | :--- |
| 交易日 | 日期 | `trade_date` | 结构事件触发日（日线=该交易日；周线=已收盘周的周五标签日；月线=该自然月最后一个交易日） |
| 股票 | 代码 + 名称 | `code`、`name` | `market_type` 决定标的池（见筛选栏），列表本身不单独显示市场类型 |
| 结构事件 | 色标标签 + 中文副标 | `event_type`、`direction`、`event_key`、`event_key_label` | 上：`CHOCH/BOS · 看涨/看跌`；下：五类中文标签 |
| 趋势 / 偏向 | 趋势色标 + 偏向文案 | `trend`、`trend_label`、`structure_bias`、`structure_bias_label` | 趋势来自 HH/HL；偏向由其映射，单次 CHOCH/BOS **不立刻改写**偏向 |
| 破位关键价 | 价格 + 摆动点日期 | `level`、`level_date` | 被收盘有效突破/跌破的最近确认摆动高或摆动低 |
| 收盘 / 超幅 | 收盘价 + 百分比 | `close`、`excess_pct` | **超幅≠振幅**：相对 `level` 的收盘超越幅度（%） |
| 活跃 OB | 个数 + 最近一块摘要 | `active_ob_count`、`nearest_ob_direction`、`nearest_ob_low`、`nearest_ob_high` | 仅统计 `status=active`；区间为最近（近端优先）活跃 OB |
| 未补 FVG | 个数 + 最近一条摘要 | `open_fvg_count`、`nearest_fvg_direction`、`nearest_fvg_low`、`nearest_fvg_high` | 统计未完全回补（`open`/`partial`）；展示最近一条区间 |
| 口径 | 前复权 / 不复权 | `price_adjust` | 该条事件计算所用价格复权口径 |
| 操作 | 补算、详情 | — | 补算：按该标的重跑；详情：打开抽屉读 `detail` JSONB |

同一股票在同 `(trade_date, market_type, period)` 下最多 **1** 条事件（多空同时破位时取 `|excess_pct|` 更大者）。

---

## 2. 结构事件（`event_type` / `direction` / `event_key`）

### 2.1 取值枚举

| `event_key` | `event_type` | `direction` | 列表中文（`event_key_label`） | 触发条件（收盘有效破位） |
| :--- | :--- | :--- | :--- | :--- |
| `choch_bullish` | `choch` | `bullish` | 看涨性质转换 | 破位语境为 `bearish` 时上破最近摆动高 |
| `choch_bearish` | `choch` | `bearish` | 看跌性质转换 | 破位语境为 `bullish` 时下破最近摆动低 |
| `bos_bullish` | `bos` | `bullish` | 看涨结构延续 | 破位语境为 `bullish` 时上破最近摆动高 |
| `bos_bearish` | `bos` | `bearish` | 看跌结构延续 | 破位语境为 `bearish` 时下破最近摆动低 |
| `structure_shift_unconfirmed` | `bos` | `bullish` 或 `bearish` | 结构位移未确认 | 破位语境为 `neutral` 时上破高或下破低（不升格 CHOCH） |

破位语境不等于列表上的展示偏向。展示偏向在趋势为转换、震荡或信息不足时为 `neutral`；趋势为 `transition` 时，分类仍可能沿用前序空头或看多语境。细则见 §3.3。

列表标签文案规则：

- 主标签：`(event_type).upper() · 看涨|看跌`（由 `direction` 映射）
- 副标签：`event_key_label`（上表中文）

### 2.2 破位缓冲参数（判定「有效」破位）

实现常量见 `smc_engine.py`：

| 参数 | 默认值 | 含义 |
| :--- | :--- | :--- |
| `BOS_BREAK_FLOOR_PCT` | `0.005`（0.5%） | 破位缓冲下限 |
| `BOS_BREAK_ATR_FRAC` | `0.3` | 有 ATR 时缓冲取 `max(0.5%, 0.3×ATR/价位)` |
| `BOS_BREAK_MULT_UP` | `1.005` | 上破倍数下限（未给 ATR 时） |
| `BOS_BREAK_MULT_DOWN` | `0.995` | 下破倍数上限（未给 ATR 时） |

详情抽屉中的 **破位缓冲倍数** = 字段 `buffer_mult`（该次触发实际使用的上破或下破倍数）。

---

## 3. 趋势 / 偏向

### 3.1 日线 / 周线 / 月线趋势 `trend`

| `trend` | `trend_label` | 含义 |
| :--- | :--- | :--- |
| `uptrend` | 上升趋势 | HH/HL 序列主导上升 |
| `downtrend` | 下降趋势 | LH/LL 序列主导下降 |
| `transition` | 趋势转换 | 高低点结构处于切换过程，见 §3.3 |
| `range` | 震荡整理 | 无明显单边结构 |
| `insufficient` | 信息不足 | 摆动点/样本不足以判趋势 |

来源：ZigZag 摆动点上的 HH/HL/LH/LL 标注（`market_structure._trend_from_labels`）。入库的 `trend` 取触发日收盘后的整段结构结果。

### 3.2 结构偏向 `structure_bias`

| `structure_bias` | `structure_bias_label` | 映射规则 |
| :--- | :--- | :--- |
| `bullish` | 看涨 | `trend == uptrend` |
| `bearish` | 看跌 | `trend == downtrend` |
| `neutral` | 中性 | 其余趋势（转换 / 震荡 / 信息不足等） |

要点：

- `structure_bias_basis = hh_hl_trend`
- **单次 CHOCH/BOS 不会立刻改写偏向**；可出现「偏向看涨 + 当日 `choch_bearish`」等并存，表示已有性质转换迹象、大结构尚未确认翻转。
- 列表列使用上表的展示偏向。CHOCH/BOS 分类使用破位语境，见 §3.3。详情中的 `detail.last_event.structure_bias` 是该次破位语境，趋势为转换时可以与列表列不同。

### 3.3 趋势转换如何判定

日线、周线、月线共用 `market_structure._trend_from_labels`。完整算法见 `docs/features/支撑阻力与形态识别_算法说明.md` §1.3。

1. 分形默认左右各 2 根，再经 ZigZag 过滤得到摆动点；新高/新低相对前一同向极值标注为 `HH`/`LH` 或 `HL`/`LL`。
2. 只看最近 8 个摆动点。少于 4 个摆动点时为信息不足。
3. 判定顺序：
   - 最近一组为 `HH+HL`，近端仍有至少 2 个 `LH`/`LL`，且尚未连续两组高点、低点都抬高 → `transition`（`bull_pair_after_bear`）
   - 最近一组为 `LH+LL`，近端仍有至少 2 个 `HH`/`HL`，且尚未连续两组高点、低点都降低 → `transition`（`bear_pair_after_bull`）
   - 连续抬高或近 4 个标注明显偏多 → `uptrend`；连续降低或近 4 个标注明显偏空 → `downtrend`
   - 近端多头或空头计数占优 → 对应单边趋势
   - 高低点方向不一致，或只形成一组多头/空头组合 → `transition`（`mixed_legs`）
   - 其余有标注的情况 → `range`

`transition` 时列表偏向为中性。破位分类还会看 `trend_meta.reason`：

| 原因或计数 | 破位语境 | 上破摆动高 | 下破摆动低 |
| :--- | :--- | :--- | :--- |
| `bull_pair_after_bear`，或空头标注不少于 2 且多于多头 | `bearish` | `choch_bullish` | `bos_bearish` |
| `bear_pair_after_bull`，或多头标注不少于 2 且多于空头 | `bullish` | `bos_bullish` | `choch_bearish` |
| 无法判出前序多空 | `neutral` | `structure_shift_unconfirmed` | `structure_shift_unconfirmed` |

对照例子：`688291` 于 2026-06-23 收盘 63.78，上破摆动高 57.28，超幅约 11.35%。近端为 `LH`、`LL` 之后出现 `HH`、`HL`、`HH`，趋势为转换、展示偏向为中性；破位语境为 `bearish`，事件为看涨 CHOCH。详情摆动点表可核对这组标注，`detail.trend_meta.reason` 为 `bull_pair_after_bear`。

---

## 4. 价格与幅度字段

| 字段 | 列表位置 | 单位 / 类型 | 含义与计算 |
| :--- | :--- | :--- | :--- |
| `level` | 破位关键价（上行） | 价格（与 `price_adjust` 同口径） | 被突破/跌破的摆动点价格 |
| `level_date` | 破位关键价（下行） | 日期 | 该摆动点所在 K 线日期 |
| `close` | 收盘 / 超幅（上行） | 价格 | 触发日收盘价 |
| `excess_pct` | 收盘 / 超幅（下行） | 百分比，保留约 3 位小数 | `(close / level - 1) × 100`；上破多为正、下破多为负 |
| `atr` | 仅详情 | 价格 | 触发日 Wilder ATR(14) |
| `buffer_mult` | 仅详情 | 倍数 | 本次破位实际缓冲倍数 |
| `price_adjust` | 口径列 | `qfq` / `none` | `qfq`=前复权（库内 `stock_adj_factor`）；无因子则降级 `none`，**不外拉** |

排序「破位超幅|%|」按 `ABS(excess_pct)`。

---

## 5. 活跃 OB（订单块）

列表展示：`{active_ob_count} 个` + `看涨|看跌 [low–high]`（最近一块）。

| 字段 / 概念 | 取值 | 说明 |
| :--- | :--- | :--- |
| `active_ob_count` | 整数 ≥ 0 | 触发日快照中 `status=active` 的 OB 数量 |
| `nearest_ob_direction` | `bullish` / `bearish` | 最近活跃 OB 方向 → 界面「看涨/看跌」 |
| `nearest_ob_low` / `nearest_ob_high` | 价格 | 该 OB 价区下沿 / 上沿 |
| OB 来源（算法） | — | 引发 BOS/CHOCH 的冲动腿内最后反向 K（无则腿起点） |
| OB 状态（详情） | `active` / `mitigated` | 活跃 / 已缓解 |
| 合并 | `zone_merge_ratio` 默认 `0.5` | 同向重叠比例 ≥ 阈值则合并为并集带 |
| 远近 | `remote_distance_pct` 默认 `20` | mid 距现价超 20% 标 `relevance=remote` |
| 数量上限 | `MAX_ORDER_BLOCKS = 6` | 近端优先保留 |

列表的「活跃 OB」**只计 active**；详情表可含 mitigated / remote。

---

## 6. 未补 FVG（公允价值缺口）

列表展示：`{open_fvg_count} 个` + `看涨|看跌 [low–high]`（最近一条未完全回补）。

| 字段 / 概念 | 取值 | 说明 |
| :--- | :--- | :--- |
| `open_fvg_count` | 整数 ≥ 0 | 未完全回补条数（`open` + `partial`） |
| `nearest_fvg_direction` | `bullish` / `bearish` | 最近未补 FVG 方向 |
| `nearest_fvg_low` / `nearest_fvg_high` | 价格 | 缺口下沿 / 上沿 |
| 形成规则 | 三连 K 缺口 | 高度 ≥ `max(ATR×0.15, close×0.3%)`（`FVG_ATR_MULT=0.15`，`FVG_MIN_PCT=0.003`） |
| 状态（详情） | `open` / `partial` / `filled` | 未回补 / 部分回补 / 已回补 |
| 数量上限 | `MAX_FVGS = 8` | 近端优先；合并与 remote 规则同 OB |

---

## 7. 筛选栏与统计卡（非表列，但影响列表结果）

### 7.1 常用筛选参数

| 筛选项 | 请求参数 | 取值 |
| :--- | :--- | :--- |
| 周期 | `period` | `daily`（日线）/ `weekly`（周线，周五标签）/ `monthly`（月线，月末交易日标签） |
| 日期模式 | `trade_date` 或 `start_date`+`end_date` | 单日 / 区间 |
| 标的类型 | `market_type` | `CN` 个股、`CN_IDX` 指数、`CN_IND` 行业、`CN_CON` 概念、`HK` 港股 |
| 代码/名称 | `keyword` 等 | 模糊匹配代码或名称 |
| 事件类型 | `event_type` | `choch` / `bos`（空=全部） |
| 方向 | `direction` | `bullish` / `bearish` |
| 趋势 | `trend` | 见 §3.1 五类 |
| 价格口径 | `price_adjust` | `qfq` / `none` |
| 排序 | `sort_by` / `sort_order` | `trade_date` / `excess_pct` / `active_ob_count` / `open_fvg_count` / `code`；`desc`/`asc` |

统计卡点击会切换对应 `event_key` 过滤（五类与 §2.1 一致）。

### 7.2 统计卡含义

| 卡片 | 统计口径 |
| :--- | :--- |
| 总触发 | 当前筛选下事件条数；括号内多/空为 `direction` 计数 |
| CHOCH ↑ / BOS ↑ / CHOCH ↓ / BOS ↓ / 结构位移未确认 | 分别对应五类 `event_key` 计数 |

---

## 8. 详情抽屉额外字段

点击「详情」加载 `GET /api/admin/smc-events/{id}`，在列表字段之外还包括：

| 展示项 | 字段路径 | 说明 |
| :--- | :--- | :--- |
| SMC 摘要文案 | `smc_summary` | 触发日结构一句话说明 |
| ATR(14) | `atr` | 见 §4 |
| 破位缓冲倍数 | `buffer_mult` | 见 §2.2 |
| 订单块表 | `detail.order_blocks[]` | `direction`、`low`/`high`、`status`、`relevance`、`source_event`、`bar_date` 等 |
| FVG 表 | `detail.fvgs[]` | `direction`、区间、`status`、`start_date`、`end_date` 等 |
| 摆动点表 | `detail.points[]` | `date`、`kind`(high/low)、`price`、`structure`(HH/HL/LH/LL/—) |
| 趋势判定明细 | `detail.trend_meta` | 近 8 点的 `HH`/`HL`/`LH`/`LL` 计数、`last4`、`reason`（如 `bull_pair_after_bear`） |
| 破位语境偏向 | `detail.last_event.structure_bias` | 该次 CHOCH/BOS 分类所用语境；趋势为转换时可能与列表列 `structure_bias` 不同 |
| 参数快照 | `detail.params`（若有） | 计算窗口、缓冲、合并阈值等点时参数 |

`detail` 为触发日 **Point-in-Time** 快照，后续交易日不会回改历史行。

---

## 9. 与代码 / 文档索引

| 层级 | 路径 |
| :--- | :--- |
| 列表 UI | `admin/src/views/SmcEventsView.vue` |
| 管理端 API | `backend_api/admin/smc_events_admin_routes.py` |
| 查询 / 入库 | `backend_core/analysis/smc_events/storage.py` |
| 批算 | `backend_core/analysis/smc_events/batch_engine.py` |
| 事件 / OB / FVG 算法 | `backend_core/analysis/smc_engine.py` |
| 趋势 / HHHL | `backend_core/analysis/market_structure.py`、`swing_zigzag.py` |
| 业务规则全文 | `docs/features/SMC结构事件每日采集与查询_业务规则与设计.md` |
| 指数板块扩展 | `docs/features/SMC结构事件_指数与板块扩展_业务规则与设计.md` |
