# SMC 结构事件每日采集与管理端查询 — 业务规则与设计文档

> **版本**：v1.0  
> **状态**：已确认（Q1～Q17 决策全部锁定）  
> **关联算法文档**：`docs/features/支撑阻力与形态识别_算法说明.md`  
> **列表字段说明**：`docs/features/SMC结构事件列表字段说明.md`（管理端列表列 / 详情抽屉取值与参数）  
> **核心代码基准**：`backend_core/analysis/market_structure.py`、`backend_core/analysis/smc_engine.py`、`backend_core/analysis/swing_zigzag.py`

---

## 1. 建设背景与目标

个股分析页「波段与趋势（价格行为分析）」已完整实现基于 ZigZag 分形摆动点的 SMC（Smart Money Concepts）日线结构分析，包含：
- **结构事件**：`CHOCH`（性质转换）、`BOS`（结构延续 / 结构位移未确认）；
- **关键价区**：订单块（`OB`，Order Block）、公允价值缺口（`FVG`，Fair Value Gap）。

此前 SMC 仅在用户打开个股分析页时按单股实时计算，无法在全市场维度回答以下问题：
- 「今日全市场有哪些股票刚刚触发了看涨 CHOCH / 看涨 BOS？」
- 「某只股票历史上历次结构转换的时间、价位和当时 OB/FVG 上下文是什么？」
- 「各类结构事件的每日触发密度与后续表现如何统计与回测？」

### 1.1 一期定位与非目标
- **核心定位（Q1）**：用于**全市场筛选、策略信号统计与事件追踪复盘**。
- **非目标**：
  - 不替代个股分析页的实时交互计算与 SVG 折线渲染；
  - 不修改 `smc_engine.py` / `market_structure.py` / `swing_zigzag.py` 现有业务判定规则；
  - 不入策略硬筛，保持与形态短期三态并列参考；
  - 不发起任何外部第三方网络请求（如在线补拉复权因子）；
  - **不**把第三方库 `smartmoneyconcepts` 写入生产事件表或替换 `smc_engine`；对照现算走管理端独立菜单「SMC 结构事件-第三方组件 / SMC 扫荡池-第三方组件」（`/api/admin/smc-thirdparty/*`，可选依赖），或 `test/compare_smc_with_smartmoneyconcepts.py`；
  - 交易服务请走**交易级过滤**（`trade_grade.py` / 管理端 `trade_grade=true`），详见 `docs/features/SMC交易级过滤_规则说明.md`；宽事件表仍保持扫描密度。

---

## 2. 业务规则（已锁定口径）

### 2.1 数据粒度：事件驱动 + 点时快照（Q2、Q5）
1. **仅记录当日新触发事件**：对基准交易日 `T`，仅当 `smc.last_event` 存在且 `last_event.bar_date == T` 时写入一条事件记录；当日未触发新结构事件的股票不落库。
2. **单股单日唯一性**：依据 `smc_engine.detect_structure_events` 现有规则，同一根 K 线若同时满足多空破位，仅保留 `|excess_pct|` 更大者；因此同一股票在同交易日、同市场、同周期下最多产生 **1 条** 结构事件。
3. **点时快照（Point-in-Time）**：每日仅按当日 `T` 收盘后可见的历史窗口（最近 180 根日线）判定，**后续交易日绝不回改历史已入库记录**，确保历史统计与回测无未来函数污染。
4. **重跑幂等清理（Q10）**：人工重跑某交易日 `T` 时，在单事务内执行：
   - 对本次命中记录按唯一键 `(code, trade_date, market_type, period)` 执行 `INSERT ... ON CONFLICT DO UPDATE`；
   - 删除 `(trade_date=T, market_type, period)` 作用域内（若指定了 `stock_codes` 则限定在 `stock_codes` 内）本次未再命中的旧记录，杜绝幽灵脏数据。

