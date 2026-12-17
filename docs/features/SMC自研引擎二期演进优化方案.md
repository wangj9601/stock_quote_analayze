# SMC 自研引擎二期演进优化方案（P0 → P1 → P2）

> **前置文档**：[SMC_A股场景演进优化_详细方案设计.md](./SMC_A股场景演进优化_详细方案设计.md)  
> **实施原则**：先修策略层真实影响买卖与回测准确性的硬缺口（零金标扰动），再用带止损/止盈的策略回测做因子归因；OB 精细买区与折价/溢价区按回测 AB 对照演进；逐根 ATR 与除权保护以默认关闭开关预留，经离线对照重算确认后再切换生产口径。

---

## 一、P0：策略层接线缺口与回测成交/离场修复（最高优先）

### P0.1 打通独立 SMC 策略的 `weekly_bear_dates` 接线
- **现状**：`entry_detector.py` 已实现 `weekly_bear_penalty` 扣分，`evaluate_range` 也预留了 `weekly_bear_dates` 参数，但以下 4 处调用均未传入，导致周线看跌扣分实际未生效：
  1. `backend_core/strategies/smc/strategy_engine.py`（`screen_market`）
  2. `backend_core/strategies/smc/backtest_runner.py`（`SMCBacktestRunner.run`）
  3. `backend_core/strategies/smc/scheduled_precompute.py`（全市场预计算）
  4. `backend_core/strategies/smc/frontend_interface.py`（个股轨迹现算补齐）
- **方案**：
  - 在 `SMCDataLoader` 新增 `preload_weekly_bear_dates(db, codes, start_date, end_date, market_type="CN", lookback_days=45)`：批量读取 `smc_structure_events`（`period='weekly'`）中 `trade_date <= 目标日` 的最新周线事件，按交易日映射出每只标的处于周线看跌（`direction='bearish'` 或 `structure_bias='bearish'` 或 `trend='downtrend'`）的日期集合；库表无数据时安全降级返回空集。
  - 在上述 4 处调用 `evaluate_range` 时统一传入 `weekly_bear_dates`。

### P0.2 修复结构离场 `events[-12:]` 截断导致的长窗口漏判
- **现状**：`backtest_runner.py` 的 `_bearish_choch_dates_for_bars` 读取 `smc["events"]`，而 `smc_engine.analyze_smc` 返回的 `events` 硬编码截断为 `events[-12:]`。长区间回测时早期看跌 CHOCH 会丢失，导致 `structure_exit` 离场失真。
- **方案**：
  - `analyze_smc` 新增可选参数 `max_events: Optional[int] = 12`（默认保持 12 兼容旧接口；传入 `None` 或 `<= 0` 返回全量事件）；
  - `analyze_market_structure` 支持透传 `max_events`（或 `_bearish_choch_dates_for_bars` 直接基于 `detect_structure_events` 获取全量事件，不走截断）。

### P0.3 回测接入一字涨停无法买入成交约束（`unfillable_limit_up`）
- **现状**：`SMCBacktestRunner` 在 `next_open` / `signal_close` 模拟买入时未调用 `backend_core/strategies/execution.py` 的 `unfillable_limit_up`，导致一字涨停封板买不进的标的仍计入回测成交。
- **方案**：
  - 复用 `unfillable_limit_up(code, prev_close, entry_bar)`：在 `entry_price_mode == "next_open"` 检查 T+1 K 线（前收为 T 日收盘），在 `signal_close` 检查 T 日 K 线（前收为 T-1 日收盘）；命中一字涨停无法成交时跳过该笔交易，并在回测汇总中记录 `skipped_unfillable_limit_up` 计数。

---

## 二、P1：回踩折价/溢价区、OB 精细买区选项与策略回测归因

