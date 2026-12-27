# A 股垃圾股排雷系统升级改造方案（v2 定稿）

> **状态**：v2 修订稿（已完整吸收《审查意见》全部 6 项阻断问题、7 项重要问题及实测接口验证结论）  
> **日期**：2026-12-27  
> **适用范围**：全站选股策略统一排雷引擎（`trash_stock_filter.py`）、公告风险扫描（`fundamental_flags.py`）、财务排雷采集器（`financial_risk_snapshot.py`）、困境反转策略排雷层（`turnaround/`）、全局拦截中间件（`trash_filter_middleware.py`）、选股路由（`stock_screening_routes.py`）、月线观察存储（`monthly_zone_storage.py`）及前端排雷展示控件（`trash_filter_control.js`）。

---

## 一、改造背景与总体目标

本方案对齐 **2024“新国九条”及 2025 年全面施行的沪深北交易所退市规则** 与 **机构级买方风控实践**，解决当前排雷系统存在的 6 大核心短板，并针对第一版方案审查中暴露的**防未来函数漏项、公告豁免误放、质押口径错配、审计字段被覆盖、北交所流动性误杀、历史期数不足**等问题完成彻底修正。

所有数据库与接口改动均保持**向后兼容**，每个阶段均先以 `shadow` 模式全市场影子运行并完成量化验收，再切换为 `hard` 生效。

### 总体架构

```mermaid
flowchart TD
    A["数据采集层<br/>financial_risk_snapshot.py"] -->|三表全口径+OPINION_TYPE / 独立质押历史表 / 业绩预告表| B["PostgreSQL 存储层<br/>stock_financial_risk_snapshot<br/>stock_pledge_ratio_history<br/>stock_notice_report / 行情与股本"]
    B --> C["时点安全批量加载器<br/>load_trash_filter_context<br/>统一 asof_date 截断（防未来函数）"]
    C --> D["核心排雷引擎 evaluate_trash_stock_risk"]
    D --> D1["维度一：分板块退市红线<br/>主板/双创/北交（法定红线 vs 内部风控）"]
    D --> D2["维度二：专业财务质量排雷<br/>有息负债/现金短债比/存贷低息异常/应收存货/其他应收/净现比/商誉分级"]
    D --> D3["维度三：纠偏公告与治理<br/>去简称+单关键词豁免+双窗口SQL防截断+事件去重"]
    D --> D4["维度四：流动性与盘面<br/>分板块20日均成交额+低价市值联动（互斥防叠分）"]
    D1 & D2 & D3 & D4 --> E["正交双输出<br/>风险等级（high/medium/low/none）<br/>× 数据完整度（full/partial/minimal）"]
    E --> F["策略归口与配置预设<br/>STANDARD / STRICT / TURNAROUND"]
    F --> G["前端统一展示<br/>trash_filter_control.js"]
```

---

## 二、数据库 Schema 扩展与运维同步（增量、向后兼容）

> **上线顺序铁律**：所有阶段均严格遵循 **先执行 Alembic 迁移 → 再同步更新跨环境脚本 → 最后发布读取新字段的代码**。生产环境以 Alembic 迁移为准，采集器内 `ensure_risk_snapshot_table` 仅作本地开发兜底并与 Alembic 保持一致。

### 2.1 `stock_financial_risk_snapshot` 增量字段（`backend_api/models.py` + Alembic 迁移）

| 新增字段名 | 类型 | 可空/默认值 | 单位与口径说明 |
| :--- | :--- | :--- | :--- |
| `non_current_liab_due_1y` | `DOUBLE PRECISION` | `NULL` | 元，一年内到期的非流动负债（`NONCURRENT_LIAB_1YEAR`） |
| `short_bond_payable` | `DOUBLE PRECISION` | `NULL` | 元，应付短期债券（`SHORT_BOND_PAYABLE`） |
| `long_term_debt` | `DOUBLE PRECISION` | `NULL` | 元，长期借款 + 应付债券（`LONG_LOAN + BOND_PAYABLE`） |
| `interest_bearing_debt` | `DOUBLE PRECISION` | `NULL` | 元，近似有息负债（`SHORT_LOAN + NONCURRENT_LIAB_1YEAR + SHORT_BOND_PAYABLE + LONG_LOAN + BOND_PAYABLE`） |
| `other_receivables` | `DOUBLE PRECISION` | `NULL` | 元，优先取 `OTHER_RECE`，缺失时取 `TOTAL_OTHER_RECE` |
| `other_receivables_source` | `VARCHAR(24)` | `NULL` | 记录来源列名（`OTHER_RECE` / `TOTAL_OTHER_RECE`） |
| `interest_income` | `DOUBLE PRECISION` | `NULL` | 元，严格锁定财务费用-利息收入（`FE_INTEREST_INCOME`，严禁跨口径回退到 `INTEREST_INCOME`） |
| `interest_expense` | `DOUBLE PRECISION` | `NULL` | 元，严格锁定财务费用-利息费用（`FE_INTEREST_EXPENSE`） |
| `internal_control_opinion` | `VARCHAR(64)` | `NULL` | 文本，内控审计意见（预留结构化扩展） |
| `is_non_standard_ic_audit` | `BOOLEAN` | **`NULL`（三态）** | `TRUE` 非标 / `FALSE` 正常 / `NULL` 未知 |
| `audit_ann_date` | `VARCHAR(8)` | `NULL` | `YYYYMMDD`，审计意见披露日期（取年报 `NOTICE_DATE`） |