### 2.2 市场、周期与股票池范围（Q3、Q9）
1. **市场与周期**：
   - 定时采集范围：A 股个股 / 指数 / 板块，周期含日线（`daily`）、已收盘周线（`weekly`，周五标签）、已收盘月线（`monthly`，月末交易日标签）；
   - 数据库表结构与查询接口的 `market_type`、`period` 为字符串字段；港股 SMC 仍可后置扩展。
2. **扫描股票池**：
   - 取 `historical_quotes` 在目标交易日 `T` 有有效收盘行情（`high/low/close IS NOT NULL`）的全部 A 股；
   - 满足算法最低 K 线根数要求（`len(bars) >= fractal_left + fractal_right + 5 = 9`）；
   - **采集阶段不做主观过滤**（不剔除 ST、北交所、小市值或低成交额个股），保持客观事实完整；「排除 ST」等筛选放在查询层与管理端页面。

### 2.3 价格复权口径（Q4）
- 个股分析页盘后默认使用前复权（`adjust=qfq`），而生产 PostgreSQL 库内 `stock_adj_factor` 表已缓存 8,271 只股票的复权因子（全表读取仅 ~0.17s）。
- 批处理严格遵循**「本地只读复权因子，零外部网络请求」**原则：
  1. 启动批算时一次性从 `stock_adj_factor` 加载因子并按 `code` 分组升序排列；
  2. 若某股票在库内存在有效复权因子（且 `f_T > 0`），复用 `backend_api.utils.adj_quotes.apply_qfq_to_bars`（公式 `P_qfq = P_raw × f_t / f_T`，按日 forward-fill）对当前 180 根窗口做前复权，记录 `price_adjust = 'qfq'`；
  3. 若库内无该股票复权因子或因子异常，自动降级为不复权原价计算，并记录 `price_adjust = 'none'`；
  4. **禁止**在批算过程中触发 Sina / BaoStock / AkShare 外部拉取，确保全市场任务不被限速阻塞。
- 当指定历史交易日 `T` 做回填/重跑时，前复权锚定因子 `f_T` 取 `trade_date <= T` 的最新因子（若该股票全部因子日均晚于 `T`，则锚定该股票首个因子或保持 `<= T` 过滤后的最新因子；若 `<= T` 无因子则降级 `none`），与点时视角一致。

### 2.4 事件类型收录范围（Q7）
全量收录 `smc_engine` 定义的 5 类 `event_key`：

| `event_key` | `event_type` | `direction` | 中文标签 | 触发语义 |
| :--- | :--- | :--- | :--- | :--- |
| `choch_bullish` | `choch` | `bullish` | 看涨性质转换 | 破位语境为 `bearish` 时，收盘有效突破最近摆动高点 |
| `choch_bearish` | `choch` | `bearish` | 看跌性质转换 | 破位语境为 `bullish` 时，收盘有效跌破最近摆动低点 |
| `bos_bullish` | `bos` | `bullish` | 看涨结构延续 | 破位语境为 `bullish` 时，收盘有效突破最近摆动高点 |
| `bos_bearish` | `bos` | `bearish` | 看跌结构延续 | 破位语境为 `bearish` 时，收盘有效跌破最近摆动低点 |
| `structure_shift_unconfirmed` | `bos` | `bullish` / `bearish` | 结构位移未确认 | 破位语境为 `neutral` 时上破摆动高或下破摆动低 |

入库列 `trend` / `trend_label` 由 `market_structure._trend_from_labels` 给出，`transition` 的中文标签为「趋势转换」。入库列 `structure_bias` 只按趋势映射：上升为看涨、下降为看跌，转换、震荡、信息不足为中性。CHOCH/BOS 分类另用破位语境：趋势为 `transition` 时，若 `trend_meta` 仍能识别前序空头或看多结构，上破或下破可以记为 CHOCH，不因展示偏向为中性而改记「结构位移未确认」。判定顺序、原因码和展示偏向的差异见 `docs/features/支撑阻力与形态识别_算法说明.md` §1.3，列表读法见 `docs/features/SMC结构事件列表字段说明.md` §3。

