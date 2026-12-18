# RPE（比价效应）策略优化方案

> **文档状态**：实施规格（冻结稿）。已按代码、API/前端链路与本机 PostgreSQL 实测收口，可作为开工依据。  
> **适用范围**：`backend_core/strategies/rpe/`、`backend_api/stock/stock_screening_routes.py`、`backend_api/rpe_routes.py`、`backend_api/admin/rpe_admin_routes.py`、`frontend/js/rpe_screening.js`、`frontend/js/rpe_score_detail.js`、`frontend/stock_rpe_trace.html`  
> **关联文档**：
> - 现行计算规则：[RPE_比价效应_信号计算规则.md](./RPE_比价效应_信号计算规则.md)
> - 流动性分层改造：[RPE_流动性过滤_分层改造方案.md](./RPE_流动性过滤_分层改造方案.md)
> - 工程设计基线：[RPE_STRATEGY_IMPLEMENTATION_DESIGN.md](./RPE_STRATEGY_IMPLEMENTATION_DESIGN.md)

---

## 1. 背景与优化目标

RPE（Relative Price Effect）策略的核心投资逻辑是：**在强势上涨板块中，寻找相对板块出现显著统计偏离（滞涨/补涨）、且依托下方筹码支撑具备良好盈亏比的同源个股**。

当前实现已经搭建了完整的「板块基准 → 比价 Z-Score → 趋势否决 → KDE 支撑阻力与 RR → 分层流动性 → 预计算/回测」链路。代码审计确认仍存在：**量权均价基准失真、默认不复权、真补涨与接飞刀未区分、选股/预计算与追溯板块口径割裂、RR 边界漏洞、生产离场缺少止盈提示、回测样本日期错位与收益失真**。

本次优化聚焦四个目标：

1. **消除伪信号**：基准改为指数/收益链，优化配置启用前复权，并区分被动滞涨与自身暴跌、低相关蹭板块。
2. **提升趋势与结构质量**：复用库内多周期斜率与 \(R^2\)；结构过滤改为 RR 分母缓冲 + 最大追高距离 + 最小上行空间。
3. **补全交易提示闭环**：止损底线仍是收盘跌破结构支撑；新增比价回归、阻力触及、时间条件三类**提示**，不引入固定百分比止损。
4. **可验证与口径统一**：选股、预计算、追溯、回测在同一 `config_id` 下使用同一板块口径、复权口径与基准口径；回测先修度量尺再做 A/B。

**行为变更声明**：优化配置相对现行线上默认（概念扫描、不复权、VWAP 比价）属于行为变更，不是对旧 `default` 的静默升级。上线必须新建配置版本、隔离历史 trace、全量重预计算。

---

## 2. 现有业务逻辑核心问题诊断

| 编号 | 模块与代码定位 | 现状问题 | 业务风险 |
|---|---|---|---|
| **Q1** | `sector_benchmark.py` `compute_vwap_benchmark` | 比价基准 \(I_t=\sum P V/\sum V\) 是每股成交均价，不是指数/收益链。 | 单只成分放巨量即可拉动 \(I_t\)，制造伪 `catch_up` / `lead`。 |
| **Q2** | `strategy_engine.py`、`scheduled_precompute.py`、选股 API/前端 | 预计算与默认选股走 `price_adjust="none"`。前复权仅作对照现算，且禁止写 trace。 | 除权日跳空可砸出假补涨，KDE 筹码峰错位。 |
| **Q3** | `signal_detector.py` `detect_signal` | 仅凭 \(Z\le -1.5\) 触发补涨，不区分被动滞涨与自身暴跌，也不检验与板块相关性。 | 暴雷、减持、低相关蹭板块股同样触发补涨，容易接飞刀。 |
| **Q4** | `filters.py` `trend_veto`；`signal_storage.recompute_trace_for_stock` | 选股/预计算的趋势否决**已经**改读板块日度斜率（官方指数优先、等权回退），与比价 VWAP 拆开；但仍只用 60 日斜率 `<0`，不用 `slope_r2` 与 20 日斜率；`slope is None` 放行。追溯重算仍对 VWAP 基准做 `sector_slope`。 | 板块见顶连跌两周时 60 日斜率仍可能为正；追溯与选股斜率口径不一致。 |
| **Q5** | `filters.py` `structure_filter` | \(RR=(R_{res}-P)/(P-S)\) 无最大下行距离、无最小上行空间；无阻力直接放行。现价贴近支撑时 RR 被分母放大。 | 0.3% 缓冲也能算出虚高 RR；远离支撑的追高股在无阻力时仍可通过。 |
| **Q6** | `scheduled_precompute.py`、`strategy_engine.screen`、`frontend_interface.py`、`signal_storage.py` | 日终预计算、全市场 live 选股写死扫**概念**；单股/追溯主板块取**同 kind 成分最多**的行业；去重按 `|Z|` 最大。 | 选股与追溯 `sector_id` 不一致；宽行业/宽概念更容易成为主板块或去重赢家。例：`002371` 同时属于半导体(186)与半导体设备(24)，现行主板块落到半导体。 |
| **Q7** | `trade_structure_plan.py`、`evaluate_position`、正式交易 API | 生产离场只认收盘跌破结构支撑。回测 `_simulate` 已有触及阻力离场，与生产计划不一致。 | 比价回归后缺少止盈提示；时间维度缺少“拒绝补涨”提示。 |
| **Q8** | `backtest_runner.py` | `_hit_rate` / `_simulate` 调用 `load_bars(code, limit=horizon+80)` **未传信号日**，取到的是最新 K 线；信号日不在窗口内则样本被静默丢弃。另：未扣已配置费用；样本串行复利；回测扫行业、生产扫概念；命中率不校验先达标/先破位。管理端默认 `max_boards=10`、`date_step=5`。 | 近 2 年基线在修日期对齐前不可用；收益、胜率、回撤不能作为调参依据。 |

