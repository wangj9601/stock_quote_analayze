# A股个股相对强度（RS Rating）业务与前端优化方案（修订版）

> **修订说明**：本方案已结合 [`rs_rating_cn_optimization_plan_审查意见.md`](./rs_rating_cn_optimization_plan_审查意见.md) 完成修订，明确了**多周期 RPS 独立宇宙、Δ 口径分离、有效 K 线次新门槛、成交额元单位统一、A/H 股范围隔离、Alembic 迁移**，并将**概念共振**正式纳入本期实施范围。

> **目标**：结合中国 A 股“牛短熊长、板块轮动快、游资/机构博弈并存、T+1 与涨跌停限制”的市场特性，对本系统现有的 IBD 风格 RS 排名、筛选过滤机制及前端「分析 - 个股相对强度分析」工作台进行升级，使其从“滞后的历史涨幅排行榜”进化为“可实战的 A 股主线（行业+概念共振）与买点筛选系统”。

---

## 一、 现有系统诊断与本期范围界定

### 1. 现有系统 5 大痛点
1. **长周期权重滞后**：现有 `rs_rating` 固定采用 `0.4×ROC(63) + 0.2×ROC(126) + 0.2×ROC(189) + 0.2×ROC(252)`，长周期占 60% 权重（本地 `2026-12-14` 截面中，`RS≥90` 的 507 只股票里有 136 只近 63 日收益 ≤ 0）。
2. **缺乏短中周期分位与动态变化率**：无法区分“正在加速走强的新主线”与“高位派发回落的老强股”，也无法直接筛选短线启动初期标的。
3. **缺少流动性与技术位置参考**：未统计近 20 日日均成交额与乖离率/回撤，不便于在长列表里区分大资金中军与小微盘股、识别高乖离追高风险。
4. **缺少“行业 + 概念板块共振”维度**：A 股主线往往先由概念题材驱动，单只高 RS 可能是独立庄股，同一行业或概念内批量出现高 RS 才是主线共振。
5. **前端筛选与排序单一**：仅支持按综合 `RS` 降序、代码/名称、最低评级、A 股上市板块过滤，缺少多周期排序与策略快捷过滤。

### 2. 本期范围与边界（重要）
* **市场范围**：**计算升级与工作台改版仅限 A 股（`CN`）**。港股（`rs_ratings_hk`）本轮不加列、不算短周期 RPS；后端接口在 `market=HK` 时忽略新增参数并保持旧排序与旧列；前端切到港股时隐藏 A 股专用策略栏、共振条与成交额过滤。
* **综合 RS 零漂移原则**：既有 `rs_rating`、`rs_raw`、`roc_63/126/189/252`、候选池规则、90% 覆盖率门槛与 `universe_size` **100% 保持不变**，确保下游 CAN SLIM、结构推荐、每日复盘、交易计划等模块零影响。
* **术语区分**：**综合 RS Rating**（IBD 加权 1–99）、**单周期 RPS**（`rps_20/50/120` 单周期截面 1–99）、**RPE**（板块比价 Z）、**RSI**（自身强弱指标），四者严格区分；移动端追溯壳现有 `RS20/RS60/RS120` 文案接入前需统一命名。

---

## 二、 后端与业务逻辑优化方案

### 1. 多周期独立 RPS 宇宙与 Δ 口径定义

| 指标字段 | 类型 | 周期与宇宙定义 | A 股实战定位 |
| :--- | :--- | :--- | :--- |
| **`rs_rating`** | `Integer` (1–99) | **保持原宇宙（≥253 根前复权 K 线）**，按原 63/126/189/252 加权排名 | 长周期综合动量基准（下游兼容） |
| **`rps_20`** | `Integer` (1–99) | **独立宇宙**：当日有行情且有效前复权收盘 **≥ 60 根** 的标的，按 `ROC(20)` 截面排名 | 短线情绪与新主线启动（天然过滤上市 <60 日次新） |
| **`rps_50`** | `Integer` (1–99) | **独立宇宙**：当日有行情且有效前复权收盘 **≥ 60 根** 的标的，按 `ROC(50)` 截面排名 | 中期波段与机构调仓主线 |
| **`rps_120`** | `Integer` (1–99) | **独立宇宙**：当日有行情且有效前复权收盘 **≥ 121 根** 的标的，按 `ROC(120)` 截面排名 | 中长线趋势与景气赛道 |
| **`rs_delta_5` / `rs_delta_10`** | `Integer` | `当日 rs_rating - 5/10 个交易日前 rs_rating`（任一端为空则 NULL） | 综合强度的中期升降趋势 |
| **`rps20_delta_5` / `rps20_delta_10`** | `Integer` | `当日 rps_20 - 5/10 个交易日前 rps_20`（任一端为空则 NULL） | **短线资金加速流入 vs 退潮** |