**现有字段修正**：
- 将 `is_non_standard_audit` 默认值改为 **`NULL`（三态）**，`NULL` 表示未采集/未知，`FALSE` 表示已确认标准无保留意见，`TRUE` 表示非标，彻底杜绝将“未知”误当“正常”。

### 2.2 新增独立表：`stock_pledge_ratio_history`（质押历史表）
解决将质押率写入财报快照导致的“新财报覆盖丢质押、无快照股票存不了、污染历史回测”三大问题：

| 字段名 | 类型 | 说明 |
| :--- | :--- | :--- |
| `code` | `VARCHAR(16)` PK | 6 位 A 股代码 |
| `trade_date` | `VARCHAR(8)` PK | `YYYYMMDD`，中登质押统计交易日（非采集日期） |
| `pledge_ratio` | `DOUBLE PRECISION` | **全公司质押股数占总股本比例（%）**（中登口径） |
| `pledge_count` | `INTEGER` | 质押笔数 |
| `pledge_shares` | `DOUBLE PRECISION` | 质押总股数 |
| `update_time` | `TIMESTAMP` | 入库时间 |

- 索引：`CREATE INDEX idx_pledge_code_date ON stock_pledge_ratio_history (code, trade_date DESC);`

### 2.3 新增独立表（Phase 3）：`stock_earnings_forecast`（业绩预告表）
- 主键：`(code, report_date, ann_date, forecast_type)`，完整保留修正记录与公告日期，服务于 1 月/4 月日历效应风控。

### 2.4 索引与跨环境同步清单
- 评估为 `stock_notice_report` 新增复合索引：`CREATE INDEX IF NOT EXISTS idx_notice_code_pubdate ON stock_notice_report (code, publish_date DESC);`
- 同步更新 `scripts/sync_financial_risk_snapshot_to_baidu.ps1` 的导出/导入字段列表，纳入全部新增列。

---

## 三、数据采集层改造（基于 AkShare 1.18.81 / 东财接口实测）

涉及文件：`backend_core/data_collectors/akshare/financial_risk_snapshot.py`

### 3.1 实测数据源验证结论

通过环境内只读探测，已确认各核心字段的真实可用性：

| 目标数据 | 实测可用接口 | 实测字段 / 结论 |
| :--- | :--- | :--- |
| **三表负债/利息/其他应收** | 现有东财 F10 三表（`RPT_F10_FINANCE_GBALANCE` / `GINCOME` / `GCASHFLOW`） | 原生返回 `SHORT_LOAN`、`NONCURRENT_LIAB_1YEAR`、`SHORT_BOND_PAYABLE`、`LONG_LOAN`、`BOND_PAYABLE`、`OTHER_RECE`、`TOTAL_OTHER_RECE`、`FE_INTEREST_INCOME`、`FE_INTEREST_EXPENSE`、`NOTICE_DATE`。 |
| **财报审计意见** | 同上（`RPT_F10_FINANCE_GBALANCE`） | **原生返回 `OPINION_TYPE`**（如 `标准无保留意见`、`保留意见`、`无法表示意见` 等）！零额外请求，且支持按 `(REPORT_DATE='YYYY-12-31')` 全市场分页批量拉取（实测 2025 年报非标样本 1,164 条）。 |
| **股权质押率** | `ak.stock_gpzy_profile_em()` + `ak.stock_gpzy_pledge_ratio_em(date=YYYYMMDD)` | 先从 `profile` 取最新统计交易日（如 `20261225`），再显式传 `date` 拉取，避免落入默认旧日期 `20240906`；口径为**全公司质押占总股本比例**；未返回股票标记缺失，不视为 0。 |
| **扣除后营业收入** | 东财免费公开接口实测无直接字段 | 保留 `deducted_revenue` 列兼容未来 Tushare/付费源；当前缺失时，对**亏损且原始营收在 `[红线, 红线×1.25]` 区间**的股票附加“缺少扣除后营收核验”高危预警，防止保壳股漏报。 |
| **内控审计意见** | 东财免费公开接口实测无独立结构化列 | 保留 `internal_control_opinion` / `is_non_standard_ic_audit`（可空三态）；短期通过纠偏后的公告扫描器精准捕获内控非标公告，后续接入付费源或年报解析可直接回填。 |
| **业绩预告** | `ak.stock_yjyg_em(date=YYYYMMDD)` | 按报告期（`1231`/`0331`/`0630`/`0930`）批量拉取全市场预告，保留 `公告日期` 与修正记录。 |

