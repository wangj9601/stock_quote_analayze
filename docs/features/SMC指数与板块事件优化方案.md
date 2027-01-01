# SMC 指数、行业与概念板块结构事件优化方案（v2 · 阿里云基线修订版）

> **文档状态**：v2 修订完成（基于阿里云生产库真实数据体检 + 吸收 `SMC指数与板块事件优化方案_审查意见.md` 全部有效意见 + 锁定“行业以同花顺 `88` 体系为准”原则）  
> **修订日期**：2027-01-01  
> **父文档 / 关联基线**：
> - `docs/features/SMC结构事件_指数与板块扩展_业务规则与设计.md`（一期 Q1～Q17 扩展规则）
> - `docs/features/SMC趋势转换与CHOCH判定逻辑优化方案.md`（个股 v2 / `Exp-2` + 方案 A 修订版）  
> **涉及核心模块**：
> - `backend_core/analysis/smc_events/context_tags.py`（旁路共振上下文）
> - `backend_core/analysis/smc_events/batch_engine.py` / `storage.py` / `trade_grade.py`
> - `backend_core/analysis/market_structure.py` / `smc_engine.py` / `index_analysis_bundle.py`
> - `admin/src/views/SmcEventsView.vue` & `admin/src/services/smcEvents.service.ts`
> - `scripts/backfill_smc_v2_2y.py` & `scripts/shadow_compare_smc_index_board.py`

---

## 1. 阿里云生产数据基线与现状盘点

> **口径说明**：本机开发库非个股行情存在残缺，以下评估统一以**阿里云生产库（`47.99.185.87`）截至 `2026-12-31` 的只读体检数据**为准。

### 1.1 行情覆盖与 K 线根数分布（阿里云生产库）

| `market_type` | 行情表 | 标的总数 | 满 180 根数 | `<60` 根数 | K 线中位数 | 行情区间 | `2026-12-31` 完整性 | 现存日线事件 |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- | :--- |
| **`CN_IDX`** | `index_historical_quotes` | 562 | **562 (100%)** | 0 | 733 根 | `2023-09-04`~`2026-12-31` | 562 / 562 全齐 | 2,034 条（213 交易日） |
| **`CN_IND`** | `industry_board_historical_quotes` | 95 | **95 (100%)** | 0 | 506 根 | `2024-12-03`~`2026-12-31` | 94 / 95 全齐 | 3,108 条（442 交易日） |
| **`CN_CON`** | `concept_board_historical_quotes` | 160 | **121 (75.6%)** | 39 | 506 根 | `2022-12-22`~`2026-12-31` | 160 / 160 全齐 | 4,070 条（453 交易日） |

- **6 只标杆宽基均满 3 年**：`000001.SH`、`000300.SH`、`399001.SZ`、`399006.SZ` 均为 **806 根**；`000688.SH`（科创 50）与 `000016.SH`（上证 50）均为 **734 根**。
- **v2 基线状态声明**：个股 v2（`Exp-2` + 方案 A）代码已同步至双云并正在执行个股 2 年回填；阿里云/百度云库内现存的 `CN_IDX / CN_IND / CN_CON` 历史行仍为旧 v1 口径。**影子对照一律按交易日显式开关重算，绝不把库内旧行当作 `Exp-2` 基线**。

### 1.2 行业归属根因与锁定原则（同花顺 `88` 体系）
阿里云 `industry_board_constituents` 混存了 514 个无行情的东方财富 `BK` 板块与 96 个同花顺 `88` 板块，导致现行 `_map_industry` 按 `board_code ASC` 截取第一条不可靠。  
而在有行情的 `industry_board_historical_quotes`（95 个板块）中，**94 个为同花顺 `88` 开头**，对齐后 `5,314 / 5,554`（**95.7%**）个股唯一对应 1 个行业，仅 `240` 只（4.3%）挂 2 个行业。

> **锁定业务原则**：**行业板块代码原则以同花顺（`88` 开头）为准**。`context_tags._map_industry` 与行业板块旁路仅匹配同花顺 `88` 体系且有行情记录的行业代码，彻底过滤无行情的 `BK` 映射。

---

## 2. 需解决的核心问题清单