---

## 3. 实施顺序（度量尺 → P0 → P1 → P2）

第 4 节的阶段编号表示改造包，**落地顺序以本节为准**：

1. **第 1 步：先修度量尺（Phase 3.1 最小集）**  
   修复回测按信号日取未来窗口、费用、命中时序、组合净值。用**现行生产口径**跑基线：`board_kind=concept`、`price_adjust=none`、`benchmark_mode=vwap_legacy`、旧过滤规则。近 2 年、`date_step=1`、不截断 `max_boards`（或显式记录截断）。
2. **第 2 步：P0**  
   新基准 + 归一化比价 + 优化配置启用 qfq + 质量过滤 + 双周期斜率。扫描口径仍保持概念，便于与第 1 步基线同板块 A/B。
3. **第 3 步：P1**  
   结构边界、离场提示、默认扫描改行业、主板块改细分、去重改质量分。再跑一版行业口径对照。
4. **第 4 步：P2 归因**  
   在已修复的回测上输出分层 attribution。KDE 内核（typical/amount、`compute_kde_bundle`）单独立项，不绑进 P1 默认上线。

每个阶段独立配置版本、独立预计算、独立回测任务。禁止把 P0 信号改动和回测引擎修复混在同一次无法归因的发布里。

---

## 4. 分期改造规格

### Phase 1（P0）：基准、比价、前复权、质量过滤、双周期斜率

#### 4.1 板块基准 \(I_t\) 与归一化比价 \(R_t^{norm}\)

**改造点**：`sector_benchmark.py`、`strategy_engine.py`、`signal_storage.py`、`frontend/js/rpe_score_detail.js`；实施时同步改信号计算规则文档。

**\(I_t\) 口径**（与 `sector_slope_store.py` 同源）：

1. **优先**读取同花顺官方板块指数日线（`industry_board_historical_quotes` / `concept_board_historical_quotes`），`index_closes_to_benchmark`。
2. **回退**：指数有效点数 `< z_window + 5` 时，用前复权成分股计算收益链：
   - 默认 `index_or_ew` → `compute_equal_weight_return_benchmark`（已存在，close 必须前复权）。
   - 可选 `amount_weight_return` → 新增 `compute_amount_weighted_return_benchmark`：  
     \(w_{i,t-1}=\mathrm{amount}_{i,t-1}/\sum_j\mathrm{amount}_{j,t-1}\)，\(R_t=\sum_i w_{i,t-1} r_{i,t}\)，\(I_t=I_{t-1}(1+R_t)\)。用前一日成交额，避免当日放量前视。
3. `vwap_legacy` 仅用于旧配置与基线回测。

本机指数覆盖（2026-12-18）：行业指数 94 个板块有行情；概念指数 121/141。概念扫描时仍有板块走回退，结果行必须写 `benchmark_source`。

**禁止**把指数点位或收益链点位直接当作原 \(R=P/I\) 的分母展示。

**归一化定义**（同一评估日、同一 lookback 窗口内）：

- 评估窗口：评估日及之前、长度 `lookback_days`（默认 250）的对齐序列。Z 仍只取该序列最后 `z_window`（默认 40）个有效点。
- \(t_0\)：**该窗口内第一个同时满足 \(P>0\) 且 \(I_t>0\) 的交易日**。个股或基准在窗口首日停牌/缺数时，\(t_0\) 顺延到首个双边有效日。
- 公式：

\[
R_t^{\mathrm{norm}}=\frac{P_t/P_{t_0}}{I_t/I_{t_0}}=\frac{P_t/I_t}{P_{t_0}/I_{t_0}}
\]

- 同一评估日内 \(I_{t_0}/P_{t_0}\) 为正常数，故 \(Z(R^{norm})\equiv Z(P/I)\)。实现可对 \(P/I\) 或 \(R^{norm}\) 求 Z，但 `ratio` 字段必须按模式落库。
- 展示：\(R_{t_0}^{norm}=1.0000\)；`0.8800` 表示相对 \(t_0\) 跑输板块 12%。
- 追溯逐日滚动时，每个评估日的 lookback 与 \(t_0\) 都滑动，**禁止跨日直接比较 `ratio`**。

**字段**：