> **说明**：
> * 经核查 `stock_basic_info.listing_date` 空值率过高且格式不统一，**次新股过滤统一以“有效前复权收盘根数 ≥ 60”为唯一主口径**。
> * 覆盖率不足（<90%）未发布综合 `rs_rating` 的交易日，当日同步不发布 `rps_20/50/120`，保证发布日一致性。
> * 满足 60~252 根 K 线的次新/准次新股可落库 `rps_20/50/120`（`rs_rating` 为 NULL）；**默认列表仍只展示已有 `rs_rating` 的股票**（保证默认列表与现网一致），同时提供可选开关 `include_short_history=true`（或在「主线启动」预设下可选开启）以观察上市 2~12 个月的新主线标的。

### 2. A 股风控与技术位置衍生字段（均在日终预计算落库）

| 字段名 | 存储单位/类型 | 计算口径（均基于前复权收盘 `qfq_close` / 原始 `amount`） | 实战用途 |
| :--- | :--- | :--- | :--- |
| **`avg_amount_20`** | `Float`（**元**） | 近 20 个有效交易日（剔除停牌 `amount <= 0` 或空）的 `amount` 均值；有效天数 < 10 天则为 NULL | 流动性过滤（接口另可附带 `avg_amount_20_yi` 供展示） |
| **`bias_20`** | `Float`（小数） | `(qfq_close[-1] - MA20) / MA20`，MA20 为近 20 根前复权收盘均值 | 防追高与识别贴近 20 日线回踩买点 |
| **`drawdown_250`** | `Float`（小数） | `qfq_close[-1] / max(qfq_close[-250:]) - 1`（≤ 0） | 识别距近一年高点 <10% 的突破蓄势标的 |

> **注**：`historical_quotes.amount` 库内单位为**元**（非亿元），落库严格保持元，前端选择 `3亿/5亿/10亿` 时换算为元传参，且**默认不过滤（不限）**。

### 3. 行业与概念共振设计（查询层聚合）
* **行业维度**：直接关联 `stock_basic_info.industry`（空值归入“未分类”）。
* **概念维度**：关联 `concept_board_constituents`（联合主键 `(board_code, stock_code)`）与 `concept_board_basic_info`（`board_code`, `board_name`）。
* **去重与防大杂烩失真**：
  * 统计口径：在当前**全部查询条件过滤后、分页前**的独立股票池上统计。
  * 排除泛概念（如“融资融券”、“沪股通”、“深股通”、“富时罗素”、“标准普尔”、“昨日涨停”等宽基/属性类板块，可配置排除名单或按成分股总数 > 500 过滤）。
  * 输出字段：`board_code`、`board_name`、`hit_count`（命中家数）、`total_count`（该概念总成分股数）、`hit_ratio`（`hit_count / total_count` 渗透率）。按渗透率与命中家数综合排序返回 Top 10，既看热度又看板块内部纯度。

### 4. 数据库迁移与写入链路（Alembic）
* **必须走 Alembic**：使用 `python scripts/db_migrate.py revision -m "rs_ratings cn rps columns"` 新增 revision，`upgrade()` 使用 `ADD COLUMN IF NOT EXISTS`（旧历史行允许 NULL），并实现对应 `downgrade()`。
* **同步更新清单**：
  * ORM：`backend_api/models.py` 中 `RSRatings`
  * 写入：`backend_core/indicators/rs_rating/storage.py` upsert 列清单
  * 计算与任务：`qfq_closes.py`（补充加载当日及近 20 日有效 `amount`）、`calculator.py`、`scheduled_precompute.py`、`force_precompute.py`、`scripts/batch_rs_rating_precompute.py`
  * 回填顺序：先跑 Phase 1a 落库基础 `rps_*` / `avg_amount_20` / `bias_20` / `drawdown_250`，再按**交易日升序**回填 `rs_delta_*` 与 `rps20_delta_*`。

### 5. API 扩展（`GET /api/analysis/rs-ratings`）
保持未传新参数时返回集合、排序、分页与现网 **100% 一致**：
* **新增查询参数**（仅 `market=CN` 生效）：
  * `sort_by`（白名单校验，禁止拼接 SQL）：`rs_rating`（默认） | `rps_20` | `rps_50` | `rps_120` | `rs_delta_10` | `rps20_delta_10` | `roc_63` | `avg_amount_20` | `bias_20`；次排序键保持 `rs_raw DESC NULLS LAST, code ASC`。
  * `preset`（可配置快捷观察池，默认关闭，与 `min_rating` 为 `AND` 关系）：
    * `startup`（主线启动）：`rps_20 >= 85 AND rps_50 >= 75 AND rps20_delta_10 >= 10`
    * `uptrend_pullback`（强势回踩）：`rs_rating >= 85 AND bias_20 BETWEEN -0.03 AND 0.05`
    * `resonance`（三线共振）：`rps_20 >= 85 AND rps_50 >= 85 AND rps_120 >= 85`
  * `min_amount`：最低 20 日均成交额（单位：元，NULL 值被排除）
  * `max_bias_20`：最大 20 日乖离率（如 `0.15`，默认不限）
  * `industry`：按 `stock_basic_info.industry` 过滤
  * `concept_code`：按概念板块 `board_code` 过滤
  * `include_short_history`：`bool`，默认 `false`
