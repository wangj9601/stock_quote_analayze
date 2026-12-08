# SMC 结构事件 — 指数与板块扩展：业务规则与设计文档

> **版本**：v1.0  
> **状态**：已确认（grilling Q1～Q17 全部锁定）  
> **父文档**：`docs/features/SMC结构事件每日采集与查询_业务规则与设计.md`（个股一期）  
> **关联实现基线**：  
> - 个股批算：`backend_core/analysis/smc_events/`  
> - 指数现算（不落库）：`backend_core/analysis/index_analysis_bundle.py`、`frontend/index_detail.html`  
> - 行情表：`index_historical_quotes`、`industry_board_historical_quotes`、`concept_board_historical_quotes`

---

## 0. 决策摘要（Q1～Q17）

| ID | 决策 | 锁定结论 |
| :--- | :--- | :--- |
| Q1 | 是否正式落库 | **要做**：指数/板块 SMC 事件正式写入 PostgreSQL，可定时与可重算 |
| Q2 | 首要用例 | **B 为主、A 为辅**：个股 SMC 列表挂宏观/板块结构标签；管理端旁路展示次之 |
| Q3 | 宽基指数池 | **库内有日 K 的指数全量**（`index_historical_quotes` 当日有效 OHLC） |
| Q4a | 宽基是否一期 | **是** |
| Q4b | 板块是否同包 | **是**：行业 + 概念与宽基 **同一期交付**（不再拆二期） |
| Q5 | 存储模型 | **共用** `smc_structure_events`；用 `market_type` 分型 |
| Q6 | 复权 | 指数/板块一律 **`price_adjust='none'`** |
| Q7 | 工作流 | **拆节点**：个股已有 `smc_events_cn`；新增宽基节点 + 板块节点 |
| Q8 | 个股侧挂载 | **C**：宽基 + 行业 + 概念均可挂；**默认开宽基+行业，概念默认关**（可开关） |
| Q9 | 管理端 | **扩展现有策-SMC 页**，按 `market_type` 切换，不新建菜单页 |
| Q10 | 板块代码键 | `code` = 行情表主键 **`board_code`**；`name` = `board_name` |
| Q11 | 概念默认关 | **仅 UI 默认不展示**；落库仍 **全量计算概念板块事件** |
| Q12 | 港股 | **本期仅 A 股**；港股指数/板块以后再做 |
| Q13 | 算法参数 | 与个股/指数详情页 **同参**，不为指数单独调参 |
| Q14 | OB/FVG | 命中后同样补算并写入摘要列 + `detail` JSONB |
| Q15 | 节点依赖 | 排在对应日 K 归档之后；无 K 则跳过该标的，节点整体仍可成功 |
| Q16 | 上线回填 | 默认回填最近 **60 个交易日**（宽基+行业+概念） |
| Q17 | 手动重算 | 现有弹窗增加类型多选：`CN` / `CN_IDX` / `CN_IND` / `CN_CON` |

---

## 1. 建设背景与目标

### 1.1 现状缺口
- 个股 SMC 事件已日批落入 `smc_structure_events`（`market_type='CN'`）。
- 宽基指数、行业/概念板块分析页已能 **现算** SMC（不复权），但 **不写事件表**，无法：
  - 按日回答「今日哪些宽基/板块触发了 CHOCH/BOS」；
  - 在个股 SMC 筛选旁挂「大盘 / 所属行业 / 所属概念」当日结构标签；
  - 对指数与板块结构事件做历史密度统计与复盘。

### 1.2 本期目标
1. 将 **A 股宽基指数**、**行业板块指数**、**概念板块指数** 的日线结构事件，按与个股相同的点时规则写入 **同一张** `smc_structure_events`。
2. 扩展管理端策-SMC 查询/重算/导出，支持按 `market_type` 切换。
3. 为个股 SMC 列表提供可开关的宏观/板块结构旁路标签（默认：宽基 + 行业开，概念关）。

