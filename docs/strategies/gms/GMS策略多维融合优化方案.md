# GMS 策略多维融合优化方案

> **版本**：v1.0  
> **日期**：2026-12-16  
> **适用范围**：`backend_core/strategies/gms`、预计算、选股接口、交易计划及回测引擎

---

## 一、背景与现状诊断

GMS（均值引力与动量突变策略）已完成双态评分（左侧蓄势 / 右侧动量）、多版本管理（`default`、`gms_penalty`、`default_weekly`）、`gms_signal_trace` 预计算、KDE 结构盈亏比及异步回测等工程建设。但对照系统最新建成的**指数与情绪复盘、板块闸门与 RRG 轮动、主力资金流与成本重心、多周期 SMC 事件预计算**四大分析底座，现有逻辑存在以下核心短板：

### 1.1 口径断层与代码级缺陷（P0 必修）
1. **板块共振与闸门未进入引擎与回测**：`board_resonance.py` 仅在选股 API 后处理中调用，未接入 `GMSStrategyEngine`、`scheduled_precompute.py` 与 `backtest_runner.py`，导致实盘展示分与预计算/回测分口径不一致。
2. **趋势破坏检测键名错位**：`strategy_engine.py` 组装多日序列时读取 `r.get("d")`，但 `data_loader.load_indicators_multi_day()` 返回键为 `ma20_d`，导致 `d` 恒为 0、`detect_trend_break` 失效；且天数硬编码，未读取 `exit.trend_break_days`。
3. **部分已注册减分规则静默失效**：
   - `TieredDualPenaltyScorer.calculate()` 传入 `PenaltyEngine.apply(row)` 的是原始 `row`，缺少 `score_momentum` 与 `fz_ratio`，导致 `momentum_fade` 永不触发；
   - `penalties.py` 与 `risk_tags.py` 读取 `scoring.overbought_ratio`，而默认配置位于 `exit.overbought_ratio`；
   - `signal_detector.py` 校验 `left_buy.min_amount` 时访问 `indicators.amount`，但 `GMSIndicators` 缺少该字段。
4. **回测引擎存在死参数与策略脱节**：`run_gms_backtest` 暴露了 `atr_period`、`init_stop_atr_k`、`trail_stop_mode`、`trail_atr_k`，但 `_simulate_trade_exit` 未实际使用 ATR 计算止损/跟踪止损，且未支持按 GMS 自身趋势破坏/过热信号出场。

### 1.2 策略逻辑层盲区（P1/P2 核心优化）
1. **缺乏大盘/风格指数与情绪择时**：无市场 Regime、风格指数立场及情绪水位约束，熊市/指数型反弹行情中易产生大量假买点。
2. **量价缺少资金流证伪**：右侧仅靠 `volume_ratio >= 1.5` 触发，无法甄别「主力放量建仓」与「放量拉高派发」。
3. **板块因子单一且一刀切**：仅以 60 日斜率 `< 0` 触发 `board_weak` 减分，未区分左右侧场景（误杀左侧吸筹板块），也未对主线强势板块给予正向共振激励。
4. **SMC 能力利用极浅**：多周期 `smc_structure_events`（日/周/月 + 大盘/板块/个股）与 `smc_liquidity_sweeps` 已预计算落库，但 GMS 仅在回测右侧止损收紧与推荐流中使用，未融入评分、周线逆势降级与左侧扫单确认。
5. **减分与买卖标签解耦**：`tiered_dual_penalty` 扣分后不重评买点与等级，可能出现“总分偏低却仍标示 S 级 / 全速切入”的矛盾。
6. **交易计划未结构化**：`trade_price_plan.py` 仅按固定 ±5% 生成止损/止盈，未结合 KDE 支撑阻力、SMC 失效价及主力成本重心 `cost_center`。

---

## 二、总体融合架构设计

### 2.1 设计原则
1. **零破坏向后兼容**：保留现有 `default`、`gms_penalty`、`default_weekly` 版本行为不变；所有新增多维共振规则通过可配置参数与新标准版本 **`gms_v2_confluence`** 启用，支持多版本并行回测 A/B 对比。
2. **只读预计算表，严禁触发外部网络**：所有新增因子直接读取已落库日频表（`stock_fund_flow_em_daily`、`smc_structure_events`、`smc_liquidity_sweeps`、`board_gate_daily`、`board_fund_flow_features`、`board_rs_ratings`、`industry_board_daily_metrics`、`index_historical_quotes`、`market_daily_review`），回测与全市场筛选采用**批量预取 + 内存索引**消除 N+1 查询。
3. **数据缺失安全降级**：任一外部数据表缺失或无当日记录时，跳过对应加/减分项并在明细中留痕，不猜测、不硬杀。
4. **透明可追溯**：所有加分、减分、降级原因均写入 `penalty_details` / `confluence_details` 与 `risk_tags`，前端与回测报表清晰可查。