| 编号 | 优先级 | 问题点 | 代码位置 | 解决方向 |
| :--- | :---: | :--- | :--- | :--- |
| **I1** | **P0** | 行业旁路混杂 `BK` 与 `88` 且按字母序截断，归属不稳定 | `context_tags.py::_map_industry()` | 限定同花顺 `88` 体系（且在行情表存在）；极少数（4.3%）跨 2 个 `88` 行业的个股全部返回列表并标明代码。 |
| **I2** | **P0** | 旁路上下文仅查严格当日，且管理端 `SmcEventsView.vue` 尚未接入该接口 | `context_tags.py`<br>`SmcEventsView.vue` | 1. 按对应 `market_type` 的**真实交易日历**支持滚动窗口（默认先保守测 `0` vs `5` 交易日）；<br>2. 在 `SmcEventsView.vue` 正式接入 `/api/admin/smc-events/context`（严格遵循一期 Q8/Q11：宽基+行业默认开，概念默认关）。 |
| **I3** | **P0** | 旁路事件取哪一条、4 条宽基冲突及同向定义未明确 | `context_tags.py` | 4 条默认宽基分别展示不硬合成单一方向；同向仅对比同一交易日、同周期个股事件方向；内部结构（`is_internal=True`）与未确认位移单独标识、不计入主共振。 |
| **I4** | **P1** | 分型调参（低波动宽基）涉及一期 Q13 且受滚动 ATR 托底制约 | `market_structure.py`<br>`smc_engine.py`<br>`trade_grade.py` | **默认继续守住一期 Q13（与个股 v2 `Exp-2` 完全同参）**；仅通过只读影子对照评估低波动宽基参数，并单列“百分比下限 vs ATR 项”生效天数，不盲目改参；周/月线参数本期不变。 |
| **I5** | **P1** | 短样本提示与成分股共振边界 | `storage.py`<br>`SmcEventsView.vue` | 1. 统一透出 `sample_bars` 与周期设计窗口（日 180 / 周 120 / 月 60），重点覆盖 39 只 `<60` 根新概念及任何短窗口标的；<br>2. 成分股共振因无历史生效区间，仅作为当前截面只读参考（标注“按最新成分估算”），不进历史回填、不设硬阈值。 |
| **I6** | **P1** | 现有 2 年回填脚本默认仅核验个股 `CN` 与 `688291` | `scripts/backfill_smc_v2_2y.py` | 扩展支持按各 `market_type` 自身行情表取完整截止日，增加 `CN_IDX / CN_IND / CN_CON` 标杆（如 `000001.SH / 000300.SH / 399006.SZ`）核验，双云回填前保留旧表快照并明示口径切换覆盖。 |

---

## 3. 分项优化方案

### 优化项 1（P0）：行业归属锁定同花顺 `88` 体系 + 交易日滚动旁路上下文

#### 1.1 行业归属修正（`context_tags.py::_map_industry`）
- 仅查询 `board_code LIKE '88%'` 且在 `industry_board_historical_quotes` 中存在行情的行业板块；
- 返回类型由 `Dict[str, str]` 升级为 `Dict[str, List[str]]`（同时保留向后兼容字段 `industry` 取首个主行业 + 新增 `industries` 列表承载极少数 4.3% 双行业个股）。

#### 1.2 按交易日历计算滚动窗口与 `days_ago`
- **禁止使用自然日减法**（`trade_date - lookback_days`）；
- 从对应 `market_type` 的行情表取 `<= trade_date` 的最近 `lookback_days + 1` 个实际交易日列表 `valid_dates`：
  - `days_ago = valid_dates.index(event_trade_date)`（`0` 表示事件日等于查询日，严格对齐交易日历）；
  - 若某指数当日无行情，不把更早事件标为 `days_ago = 0`。
- 参数 `lookback_days` 开放给接口与前端切换（`0` = 仅当日，`5` = 近 5 个交易日），**默认值在完成 v2 历史回填并实测当日命中率 vs 近 5 交易日命中率后最终拍板**（实现阶段支持配置，初版默认 `5` 且前端可一键切回 `0`）。

#### 1.3 旁路事件优选与共振规则
- 窗口内若同一标的有多条事件，优先级为：**主结构 CHOCH (`is_internal=False`) > 主结构 BOS > 内部结构 CHOCH > 内部结构 BOS > 未确认位移**，同级取最近交易日；
- `_event_brief()` 补充透出：`trend`、`trend_label`、`trend_reason`、`is_internal`、`days_ago`、`level`、`excess_pct`；
- **共振规则**：
  - 默认 4 条宽基（`000001.SH / 399001.SZ / 399006.SZ / 000300.SH`）**分别独立展示**，不强行合并成一个单一方向；
  - `structure_shift_unconfirmed` 与 `is_internal = True` 单独带灰标展示，**不计入主共振**；
  - 概念板块仅在用户打开概念开关（默认关，遵循 Q8/Q11）后展示，按 `(is_internal ASC, event_type=='choch' DESC, days_ago ASC, abs(excess_pct) DESC)` 排序，默认展示 Top 3，其余折叠。

#### 1.4 管理端页面落点（`SmcEventsView.vue`）
- 当 `filters.market_type === 'CN'` 且为单日/列表视图时，调用 `GET /api/admin/smc-events/context`：
  - 表格顶部（统计条下方）展示当日/近 N 日 **4 大宽基状态条**（默认开）；
  - 个股行内或详情抽屉展示 **所属同花顺行业（默认开）** 与 **所属概念（默认关，筛选栏提供开关 + 滚动窗口 0/5 日切换）**。