### 1.3 非目标
- 不修改 `smc_engine.py` / `market_structure.py` / `swing_zigzag.py` 判定规则；
- 不把指数/板块 SMC 作为策略硬筛条件（仍为参考标签）；
- 不发起外部网络补拉行情或复权因子；
- 本期不做港股指数/港股板块 SMC 落库；
- 不替代指数/板块详情页的实时现算与图表渲染；
- 不把 ETF 或个股误写入 `CN_IDX` / `CN_IND` / `CN_CON`。

---

## 2. 业务规则

### 2.1 标的分型与 `market_type`（Q5、Q12）

| `market_type` | 含义 | 行情源 | `code` 存法 | `name` |
| :--- | :--- | :--- | :--- | :--- |
| `CN` | A 股个股（已有） | `historical_quotes` | 个股代码（如 `600519`） | 股票简称 |
| `HK` | 港股个股（表已预留） | `historical_quotes_hk` | 港股代码 | 名称 |
| `CN_IDX` | A 股宽基/市场指数 | `index_historical_quotes` | **`ts_code`**（如 `000001.SH`） | 指数名称 |
| `CN_IND` | A 股行业板块指数 | `industry_board_historical_quotes` | **`board_code`** | `board_name` |
| `CN_CON` | A 股概念板块指数 | `concept_board_historical_quotes` | **`board_code`** | `board_name` |

唯一键不变：`(code, trade_date, market_type, period)`。
`period` 除日线 / 周线外，支持月线 `monthly`（月末交易日标签，仅已收盘月）；工作流节点为 `smc_events_monthly_cn_idx` / `smc_events_monthly_cn_board`。  
**禁止** 在 `market_type='CN'` 下用 6 位展示码存上证综指，以免与平安银行等个股撞码。

### 2.2 扫描池（Q3、Q4）

对目标交易日 `T`、指定 `market_type`：

1. **`CN_IDX`**：`index_historical_quotes` 中 `trade_date=T` 且 OHLC 有效的全部 `ts_code`（全量，无白名单裁剪）。
2. **`CN_IND`**：`industry_board_historical_quotes` 中 `trade_date=T` 且 OHLC 有效的全部 `board_code`。
3. **`CN_CON`**：`concept_board_historical_quotes` 中 `trade_date=T` 且 OHLC 有效的全部 `board_code`。

公共门槛：窗口内有效 K 线根数 ≥ 算法最低要求（与个股相同，`fractal_left + fractal_right + 5 = 9`）；不足则跳过该标的。

### 2.3 事件粒度与点时规则（继承个股一期）
1. 仅当 `last_event.bar_date == T` 时落库一条；当日无新结构事件不落库。
2. 同标的、同日、同 `market_type`、同 `period` 最多 1 条（现有破位择优规则不变）。
3. 点时快照：只用 `T` 及以前可见的历史窗口（默认最近 180 根日线）；**禁止回改历史已入库行**。
4. 重跑幂等：`ON CONFLICT DO UPDATE` + 删除同作用域未再命中的旧行（作用域 = `trade_date` + `market_type` + `period`，若指定 codes 则再收窄）。

### 2.4 复权口径（Q6）
- 宽基 / 行业 / 概念：**固定** `price_adjust='none'`。
- 批算路径 **不得** 读取 `stock_adj_factor`，也不得触发任何外部复权拉取。
- 与指数详情页、板块分析页现算口径一致，保证「页上看到的当日事件」与落库可金标对齐。

### 2.5 事件类型与上下文（Q13、Q14）
- 全量收录既有 5 类 `event_key`（与个股一期 §2.4 相同）。
- 两阶段策略不变：先轻量结构事件，仅对命中标的补算 OB/FVG、`smc_summary` 与 `detail`。