| 字段 | 规则 |
|---|---|
| `ratio` | `index_or_ew` / `amount_weight_return` 存 \(R_t^{norm}\)；`vwap_legacy` 存 \(P_t/I_t\) |
| `detail.raw_ratio` | 原始 \(P_t/I_t\) |
| `detail.ratio_base_date` | \(t_0\) |
| `detail.benchmark_mode` | `index_or_ew` / `amount_weight_return` / `vwap_legacy` |
| `detail.benchmark_source` | `ths_index` / `equal_weight_return` / `amount_weight_return` / `vwap` |
| `detail.i_t` | 当日基准点位（指数或链），明细须标明不是量权均价 |

前端 `rpe_score_detail.js` 与 `judgment.formula_detail` 按 `benchmark_mode` 渲染：旧 trace 或 `vwap_legacy` 仍显示「量权收盘价」；新模式显示「板块基准指数/收益链 + 相对净值比」。

个股 \(P\) 与回退链必须同一 `price_adjust`。官方指数本身是连续点位，不对其做个股前复权。

#### 4.2 前复权与 Trace 链路（含深合并隔离）

**改造点**：`config.py`、`strategy_engine.py`、`frontend_interface.py`、`scheduled_precompute.py`、`signal_storage.py`、`stock_screening_routes.py`、`frontend/js/rpe_screening.js`、`backtest_runner.py`、Alembic。

**现行冲突**（行号以 2026-12-18 代码为准）：

- `rpe_signal_trace` 无 `price_adjust` 列，约定 trace 只存 `none`。
- `frontend_interface.py` 约第 58 行：`use_trace = trace_only and adjust_n == "none"`。
- 同文件约第 118 行：读 trace 硬编码 `"price_adjust": "none"`；约第 120 行硬编码 `"board_kind": "concept"`。
- 同文件约第 69 行、 `strategy_engine.screen()` 约第 689 行：全市场 live 写死 `concept`。
- 约第 158 行：`adjust_n != "qfq"` 才允许回写。
- `stock_screening_routes.py` API 默认 `adjust="none"`；约第 4894 行全市场 qfq 必须传 `codes`。
- `frontend/js/rpe_screening.js`：`buildRpeQuery` 默认 `adjust='none'`，首屏 `buildRpeQuery({ adjust: 'none' })` **总会显式传 adjust**。

**配置隔离（必须遵守，禁止只改默认骨架）**：

`RPEConfigManager.get_config()` 对库内 JSON 做 `_deep_merge(get_default_rpe_config(), stored)`。本机 `config_id=1` 的存量 JSON **没有** `price_adjust` / `benchmark_mode`。若把 `get_default_rpe_config()` 改成 `qfq`，旧 `default` 会在下次读取时被静默升级。

因此：

1. **`get_default_rpe_config()` 只增加“旧行为安全值”**：`price_adjust="none"`，`benchmark_mode="vwap_legacy"`，质量过滤默认关闭，斜率门槛保持 `min_sector_slope_60=0` 且 `veto_on_missing_slope=false`，`scan.board_kind="concept"`。这样深合并不会改变旧配置行为。
2. **优化参数只写入新建配置** `rpe_v2`（名称可配），使用第 5.2 节模板。禁止把优化值写进默认骨架。
3. 升级脚本给旧 `default` **显式写入** `"price_adjust":"none"`、`"benchmark_mode":"vwap_legacy"`、`"scan.board_kind":"concept"`，避免日后骨架再变时再次被 merge。
4. `rpe_v2` 预计算完成并验收后，才把系统默认 `config_id` 切到 `rpe_v2`。旧 `default` 保留只读，不与新 trace 混用。

**Trace 列与 Alembic（必做）**：

- `rpe_signal_trace` 新增 `price_adjust VARCHAR(8) NOT NULL DEFAULT 'none'`。
- 必须用 `python scripts/db_migrate.py revision -m "rpe_signal_trace_price_adjust"` 生成 Alembic revision，`upgrade()` 使用 PostgreSQL 幂等写法（如 `ADD COLUMN IF NOT EXISTS`）。
- 若同时保留 `migrations/` 脚本，必须与该 revision 同一次改动提交，并写明 revision id。
- `load_traces` 读列值；列为空时回退 `detail.price_adjust`，再回退 `'none'`。`detail` 回退只作兼容，不能替代加列。

**读/写与 API**：

- `cfg_adjust = cfg.get("price_adjust") or "none"`。
- API：`adjust` 改为可选。未传时跟随 `cfg_adjust`。
- 前端首屏与默认刷新：`adjust` 跟随当前配置的 `price_adjust`，不得再写死 `'none'`。`trace_only` 在 `adjust == cfg_adjust` 时对全市场生效，不再附加 `adjust_n == "none"`。
- 读 trace：`trace_only and adjust_n == cfg_adjust`。返回的 `price_adjust`、`board_kind` 取自该配置与 trace 行，删除硬编码 `none` / `concept`。
- 写 trace：仅当 `adjust_n == cfg_adjust`。跨口径对照走 live，禁止回写。
- 全市场：`scope=cn` 且 `adjust_n == cfg_adjust` 时允许读预计算，不要求 `codes`。仅当 `adjust_n != cfg_adjust` 做全市场跨口径对照时，保留分批 `codes` 现算。
- 前端徽标跟 `data.price_adjust`，不再用 `source === 'live_qfq'` 作为唯一前复权标记。优化配置下，「前复权」按钮改为口径对照开关。

**因子日更与启动门禁**：