### 2.5 附带结构上下文（Q8）
利用两阶段策略——**全市场先算轻量结构事件，仅对当日命中事件的个股补算 OB / FVG**（额外耗时 < 5 秒）：
- **核心结构化列**：事件核心属性（`event_type`、`direction`、`event_key`、`event_key_label`）、趋势上下文（`trend`、`trend_label`、`structure_bias`、`structure_bias_label`）、破位数值（`level`、`level_date`、`close`、`excess_pct`、`buffer_mult`、`atr`）、口径（`price_adjust`）、OB/FVG 计数与最近关键区摘要列（`active_ob_count`、`open_fvg_count`、`nearest_active_ob_dir/low/high`、`nearest_open_fvg_dir/low/high`、`smc_summary`）。
- **扩展明细 `detail`（JSONB）**：保存触发当日的完整 `last_event`、精简 `order_blocks`（活跃/缓解/远近）、精简 `fvgs`（未回补/部分回补/已回补）、`trend_meta`、近端 `points`（HH/HL/LH/LL 序列）与 `params`，支撑管理端详情抽屉展示与未来高级筛选。

---

## 3. 数据库设计（PostgreSQL + Alembic）

### 3.1 表结构：`smc_structure_events`

遵循项目 Alembic 同步规范，通过 `alembic/versions/` 新增 revision（`0012_smc_structure_events`）幂等建表，并同步挂入「A股收盘后标准流程」。

```sql
CREATE TABLE IF NOT EXISTS smc_structure_events (
    id BIGSERIAL PRIMARY KEY,
    code VARCHAR(20) NOT NULL,
    name VARCHAR(200),
    market_type VARCHAR(10) NOT NULL DEFAULT 'CN',
    period VARCHAR(16) NOT NULL DEFAULT 'daily',
    trade_date DATE NOT NULL,

    -- 事件核心标识
    event_type VARCHAR(16) NOT NULL,          -- 'choch' | 'bos'
    direction VARCHAR(16) NOT NULL,           -- 'bullish' | 'bearish'
    event_key VARCHAR(40) NOT NULL,           -- 5类 event_key
    event_key_label VARCHAR(64),

    -- 破位价格与幅度
    level DOUBLE PRECISION,                   -- 被突破/跌破的摆动点价格
    level_date DATE,                          -- 该摆动点日期
    close DOUBLE PRECISION,                   -- 触发日收盘价（对应 price_adjust 口径）
    excess_pct DOUBLE PRECISION,              -- 超越摆动点幅度（%）
    buffer_mult DOUBLE PRECISION,             -- 实际破位缓冲倍数
    atr DOUBLE PRECISION,                     -- 触发日 Wilder ATR(14)

    -- 结构背景
    trend VARCHAR(24),                        -- uptrend | downtrend | transition | range | insufficient
    trend_label VARCHAR(32),
    structure_bias VARCHAR(16),               -- bullish | bearish | neutral
    structure_bias_label VARCHAR(16),
    price_adjust VARCHAR(10) NOT NULL DEFAULT 'qfq',  -- 'qfq' | 'none'

    -- 伴生 OB / FVG 摘要（便于列表直接展示与筛选）
    active_ob_count INTEGER NOT NULL DEFAULT 0,
    open_fvg_count INTEGER NOT NULL DEFAULT 0,
    nearest_ob_direction VARCHAR(16),
    nearest_ob_low DOUBLE PRECISION,
    nearest_ob_high DOUBLE PRECISION,
    nearest_fvg_direction VARCHAR(16),
    nearest_fvg_low DOUBLE PRECISION,
    nearest_fvg_high DOUBLE PRECISION,
    smc_summary TEXT,

    -- 完整上下文明细（OB 列表、FVG 列表、HH/HL 摆动点、params 等）
    detail JSONB,

    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_smc_structure_events_key
        UNIQUE (code, trade_date, market_type, period)
);
```