### 2.6 个股列表旁路标签（Q2、Q8、Q11）
在个股 SMC 查询结果上可附加只读上下文（实现可分 API 字段或前端二次请求）：

| 标签源 | 默认 | 说明 |
| :--- | :--- | :--- |
| 宽基（如沪深300 / 上证等，具体展示集合可配置） | **开** | 取对应 `CN_IDX` 当日事件（若有） |
| 个股所属行业板块 | **开** | 取该股映射行业的 `CN_IND` 当日事件（若有） |
| 个股所属概念板块（可多） | **关** | 数据已全量落库；UI 默认不展示，用户可打开 |

概念「默认关」**不影响** `CN_CON` 批算与入库。

---

## 3. 数据库与迁移

### 3.1 表结构
**不新建表**。继续使用 `smc_structure_events`（见个股一期 §3.1）。

本期 Alembic revision（建议名：`0013_smc_events_index_board`）职责：
1. 文档化 / 如有需要则放宽或注释 `market_type` 取值约定（`CN`/`HK`/`CN_IDX`/`CN_IND`/`CN_CON`）；现有 `VARCHAR(10)` 长度足够。
2. 幂等注册工作流节点（见 §5）。
3. 可选：为 `(market_type, trade_date DESC)` 查询补充或确认已有索引仍覆盖（既有 `ix_smc_events_date_mkt_period` 已含 `market_type`）。

### 3.2 容量粗估（相对个股）
- 宽基：日命中通常个位数～数十，可忽略。
- 行业：板块数量约百级；概念：数百级；日命中远小于全 A 股。
- 年增量相对个股一期为小头；同表存储可接受。

---

## 4. 批算引擎设计

### 4.1 模块扩展（建议落点）
在 `backend_core/analysis/smc_events/` 内扩展或并列：

| 能力 | 说明 |
| :--- | :--- |
| 行情适配 | 按 `market_type` 选择表与主键列：`ts_code` / `board_code`；**禁止**指数走 `historical_quotes` |
| 复权 | `CN_IDX`/`CN_IND`/`CN_CON` 跳过因子加载，强制 `none` |
| 入口函数 | 复用或泛化 `compute_smc_events_for_date` / `_for_range`，增加 `market_type` 分支；保留个股路径行为不变 |
| 并行 | HTTP 重算继续受 `SMC_EVENTS_API_WORKERS`（默认 1）约束；定时可用 `SMC_EVENTS_WORKERS` |

### 4.2 金标对齐
对抽样宽基、行业、概念各若干代码：  
批算 `last_event` 核心字段与 `analyze_market_structure(bars, price_adjust='none')`（或指数 bundle 等价路径）**100% 一致**。

### 4.3 与现有指数现算的关系
- 详情页继续现算，不强制改读事件表。
- 落库结果应与同日同窗口现算事件一致，便于抽检。

---

## 5. 工作流节点（Q7、Q15）

| 节点 Key | 显示名 | 扫描 `market_type` | 建议挂载位置 |
| :--- | :--- | :--- | :--- |
| `smc_events_cn` | SMC结构事件日算(A股) | `CN` | 已有 |
| `smc_events_cn_idx` | SMC结构事件日算(A股指数) | `CN_IDX` | 对应指数日 K 节点之后（如 `index_daily_cn` / `cn_index_historical` 之后；若多源以「能提供当日 OHLC」的节点为准） |
| `smc_events_cn_board` | SMC结构事件日算(A股板块) | 依次或并行段：`CN_IND` + `CN_CON` | 行业/概念板块日 K 归档之后 |

共同约定：
- `on_failure = 'continue'`；
- 参数 schema 与个股节点对齐：`trade_date` / `start_date` / `end_date` / `force`；可选 `codes`（指数为 `ts_code` 列表，板块为 `board_code` 列表）；
- 休市守卫与「显式日期绕过」规则与个股节点一致；
- 无 K 线标的跳过，不导致节点失败。