### P1.1 波段折价/溢价区（Premium / Discount）—— 聚焦回踩入场阶段
- **核心原则**：CHOCH 确认当日往往已拉离波段低位，**不在事件触发当天硬杀 `>50%`**，而是将折价/溢价区放在**回踩入场（`entry_detector`）**阶段作为证据、评分与可选配置开关。
- **方案**：
  1. 在 `smc_engine.py` 新增 `compute_premium_discount(ohlc, labeled_zigzag, last_close)`，计算当前价在最近确认 ZigZag 波段 `[range_low, range_high]` 中的分位 `position_pct` 及区域 `discount(<=45%) / equilibrium(45~55%) / premium(>=55%)`，挂载于 `analyze_smc(...)["premium_discount"]`。
  2. 在 `setup_detector.py` 与 `entry_detector.py` 中透出 `pd_zone / pd_position_pct`，支持配置开关 `require_discount_on_entry`（默认 `False`，便于回测 AB 对照）与 `max_entry_pd_pct`（默认 `75.0`，开启时拦截高位深度溢价追单），同时在回踩买点评分明细中记录折价区状态。

### P1.2 OB 实体区间、50% 中轴与量能强度（保留原定义，提供买区模式开关）
- **现状**：策略层已有 `max_risk_pct=12%` 兜底，直接改写 OB 生成定义风险较大。
- **方案**：
  1. `market_structure.py` 构造 `bars_window` 时保留 `volume` 透传给 `analyze_smc`。
  2. `detect_order_blocks` 保持原 `[low, high]` 定义不变，仅**附加** `body_low`、`body_high`、`height_pct`、`wide_zone`（`>= 8%`）、`volume_ratio`（防前视 20 日均量比）、`volume_confirmed`（`>= 1.2`）和 `limit_locked`（`high == low` 一字板标记）；`detect_fvgs` 同步附加 `limit_locked` 标记。
  3. 独立策略配置新增 `ob_zone_mode`（`"full"` 默认全振幅 / `"body"` 实体区 / `"mid_upper"` 50% 中轴上半区），支持在回测中对超宽 OB 做盈亏比 AB 对照，并支持 `skip_limit_locked_zone`（默认 `False`）过滤一字板假价区。

### P1.3 强化策略回测因子归因报告（`backtest_factor_report.py`）
- **方案**：
  - 在 `SMCBacktestRunner` 的每笔 `trade["detail"]` 中透出：`displacement_kind`（`fvg` vs `strong_impulse`）、`pd_zone`、`pd_position_pct`、`weekly_bear`、`ob_volume_confirmed`、`ob_wide_zone`、`ob_limit_locked`、`market_regime`（可选大盘环境标签）。
  - 在 `backtest_factor_report.py` 的 `build_factor_report` 中新增分组归因维度：
    - `by_displacement_kind`（FVG vs 强实体位移）
    - `by_pd_zone`（折价 / 均衡 / 溢价区）
    - `by_weekly_bear`（周线看跌 vs 非看跌）
    - `by_ob_volume`（OB 放量确认 vs 普通）
    - `by_market_regime`（大盘环境分组，当传入时）
  - 同步增强 `test/export_smc_trade_grade.py`，补充 `displacement_kind` 独立对照表与盈亏比（Payoff Ratio）。

---

## 三、P2：底层事件口径开关（默认关闭，对照验证后上线）

- **逐日滚动 ATR（`wilder_atr_series`）**：
  - 在 `swing_zigzag.py` 新增 `wilder_atr_series`；
  - `detect_structure_events`、`detect_fvgs`、`analyze_smc` 通过显式参数 `atr_series` 支持逐日滚动 ATR（**默认不改变既有生产标量 ATR 行为**），供离线对照脚本评估事件密度变化。
- **个股无复权除权断层保护**：
  - 仅针对**个股**（严格排除 `INDEX_BOARD_MARKET_TYPES` 指数与板块）且 `price_adjust == "none"` 时，提供可选参数 `guard_ex_dividend_gap: bool = False`，识别单日向下断层跳空（`open < prev_close * 0.895 and high < prev_close * 0.905`），防止误报虚假看跌破位与看跌 FVG。