### 3.2 关键防覆盖与历史回填机制
1. **彻底修复 `UPSERT` 覆盖 Bug（阻断项 #4）**：
   - `parse_stock_risk_rows` 从三表提取 `OPINION_TYPE` 时：有明确文本才设置 `is_non_standard_audit` 为 `True` 或 `False`，无文本时保持 **`None`**。
   - `UPSERT_SQL` 对独立子任务维护的列（`deducted_revenue`、`internal_control_opinion`、`is_non_standard_ic_audit`）使用 `COALESCE(EXCLUDED.col, existing.col)` 且三表采集默认传 `None`，确保永不覆盖已回填值。
2. **保证至少 4 期年报覆盖（重要项 #10）**：
   - 将采集器默认 `max_periods` 从 `8` 提升至 **`16`**（覆盖最近 4 年季报+年报），或分别保存最近 8 期季报 + 最近 4 期年报，确保“近 3 年扣非连亏”和“近 3 年净现比”永远有足够年报期数。
3. **新增 `--backfill-new-cols` 参数**：
   - 解决 `--skip-existing` 导致已有股票无法补齐新增字段的问题；并确保 `--limit` 同时约束全部子任务，避免小样本测试触发全市场拉取。
4. **明确定时调度归口**：
   - 接入现有日终/周终调度器（`start_scheduler.py`），配置：财报三表（财报季日频/平时周频）、质押历史表（每周六凌晨）、业绩预告（1/4/7/10 月日频），记录失败重试与覆盖率日志。

---

## 四、核心排雷引擎改造（`backend_core/analysis/trash_stock_filter.py`）

### 4.1 统一时点过滤与防未来函数（阻断项 #1）

为 `load_trash_filter_context`（及 `turnaround/data_loader.py`、`fundamental_flags.py`）统一引入严格 `asof_date` 时点约束：

1. **统一日期解析**：兼容 `YYYY-MM-DD` 与 `YYYYMMDD`，遇到非法日期显式报错或记录降级错误，绝不静默退回 `datetime.now()`。
2. **财报有效可见日（`CASE` 放在 `ROW_NUMBER()/DISTINCT ON` 之前）**：
   ```sql
   CASE
     WHEN ann_date IS NOT NULL AND ann_date <> '' THEN ann_date
     WHEN SUBSTRING(report_date, 5, 4) = '1231' THEN (CAST(SUBSTRING(report_date, 1, 4) AS INT) + 1)::TEXT || '0430'
     WHEN SUBSTRING(report_date, 5, 4) = '0331' THEN SUBSTRING(report_date, 1, 4) || '0430'
     WHEN SUBSTRING(report_date, 5, 4) = '0630' THEN SUBSTRING(report_date, 1, 4) || '0831'
     WHEN SUBSTRING(report_date, 5, 4) = '0930' THEN SUBSTRING(report_date, 1, 4) || '1031'
     ELSE report_date
   END <= :asof_yyyymmdd
   ```
   - 若为回测收盘前决策模式（可选 `strict_prev_day_ann=True`），改为 `< :asof_yyyymmdd`（次日生效）。
3. **全数据源时点截断**：
   - **行情与市值**：历史查询（`asof_date` 早于最新交易日）严格取 `historical_quotes` 中 `date <= asof_date` 的不复权收盘价与成交额；实时查询则比较 `stock_realtime_quote.trade_date` 与 `historical_quotes.date` 取较新者（避免用到过期的实时行情表）。
   - **公告**：严格增加上界 `publish_date <= :asof_date`（注意适配本地库 `publish_date` 为 `text` 类型）。
   - **质押**：从 `stock_pledge_ratio_history` 取 `trade_date <= :asof_yyyymmdd` 且距今不超过 45 天的最新一条。
   - **历史回测边界显式声明**：本地库暂不具备历史 ST 名称变更表、历史每日总股本表及财报重述版本表。当 `asof_date` 为历史日期时，在 `trash_data_coverage.asof_limitations` 中显式写入 `["current_st_name_used", "current_total_shares_used"]`，保持完全透明。