- 当前 `backend_core/data_collectors/main.py` 仅注册 RPE 预计算 `rpe_signals_cn`（默认 19:40），**没有**独立的 `stock_adj_factor` 日更 cron。补数入口是 `migrations/backfill_missing_adj_factors.py`。
- **P0 上线前一次性追平（本机实测 `stock_adj_factor` `max_date=2026-09-14`，已滞后 3 个月）**：跑 P0 预计算与回测前，须先执行历史因子补齐，将 `stock_adj_factor` 追平至最新交易日。
- P0 必须新增可调度任务（建议 id：`adj_factor_cn_daily`，默认 19:10，早于 19:40），对 A 股做增量补齐并写入 `stock_adj_factor`，同时记录当日任务运行状态。
- **状态传递与门禁**：`rpe_v2` 预计算不得仅靠时间先后盲跑。推荐在采集工作流（`collection_workflow`）中将 `adj_factor_cn_daily` 设为 `rpe_signals_cn` 的前置 DAG 节点；若独立调度，则 `rpe_v2` 启动前必须校验当日 `adj_factor_cn_daily` 运行状态为 `completed`（或最近一次成功记录覆盖当日/最近交易日）。前置任务未成功时，当日 `rpe_v2` 预计算**中止**并记失败，禁止带病写入。
- 预计算保持 `prefer_db=True`、`refresh_factor=False`，禁止对全市场逐只打外网。
- 因缺因子被 `_apply_qfq_bars` 剔除的股票占比 `> 5%`：预计算可完成，但 `RPEPrecomputeRun.message` 与日志必须告警。被剔除后若板块有效成分 `< min_sector_members`，该板当日跳过。

缺因子个股不得混入不复权价格。

#### 4.3 真补涨 vs 接飞刀（全部为 AND，可整层开关）

**改造点**：`filters.py` 新增 `catch_up_quality_filter()`、`sector_correlation_ok()`；纳入 `evaluate_in_sector` 与 `judgment_steps`。仅作用于 `catch_up` 入场；`lead` 默认仍只观察。

`catch_up_quality.enabled=false` 时本层全部跳过（旧配置安全值）。`rpe_v2` 默认 `true`。

入场须**同时**满足：

1. **相关性**  
   - 个股前复权日收益与**当日所用板块基准**日收益，取过去 `corr_window=60` 个交易日。  
   - 对齐规则：只保留双方当日都有有效收益的日期；停牌日双边剔除，不做填 0。  
   - 有效样本 `< corr_min_obs`（默认 40）→ 本层失败，原因 `corr_insufficient`。  
   - 否则要求皮尔逊 \(\rho \ge min_sector_corr\)（默认 0.35）。

2. **自身跌幅（同时满足，禁止写成“或”）**  
   - 近 20 日累计收益 \(\ge min_self_return_20d\)（默认 -12%）；**且**  
   - 近 5 日累计收益 \(\ge min_self_return_5d\)（默认 -8%）。  
   - 收益一律用与评估相同的复权收盘价。

3. **当日加速下跌**  
   - 要求当日涨幅 \(\ge min_daily_return\)（默认 -5%）；**且**  
   - 当日非跌停（按板块涨跌停幅度判定，见 4.8）。  
   - **不**把“近 20 日收盘新低”作为否决条件。滞涨补涨候选允许靠近阶段低点。

4. **ST**  
   - `exclude_st=true` 时，简称含 `ST` / `*ST` / `退` 的标的本层失败。名称取成分名，缺失时回退 `stock_basic_info`。

任一条失败：`signal_type` 仍可为 `catch_up`，但 `entry_signal=false`，`reason=catch_up_filtered`，judgment 写明未通过的子条件。

#### 4.4 双周期趋势否决

**改造点**：`filters.py`、`strategy_engine.py`、`scheduled_precompute.py`、`signal_storage.py`。

继续读 `sector_slope_store` 的入库斜率，不回到 VWAP 回归。预加载需同时取出 60 日与短窗的 `sector_slope`、`slope_r2`。

RPE 否决阈值**不是**行情页“走强”阈值。库内走强默认是 60 日斜率 \(\ge 0.001\) 且 \(R^2\ge 0.30\)；本策略只用更松的“非弱势”门。

`rpe_v2` 规则（同时满足才通过趋势关）：

- 60 日对数斜率 \(\ge\) `min_sector_slope_60`（默认 0.0005）。
- 60 日 `slope_r2` \(\ge\) `min_sector_slope_r2`（默认 0.15；**默认开启**，不是可选项）。
- `enable_short_slope_veto=true` 时，短窗对数斜率 \(\ge 0\)。短窗默认 `sector_slope_short_window=20`（有意不用库内短线展示窗 10）。
- 任一所需斜率或 \(R^2\) 缺失：若 `veto_on_missing_slope=true` 则否决。

旧配置安全值：`min_sector_slope_60=0`，`min_sector_slope_r2=0`（视为不启用 \(R^2\)），`enable_short_slope_veto=false`，`veto_on_missing_slope=false`。

参数名统一为 `min_sector_slope_60`、`min_sector_slope_r2`，禁止再使用 `min_sector_slope`。

