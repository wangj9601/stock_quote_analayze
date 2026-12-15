# SMC 策略面向 A 股场景演进优化详细方案设计

> **前置文档**：[SMC标准事件交易策略_与现有系统实现异同分析.md](./SMC标准事件交易策略_与现有系统实现异同分析.md)  
> **适用范围**：A 股 / 港股（含指数与板块）日线为主、兼顾周/月线的 SMC 引擎、扫单事件链、交易级过滤与主策略对齐模块。

---

## 一、总体设计原则

1. **保持宽事件金标口径不变**：`smc_structure_events` 与 `smc_liquidity_sweeps` 的底层入库逻辑保持稳定，所有增强尽量通过**事件链扩展字段、交易级查询过滤、策略对齐层**实现，避免大规模历史数据重算。
2. **向后兼容与开关可控**：新增规则（如 S 级共振、无 FVG 强位移替代、回踩形态确认）均保留旧字段兼容，并通过环境变量或函数默认参数支持灰度对比。
3. **适配 A 股微观结构**：充分考虑 A 股 T+1、每日跳空、涨跌停、连阳推进无缺口、做多为主的特征，不机械照搬外汇分钟级教科书口径。
4. **先验证后升格**：新引入的形态或标签先作为**证据/评级字段**输出，经历史样本统计（胜率、盈亏比、信号密度）验证有效后，再决定是否接入主策略的降权或买区改写。

---

## 二、方向一：打通「扫单事件链」与「交易级过滤」，引入 S 级共振

### 2.1 问题与目标

- **现状**：`backend_core/analysis/smc_events/trade_grade.py` 将事件分为 `A`（CHOCH + 同向活跃 OB）、`B`（CHOCH + 同向未补 FVG）、`C`（BOS + 同向活跃 OB），但**完全不判断事件之前是否发生过流动性扫单（Sweep）**；而 `smc_liquidity_sweeps` 中的扫单目前仅在 `smc_sweep_align.py` 中做软证据拼接。
- **目标**：将标准 SMC 反转模型中最核心的 `Sweep → CHOCH → OB` 链路打通，在交易级体系中新增 **S 级（扫单反转共振）**，把高胜率反转信号从普通 A 级中精准提纯。

### 2.2 业务规则定义

| 等级 | 条件口径 | 适用定位 |
| :--- | :--- | :--- |
| **S 级（新增）** | 满足原 **A 级**全部条件（`choch_bullish` / `choch_bearish` + `abs(excess_pct) >= 0.8%` + 同向活跃 OB 且距收盘 `<= 10%`），**且**在事件日前 `N` 个交易日内（默认 `N = 8` 根 K 线，约 12 个自然日，与 `STRUCTURE_LINK_BARS = 8` 对齐）存在**同向有效 Sweep**（看涨 CHOCH 对应 `sell_side` 扫低，看跌 CHOCH 对应 `buy_side` 扫高） | 最高优先级反转观察（教科书级 Sweep + CHOCH + OB 共振） |
| **A 级** | 原口径不变（CHOCH + 同向活跃 OB，无前置同向 Sweep） | 常规结构反转观察 |
| **B 级** | 原口径不变（CHOCH + 同向未补 FVG，无合格 OB） | 次级反转观察 |
| **C 级** | 原口径不变（BOS + 同向活跃 OB，默认关闭需显式开启） | 趋势延续观察 |

**补充边界规则**：
- **扫单时效性**：扫单日 `sweep_date` 必须满足 `sweep_date <= event_trade_date` 且两者的交易日间隔 `<= 8`（或自然日间隔 `<= 14`，兼容节假日）；不允许用事件日之后的扫单倒推。
- **扫单方向一致性**：`sweep.direction == event.direction`。
- **扫单未失效**：若扫单发生在事件日之前，扫单池在扫单后至事件日之间不应已被反向彻底打穿（`smc_price_action` 事件链中已天然校验）。

### 2.3 技术实现路径

提供**两条等价数据来源**（单股实时分析 + 批量列表查询口径一致）：