### 4.2 板块识别与分板块退市红线（阻断项 #5）

将 `cn_board_segment_of` 抽离为公共函数（供 `trash_stock_filter`、`smc`、`turnaround` 共用），并**补全创业板 `302` 前缀**（如 `302132` 中航成飞）：
- `MAIN`（沪深主板）：`600/601/603/605/000/001/002/003`（注：保留 `SZ_SME` 映射兼容旧策略配置，退市规则归入 `MAIN`）
- `CYB`（创业板）：`300/301/302`
- `KCB`（科创板）：`688/689`
- `BJ`（北交所）：`8/4/920`
- `UNKNOWN`（未知 6 位代码）：按 `MAIN` 规则保守评估并记入 `unknown_board` 提示。

#### 分板块红线与内部风控对照表（明确区分“法定退市标准”与“系统内部风控”）

| 板块 | 亏损+营收红线（硬阻断） | 营收预警线 | 市值退市红线（硬阻断） | 市值高危预警 | 面值退市硬阻断（内部风控提前） |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **沪深主板** | `< 3.0 亿`（法定，2024年报起） | `< 3.5 亿` | 连续 20 日 `< 5.0 亿`（法定，2024-10-30起；此前 3 亿） | 连续 5 日 `< 6.0 亿` 或 最新 `< 8.0 亿`（+45分） | 连续 **5** 个交易日不复权收盘 `< 1.0 元`（法定 20 日） |
| **创业板** | `< 1.0 亿`（法定） | `< 1.3 亿` | 连续 20 日 `< 3.0 亿`（法定） | 连续 5 日 `< 3.5 亿` 或 最新 `< 5.0 亿`（+45分） | 连续 **5** 个交易日不复权收盘 `< 1.0 元`（法定 20 日） |
| **科创板** | `< 1.0 亿`（法定） | `< 1.3 亿` | 连续 20 日 `< 3.0 亿`（法定） | 连续 5 日 `< 3.5 亿` 或 最新 `< 5.0 亿`（+45分） | 连续 **5** 个交易日不复权收盘 `< 1.0 元`（法定 20 日） |
| **北交所** | `< 0.5 亿`（法定） | `< 0.7 亿` | 连续 20 日 `< 1.5 亿`（**系统内部风控线**；法定仅第四套标准连续60日<3亿） | 最新 `< 3.0 亿`（+35分） | 连续 **10** 个交易日不复权收盘 `< 1.0 元`（**系统内部风控**；法定 60 日） |

**配套细节修正**：
- **科创板 `-U` 豁免**：仅豁免“近 3 年扣非连亏”硬阻断（降级为低风险提示），**不豁免**营收、净资产、审计意见和市值红线。
- **同步改造旧 `low_price_near_rev_3e8` 规则**：改为按当前股票所属板块的 `near_revenue_line` 判定，且要求**同时亏损**（不再用主板 3.5 亿误杀双创/北交盈利股）。
- **低价提示互斥防叠分**：`连续N日<1元（+95分硬阻断）` > `单日<1元（+65分高危）` > `<1.2元且市值<30亿（+30分中度）` > `<2.0元且市值<50亿（+10分低风险）`，四档严格 `if/elif` 互斥，绝不重复叠分。
- **内控审计意见分级**：仅“否定意见 / 无法表示意见”触发高危硬阻断（+90分）；“带强调事项段的无保留意见 / 保留意见”标中度风险（+30分），不硬阻断。
- **缺失扣除后营收防漏报**：若最新年报亏损、原始营收在 `[板块红线, 板块红线 × 1.25]` 之间且 `deducted_revenue` 为空，触发高危预警（+50分：“亏损且营收逼近退市红线，缺少扣除后营收核验”）。

### 4.3 财务质量排雷专业化升级（重要项 #9、#10）