### 2.2 统一上下文富集层（`confluence_context.py`）
新建 `backend_core/strategies/gms/confluence_context.py`，作为 GMS 与系统四大分析底座的统一只读适配器，提供单日批量加载（用于选股与定时预计算）和日期区间批量预取（用于回测引擎）：

| 维度 | 数据来源表 / 复用模块 | 注入 GMS 的核心特征字段 |
| :--- | :--- | :--- |
| **指数与情绪** | `index_historical_quotes`、`smc_structure_events(CN_IDX)`、`market_daily_review`、`recommend/context_layers.py` | `market_stance`、`market_regime`、`style_index_code`、`style_stance`、`style_smc_bear`、`market_season`、`market_fgi`、`is_index_rebound` |
| **板块轮动与闸门** | `board_gate_daily`、`board_fund_flow_features`、`board_rs_ratings`、`industry_board_daily_metrics`、`rotation_flow_signal.py` | `board_short_state`、`board_midlong_state`、`board_fund_stage`、`board_rs_rating`、`board_rotation_signal`、`board_slope_60` |
| **个股主力资金流** | `stock_fund_flow_em_daily`、`analysis/main_force_entry.py` | `main_net_inflow`、`main_net_inflow_pct`、`main_net_5d_sum`、`main_force_status`、`main_cost_center` |
| **多周期 SMC 与扫单** | `smc_structure_events(daily/weekly/monthly)`、`smc_liquidity_sweeps`、`analysis/smc_price.py` | `daily_smc_event`、`weekly_smc_trend`、`weekly_smc_bear`、`recent_bull_sweep`、`in_bull_ob_or_fvg`、`smc_invalidation_price` |

---

## 三、分维度规则设计

### 3.1 资金流鉴伪与确认规则
- **减分项 `right_buy_main_outflow`（默认 -12 分）**：
  - 触发条件：存在右侧买点特征（`volume_ratio >= 1.5` 且 `delta > 0`），且当日主力净流入 `main_net_inflow < 0`（或 `main_net_inflow_pct <= -1.0%`）。
  - 意义：过滤放量拉高出货、散户接盘的假突破。
- **正向共振 `main_force_accumulating`（默认 +5 分）**：
  - 触发条件：主力处于建仓状态（`main_force_status == "accumulating"`）或当日主力净流入占比 `main_net_inflow_pct >= 3.0%` 且近 5 日主力净流入为正。

### 3.2 SMC 多周期约束与左侧扫单共振
- **减分项 `weekly_smc_bear`（默认 -10 分）**：
  - 触发条件：标的在 `smc_structure_events`（`period='weekly'`）近 8 周内最近一次结构事件为看跌（`choch_bearish`/`bos_bearish`）且尚未出现更新的看涨事件。
  - 联动：写入风险标签 `周线SMC看跌(偏短线)`。
- **减分项 `daily_smc_bear`（默认 -10 分）**：
  - 触发条件：近 2 个交易日内出现日线看跌结构事件（`choch_bearish`/`bos_bearish`）。
- **正向共振 `left_buy_smc_sweep_ob`（默认 +8 分）**：
  - 触发条件：具备左侧蓄势特征（`score_accumulation >= 60` 或 `left_buy_signal`），且近 5 日存在 `smc_liquidity_sweeps` 看涨扫单（`direction='bullish'`）或现价位于活跃看涨 OB/FVG 承接区间。
- **正向共振 `right_buy_smc_bos`（默认 +5 分）**：
  - 触发条件：具备右侧动量特征（`score_momentum >= 60` 或 `right_buy_signal`），且近 3 日存在日线 `bos_bullish` 或 `choch_bullish`。

### 3.3 板块差异化共振与双闸门
- **减分项 `board_gate_avoid`（默认 -12 分）**：
  - 触发条件：所属主行业板在 `board_gate_daily` 中 `short_state == 'avoid'`（左侧买点若同时满足 `board_fund_stage == 'accumulate'` 可减半扣分）。
- **升级 `board_weak`（左侧吸筹豁免）**：
  - 当标的为左侧蓄势（`left_buy_signal` 且非右侧买点）且所属板块 `board_fund_stage == 'accumulate'`（资金底部吸筹）或 `board_rotation_signal == 'left_ambush'` 时，豁免 `board_weak` 扣分，避免误杀左侧潜伏机会。