### 3.2 索引设计
```sql
CREATE INDEX IF NOT EXISTS ix_smc_events_date_mkt_period
    ON smc_structure_events (trade_date DESC, market_type, period);

CREATE INDEX IF NOT EXISTS ix_smc_events_date_event_key
    ON smc_structure_events (trade_date DESC, event_key);

CREATE INDEX IF NOT EXISTS ix_smc_events_date_dir_type
    ON smc_structure_events (trade_date DESC, direction, event_type);

CREATE INDEX IF NOT EXISTS ix_smc_events_code_date
    ON smc_structure_events (code, trade_date DESC);
```

### 3.3 容量与性能预估
- **日增量**：常规交易日 ~200～600 行，大波动日峰值 ~1,400 行，年均约 **10～25 万行**；
- **单行大小**：含精简 JSONB 约 1.5～2.5 KB，全年数据+索引约 **300～600 MB**，对 PostgreSQL 无任何压力。

---

## 4. 批量计算引擎与性能优化设计（Q15）

### 4.1 架构与模块划分
新增独立模块包 `backend_core/analysis/smc_events/`：
- `storage.py`：PostgreSQL 批量 `ON CONFLICT DO UPDATE` upsert、作用域清理、分页查询与统计聚合查询；
- `batch_engine.py`：
  - 批量按日期窗口一次 SQL 加载行情（`WHERE date >= :min_date AND date <= :max_date`，180 交易日向前取 300 自然日冗余缓冲，覆盖停牌与长假）；
  - 一次性全量读取 `stock_adj_factor`（~0.17s），内存中按股票本地前复权；
  - 支持**单日计算** `compute_smc_events_for_date` 与**历史区间内存切片回填** `compute_smc_events_for_range`（只查一次库，在内存中沿每个交易日滑窗重放）；
  - 两阶段计算 + 多进程并行（`ProcessPoolExecutor`，默认 worker 数 `min(4, cpu_count)`，支持环境变量 `SMC_EVENTS_WORKERS` 覆盖，设为 `1` 可走单进程便于测试/调试）。
- `scheduled_precompute.py`：定时/工作流封装入口 `run_smc_events_precompute`、`scheduled_smc_events_cn`。

### 4.2 零口径漂移的纯工程优化（保证 100% 金标一致）
1. **避免 `ROW_NUMBER()` 窗函数全表扫描**：改为日期范围单次 SQL（实测从 ~88s 降至 ~16s）。
2. **两阶段算 SMC**：
   - Stage 1：对每只股票运行与 `analyze_market_structure` 完全等价的 `wilder_atr → find_fractal_pivots → _augment_with_window_extremes → zigzag_from_fractals → _label_hhhl → detect_structure_events`（若无历史事件则补 `_snapshot_last_event`）；判断 `last_event.bar_date == target_date`。
   - Stage 2：仅对命中的个股（通常占全市场 5%～25%）调用完整 `analyze_market_structure` 生成 OB、FVG、合并/远近相关性标注、`smc_summary` 与 `detail`。
3. **无语义差异的微优化**：
   - 预解析 `date` 对象，消除 `_parse_bars` 与 `parse_ohlc_bars` 内对同一根 K 线重复调用 `datetime.strptime`；
   - `detect_structure_events` 扫描 K 线时，仅当新的摆动点进入已确认集合 `active`（`p["index"] + cr < i`）时才重新计算 `_trend_from_labels(active)` / `last_high` / `last_low`（180 根 K 线中 `active` 实际仅变化 ~8～15 次，可减少 ~90% 的重复 `_trend_from_labels` 调用，输出逐字段完全一致）。
4. **金标验证要求**：单测中对多只合成与真实 K 线序列对比「批算引擎结果」与「直接调用 `analyze_market_structure` + `apply_qfq_to_bars`」的 `event_type`、`direction`、`event_key`、`level`、`level_date`、`close`、`excess_pct`、`buffer_mult`、`trend`、`structure_bias`、`active_ob_count`、`open_fvg_count`，断言 **100% 一致**。