* **返回结构增强**：
  * `sector_summary`：当前过滤池 Top 10 行业分布（`name`, `count`, `ratio`）
  * `concept_summary`：当前过滤池 Top 10 概念共振分布（`board_code`, `board_name`, `hit_count`, `total_count`, `hit_ratio`）
* **管理端对齐**：将公共查询与过滤逻辑下沉到 `list_rs_ratings_page` 供后续复用，确保管理端 `GET /api/admin/stock-basic/rs-ratings` 不长期分叉。

---

## 三、 前端「个股相对强度分析」页面优化方案

针对 [`analysis.html`](../../frontend/analysis.html)（`tab=rs-rating`）与 [`rs_rating_analysis.js`](../../frontend/js/rs_rating_analysis.js)（A 股视图）：

1. **快捷观察池与过滤器（默认全关闭，保持旧版首屏兼容）**
   * 策略药丸：`全部排名` | `🔥 主线启动` | `🎯 强势回踩` | `🚀 三线共振`（文案明确标注为观察过滤池）
   * 过滤控件：`20日均额（不限 / ≥3亿 / ≥5亿 / ≥10亿）`、`行业下拉`、`排除高乖离(>15%)`、`包含次新(60~252日)`。
2. **「主线共振看板」（行业 + 概念双 Tab 切换）**
   * 在表格上方增加紧凑横向分布条，支持切换 **`概念共振 Top 10`** 与 **`行业共振 Top 10`**。
   * 概念标签同时展示命中家数与渗透率（如 `人形机器人 18/62 (29%)`）；点击标签直接过滤当前列表（`concept_code` / `industry`），**不跳转板块分析页**，避免权限与口径耦合。
3. **默认列收敛与视图切换（防止宽表溢出）**
   * **实战视图（默认）**：勾选框、综合 `RS`（附 `rs_delta_10` 微标）、`RPS 20/50/120` 矩阵（附 `rps20_delta_10` 微标）、代码/名称/行业、20日均额（亿元）、技术位置（`bias_20` / `drawdown_250`）、操作（分析 / 追溯 / 自选）。
   * **经典视图 / 更多列开关**：切换或展开原有的 `近63/126/189/252日 ROC`、`RS_Raw`、`样本数`。
   * **历史曲线**：本期不做列表行内 Sparkline（避免每行请求），继续通过「追溯」按钮查看历史曲线。
4. **移动端（`frontend/m/analysis.html`）**：保持原有接口兼容，确保旧列表正常展示不回归；复杂策略与概念共振本轮不上移动端。

---

## 四、 分阶段实施计划与验收标准

### 实施顺序
1. **Phase 1a（Schema 与基础因子）**：Alembic 加列（`rps_20/50/120`、`rs_delta_5/10`、`rps20_delta_5/10`、`avg_amount_20`、`bias_20`、`drawdown_250`）→ 同步 ORM/upsert/预计算/强算/批量脚本 → 回填近端交易日基础分位与技术因子。
2. **Phase 1b（Δ 字段升序回填与零漂移校验）**：按交易日升序回填 `rs_delta_*` / `rps20_delta_*`，验证综合 `rs_rating` 零漂移。
3. **Phase 2（查询、概念/行业聚合与单测）**：扩展 `list_rs_ratings_page` 与 `/api/analysis/rs-ratings`，实现白名单排序、策略预设、`sector_summary` + `concept_summary`、HK 参数忽略；补充完整单测。
4. **Phase 3（PC 前端工作台升级）**：升级 `analysis.html` 与 `rs_rating_analysis.js`（视图切换、策略栏、行业/概念共振条、HK 隔离），回归移动端兼容。
5. **文档更新**：实施完成后同步更新 [`股价相对强度_RS_Rating.md`](./股价相对强度_RS_Rating.md)。

### 核心验收标准（必过项）
1. **零漂移**：同一交易日，改造前后综合 `rs_rating`、`rs_raw`、四期 `roc_*`、`universe_size` 完全一致；CAN SLIM、结构推荐、每日复盘抽样结果不变。
2. **宇宙与次新规则**：有效 K 线 < 60 根不进 `rps_20/50` 排名；60~252 根可落库 `rps_*` 但 `rs_rating` 为 NULL；覆盖率不足日均不发布。
3. **单位与计算准确性**：回填后抽查 3 个交易日手算核对 `rps_20`、`bias_20`、`avg_amount_20`（元）、`drawdown_250`。
4. **概念/行业共振准确性**：`concept_summary` / `sector_summary` 统计口径与过滤后全集一致，无一对多重复计数导致的占比 > 100% 异常。
5. **向后兼容**：未传新参数时，PC 分析页、移动端、港股切换均与现网一致。
6. **迁移可回滚**：`python scripts/db_migrate.py upgrade` 与 `downgrade` 均可正常执行。