> **统一数据前置规则**：
> 1. 所有比率类指标的**营收/利息/利润分母或分子**，均严格使用**最新年报**（或已完备的 4 季 TTM），**严禁拿一季报/中报累计值直接对比年度阈值**。
> 2. 单独查询确保每只股票至少加载最近 **4 期年报** + 最新一期季报，解决 `LIMIT 8` 凑不齐 3 年年报的 Bug。
> 3. **金融行业豁免全覆盖**：对金融行业（银行/证券/保险/信托/期货/多元金融），统一豁免总负债率、现金短债比、存贷异常、应收账款占比、存货占比、净现比；行业为空时在 `trash_data_coverage` 中标注 `industry_missing: true`。
> 4. **科目空值与零分母安全**：所有分母 `<= 0` 或分子为 `NULL` 时安全跳过并记入缺失项，绝不报错或误判为 0 风险；无短期有息负债（`短期借款 + 一年内到期非流动负债 + 短期应付债券 == 0`）直接视为短期偿债安全，不触发现金短债比预警。

1. **债务风险重塑（有息负债率 + 现金短债比）**：
   - 有息负债率 = `interest_bearing_debt / total_assets × 100%`（若仅回退到 `short_term_debt`，在覆盖度中标记 `debt_partial: true`）。
   - 短期有息负债 = `COALESCE(short_term_debt, 0) + COALESCE(non_current_liab_due_1y, 0) + COALESCE(short_bond_payable, 0)`（至少一项非空且总和 > 0 时计算）。
   - **现金短债比** = `monetary_funds / 短期有息负债`：
     - `< 0.5` 且 `有息负债率 > 40%` → 高危硬阻断（+75分）；
     - `< 0.8` 且 `有息负债率 > 25%` → 中度风险（+30分）。
   - **总资产负债率 > 80%**：对本地真实行业值中的高经营杠杆行业（精确映射：`建筑装饰`、`建筑材料` 中的央企/高预收、`机场航运`、`军工装备`、`船舶制造`）放宽总负债率，仅按上述“有息负债率 + 现金短债比”判定；其他非金融行业保持 `> 80%` 且（有息负债率 > 35% 或 现金短债比 < 1.0）时硬阻断，否则降级中度预警。
2. **存贷异常升级（更名为“存贷双高与低息异常”）**：
   - **基础存贷双高**：`货币资金/总资产 >= 20%` 且 `有息负债/总资产 >= 20%` → 中度风险（+30分）。
   - **低息资金异常升级**：在满足基础存贷双高基础上，若最新年报 `FE_INTEREST_INCOME` 非空，计算 `年化隐含存款利率 = FE_INTEREST_INCOME / 平均货币资金`（无期初则取期末货币资金），若 `< 1.0%` → 升级为 **高风险（+60分，严格模式可配硬阻断）**。
3. **财务造假三件套与盈利含金量**：
   - **疑似资金占用**：`other_receivables / total_assets > 10%` → 高风险预警（+50分，**不直接硬阻断**，明确标注“疑似”，确认资金占用由公告红线硬阻断）。
   - **应收账款畸高**：最新年报 `accounts_receivable / revenue > 50%` **且** 非长账期行业（精确排除：`建筑装饰`、`软件开发`、`IT服务`、`军工装备`、`军工电子`、`环保`，注意不误排除 `工程机械`），**或** 应收账款同比增速超过营收同比增速 30 个百分点以上且占比 > 30% → 中度风险（+25分）。
   - **存货异常**：`inventory / total_assets > 40%`（排除 `房地产开发`、`白酒`、`建筑装饰`、`珠宝首饰`）→ 中度风险（+20分）。
   - **盈利含金量（净现比）**：仅在近 3 年累计净利润 **为正且 > 1000 万元** 时计算；若近 3 年累计 `经营现金流净额 / 净利润 < 0.5` → 中度风险（+25分，若已触发“连续 2 年经营现金流为负”，两者取高分不重复叠加）。
4. **商誉分级阻断**：
   - `商誉/净资产 > 50%` → 极端商誉，直接硬阻断（+75分）；
   - `30% < 商誉/净资产 <= 50%`：取**最新年报 ROE** 与 **年报扣非净利润同比**：若 `年报 ROE < 8%` 或 `年报扣非净利润同比 <= -15%`（或扣非为负），硬阻断（+70分）；若盈利稳健（`年报 ROE >= 8%` 且扣非未大幅下滑），降级为中度提示（+20分，不硬阻断）；若 ROE 与扣非增速均缺失，保守按中度风险（+35分）并标注数据缺失。
5. **股权质押（按总股本口径重设阈值）**：
   - 数据来自 `stock_pledge_ratio_history`（中登全公司质押占总股本比例）：
   - `>= 50%` → 高风险（+55分，标签：`全公司质押比例极高（XX%，总股本口径）`，标准模式预警、严格模式硬阻断）；
   - `30% <= 比例 < 50%` → 中度风险（+25分，标签：`全公司质押比例偏高`）。