### 4.3 全市场时长预算
- **单日 A 股全市场（~5,600 只，4 核）**：SQL 加载 ~16s + 复权因子 0.2s + 4 核两阶段计算 ~10～20s + 批量写入 <0.5s ≈ **27～38 秒**；
- **对比现有收盘流程（50～80 分钟）**：占比 < 1.2%，完全适合日常定时执行。

---

## 5. 工作流节点与历史回填设计（Q6、Q11、Q13、Q14）

### 5.1 工作流节点注册：`smc_events_cn`
- **节点 Key**：`smc_events_cn`
- **显示名**：`SMC结构事件日算(A股)`
- **分类**：`strategy`
- **参数 Schema（支持单日 / 区间单独重跑）**：
  - `trade_date`（`date`，可选）：指定单个交易日重跑；留空默认取 `historical_quotes` 最新交易日；
  - `start_date`（`date`，可选）：区间重跑开始日期；
  - `end_date`（`date`，可选）：区间重跑结束日期（与 `start_date` 配合走内存切片批量补算）；
  - `force`（`boolean`，默认 `false`）：强制执行，绕过流程级休市跳过。
- **休市守卫规则**：
  - 未显式传入 `trade_date` / `start_date` / `end_date` 且未勾选 `force` 时，若今日为 A 股休市日则自动 `NodeResult.skip`；
  - **只要显式指定了 `trade_date` 或 `start_date`/`end_date`（单独重跑历史日），自动绕过休市跳过**，方便周末/节假日补采。
- **工作流返回值**：返回 `saved`、`hit_count`、`screened`、`trade_date`（或 `dates` 列表）、`elapsed_sec`，自动适配 `signal_count.classify_signal_payload` 日志统计展示。

### 5.2 自动挂入「A股收盘后标准流程」
- 在 Alembic revision `0012_smc_structure_events` 中幂等插入节点到 `A股收盘后标准流程`：
  - 位置：`cupb_signals_cn`（若不存在则 `sepa_signals_cn`，再回退 `cn_historical`）之后；
  - 失败策略：`on_failure = 'continue'`，确保异常不会阻断推荐简报等后续节点。

### 5.3 命令行历史回填脚本
- 新增 `scripts/backfill_smc_events.py`：
  - 参数：`--start-date YYYY-MM-DD`、`--end-date YYYY-MM-DD`（或 `--days N` 回填最近 N 个交易日）、`--market CN`、`--workers 4`、`--codes 000001,600519`（可选局部代码调试）；
  - 内部直接调用 `compute_smc_events_for_range`，一次查库内存滑窗按日计算并逐日事务提交，打印每日命中数与耗时进度。

---

## 6. 管理端 API 与功能页设计（Q16、Q17）

### 6.1 后端管理端 API（`backend_api/admin/smc_events_admin_routes.py`）
路由前缀：`/api/admin/smc-events`，鉴权：统一使用 `Depends(get_current_admin)`。

1. `GET /api/admin/smc-events` — **分页查询事件列表 + 同口径统计概览**
   - 查询参数：
     - `trade_date`（单日）或 `start_date` + `end_date`（日期范围；均为空时默认取库内最新 `trade_date`）
     - `code_or_name`（代码/名称模糊匹配）
     - `event_type`（`choch` / `bos`）
     - `direction`（`bullish` / `bearish`）
     - `event_key`（多选逗号分隔或单值）
     - `trend`（`uptrend` / `downtrend` / `transition` / `range` / `insufficient`）
     - `price_adjust`（`qfq` / `none`）
     - `exclude_st`（`bool`，默认 `false`，过滤名称含 `ST`/`退`）
     - `market_type`（默认 `CN`）、`period`（默认 `daily`）
     - `sort_by`（`trade_date` / `excess_pct` / `code`）、`sort_order`（`desc` / `asc`）
     - `page`（默认 1）、`page_size`（默认 50，最大 200）
   - 返回：`items`、`total`、`page`、`page_size`、`effective_date_range`、`latest_trade_date`、`summary`（总触发数 + 5 类 `event_key` 分布计数 + 多/空计数）。