追溯 `recompute_trace_for_stock` 的斜率改为 `_resolve_board_trend_slope`（按评估日 as-of），与 `screen_board` 同源。该修复列入 P0，避免 P0 期间选股与追溯斜率继续分裂。

---

### Phase 2（P1）：结构边界、离场提示、板块口径、主板块与去重

#### 4.5 结构过滤边界

**改造点**：`filters.py` `structure_filter`、`strategy_engine.py`。

仍要求现价站上最近支撑。在此基础上：

1. **最大下行距离**：\(D_{\%}=(P-S)/P \le max_downside_pct\)（默认 10%）。无阻力时同样适用，避免远离支撑 20%+ 仍因 `no_resistance` 放行。
2. **最小上行空间**：存在阻力时 \((R_{res}-P)/P \ge min_upside_pct\)（默认 6%）。
3. **RR 分母缓冲（替代“最小下行 1.5% 硬过滤”）**：  
   \[
   D_{\mathrm{eff}}=\max(P-S,\ min_downside_pct\cdot P),\quad
   RR=\frac{R_{res}-P}{D_{\mathrm{eff}}}
   \]
   `min_downside_pct` 默认 0.015。现价贴近支撑时仍允许作为候选，但 RR 不再被 0.3% 分母放大。`min_rr_to_resistance` 仍默认 1.5。
4. 无阻力：若已通过站上支撑与最大下行距离，则 `structure_valid=true`，`reason=no_resistance`，`rr=null`。

P1 **默认不切换** KDE 内核：继续 `close` + `volume`。`kde_price_field=typical`、`kde_weight_field=amount`、接入 `compute_kde_bundle` 均为后续独立开关，默认保持旧值，避免与 RR 边界改造混在同一 A/B。

第 6 节画像中的“上行空间 \(\ge 8\%\)、回踩支撑上方 2%～6%”只作为人工复核，不写入系统硬门槛。

#### 4.6 离场提示闭环

**改造点**：`trade_structure_plan.py`、`strategy_engine.evaluate_position`、`rpe_routes.py`、`backtest_runner.py`、观察池展示。

硬规则保持不变：

- 策略止损底线仍是收盘跌破结构支撑 `structure_break`。
- 正式交易 API 继续拒绝把 `fixed_pct` / `percent_stop` 等作为离场理由。

新增字段为**提示**，默认不自动平仓：

| 代码 | 触发 | 性质 |
|---|---|---|
| `structure_break` | 收盘 \(<\) 结构支撑 | 硬离场 |
| `z_reversion_exit` | 入场后 \(Z\) 升至 \(\ge z_reversion_target\)（默认 0.0），**且**持仓收益 \(>0\) | 止盈提示。仅 Z 回归但收益 \(\le 0\)（常见于板块下跌抹平偏离）不提示止盈 |
| `resistance_hit` | 最高价或收盘进入阻力的 98%～100% | 分批兑现提示 |
| `time_stop` | 持有满 `max_hold_days`（默认 15 个交易日），收益 \(\le time_stop_min_return\)（默认 3%）**且** \(Z\le time_stop_max_z\)（默认 -1.0） | 换仓提示。3% 是时间条件的辅助阈值，不是固定止损价 |

`evaluate_position`、观察池、正式交易 `live_eval`、回测必须使用同一套枚举。回测模拟默认按提示执行平仓，以便计量；报告中单独给出“仅硬止损”对照。

**`evaluate_position` 接口契约与 $Z$ 数据来源（性能边界）**：

- 现行 `evaluate_position(code, structure_support, date)` 不含持仓上下文与板块 $Z$；改造后需支持传入 `entry_price`、`entry_date`、`sector_id`、`config_id`（旧参数保持向后兼容，缺参时仅判定 `structure_break`）。
- 由于常规日终预计算只落库 `catch_up` / `lead`，持仓股涨回中性区（$Z \approx 0$，`in_band`）时 `rpe_signal_trace` **没有当日记录**。
- 因此规定两级获取策略（严禁在列表刷新接口中对多只持仓无缓存全板现算）：
  1. **日终补算（主路径）**：`scheduled_rpe_signals_cn` 末尾对当前活跃观察池与未平仓正式交易涉及的 `(code, sector_id)` 额外评估并写入当日 `z_score`（含 `in_band` 行，或写入持仓快照表），盘后查询直接读库。
  2. **盘中/缺失兜底**：当日无记录时仅允许单股按需现算并加当日短缓存（按 `(sector_id, trade_date, config_id)` 缓存板块基准），批量列表查询若缺失当日 $Z$ 则降级只返 `structure_break` 与 `resistance_hit`，不阻塞接口。

#### 4.7 板块口径、主板块、去重

**本机同花顺实测（2026-12-18）**：