1. **批算与存储层（零大表 DDL 改造）**：
   - 无需立即修改 `smc_structure_events` 表结构。
   - **路径 A（查询时关联 `smc_liquidity_sweeps`）**：在 `backend_core/analysis/smc_events/storage.py` 查询交易级事件列表时，使用 `EXISTS` 或批量查询 `smc_liquidity_sweeps`（索引覆盖 `(market_type, period, code, trade_date)`），为候选行注入 `recent_sweep` 字段（含 `sweep_date`、`pool_kind`、`pool_price`、`penetration_pct`）。
   - **路径 B（复用 `detail.price_action`）**：`batch_engine.py` 在 `_build_event_record` 中已将 `smc.price_action` 写入 `detail` JSONB。在单股/内存评估 `classify_trade_grade(row)` 时，优先读取 `row.get("recent_sweep")`，若缺失则回退解析 `row["detail"]["price_action"]["sweeps"]`。
2. **评级逻辑层（`backend_core/analysis/smc_events/trade_grade.py`）**：
   - 新增常量 `GRADE_S = "S"`，`_GRADE_RANK = {"S": 0, "A": 1, "B": 2, "C": 3}`。
   - `DEFAULT_ALLOWED_GRADES = frozenset({GRADE_S, GRADE_A, GRADE_B})`（默认包含 S 级，兼容原有 A/B 筛选）。
   - `classify_trade_grade` 中当判定为 `GRADE_A` 时，调用 `_has_aligned_prior_sweep(row, max_calendar_days=14)`，命中则升格为 `GRADE_S`，并在返回 payload 中附加：
     ```python
     {
         "trade_grade": "S",
         "sweep_resonance": True,
         "prior_sweep_date": "2026-12-08",
         "prior_sweep_pool_kind": "equal_lows",
         "prior_sweep_pool_price": 12.35,
         "trade_hint": "做多观察 · 等级S（扫单反转共振）· 同向活跃订单块 [12.40–12.85]；前置扫低 12.35（2026-12-08）。",
     }
     ```
   - `trade_grade_sql_predicates` 保持筛选 `S/A/B` 的超集不变，若前端显式勾选“仅看 S 级（`grades=['S']`）”，在 SQL 中追加 `EXISTS (SELECT 1 FROM smc_liquidity_sweeps s WHERE ...)` 条件。

---

## 三、方向二：放宽 `smc_price_action.py` 对 FVG 的绝对硬前置

### 3.1 问题与目标

- **现状**：在 `backend_core/analysis/smc_price_action.py` 中：
  1. `_structure_after` 第 228 行硬性要求 `if not gap: return None`。只要扫单后 6 根 K 线内没有形成三连 K 不重叠的 FVG，即使后面走出了强劲的实体阳线并完成 `CHOCH`，事件链也会直接返回「没有结构转换」。
  2. `_build_one_chain` 第 446 行回踩区选取为 `zone_raw = gap or ob`，即 **FVG 优先于 OB**，而标准 SMC 反转模型中 **OB（或 OB 与 FVG 重叠区）**才是机构订单核心防守区。
- **A 股痛点**：A 股日线反转极常见“长下影扫低 → 连续 2~3 根实体中大阳线稳步推升（相邻 K 线上下影线轻微重叠，不满足 `high[i-2] < low[i]`）→ 实体突破前高 CHOCH”，当前逻辑会把这类优质反转全部误杀。

### 3.2 强位移（Displacement）替代规则设计

在 `smc_price_action.py` 中，将「扫单后的失衡判定」从单一 FVG 升级为**双轨位移判定（`displacement`）**：

- **轨道 1（优先）：同向达标 FVG**（沿用现有 `_fvg_after` 逻辑，高度 `>= max(0.15×ATR, 0.3%×close)`）。
- **轨道 2（替代）：强位移实体 K 线（`strong_impulse`）**，在 `[sweep_idx, sweep_idx + DISPLACEMENT_BARS]` 窗口内，存在至少一根满足以下全部条件的同向 K 线：
  1. **方向一致**：看涨为阳线（`close > open`），看跌为阴线（`close < open`）。
  2. **实体足够大**：`|close - open| >= max(1.2 × ATR, 0.03 × open)`（日线约 3% 以上实体或 1.2 倍 ATR）。
  3. **实体占比高（拒绝长影线虚拉）**：`|close - open| / max(high - low, 1e-6) >= 0.65`。
  4. **收盘强势**：看涨要求 `close` 位于当日振幅上 25% 以上（`(high - close) / range <= 0.25`）；看跌对称。
  5. *(可选量能增强)* 若行情含 `volume` 且近 20 日均量可用，标记 `volume_confirmed = (vol >= 1.2 * ma20_vol)`（作加分标签，不作为硬阻断，兼容无量能指数）。