2. `GET /api/admin/smc-events/{event_id}` — **单条事件完整明细**（含完整 `detail` JSONB：OB/FVG 列表、摆动点、参数）。
3. `GET /api/admin/smc-events/dates` — **已入库可用交易日列表**（最近 60 个有事件的交易日及当日触发总数，供前端快速切换日期）。
4. `POST /api/admin/smc-events/recompute` — **手动按单日或区间补算/重跑**
   - 请求体：`{ trade_date?, start_date?, end_date?, stock_codes?, market_type='CN', period='daily'|'weekly'|'monthly' }`
   - 同步执行并返回 `screened`、`hit_count`、`saved`、`deleted_stale`、`elapsed_sec`、`dates`。
5. `GET /api/admin/smc-events/export` — **按当前筛选条件导出 CSV**（UTF-8 BOM，Excel 直接打开不乱码，上限 10,000 行）。

### 6.2 管理端前端页面（`admin/src/views/SmcEventsView.vue`）
- **菜单归属**：侧边栏 **「策略」** 分组下，名称 `SMC 结构事件`，路由 `/smc-events`，归档码 `策-SMC`（同步更新 `admin/src/router/index.ts`、`admin/src/views/AdminLayout.vue`、`admin/src/archive/catalog.ts`）。
- **页面 4 大核心区域**：
  1. **筛选栏**：单日 / 日期区间切换（默认最新事件日，提供最近事件日快捷下拉）、代码/名称搜索、事件类型、方向、`event_key`、当前趋势、复权口径、「排除 ST」开关、查询与重置；
  2. **统计概览条**：展示总触发数及 5 类 `event_key` 胶囊计数，**点击任意计数卡片可一键切换/取消对应 `event_key` 过滤**；
  3. **分页结果表 + 详情抽屉**：展示交易日、代码、名称、事件标签（按多空/CHOCH/BOS 区分色标）、结构偏向与趋势、破位价位（含原摆动点日期）、当日收盘与超幅%、活跃 OB / 未补 FVG 数量及最近价区、价格口径；点击行或「详情」按钮打开右侧抽屉，展示完整 `smc_summary`、OB 明细表、FVG 明细表及近期 HH/HL 摆动点；**各列取值与参数见** `docs/features/SMC结构事件列表字段说明.md`；
  4. **快捷运维区**：支持「手动补算/重跑」弹窗（可选单日或区间及可选指定股票代码）和「导出 CSV」按钮。

---

## 7. 测试与验收计划

1. **金标一致性测试（`test/test_smc_events_batch.py`）**：
   - 验证纯工程微优化后的事件检测与原始 `detect_structure_events` / `analyze_market_structure` 逐字段 100% 一致；
   - 验证本地前复权批算结果与个股页 `apply_qfq_to_bars` + `analyze_market_structure` 100% 一致；
   - 验证无复权因子自动降级为 `price_adjust='none'` 且不发起任何外部请求；
   - 验证两阶段计算仅对当日触发股票补算 OB/FVG、重跑清理幽灵旧事件、区间内存切片回填与逐日计算结果一致。
2. **工作流与接口测试（`test/test_smc_events_workflow_and_api.py`）**：
   - 验证 `smc_events_cn` 节点注册、`param_schema`、显式传 `trade_date` / `start_date`+`end_date` 绕过休市跳过、未传日期遇休市跳过；
   - 验证管理端列表查询、5 类分布统计、排除 ST、详情接口、CSV 导出接口。
3. **本地库实测验收**：
   - 执行 `python scripts/db_migrate.py upgrade --yes` 验证 Alembic 迁移成功且工作流节点挂载成功；
   - 对本地最新交易日实跑一次全市场 `smc_events_cn` 计算，核实端到端耗时、入库条数与任意抽样个股分析页结果一致；
   - 执行管理端前端构建检查（`npm run build` 或类型检查 `vue-tsc`）确保零编译报错。