- **正向共振 `board_strong_resonance`（默认 +5 分）**：
  - 触发条件：`board_short_state == 'alloc'` 且（`board_rs_rating >= 70` 或 `board_rotation_signal in ('main_uptrend', 'improve_bid')`）。

### 3.4 指数与情绪环境约束
- **减分项 `style_index_bear`（默认 -8 分）**：
  - 触发条件：标的对应风格指数（科创 50 / 创业板 / 深成 / 上证）立场为 `bear`，或近 2 日出现 `CN_IDX` 看跌 SMC 事件。
- **情绪风险标注**：当 `market_season == '冬'` 或 `is_index_rebound == True` 时自动写入风险标签，提示控制仓位。

### 3.5 减分后联动重评机制（`regrade_after_penalty`）
- 在 `gms_v2_confluence` 中默认开启 `scoring.regrade_after_penalty = True`（`gms_penalty` 保持 `False` 兼容历史）：
  - 若最终 `score_total < watch_threshold`（默认 60），自动清除 `accumulation_grade` / `momentum_grade` 的高等级标识（或在信号检测中受最终总分门控），避免“低总分却展示 S 级/全速切入”的认知冲突。

### 3.6 结构化交易计划与回测出场增强
1. **`trade_price_plan.py` 升级**：
   - `compute_price_plan` 支持可选 `structure_context`（`nearest_support`、`nearest_resistance`、`smc_invalidation_price`、`main_cost_center`）。
   - **结构止损**：在有效结构止损（`nearest_support * 0.99`、`smc_invalidation_price`）与固定百分比止损之间取合理收紧值（限制在 `[2%, 10%]` 风险带宽内防极端值），并输出 `stop_loss_source`（`smc_invalidation` / `kde_support` / `fixed_pct`）。
   - **结构止盈**：若存在有效上方阻力位且目标收益 ≥ 5%、盈亏比 ≥ 1.5，止盈价锚定 `nearest_resistance * 0.995` 并标记 `take_profit_source = "kde_resistance"`，否则回退固定百分比。
   - **主力成本参考**：透出 `main_cost_center` 供交易员判断建仓逻辑是否证伪。
2. **`backtest_runner.py` 升级**：
   - 修复并真正启用 ATR 止损/移动止损（当 `trail_stop_mode == "atr"` 且 `trail_atr_k > 0` 时按真实波幅跟踪止损；`init_stop_atr_k > 0` 时与百分比止损协同生效；默认配置下完全保持既有百分比回测行为不变）。
   - 增加可选开关 `enable_gms_exit_signals`（响应趋势破坏连破 MA20 与乖离过热出场）与 `enable_confluence_prefetch`（在回测前批量预取板块、资金流、SMC 与指数上下文）。

---

## 四、分阶段实施计划与验收标准

### 阶段 P0：缺陷修复与口径对齐
- **改动范围**：`strategy_engine.py`、`tiered_dual_penalty.py`、`penalties.py`、`risk_tags.py`、`models.py`、`data_loader.py`、`signal_detector.py`。
- **验收标准**：
  - `detect_trend_break` 在 `ma20_d` 键名下正确触发，且遵循 `exit.trend_break_days`；
  - `momentum_fade`、`excessive_deviation`、`left_buy.min_amount` 全部可通过单元测试触发；
  - 既有 GMS 测试套件零回归。

### 阶段 P1：多维上下文融合与 `gms_v2_confluence` 版本落地
- **改动范围**：新增 `confluence_context.py`；扩展 `penalties.py`、`tiered_dual_penalty.py`、`config.py`、`strategy_engine.py`、`risk_tags.py`。
- **验收标准**：
  - 新增标准版本 `gms_v2_confluence`，包含资金流鉴伪、SMC 多周期/扫单共振、板块双闸门与左侧吸筹豁免、减分后联动重评；
  - 支持批量预取上下文，无数据库表或数据缺失时优雅降级不报错；
  - 编写完整单元测试覆盖所有新增规则的正反用例与降级路径。

### 阶段 P2：指数/情绪环境约束 + 结构化交易计划与回测引擎增强
- **改动范围**：`confluence_context.py`、`trade_price_plan.py`、`backtest_runner.py`。
- **验收标准**：
  - 风格指数看跌、市场复盘情绪冬季/指数型反弹可正确注入减分与风险标签；
  - `compute_price_plan` 在提供/不提供结构上下文时均输出准确价位及来源标签；
  - 回测引擎支持 ATR 移动止损、GMS 趋势破坏出场及多维上下文批量预取，单元测试全绿。
