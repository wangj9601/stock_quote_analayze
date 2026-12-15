# SMC 标准事件交易策略与现有系统实现异同分析

> **文档目的**：系统梳理经典 SMC（Smart Money Concept，聪明钱概念）价格行为事件交易策略的核心逻辑，与本系统现有的 SMC 引擎、扫单事件链、交易级过滤及策略对齐实现进行逐项对照，明确已对齐部分、工程化取舍与后续演进方向。

---

## 一、标准 SMC 事件交易策略核心思路

经典 SMC 体系的核心公理是：**「价格先去拿流动性，再走向真正的方向」**——流动性是燃料，IDM 是诱饵，BOS/CHOCH 是方向，OB/FVG 是机会。

### 1.1 八大核心构件

| 构件 | 标准定义与作用 |
| :--- | :--- |
| **结构高低点（Swing High / Low）** | 由价格行为确认（左右两侧均有明显反向 K 线，不以固定 K 线根数硬切），标注为 `HH / HL / LH / LL`，用于判断趋势与锚定结构位 |
| **BOS（结构延续）** | **实体收盘**突破顺势方向的前高（上升趋势）或前低（下降趋势），代表趋势延续 |
| **CHOCH（结构转变）** | **实体收盘**突破反向关键结构点（跌破上升趋势重要低点或突破下降趋势重要高点），代表趋势可能反转 |
| **流动性（BSL / SSL）** | 前高上方聚集买方止损/挂单（`BSL`），前低下方聚集卖方止损/挂单（`SSL`），易被机构扫单获取对手盘 |
| **扫流动性（Sweep） vs 真实突破** | **Sweep**：仅影线刺破关键高低点、实体收回关键位内（假突破，大概率反向运行）；**真实突破**：实体有效收盘在关键位外，通常伴随动能 |
| **IDM（Inducement，诱导结构）** | 位于外部关键流动性之前的内部小结构高低点，制造假突破以诱导散户追单、提供流动性 |
| **订单块（Order Block，OB）** | 引发强势位移之前的最后一根反向 K 线（或一组 K 线），代表机构可能再次介入的供需区 |
| **公允价值缺口（FVG）** | 由三根连续 K 线形成的价格不重叠失衡区，代表强势位移，常作为回踩目标区 |

### 1.2 两类标准进场模型

1. **反转模型（多头 / 空头）**：
   - 流程：`大周期（HTF）定方向` → `流动性清扫（Sweep，仅影线刺破并收回）` → `诱导结构（IDM，内部假突破）` → `结构转变（CHOCH，实体收盘确认）` → `回踩 OB / FVG` → `小周期（LTF）精细形态确认（Pin Bar、吞没、LTF CHOCH）入场` → `止损置于 OB 外侧 + 分批止盈（TP1 / TP2 / TP3）`。
2. **延续模型（多头 / 空头）**：
   - 流程：`大周期趋势明确` → `BOS（实体收盘突破）` → `回踩 FVG / OB（不一定完全回补）` → `小周期确认信号入场`。

---

## 二、本系统现有 SMC 实现全貌

本系统面向 A 股 / 港股（含宽基指数与行业/概念板块）的**日 / 周 / 月**周期，已搭建完整的 SMC 计算、事件入库、交易级过滤及策略对齐体系：

| 模块 | 核心代码路径 | 职责说明 |
| :--- | :--- | :--- |
| **摆动点与趋势结构** | `backend_core/analysis/swing_zigzag.py`<br>`backend_core/analysis/market_structure.py` | Williams 分形（左右各 2 根）+ ZigZag 深度过滤生成摆动点，标注 `HH/HL/LH/LL` 并判定趋势与偏向 |
| **SMC 核心引擎** | `backend_core/analysis/smc_engine.py` | 扫描 `BOS / CHOCH / structure_shift_unconfirmed`，回溯冲动腿生成 `OB`，检测三连 K `FVG`，执行同向重叠合并与远端降权 |
| **扫单事件链** | `backend_core/analysis/smc_price_action.py` | 聚合 `BSL / SSL` 流动性池（含等高/等低点），检测 `Sweep`，串起「失衡 → 结构 → 回踩 → 下一笔流动性」四个结构化回答 |
| **交易级过滤** | `backend_core/analysis/smc_events/trade_grade.py` | 在全量宽事件上按 `A / B / C` 三级收窄，过滤超幅不足、无同向价区及远端价区事件 |
| **多周期批算与扫荡池** | `backend_core/analysis/smc_events/batch_engine.py`<br>`backend_core/analysis/smc_events/liquidity_board.py` | 支持 `CN / HK / CN_IDX / CN_IND / CN_CON` 与 `daily / weekly / monthly` 点时前复权批算、结构事件与扫单入库 |
| **策略对齐与软证据** | `backend_core/recommend/smc_strategy_align.py`<br>`backend_core/recommend/smc_sweep_align.py` | 将 SMC 接入 URT / CSB / SBBR / GMS 等主策略，调整买区、收紧止损或降为观察；近端看涨扫单作为软证据加注 |