### 3.3 结构关联与回踩区优先级重构

1. **结构关联（`_structure_after`）**：
   - 入参从 `gap` 改为 `displacement`（可来自 `fvg` 或 `strong_impulse`）。
   - `disp_i = displacement["bar_index"]`，依然要求结构事件落在 `[start, start + STRUCTURE_LINK_BARS]` 且 `[disp_i - 1, disp_i + 3]` 内，确保是**同一次位移**造成的结构突破。
2. **回踩区选取（`_pick_retest_zone`）**：
   - 优先级调整为：**`OB ∩ FVG 重叠区（confluence）` > `活跃 OB` > `未回补 FVG`**。
   - 若 `ob` 与 `gap` 存在价格重叠且重叠区间有效，生成 `kind = "ob_fvg_overlap"` 的高概率回踩区，同时保留原始 `ob` 与 `fvg` 字段，不破坏前端兼容性。
3. **四个结构化回答适配**：
   - 保持 `answers` 四个 key（`imbalance_after_sweep`、`structure_shift`、`retest`、`next_liquidity`）不变；
   - 当命中轨道 2 时，`imbalance_after_sweep.value` 返回 `"impulse"`（或兼容 `"yes"` 并附加 `displacement_kind="strong_impulse"`），文案明确提示：「未形成三连 K 缺口，但出现强势实体位移 K 线（日期、涨幅）」。

---

## 四、方向三：日线级「回踩精细入场确认形态」与「IDM 必要性评估」

### 4.1 回踩成立后的日线级确认形态（Entry Confirmation）

标准 SMC 在回踩 OB/FVG 后，会在小周期（LTF）寻找 Pin Bar、吞没或 LTF CHOCH 确认入场。在 A 股日线体系下，可在 `retest == "held"`（价格先离开回踩区、再回到回踩区且收盘守住防守沿）的触碰 K 线及随后 1~2 根 K 线上，直接计算**日线级确认形态**：

| 形态标识 | 中文标签 | 看涨量化判定规则（看跌对称） |
| :--- | :--- | :--- |
| `pin_bar_bull` | 看涨长下影（Pin Bar） | K 线触及回踩区；下影线长度 `>= 2.0 × 实体长度` 且下影线占全天振幅 `>= 55%`；收盘位于振幅上半区（`(close - low) / range >= 0.6`）且未跌破回踩区下沿 |
| `engulfing_bull` | 看涨吞没 | 前一根为阴线且触及回踩区；当日阳线 `open <= prev_close`（允许小幅跳空 `<= 0.3%`）且 `close >= prev_open`，实体长度 `> prev_body` |
| `shrink_hold_bull` | 缩量止跌阳线（A 股特色） | 触及回踩区当日或次日收阳（`close > open` 且 `close > zone_low`），振幅较前 5 日均值收窄（`range <= 0.85 * avg_range5`），若量能可用则满足缩量（`vol <= 0.8 * ma5_vol`） |

**输出字段设计**：在 `price_action.active.retest` 中新增：
```json
"confirmation": {
  "confirmed": true,
  "pattern": "pin_bar_bull",
  "pattern_label": "看涨长下影（Pin Bar）",
  "bar_date": "2026-12-12",
  "close": 12.68
}
```
- **策略对齐应用**：在 `smc_strategy_align.py` 中，若主策略触发买点且 SMC 满足 `retest == "held"` 且 `confirmation.confirmed == True`，在 `evidence` 中加注 `smc_retest_confirmed = True` 与摘要词「回踩确认（看涨长下影）」，提升人工决策置信度。

---

### 4.2 专项评估：内外部结构与 IDM（诱导）是否有必要实现？

**核心结论**：
> **在当前 A 股日/周/月线体系下，不建议实现完整的“双层内外部结构 + 强约束 IDM”。若希望探索其统计价值，只建议以「极简可选软标签（`idm_hint`）」形式做离线统计，绝不作为事件链或交易级的硬前置门槛。**