- 行业名录 95 个，其中有成分 94 个；存在 1 组同名重复编码 `军工装备`（`881166` 与 `BK1705` 各 82 只，其中 `BK1705` 为东财风格编码误标为 `tonghuashun`，P1 实施前需核查并修正其 `board_code_source`）。按单板计，成分 `>150` 共 **6** 个：汽车零部件(271)、通用设备(251)、专用设备(200)、半导体(186)、化学制品(180)、化学制药(158)。`100～150` 共 9 个：建筑装饰(143)、电网设备(140)、医疗器械(140)、软件开发(138)、IT服务(130)、环境治理(111)、电力(110)、光学光电子(107)、电池(106)。
- 行业最大 271，且均为真实行业。**行业不设成分数上限。**
- 概念 141 个。`>500` 共 10 个：机器人概念 1209、人工智能 1082、华为概念 1007、芯片概念 907、储能 890、数据中心（AIDC）649、锂电池概念 606、军工 602、AI应用 521、商业航天 501。`300～500` 共 14 个。`150～300` 共 **26** 个。
- 若概念上限取 400，将额外去掉消费电子概念、低空经济、无人机、人形机器人、AI智能体、风电、绿色电力、医疗器械概念、东数西算（算力）、无人驾驶等，合计 **20** 个板，超出“只去掉超大泛概念”的目标。

**P1 扫描规格**：

1. `rpe_v2` 全市场默认 `scan.board_kind="industry"`。概念改为可选扫描；概念上限 `max_members_by_kind.concept=500`（只去掉 `>500` 的 10 个超大概念）。`300/400/500` 仅允许在回测中校准，不得在未改文档的情况下改生产默认。
2. 下列四处必须同时改读配置，禁止残留硬编码 `concept`：`scheduled_precompute.py`、`strategy_engine.screen()`、`frontend_interface.py` 全市场 live 与读 trace 返回的 `board_kind`、`stock_screening_routes.py` 在 `scope=cn` 时的默认 kind。
3. 剔除蹭板块个股的主力手段是 4.3 的 \(\rho\) 过滤，不是把中型概念整板删除。
4. **主板块**（单股、自选、追溯）替换“同 kind 成分最多”：
   - 行业：在成分数 \(\ge min_sector_members\) 的所属行业中，取**成分数最少**者（更细分）；并列取 `board_code` 升序。
   - 无合格行业时回退概念；概念同样取成分最少、且 `<= max_members_by_kind.concept` 的所属概念。
5. **同股去重与跨股排序规则（消除与主板块的冲突）**：
   - **行业扫描同股多行去重**（全市场约 237 只多行业股）：优先级为 **成分数最少（细分行业优先，与第 4 条主板块规则严格一致）→ `rpe_rank_score` 降序 → `|Z|` 降序 → `board_code` 升序**。确保选股页与追溯页落在同一 `sector_id`。
   - **概念扫描同股多行去重**：优先级为 **`rpe_rank_score` 降序 → `|Z|` 降序 → `board_code` 升序**。
   - **跨股默认列表排序**：`entry_signal` 降序 → `catch_up` 优先 → `rpe_rank_score` 降序 → `|Z|` 降序 → `code` 升序。
6. **落库字段**：`evaluate_in_sector` 计算并写入 `detail.sector_corr`（\(\rho\)）、`detail.sector_member_count`（板块成分数）、`detail.rpe_rank_score`，供 `load_traces` 与 `dedupe_rpe_rows_by_code` 直接读取，不在查询/去重时重算。

质量分（同一交易日、同一 `config_id` 的候选集内计算）：

\[
\begin{aligned}
n(x)&=\mathrm{clip}(x,0,1)\\
n(\rho)&=\mathrm{clip}((\rho+1)/2,0,1)\\
n(s_{60})&=\mathrm{clip}((s_{60}+0.002)/0.004,0,1)\\
n(|Z|)&=\mathrm{clip}(|Z|/3,0,1)\\
n(RR)&=\mathrm{clip}(\min(RR,5)/5,0,1)
\end{aligned}
\]

缺 \(\rho\) 记 \(n(\rho)=0\)；缺斜率记 \(n(s_{60})=0\)；无阻力导致 `rr` 为空时记 \(n(RR)=0.3\)（对应 RR=1.5）。

\[
rpe\_rank\_score=0.35\,n(\rho)+0.25\,n(s_{60})+0.15\,n(|Z|)+0.25\,n(RR)
\]

P0 若仍按概念扫描，去重可暂留 `|Z|`，但 P0 验收不得要求选股与追溯 `sector_id` 一致。P1 完成后，同一 `config_id`、同一交易日、同一股票，选股读预计算、预计算表、追溯页的 `sector_id` / `z_score` / `sector_slope` / `entry_signal` / `price_adjust` / `benchmark_mode` 必须一致。

---

### Phase 3（P2）：回测真实化与归因

#### 4.8 回测引擎（第 1 步先做最小集，P2 补归因）

**第 1 步必须完成**：

1. **按信号日取行情**：凡评估未来窗口，必须 `load_bars(..., end_date=覆盖 signal_date+horizon 的日期)` 或等价的按日切片。禁止无 `end_date` 取最新 K 线。信号日必须落在返回序列中，否则记失败样本，不得静默丢弃后假装样本完整。
2. **费用**：买卖双边 `commission_bps` + `slippage_bps`；卖出加 `stamp_duty_bps`。基线与 A/B 使用同一费率。
3. **命中时序**：逐日记录首次达标日 \(t_{hit}\) 与首次破位日 \(t_{break}\)，仅当 \(t_{hit}\) 存在且（无破位或 \(t_{hit}<t_{break}\)）才算命中。
4. **组合净值**：按日期推进；`max_positions=10`，单仓等权 \(1/N\)。同日候选超过空槽时，按当日排序规则截断（旧基线用 `|Z|`，P1 后用 `rpe_rank_score`）。输出每日净值、资金利用率、年化、夏普、最大回撤。
5. **基线口径**：与当时生产一致。第 1 步基线用概念 + none + VWAP。报告必须写明 `board_kind`、`price_adjust`、`benchmark_mode`、`date_step`、`max_boards`。