### 4.4 流动性红线（分板块阈值，避免误杀北交所）

使用 PostgreSQL `LATERAL` 查询高效拉取每只股票 `date <= asof_date` 的最近 25 个有效交易日（排除停牌 0 成交日，不足 10 日的新股标注 `new_listing_skip` 不判低流动性），计算近 20 日均成交额（单位：元）：

| 板块 | 标准模式预警线（中度，+20分） | 高危流动性枯竭线（+45分；标准预警 / 严格硬阻断） |
| :--- | :--- | :--- |
| **沪深主板 / 创业板 / 科创板** | `< 3,000 万元` | `< 1,500 万元` |
| **北交所（BJ）** | `< 800 万元` | `< 300 万元` |

### 4.5 A 股日历效应（明确逻辑与封顶）
- 窗口：每年 **1 月 15 日 ~ 1 月 31 日**（业绩预告期）及 **4 月 1 日 ~ 4 月 30 日**（年报决战期）。
- 触发条件：处于窗口期内，**且**已命中 `营收逼近板块红线`、`近3年扣非连亏`、`业绩预告首亏/续亏` 中任意一项时，附加 1 条日历风险提示（+15 分，上限 15 分，总分仍 100 封顶）。

### 4.6 正交双输出：风险等级 × 数据完整度（重要项 #11）
不再用 `insufficient_data` 覆盖 `trash_risk_level`，而是新增独立字段 **`trash_data_completeness`**：
- `trash_risk_level` 保持纯风险语义：`high` / `medium` / `low` / `none`
- `trash_data_completeness` 独立刻画覆盖度：
  - `"full"`：具备近 3 年年报快照 + 审计意见 + 市值/行情 + 公告扫描（无查询错误）
  - `"partial"`：有财报快照，但缺少 3 年完整年报、或缺少审计意见/质押/扣除后营收/市值之一
  - `"minimal"`：完全缺失 `stock_financial_risk_snapshot`（仅完成 ST/盘面/公告初筛）
  - `"error"`：数据库查询发生异常降级
- 在 `trash_data_coverage` 中明确列出 `missing_items`、`query_errors`、`asof_limitations`、`board`、`total_mv_yuan`、`avg_amount_20d_yuan`。
- `hard` 模式下：数据不完整本身**不触发硬剔除**，但前端必须显式展示“数据不完整”角标，杜绝“盲区伪安全”。

---

## 五、公告风险扫描纠偏与双窗口改造（阻断项 #2、#6）

涉及文件：`backend_core/analysis/fundamental_flags.py`（核心共享规则库）、`backend_core/analysis/trash_stock_filter.py`、`backend_core/strategies/turnaround/fundamental_filter.py`

### 5.1 公告预处理与精准豁免机制（彻底杜绝误放与误杀）
1. **剥离股票简称前缀**：匹配前先用正则 `^[^:：]{1,12}[:：]` 去除标题开头的公司简称（防止“无锡”“无线”等触发误匹配）。
2. **豁免仅作用于单个关键词**：遍历所有候选关键词，某关键词被豁免后**继续检查剩余关键词**，绝不因一条豁免跳过整条复合公告。
3. **精准限定跨度豁免与事件状态分级**：

| 关键词类别 | 精准匹配模式 | 精准豁免模式（仅限明确完成态） | 保留为中/低度提示的状态 |
| :--- | :--- | :--- | :--- |
| **资金占用 / 违规担保** | `资金占用`、`违规担保`、`担保.{0,6}(逾期\|代偿)` | `不存在.{0,12}(资金占用\|违规担保)`、`已彻底解决.{0,8}资金占用`（**严禁使用 `无.*资金占用`**） | `整改`、`进展`（维持高危） |
| **退市风险警示** | `退市风险警示`、`终止上市`、`面值退市`、`被实施.*警示` | 仅当**同时满足** `同意撤销.*警示` / `撤销.*警示` **且不含** `继续实施`、`不予撤销`、`申请撤销` | `申请撤销`、`撤销退市风险警示并继续实施其他风险警示`（维持高危/中度，不放行） |
| **司法冻结** | `司法冻结`、`银行账户被冻结`、`轮候冻结` | `全部解除.{0,8}冻结`、`解除全部.{0,8}冻结` **且不含** `继续.*冻结`、`部分解除` | `部分解除冻结`（降为中度，不放行） |
| **立案 / 处罚** | `立案调查`、`立案告知书`、`行政处罚` | `不予行政处罚`、`终止立案`、`立案.*结案` | 收到《事先告知书》（维持高危） |
| **破产 / 重整** | `破产`、`申请重整`、`受理重整`、`预重整`、`重整计划` | `重整计划执行完毕`、`终结重整程序` | `重整进展`（维持高危） |
| **内控非标** | `(内控\|内部控制).{0,12}(否定\|无法表示\|非标准\|重大缺陷)` | `非标准.*消除`、`否定意见.*消除` | —（移出宽泛的 `内控` 单词） |
| **正常担保 / 亏损** | 移出宽泛的 `担保` 单词；`亏损` 排除 `扭亏`、`减亏`、`出售亏损`、`剥离亏损` | — | — |