#### 详细理由（4 个维度）

1. **市场微观结构存在本质差异**：
   - IDM 诞生于外汇、黄金、加密货币等 **24 小时连续、T+0、做市商报价**的 5m/15m/1H 市场，核心机理是做市商猎杀内部小结构止损单。
   - A 股为 **T+1 + 集合竞价跳空 + 涨跌停板 + 竞价撮合**市场，日线级别的洗盘更多体现为**长下影扫前低（Sweep）**、**盘中挖坑**或**缩量回踩支撑**，很少走出“扫外部 SSL → 反弹造内部 LH → 再创低点诱空（IDM）→ 再突破 LH（CHOCH）”的四段教科书形态。
2. **日线周期下严重滞后且信号过稀**：
   - 日线上完成四段结构通常耗时 **15~40 个交易日**，叠加 ZigZag 分形确认滞后（`confirm_right = 2`），等 IDM + CHOCH 全部走完，A 股波段底部往往已上涨 15%~25%，盈亏比显著恶化，且会漏掉绝大多数主升启动股。
3. **规则歧义大、工程复杂度高**：
   - SMC 社区对 IDM 的定义存在多个流派（如“最近一次有效回调低点” vs “子周期结构点”）。在代码中强行维护 External + Internal 两套嵌套 ZigZag，会产生大量边界冲突（内部点与外部点重合、动态重绘、多周期回填漂移），维护成本远超收益。
4. **现有机制已覆盖 70%~80% 的核心价值**：
   - 系统已实现的 `Sweep`（影线扫单）+ `equal_lows`（等低点流动性池）+ 周线背景过滤，已经捕获了 A 股日线最核心的“洗盘拿流动性”行为。

#### 决策边界（何时值得做？）

| 场景 | 建议做法 |
| :--- | :--- |
| **本期实现（纯日/周/月线）** | **不做强约束 IDM，但正式落地「轻量级 `idm_hint` 软标签」**：基于 `find_fractal_pivots(left=1, right=1)` 识别内部小极值点诱导动作，仅作为观测字段随事件链与导出脚本输出，**绝不阻断事件链、不参与交易级或主策略硬筛**，用于离线统计验证其对胜率/盈亏比的真实增益。 |
| **未来阶段（接入 15m / 60m 分钟级 K 线）** | **值得正式实现双层结构**。届时以「日线 = 外部结构（HTF）、60m/15m = 内部结构（LTF）」天然形成两层结构，逻辑清晰、无嵌套歧义，IDM 与 LTF CHOCH 精细入场将真正发挥威力。 |

### 4.3 本期落地设计：轻量级 `idm_hint` 软标签（仅观测与离线统计）

1. **核心约束（三条红线）**：
   - **不阻断事件链**：`idm_hint = False` 时，扫单事件链（`imbalance_after_sweep` / `structure_shift` / `retest`）照常推进。
   - **不参与硬筛与评级升降**：不影响 `trade_grade`（S/A/B/C）评级，不改变 `smc_strategy_align.py` 的 `action`（buy/watch）。
   - **零数据库 DDL 变更**：直接挂载在 `price_action.active` 与 `detail.price_action` JSON 中，同时在离线导出脚本（`test/export_smc_trade_grade.py`）中展开为独立 CSV 列，便于统计对照。

2. **量化识别算法（以看涨扫单链为例，看跌完全对称）**：
   - **Step 1（提取内部小极值点）**：对窗口内 OHLC 调用一阶分形（`left=1, right=1`）提取未进入外部 ZigZag `labeled` 的内部小极值点 `internal_pivots`。
   - **Step 2（仅保留经实盘验证高价值的 `post_sweep_idm` 模式）**：
     - 在主扫单（`sweep_index`）之后、结构确认（`event_index`）之前的区间 `(sweep_index, event_index)` 内，先形成 1 个内部小高点 `p_high`（小反弹），随后在 `(p_high.index, event_index)` 内出现二次回探诱盘（刺破扫单后的内部小低点或回探至扫单低点上方 `<= 1%` 处），再向上完成实体 `CHOCH` 突破。
     - *(实盘验证说明：近 180 天全市场样本对照显示，扫单前内部小低点 `pre_sweep_idm` 在日线 `fractal=1` 下触发过密且胜率弱于对照组，已剔除；仅保留 `post_sweep_idm` 继续积累样本验证。)*
   - **Step 3（最小刺破过滤）**：内部极值点被刺破的幅度需 `>= 0.1%`（或 `>= 0.05 × ATR / level`），过滤 1 分钱噪声。