**交易约束（第 1 步一并做，否则基线仍偏乐观）**：

- 信号日收盘后，下一交易日开盘买入。
- 买入日若开盘一字涨停：`open >= prev_close * (1+limit_pct)` 且最高=最低=开盘，则放弃该笔。
- A 股 T+1：买入当日不得卖出；最早在买入后的下一交易日检查离场。
- `limit_pct`：主板 10%，创业板/科创板 20%，北交所 30%，ST 5%。
- 卖出日若一字跌停：顺延至下一可卖出开盘；最多顺延 `max_exit_delay_days=5` 个交易日，仍无法卖出则按最后可交易收盘强制记账并标记 `exit_blocked`。
- 命中率报告与交易模拟报告分开：前者可用信号日收盘作观察锚点，后者必须用 T+1 开盘。

P0/P1 的 A/B 必须复制基线的日期区间、`date_step`、费用与组合规则，只替换信号配置。

#### 4.9 归因（P2）

`summary.attribution` 至少包括：

- 60 日斜率三分位
- \(\rho\)：`<0.35` / `0.35～0.55` / `>=0.55`
- \(D_{\%}\) 与 RR 分层
- 离场原因占比与平均收益：`z_reversion_exit` / `resistance_hit` / `structure_break` / `time_stop` / `horizon` / `exit_blocked`

---

## 5. 配置模板

### 5.1 默认骨架安全值（写入 `get_default_rpe_config()`）

新增键的默认值必须保持旧行为，供深合并使用：

```python
{
    "price_adjust": "none",
    "benchmark_mode": "vwap_legacy",
    "sector_slope_short_window": 20,
    "enable_short_slope_veto": False,
    "min_sector_slope_60": 0.0,
    "min_sector_slope_r2": 0.0,
    "veto_on_missing_slope": False,
    "catch_up_quality": {
        "enabled": False,
        "corr_window": 60,
        "corr_min_obs": 40,
        "min_sector_corr": 0.35,
        "self_return_window": 20,
        "min_self_return_20d": -0.12,
        "min_self_return_5d": -0.08,
        "min_daily_return": -0.05,
        "exclude_st": True,
    },
    "min_upside_pct": 0.0,
    "min_downside_pct": 0.0,
    "max_downside_pct": 0.0,
    "kde_price_field": "close",
    "kde_weight_field": "volume",
    "exit_rules": {
        "z_reversion_target": 0.0,
        "require_positive_pnl_for_z_exit": True,
        "max_hold_days": 15,
        "time_stop_min_return": 0.03,
        "time_stop_max_z": -1.0,
        "auto_close_on_hint": False,
    },
    "scan": {
        "board_kind": "concept",
        "min_sector_members": 5,
        "max_members_by_kind": {"industry": None, "concept": None, "index": None},
        "max_results": 200,
        "max_boards": None,
    },
    "backtest": {
        "horizon_days": 40,
        "target_relative_pct": 0.08,
        "max_positions": 10,
        "stamp_duty_bps": 5.0,
        "commission_bps": 5.0,
        "slippage_bps": 5.0,
        "max_exit_delay_days": 5,
        "date_step": 1,
    },
}
```

`min_upside_pct=0`、`max_downside_pct=0`、`min_downside_pct=0` 表示旧配置不启用对应边界。

### 5.2 优化配置 `rpe_v2` 模板（新建行，不覆盖旧 default）

```python
{
    "price_adjust": "qfq",
    "benchmark_mode": "index_or_ew",
    "sector_slope_short_window": 20,
    "enable_short_slope_veto": True,
    "min_sector_slope_60": 0.0005,
    "min_sector_slope_r2": 0.15,
    "veto_on_missing_slope": True,
    "catch_up_quality": {
        "enabled": True,
        "corr_window": 60,
        "corr_min_obs": 40,
        "min_sector_corr": 0.35,
        "self_return_window": 20,
        "min_self_return_20d": -0.12,
        "min_self_return_5d": -0.08,
        "min_daily_return": -0.05,
        "exclude_st": True,
    },
    "min_upside_pct": 0.06,
    "min_downside_pct": 0.015,
    "max_downside_pct": 0.10,
    "kde_price_field": "close",
    "kde_weight_field": "volume",
    "exit_rules": {
        "z_reversion_target": 0.0,
        "require_positive_pnl_for_z_exit": True,
        "max_hold_days": 15,
        "time_stop_min_return": 0.03,
        "time_stop_max_z": -1.0,
        "auto_close_on_hint": False,
    },
    "scan": {
        "board_kind": "industry",
        "min_sector_members": 5,
        "max_members_by_kind": {"industry": None, "concept": 500, "index": None},
        "max_results": 200,
        "max_boards": None,
    },
    "backtest": {
        "horizon_days": 40,
        "target_relative_pct": 0.08,
        "max_positions": 10,
        "stamp_duty_bps": 5.0,
        "commission_bps": 5.0,
        "slippage_bps": 5.0,
        "max_exit_delay_days": 5,
        "date_step": 1,
    },
}
```