---

### 优化项 2（P1）：严格守住 Q13 同参原则 + 受限影子对照评估

- **默认口径**：`CN_IDX / CN_IND / CN_CON` 统一沿用已验证的个股 v2（`Exp-2` + 方案 A）同参口径，不改动一期 Q13，不改动周线与月线底层参数；
- **受限影子对照（`scripts/shadow_compare_smc_index_board.py`）**：
  - 在阿里云（或同步后的完整行情库）上以 **`2026-12-31`**（三类行情全齐日）为截止日，对 `2025-01-01 ~ 2026-12-31` 跑只读 Point-in-Time 对照：
    - `Baseline (v1)`：显式关闭全部 v2 开关；
    - `Exp-2 (v2 同参)`：现行默认 v2 参数；
    - `Exp-3 (低波动宽基候选)`：仅针对低波动宽基（如 `000001.SH`、`000300.SH`、`000016.SH`，不与高波动的 `399006.SZ`、`000688.SH` 混用同一组下限）测试下调 `MIN_DEPTH_PCT` / `BOS_BREAK_FLOOR_PCT`；
  - 报告必须单列：
    1. 有效深度里“由百分比下限决定”与“由滚动 ATR 项决定”的天数占比；
    2. 6 只标杆宽基（`000001.SH / 000300.SH / 399001.SZ / 399006.SZ / 000688.SH / 000016.SH`）的逐笔结构核对；
    3. 39 只 `<60` 根新概念单独分列，不混入 2 年胜率。
  - 若 `Exp-3` 未带来显著优于 `Exp-2` 的拐点捕获收益，则正式放弃分型调参，永久维持 Q13 同参。

---

### 优化项 3（P1）：全标的短样本透出 & 当前截面成分股共振（轻量只读）

1. **全标的短样本提示**：
   - 批算写入 `detail.params.sample_bars`（实际有效 K 线根数）与 `design_window`（日 180 / 周 120 / 月 60）；
   - `storage.py` 列表透出 `sample_bars`，凡 `sample_bars < design_window` 均在列表/详情给轻量提示（如 `样本 52/180日`），不仅限于概念板块。
2. **成分股同向共振（仅当前截面只读参考）**：
   - 在管理端切换至 `CN_IND`（同花顺 `88` 行业）或 `CN_CON` 时，可选展示当日同向触发 SMC 的成分股数量与占比；
   - **明确边界**：因 `*_board_constituents` 无历史生效区间，界面必须明确标注 **`按最新成分估算`**，不入历史回填、不设硬阈值（如 15%），分母口径明确为“当日有有效行情的成分股数”。

---

### 优化项 4（P1）：非个股双云 2 年历史回填与对账（适配 `backfill_smc_v2_2y.py`）

扩展 `scripts/backfill_smc_v2_2y.py` 支持非个股：
1. 截止日按对应 `market_type` 自身行情表取最新完整交易日（不写死取 `historical_quotes`）；
2. 核验快照 `benchmark` 同步增加 `CN_IDX` 标杆（`000001.SH`、`000300.SH`、`399006.SZ`、`000688.SH`）及三类 `market_type` × 三周期的完整计数；
3. 回填前自动导出旧事件快照，明示本次为 v2 口径切换全量幂等覆盖（`upsert` + `delete_stale`）；
4. 待双云当前正在运行的个股 `CN` 2 年回填收尾后，在阿里云与百度云执行 `CN_IDX,CN_IND,CN_CON`（日/周/月）回填并拉取两边 `verify` JSON 对账（先单月小样本实测耗时，不拍脑袋预估）。

---

## 4. 实施路线图

1. **阶段 1（立即执行）**：
   - 改造 `context_tags.py`（锁定同花顺 `88` 行业体系 + 按交易日历回退的滚动窗口 + 主/内部与 `days_ago` 透出 + 概念 Top 3 排序）并补齐单测；
   - 在 `SmcEventsView.vue` 接入旁路上下文展示（宽基状态条 + 行业标签 + 概念/窗口开关，严格遵守 Q8/Q11）；
   - 扩展 `storage.py` 透出 `sample_bars` 短样本提示。
2. **阶段 2（阿里云/本地影子对照）**：
   - 运行 `scripts/shadow_compare_smc_index_board.py`，在阿里云完整行情上对照 `Baseline` vs `Exp-2` vs `Exp-3（低波动宽基）`，确认是否维持 Q13 同参。
3. **阶段 3（双云回填与对账）**：
   - 扩展 `scripts/backfill_smc_v2_2y.py` 的非个股核验，在阿里云与百度云执行 `CN_IDX,CN_IND,CN_CON` 2 年 v2 历史回填并完成双云一致性核验。