4. **同一事件类型合并计分**：在评分阶段，同一风险类别（如 `立案`、`重整`）在窗口内出现多条进展公告时，仅按最高严重度计分一次，附带最新公告标题和条数，避免重复累加刷满 100 分。

### 5.2 SQL 双窗口查询（彻底解决 40 条截断问题）
在 `load_trash_filter_context` 与 `turnaround/data_loader.py` 中，将公告查询拆为两路（均带 `publish_date <= :asof_date` 上界）：
- **长窗口重大治理查询（365 天）**：SQL 层先用关键词过滤（`立案 / 退市 / 终止上市 / 破产 / 重整 / 资金占用 / 违规担保 / 无法表示意见 / 否定意见`），按 `publish_date DESC` 每股最多取 20 条，确保 1 年内立案/重整公告绝不会被近期普通公告挤出。
- **常规窗口查询（90 天）**：每股最多取 40 条，覆盖常规问询、减持、诉讼、年报换所等中度风险。
- 合并去重后交由统一的 `scan_notice_risks` 处理；同时保留最多 12 条风险摘要（优先保留全部高危项）。

---

## 六、困境反转、中间件与前端协同（重要项 #11、#12）

### 6.1 职责单一归口（避免双重过滤与规则打架）
- **困境反转（`/api/stock/turnaround/screen`）**：不加入全局中间件的 `_EXTRA_SCREENING_PATHS`，继续由 `turnaround/fundamental_filter.py` 独立执行排雷，但 **Phase 1 同步改造**：
  - 共享公共 `cn_board_segment_of`（含 `302`），各板块营收安全垫按比例设置（主板 4.0 亿 / 双创 1.5 亿 / 北交 0.8 亿，可在 `turnaround/config.py` 覆盖）；
  - 共享纠偏后的公告扫描器与双窗口 SQL（`turnaround/data_loader.py`）；
  - 同步补齐 `asof_date` 时点截断与新字段读取。
- **其余全站选股接口**：统一走 `TrashStockFilterMiddleware`，在 `TrashStockFilterConfig` 中内置 `standard()` / `strict()` 预设，同时兼容 `backend_api/stock/stock_screening_routes.py` 的 `/trash-filter/config`、`/trash-filter/evaluate` 与 `monthly_zone_storage.py` 调用（若策略显式传入旧参数 `min_revenue_yuan`，仍按覆盖值优先生效）。

### 6.2 前端同步改造（`frontend/js/trash_filter_control.js`）
- `extractRiskRecord` 新增提取：`trash_data_completeness`、`trash_data_coverage`（含 `board`、`total_mv_yuan`、`avg_amount_20d_yuan`、`asof_limitations`）。
- `buildBadgeMeta` 与表格徽章：
  - 风险等级与数据完整度独立渲染：例如 `✓ 排雷通过` 仅在 `level === 'none' && completeness === 'full'` 时显示；当 `level === 'none' && completeness !== 'full'` 时显示浅灰徽章 `? 数据待补(初筛通过)`；当 `level === 'medium' && completeness !== 'full'` 时显示 `⚠ 排雷预警 · 数据不全`。
  - 个股明细弹窗中清晰展示所属板块、最新总市值、20 日均成交额、缺失项清单与历史回测限制说明。
- 中间件 `trash_filter_stats` 新增明确口径的统计项：`completeness_breakdown`（按全部输入标的统计 `full/partial/minimal/error` 数量）与 `board_breakdown`（按各板块统计输入与剔除数）。

---

## 七、分阶段实施、灰度发布与量化验收计划（重要项 #13）

> **灰度铁律**：每个阶段代码合并后，先以 `shadow` 模式跑一次全市场对比脚本，核验新旧结果差异符合量化指标后，再开启对应规则的 `hard` 开关（所有新增硬阻断规则均提供独立配置开关，支持秒级回滚）。