Alembic `upgrade()` 幂等插入上述两节点到「A股收盘后标准流程」。

---

## 6. 管理端与 API（Q9、Q17）

### 6.1 API
扩展既有 `/api/admin/smc-events*`：
- 所有列表/统计/日期/导出：`market_type` 允许 `CN` | `HK` | `CN_IDX` | `CN_IND` | `CN_CON`（默认仍 `CN`）。
- `POST /recompute`：`market_type` 支持上述分型；**可多选类型**时建议 body 为 `market_types: string[]`（兼容旧字段 `market_type` 单值）；`stock_codes` 语义泛化为「代码列表」（个股/ts_code/board_code 随类型解释）。
- HTTP 重算保持同步 + 默认单进程，避免再现阿里云 502。

### 6.2 策-SMC 页
- 筛选栏增加 **标的类型**（`market_type`）切换。
- 「排除 ST」仅对 `CN`/`HK` 有意义；指数/板块类型下隐藏或禁用。
- 手动补算弹窗：类型多选 + 日期 + 可选代码。
- 详情抽屉复用 OB/FVG 展示。

### 6.3 个股旁路（产品接口，可随后端迭代）
- 建议在个股 SMC 列表响应中增加可选字段，例如 `context_events: { index?: ..., industry?: ..., concepts?: [...] }`，或独立轻量接口按 `trade_date` + 个股代码批量解析所属板块再查事件表。
- 前端默认展示策略遵循 Q8/Q11。

---

## 7. 回填与运维（Q16）

1. 扩展 `scripts/backfill_smc_events.py`（或新增并列脚本）：  
   `--market-type CN_IDX|CN_IND|CN_CON`（可重复），`--days 60` 默认用于上线。
2. 上线清单：
   - `python scripts/db_migrate.py upgrade --yes`（含节点挂载）；
   - 回填 60 个交易日三类非个股事件；
   - 抽检：管理端切换类型有数；任选指数详情页当日事件与库内一致；
   - 个股 SMC 页旁路标签默认态符合 Q8。

---

## 8. 测试与验收

1. **单元/集成**  
   - 分型预加载不读错表（指数绝不进 `historical_quotes`）。  
   - `CN_IDX`/`CN_IND`/`CN_CON` 强制 `price_adjust=none`。  
   - 重跑清理不误删其他 `market_type`。  
   - 工作流两节点注册与 param_schema。  
   - 管理端 `market_type` 过滤与重算多类型。
2. **金标**  
   - 宽基 / 行业 / 概念各至少 1 个真实或合成序列，与 `analyze_market_structure` 对齐。
3. **产品验收**  
   - 策-SMC 可切换四类 A 股相关类型查看。  
   - 个股列表：默认见宽基+行业标签，不见概念；打开开关后可见概念。  
   - 收盘流程中新节点可单独重跑。

---

## 9. 明确不做（本期）

- 港股指数 / 港股板块 SMC 落库；  
- 为指数单独调参或更换摆动算法；  
- 新建第二套事件表；  
- 用 6 位展示码在 `CN` 下存指数；  
- 概念「默认关」时跳过概念批算；  
- 策略引擎硬依赖指数/板块 SMC 作为买卖条件。

---

## 10. 实现顺序建议（供开发拆任务，非再决策）

1. 批算行情适配 + `market_type` 分支 + 金标测试；  
2. 工作流两节点 + Alembic；  
3. 管理端 API/页类型切换与重算；  
4. 回填脚本与 60 日上线回填；  
5. 个股列表旁路标签 API + 前端开关。

---

## 附录 A. 与父文档关系

本文件只描述 **指数/板块扩展**；个股一期规则（事件驱动、点时、5 类 event_key、两阶段 OB/FVG、管理端主流程）仍以父文档为准。若两处冲突，**以本文件「决策摘要」及分型规则为准**（例如复权：个股可 qfq，指数/板块必须 none）。