P0 预计算 `rpe_v2` 时，若 P1 尚未上线，允许临时把该配置的 `scan.board_kind` 保持 `concept`，待 P1 再改为 `industry` 并重跑预计算。切换扫描口径必须重预计算，禁止混读旧概念 trace。

---

## 6. 策略画像（人工复核，非系统硬过滤）

系统硬过滤以第 4、5 节为准。下列条目供选股后人工复核，**不得**在未改配置规格的情况下直接当成代码门槛。现行流动性仍按上市板别分层均额（主板 3000 万等）+ 换手 0.8%。

### 6.1 黄金适用区

- 板块：同质化细分行业（半导体设备/材料、有色、化工、电力设备/电网、军工、券商、煤炭/油气等），60 日与 20 日斜率共振向上。
- 个股：行业内二三线、与板块同源的补涨股。
- 流动性画像：日均成交额大约 1 亿～15 亿元、换手大约 1.5%～6%。
- 量价画像：KDE 密集区清晰；回踩支撑上方约 2%～6%；上方阻力空间最好 \(\ge 8\%\)。

### 6.2 排雷区

- 宽概念中 \(\rho<0.35\) 的蹭概念股。
- 自身暴跌导致的假补涨；ST / 退市风险简称。
- 独立庄股、连板妖股。
- “板块核心权重龙头”目前**无系统定义**（未规定市值、成交额或涨幅分位），只作人工回避，不写入自动过滤与验收。

---

## 7. 验收标准

### 7.1 第 1 步（度量尺）

- 构造信号日早于“最新 `horizon+80` 根 K 线”的样本，回测仍能取到该信号日及之后窗口。
- 费用、T+1 卖出、涨跌停放弃/顺延有单测。
- 基线报告含样本数、跳过数、`exit_blocked` 数；`date_step=1`。

### 7.2 P0

- 旧 `default` 在部署后 `price_adjust` 仍为 `none`，`benchmark_mode` 仍为 `vwap_legacy`。
- `rpe_v2` 预计算 trace 的 `price_adjust=qfq`；选股默认读取该口径，页面展示前复权。
- 已知除权样本在除权日前后 5 个交易日，\(Z\) 不再因除权跳变超过 0.5。
- 构造“其余成分涨跌为 0、单只低价股成交量变为 10 倍”：`index_or_ew` 下其他成分 \(Z\) 的绝对变化 `< 0.05`；同一构造在 `vwap_legacy` 下应明显更大。
- 质量过滤：20 日跌超 12% **或** 5 日跌超 8% 的样本均不得入场（分别覆盖单边超标单测）；仅创新低但当日跌幅温和的样本不得仅因新低被剔除。
- 因子门禁：`stock_adj_factor` 历史追平至最新交易日；前置 `adj_factor_cn_daily` 失败时 `rpe_v2` 预计算中止并记失败。
- 追溯斜率与同日 `screen_board` 的 `sector_slope` 一致。
- 预计算内存峰值仍低于 3.5GB。

### 7.3 P1

- 全市场默认行业扫描；硬编码 `concept` 四处均已改为读配置。
- `002371` 类同属半导体与半导体设备的股票，主板块为成分更少的半导体设备（在成分数达标前提下）。
- 概念成分 `>500` 的板块不进入概念扫描。
- 结构：贴近支撑不再因 RR 虚高直接通过；\(D_{\%}>10\%\) 即使无阻力也不入场；RR 使用 \(D_{eff}\)。
- 同一 `rpe_v2`、同一交易日，选股/预计算/追溯关键字段一致。

### 7.4 业务效果（同区间 A/B）

- 基线与实验使用同一区间、同一费用、同一组合规则。
- 交易模拟有效成交样本基线不少于 80 笔；不足则只报告样本，不作“提升”结论。
- 同时满足：最大回撤不劣于基线超过 1 个百分点；胜率与盈亏比至少一项提升，另一项下降不超过 2 个百分点（胜率）或 0.1（盈亏比）。未达上述门槛则记录结果并回调参数，不得宣称优化成功。
- 噪音：ST、除权假信号、低相关入场数量相对基线下降，并给出下降比例。

### 7.5 测试

`test/test_rpe_*.py` 适配通过，并至少补充：基准污染对照、\(t_0\) 停牌顺延、配置深合并不升级旧 default、质量过滤与/或关系、双周期斜率、RR 分母缓冲、回测信号日对齐、组合净值、主板块取细分行业。

---

## 8. 文档同步（实施时，不在本次方案修订范围外扩写）

P0/P1 合并前同步更新：

- `RPE_比价效应_信号计算规则.md`：新 \(I_t\)、\(R^{norm}\)、\(t_0\)、质量过滤、结构边界、离场提示。
- `RPE_比价效应_业务简化版.md`：默认口径与买卖提示。
- `RPE_STRATEGY_IMPLEMENTATION_DESIGN.md`：trace 唯一键已含 `sector_id`、预计算口径、配置隔离。