| 阶段 | 核心交付内容 | 涉及文件 | 量化验收标准 |
| :--- | :--- | :--- | :--- |
| **Phase 1（P0：止血、时点安全与新规对齐）** | 1. 公共板块识别（含 `302`）+ 分板块营收/市值/面值(5日)红线 + 低价互斥防叠分<br>2. 全数据源 `asof_date` 时点截断（`CASE` 可见日 + 公告上界 + 行情新鲜度）<br>3. 公告双窗口 SQL + 去简称 + 单关键词精准豁免 + `重整` + 事件去重<br>4. 正交双输出 `trash_data_completeness` + 前端 `trash_filter_control.js` 同步<br>5. 同步改造 `turnaround` 数据加载与排雷层 | `trash_stock_filter.py`<br>`fundamental_flags.py`<br>`turnaround/data_loader.py`<br>`turnaround/fundamental_filter.py`<br>`turnaround/config.py`<br>`trash_filter_middleware.py`<br>`stock_screening_routes.py`<br>`trash_filter_control.js`<br>`test/test_trash_stock_filter.py` | 1. **公告回归集**：从本地库抽取 50+ 条样本（正常/解除/复合/真实高危，含 ST旭蓝、*ST迪威、*ST摩登、众泰汽车等反例），误报 = 0、高危漏报 = 0；<br>2. **时点单测**：覆盖公告日前 1 日/当日/次日及 `ann_date` 为空用例；<br>3. **全市场影子对比**：统计主板/创业板/科创板/北交所新增剔除与恢复保留清单，确认科创板 `-U` 与双创 1~3 亿盈利股恢复保留、低价大盘国企不再误报；<br>4. **性能**：500 只批量评估耗时 `< 1.5s`。 |
| **Phase 2（P1：数据补齐与专业财务/流动性模型）** | 1. Alembic 迁移新增快照扩展列 + `stock_pledge_ratio_history` 表 + 同步 `sync_financial_risk_snapshot_to_baidu.ps1`<br>2. 采集器补齐三表有息负债/其他应收/利息/`OPINION_TYPE`（三态防覆盖，`max_periods=16`）+ `--backfill-new-cols` + 质押周同步<br>3. 上线有息负债率、现金短债比、存贷低息异常、其他应收/应收/存货/净现比、商誉分级、分板块 20 日均成交额（`LATERAL` 查询） | `alembic/versions/...`<br>`backend_api/models.py`<br>`financial_risk_snapshot.py`<br>`trash_stock_filter.py`<br>`sync_financial_risk_snapshot_to_baidu.ps1`<br>`test/test_trash_stock_filter.py` | 1. **防覆盖单测**：回填审计意见 → 重采三表 → 审计意见与 `is_non_standard_audit` 保持不变；<br>2. **覆盖率**：全市场非金融股最新年报审计意见覆盖率 ≥ 90%，有息负债覆盖率 ≥ 90%，最新质押日数据入库完整；<br>3. **代表性样本实测**：抽检 50 只（ST/非标/高商誉白马/建筑央企/科创-U/北交低流动性/资金占用股），结果 100% 符合预期；<br>4. **北交误杀验证**：标准模式下北交低流动性不硬剔除。 |
| **Phase 3（P2：日历效应与进阶风控）** | 1. 新增 `stock_earnings_forecast` 表及 `ak.stock_yjyg_em` 窗口同步<br>2. 上线 1 月/4 月日历效应加权<br>3. 中间件支持策略到预设（`standard`/`strict`）映射与覆写优先级 | `alembic/versions/...`<br>`financial_risk_snapshot.py`<br>`trash_stock_filter.py`<br>`trash_filter_middleware.py` | 1. 1 月/4 月模拟日期下业绩预亏/续亏正确触发日历加权且总分封顶 100；<br>2. 各策略按预设运行无冲突。 |

---

## 八、已定稿的 4 项业务口径

1. **低流动性处理**：标准模式默认预警、严格模式硬过滤；阈值分板块（沪深 `3000万/1500万`，北交 `800万/300万`），避免误杀半数北交所标的。
2. **面值退市提前阻断**：沪深连续 **5 个交易日**不复权收盘 `< 1.0 元` 硬阻断（第 1 日起高危预警）；北交所设为内部风控线连续 **10 个交易日**（法定 60 日）。
3. **实施节奏**：按 Phase 1 → Phase 2 → Phase 3 分批交付，每阶段先 `shadow` 影子运行验收再切 `hard`。
4. **困境反转同步**：Phase 1 一并完成 `turnaround/data_loader.py`、`config.py`、`fundamental_filter.py` 改造，与全局引擎共享板块识别与公告防误杀规则，并保留其独立归口与安全垫逻辑。