---

## 三、核心相同点（已高度对齐）

1. **严格区分「影线扫单」与「实体收盘突破」**
   - `smc_price_action.py`（`_detect_sweeps`）：要求卖侧扫单满足 `low < level and close > level`，买侧扫单满足 `high > level and close < level`；若此前已有 K 线收盘直接击穿池子价位，则池子失效（`broken`），不再触发扫单。
   - `smc_engine.py`（`detect_structure_events`）：`BOS / CHOCH` 严格以 `close` 有效越过摆动点触发，杜绝仅影线刺破导致的假结构突破。
2. **BSL / SSL 流动性池识别与生命周期管理**
   - `smc_price_action.py`（`_cluster_pools`、`_annotate_pools`）：将确认摆动高/低点归类为 `buy_side` / `sell_side`，并对价差与时间接近的点聚合为 `equal_highs` / `equal_lows`；完整维护 `open`（未扫）/ `swept`（已扫）/ `broken`（已穿越）状态，并计算沿突破方向的下一处未扫流动性（`next_liquidity`）。
3. **BOS / CHOCH、OB、FVG 的核心定义一致**
   - **BOS vs CHOCH**：依据 `HH/HL/LH/LL` 趋势偏向区分顺势延续（`bos_bullish` / `bos_bearish`）与逆势转换（`choch_bullish` / `choch_bearish`）。
   - **OB**：在 `detect_order_blocks` 中回溯冲动腿内最后一根反向 K 线生成；一旦后续 K 线收盘击穿防守沿即永久标记为 `mitigated`，不再因反弹复活。
   - **FVG**：在 `detect_fvgs` 中检测三连 K 线价格不重叠区，维护 `open`（未回补）/ `partial`（部分回补）/ `filled`（已回补）状态。
4. **事件链闭环校验与 OB 防守沿止损**
   - `smc_price_action.py`（`_judge_retest`）校验回踩必须**先离开价区、再回到价区、且收盘守住防守沿**才判定 `held`（成立）。
   - `smc_strategy_align.py`（`_tighten`）在突破类策略中将止损收紧至看涨 OB 下沿，与标准 SMC「止损放在 OB 外侧」逻辑一致。

---

## 四、核心差异点对照