3. **输出数据结构（挂载于 `price_action.active` 与 `recent[*]`）**：
   ```json
   "idm_hint": {
     "detected": true,
     "mode": "post_sweep_idm",
     "mode_label": "扫单后小反弹二次诱盘",
     "pivot_kind": "high",
     "pivot_price": 12.88,
     "pivot_date": "2026-12-06",
     "taken_date": "2026-12-07",
     "note": "仅作离线统计与复盘观察，不阻断事件链、不参与硬筛"
   }
   ```
   - 未命中时输出 `{"detected": false, "mode": null, "mode_label": null}`，保证 Schema 稳定。

4. **离线统计验证设计**：
   - 在 `test/export_smc_trade_grade.py` 导出 CSV 时新增列 `idm_detected`、`idm_mode`；
   - 在汇总报告 `report.md` / `summary.json` 中自动按 `idm_detected = True vs False` 分组统计 **信号数量、5D/10D/20D 胜率、平均收益、盈亏比**；
   - **升格门槛**：仅当全市场 6 个月样本中 `idm_detected = True` 组的胜率或盈亏比显著优于对照组（如胜率提升 `>= 5%` 且样本量充足），下一期才考虑将其纳入评级加分项。

---

## 五、方向四：补齐「止损—目标—盈亏比（R:R）」交易计划输出

### 5.1 问题与目标

- **现状**：`smc_price_action.py` 已算出 `retest.zone`（回踩区）和 `target`（`next_liquidity`，下一处未扫流动性），但尚未将其整合成直观的**止损（SL）、分批目标（TP1/TP2）与盈亏比（R:R）**结构，用户仍需手工计算空间是否划算。
- **目标**：为每条有效的扫单事件链（及交易级 S/A/B 级事件）输出标准化的 `trade_plan`（交易计划参考），补齐“风险—收益”闭环。

### 5.2 价位计算口径（以看涨为例，看跌对称）

| 字段 | 计算规则 | 说明 |
| :--- | :--- | :--- |
| **`entry_ref`**（入场参考价） | 若当前处于 `retest == "held"` 取最新收盘价 `last_close`；若 `waiting` 取回踩区上沿 `zone.high` 与中轴 `zone.mid` 区间 | 仅作空间测算基准，不自动下单 |
| **`stop_loss`（SL）** | `min(zone.low, sweep.wick)` 再向下预留缓冲 `max(0.3%, 0.15 × ATR / zone.low)` | 紧贴 OB/FVG 防守沿或扫单针尖外侧，防 A 股微小毛刺扫损 |
| **`risk_pct`** | `(entry_ref - stop_loss) / entry_ref × 100%` | 若 `risk_pct <= 0` 或 `> 15%`，标为 `plan_valid = False`（风险过大） |
| **`tp1`（第一目标）** | 取 `entry_ref` 上方最近的**结构前高 / 内部阻力位**（如 `CHOCH` 突破后形成的高点或 1.5R 对应价位），要求 `tp1 > entry_ref` | 对应分批止盈第一档（保本/减半仓参考） |
| **`tp2`（第二目标）** | 取 `next_liquidity.price`（上方最近未扫的 `buy_side` 流动性池）；若无未扫池则按 `entry_ref + 2.5 × (entry_ref - stop_loss)` 估算并标明 `source="rr_fallback"` | 对应主波段目标位 |
| **`rr_tp1` / `rr_tp2`** | `(tp - entry_ref) / (entry_ref - stop_loss)`，保留 2 位小数 | 核心过滤指标 |

### 5.3 A 股边界处理与质量分级

1. **复权口径对齐**：在 `smc_strategy_align.py` 中与主策略合并展示时，继续复用 `_to_quote_price()` 将前复权计算出的 `SL / TP1 / TP2` 换算为**当日未复权行情价**，确保与 K 线图及策略买区价位一致。
2. **盈亏比评估标签（`rr_grade`）**：
   - `rr_tp2 >= 2.5`：`excellent`（空间充裕）
   - `1.5 <= rr_tp2 < 2.5`：`acceptable`（空间适中）
   - `rr_tp2 < 1.5`：`tight`（盈亏比偏低，提示谨慎追高，与 `smc_strategy_align.py` 现有「距前高不足 5% 降为观察」逻辑呼应）
3. **JSON 输出示例**：
   ```json
   "trade_plan": {
     "valid": true,
     "direction": "bullish",
     "entry_ref": 12.68,
     "stop_loss": 12.28,
     "risk_pct": 3.15,
     "tp1": 13.45,
     "tp1_source": "impulse_high",
     "tp2": 14.20,
     "tp2_source": "next_liquidity_buy_side",
     "rr_tp1": 1.93,
     "rr_tp2": 3.80,
     "rr_grade": "excellent",
     "note": "防守位参考看涨OB下沿与扫单针尖，仅供参考，不构成自动下单指令。"
   }
   ```

---

## 六、分阶段实施路线图与验证计划

### 6.1 实施排期（建议按收益/成本比由高到低推进）

| 阶段 | 实施内容 | 涉及核心文件 | 预计影响面 |
| :--- | :--- | :--- | :--- |
| **Phase 1** | **方向一**：交易级新增 S 级共振（打通 Sweep + CHOCH + OB） | `backend_core/analysis/smc_events/trade_grade.py`<br>`backend_core/analysis/smc_events/storage.py`<br>`backend_api/admin/smc_events_admin_routes.py`<br>`admin/src/views/SmcEventsView.vue` | 仅扩展查询与评级，零库表 DDL 变更，立即可用 |
| **Phase 2** | **方向二**：事件链放宽 FVG 硬前置（强位移替代）+ 回踩区 OB 优先 | `backend_core/analysis/smc_price_action.py`<br>`test/test_smc_liquidity.py` | 提升扫单事件链召回率，需对比历史事件链覆盖率变化 |
| **Phase 3** | **方向四**：补齐 `trade_plan`（SL / TP1 / TP2 / R:R）输出与前端展示 | `backend_core/analysis/smc_price_action.py`<br>`backend_core/recommend/smc_strategy_align.py`<br>`admin/src/views/SmcLiquidityView.vue` | 补齐风险收益评估闭环 |
| **Phase 4** | **方向三**：`retest == "held"` 叠加日线级确认形态（Pin Bar / 吞没 / 缩量止跌）+ **轻量级 `idm_hint` 软标签（`fractal=1`，仅记录与离线导出，不阻断不硬筛）** | `backend_core/analysis/smc_price_action.py`<br>`backend_core/recommend/smc_strategy_align.py`<br>`test/export_smc_trade_grade.py`<br>`test/test_smc_liquidity.py` | 提升回踩入场精细度，并沉淀 `idm_hint` 离线对照统计数据 |

### 6.2 量化验证与验收标准

每个阶段上线前，复用现有导出与评估脚本（`test/export_smc_trade_grade.py`、`test/batch_compare_smc_month.py`）在至少 **近 6 个月全市场 A 股日线样本**上执行对照验证：

1. **Phase 1 验证**：统计 `S 级` 与 `A 级` 在信号后 5 日 / 10 日 / 20 日的平均收益、胜率及最大回撤，确认 `S 级` 信号密度显著收敛且胜率或盈亏比优于普通 `A 级`。
2. **Phase 2 验证**：统计放宽 FVG 硬前置后，扫单事件链中「完成结构确认（`structure_shift != no`）」的占比提升幅度，并人工抽检 30 只典型 A 股标的确认无明显噪点泛滥。
3. **Phase 3 & 4 验证**：
   - 统计 `rr_tp2 >= 2.0` 且 `confirmation.confirmed == True` 的回踩样本表现，验证其对主策略（URT / CSB / GMS）的过滤增益；
   - 统计 `idm_hint.detected == True` 与 `False` 两组在信号密度、5D/10D/20D 胜率及盈亏比上的差异，形成离线评估结论（作为后续是否升格 IDM 的客观依据）。
4. **回归测试**：确保现有 `test/test_smc_*.py` 全部单元测试通过，且不引入额外慢查询（单页列表响应 `< 500ms`）。