| 对比维度 | 标准 SMC 事件交易策略 | 本系统现有实现 | 差异性质 |
| :--- | :--- | :--- | :--- |
| **内外部结构与 IDM（诱导）** | 明确区分外部大结构与内部小结构；反转模型中 `IDM`（假突破诱空/诱多）是核心前置步骤 | 仅有一层 ZigZag 摆动点，**未区分内外部结构，未实现 IDM 识别** | 功能缺失 |
| **摆动高低点识别** | 基于价格行为（左右明显反向 K 线），不限定固定根数 | Williams 分形（默认 `left=2, right=2`）+ ZigZag 深度阈值 `max(2.5%, 1.5×ATR)`，存在 2 根 K 线确认滞后 | 量化工程改造 |
| **破位与扫单阈值** | 教科书标准：刺破即扫、收盘越过即破 | 引入波动率缓冲防毛刺：BOS/CHOCH 需收盘超幅 `max(0.5%, 0.3×ATR/价位)`；Sweep 需刺破 `max(0.2%, 0.1×ATR/价位)` | 量化工程改造 |
| **事件链顺序与前置约束** | `Sweep → IDM → CHOCH → 回踩 OB/FVG`（优先 OB，FVG 非硬前置） | `Sweep → 6根内同向 FVG（硬前置）→ 8根内 BOS/CHOCH → 回踩（优先 FVG，其次 OB）`；若扫单后无达标 FVG，链条直接判定不成立 | 口径差异 |
| **多周期协同与入场确认** | **HTF（4H/1D）定方向 + LTF（分钟级）精细入场**（Pin Bar、吞没、LTF CHOCH） | 支持 **日 / 周 / 月** 三周期，周线主要用于风险降权（如“周线看跌仅短线”）；**无分钟级 LTF 精细形态确认** | 周期定位差异 |
| **系统定位与多空方向** | 独立完整交易系统；多空对称；含 OB 外侧止损 + **分批止盈（TP1/TP2/TP3）** | 定位为**辅助观测与策略对齐器**（不独立下单、不入主策略硬筛）；偏重 A 股做多，看跌事件仅作回避/降为观察；无分批止盈管理 | 业务定位差异 |
| **交易级筛选与扫单关联** | 扫单是反转模型的第一步，与 CHOCH/OB 强绑定 | **两套口径分离**：`trade_grade.py` 的 A/B/C 级仅看 `CHOCH/BOS + 同向 OB/FVG + 超幅≥0.8% + 距离≤10%`，不要求前置 Sweep；扫单在策略对齐中仅作为软证据加注 | 口径割裂 |

---

## 五、差异评估与后续演进建议

### 5.1 应继续保留的工程化改造（更适配 A 股）

1. **ATR 破位缓冲与最小刺破深度**：A 股日线噪点与微小毛刺较多，`adaptive_break_mults` 与 `_sweep_min_penetration` 能有效过滤无效信号。
2. **同向重叠价区合并与远端降权**：`smc_engine.py` 中的 `merge_order_blocks` / `merge_fvgs` 及 `REMOTE_DISTANCE_PCT = 20.0%` 降权机制，能避免图表与列表被陈旧历史价区淹没。
3. **辅助对齐而非独立硬筛的定位**：在 A 股 T+1 与单边做多为主的环境下，SMC 作为主策略的买区修正、止损收紧与风险降权器，比盲目独立发单更稳健。

### 5.2 值得吸收借鉴的 4 个演进方向

1. **打通「扫单事件链」与「交易级过滤（`trade_grade.py`）」**
   - 现状：`trade_grade.py` 评 A 级只看 `CHOCH + 同向活跃 OB`，未结合是否先发生 `Sweep`。
   - 建议：新增 **S 级（或「扫单反转共振」标签）**，条件为「近期看涨 Sweep + CHOCH + 同向活跃 OB（且距离达标）」，精准承接标准 SMC 中最高胜率的反转模型。
2. **放宽 `smc_price_action.py` 对 FVG 的绝对硬前置**
   - 现状：`_structure_after` 强依赖 `_fvg_after` 命中（`if not gap: return None`），扫单后 6 根内无达标 FVG 则后续强势 CHOCH 也被丢弃；且回踩区默认 `gap or ob`（FVG 优先于 OB）。
   - 建议：A 股强势反转常表现为连续实体大阳线推进但未形成三连 K 缺口，可允许「强势位移 K 线 + 关联活跃 OB」作为 FVG 的替代前置路径；回踩区优先取 `OB`（或 `OB ∩ FVG` 重叠高概率区）。
3. **轻量引入「日线级入场确认形态」与「简版 IDM」**
   - 在不引入分钟级行情的前提下，当事件链达到 `retest == "held"`（回踩守住 OB/FVG）时，叠加日线级反转确认形态（如长下影 Pin Bar、看涨吞没、缩量止跌阳线）作为精细入场信号。
   - 可基于低一阶分形（如 `fractal=1`）识别外部摆动点前方的内部小结构高低点，探索简版 `IDM` 标注。
4. **补齐「止损—目标—盈亏比（R:R）」输出**
   - 现有事件链已计算 `next_liquidity`（下一处未扫流动性），结合 `OB 防守沿` 作为止损参考，可直接衍生出 `TP1`（最近结构位/区间中轴）、`TP2`（`next_liquidity`）及预期盈亏比，完善交易计划闭环。
