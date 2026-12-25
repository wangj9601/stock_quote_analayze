# 采集流程自动化

## 概述

将分散的采集/聚合/预计算步骤注册为可编排节点，支持管理端定义串行流程，一次手动启动或单一 cron 触发整条链。

## 启用步骤

1. 执行迁移：

```bash
python migrations/add_collection_workflow_tables.py
```

2. 重启 `backend_api`；定时流程需运行 `start_backend_core.py`（或 `start_backend_core.bat`）。

3. 管理端打开 **采集流程**（`/collection-workflows`），编辑预置「A股收盘后标准流程」或新建流程。

### 预置「A股集合竞价终态采集」

- 单节点 `cn_auction_final`：Fuyao `stage=final` 全市场快照 + 短线风向标基准 → `stock_auction_daily` / `stock_auction_benchmark`
- 默认 cron：`mon-fri` **09:26**，`skip_on_holiday=CN`
- 已有库补流程：

```bash
python migrations/add_auction_workflow_node.py
```

4. 切换到流程级定时、停用分散 cron（可选）：

```env
ENABLE_LEGACY_COLLECTION_CRON=false
```

### 修改后是否要重启 core？

- **节点增删改 / 失败策略 / 重试**：无需重启。每次运行（手动或定时触发）都会从 DB 重新加载节点。
- **启用开关、触发方式、cron 时间**：无需重启。core 每 5 分钟检测流程配置签名；**仅当没有 pending/running 流程**时自动热同步 APScheduler。
- 若当时有流程在跑，会暂缓同步，待空闲后下一轮自动生效。

旧说明「cron 变更须重启 core」已废弃。

## API

前缀：`/api/admin/collection-workflows`（与管理端 `apiService` 的 baseURL `/api/admin` 一致）

- `GET /nodes` 节点库
- CRUD `/`、`/{id}`、`/{id}/nodes`
- `POST /{id}/run` 手动启动
- `GET /runs`、`GET /runs/{run_id}`、`POST /runs/{run_id}/cancel`
- `POST /runs/{run_id}/restart-node` 重启正在运行的环节（body 可选 `order_index`；省略则重启当前节点）

### 重启环节说明

- 仅当流程状态为 `running` / `pending`，且目标节点为 `running`（或等于 `current_node_index`）时可重启。
- **强制停止**：节点在独立子进程中执行；点击重启会对子进程 `terminate`/`kill`，然后立即重跑该节点并继续后续环节。
- **引擎恢复**：若 API 热重载/进程重启导致引擎线程丢失，强制重启会写入 DB 意图并重新拉起执行线程（跳过已完成节点，从目标节点重跑）。
- **子进程日志**：节点业务日志经 Queue 回传到 API 进程（uvicorn 终端可见），并写入 `logs/app.log`，带 `[wf:run_id/node_key]` 前缀。IDE 若只盯父进程输出，旧行为下会误以为「没日志」——可直接看 `logs/app.log`。
- **非 daemon 子进程**：节点进程必须 `daemon=False`，否则内部 `ProcessPoolExecutor`（如批量 MA/MAVOL）会报 `daemonic processes are not allowed to have children`。
- 与「取消整条流程」不同：重启不结束 run，只强杀并重做当前环节。
- 单测可用环境变量 `COLLECTION_WORKFLOW_SYNC_NODES=1` 退回同进程同步执行（无法强杀）。

## 与单任务采集互斥

- **多个采集流程**可并行运行（每个流程占用独立 execution 槽）。
- **单任务采集**（`/api/data-collection/*`）仍全局独占：不能与任何流程或其它单任务并发，避免写库冲突。
- 流程运行期间无法从管理端启动单任务采集；单任务运行期间无法启动流程。

`GET /active-execution` 返回 `active` 数组与 `active_count`，便于监控并发流程。

## 预置「A股收盘后标准流程」要点

推荐顺序（节选）：

1. … `cn_historical`（日 K；内部算涨跌幅/MA/MAVOL/PVFRS）→ `cn_board_historical`（先归档同花顺行业/概念板块历史日 K）→ `cn_industry_board`（行业板块实时 + 行业/概念全成分斜率刷新；**须位于 `gms_signals_cn` 与 `rpe_signals_cn` 之前**，避免 GMS/RPE 读到上一交易日旧斜率或重复重算斜率；已有库可用 `scripts/deploy/linux/phase1_reorder_wf1.sql` 对齐）
2. `index_daily_cn` / 周期 K / 指数归档
3. `ths_fund_flow_daily` → **`em_stock_fund_flow_daily`**（东财个股分档兜底/活跃池增量；可指定 `trade_date`）→ **`tushare_moneyflow_daily`**（**日终主力主源**：Tushare 全市场单日，失败可 continue；同日 UPSERT 覆盖东财）→ **`board_fund_flow_daily`**（板块资金流向；可指定 `trade_date` 补历史）
4. **`zt_pool_em_daily`**（东财涨停股池；可指定交易日）→ **`market_daily_review`**（每日复盘指标落库；含主线、行业确认、**板块启动观察**与**个股启动观察**。板块启动另依赖 `board_fund_flow_daily`、板块日 K/RRG 与多窗斜率；个股启动另依赖 SMC 事件与可选 GMS trace；缺数据则对应节标未覆盖，不阻断快照）

个股主力/分档资金流说明：

- 写入表：`stock_fund_flow_em_daily`（与同花顺 `stock_fund_flow_daily` 的流入/流出/净额**分表、分口径**）
- **日终主源**：`tushare_moneyflow_daily` → `pro.moneyflow(trade_date)` 全市场单日；金额万元→元；主力≈特大单+大单净额；`source=tushare`；需 `TUSHARE_TOKEN`
- **东财兜底/历史**：`em_stock_fund_flow_daily` → `ak.stock_individual_fund_flow`（按票；全市场耗时长，日更默认只 upsert 近几日）；无 token 或回填深度时仍有用
- 环境变量：`EM_FUND_FLOW_SLEEP_SEC`（默认 0.35）、`EM_FUND_FLOW_MAX_CODES`（0=不限制）、`EM_FUND_FLOW_RECENT_DAYS`（日更保留末尾 N 日，默认 5）
- 历史回填：东财 `python test/backfill_em_stock_fund_flow_daily.py --codes 600519`；Tushare `python test/backfill_tushare_moneyflow_daily.py --codes 600519 --days 60`
- **分析页「拉取数据」**：先 Tushare `moneyflow`，失败再东财（与日终「先东财后 Tushare 覆盖」顺序不同）
- 建表（Alembic）：`python scripts/db_migrate.py upgrade --yes`（revision `0002_em_fund_flow_daily`；幂等）
- 流程缺节点时：`python migrations/add_em_fund_flow_workflow_node.py`、`python migrations/add_tushare_moneyflow_workflow_node.py`（数据脚本，非 schema）
- 产品口径：主力 = 订单分档净流入（**日终以 Tushare 为准**），**非**机构身份；「主力入场」见交易分析判定卡 / `GET /api/stock_fund_flow/main_force_entry`
5. **`rs_rating_cn`**：A 股相对强度 RS Rating 全市场预计算  
   - 输入：不复权日 K + 库内 `stock_adj_factor` → **前复权**现算 ROC  
   - 输出：截面百分位写入 `rs_ratings`  
   - 建议：**每个交易日收盘链路跑一次**；休市跳过；改算法/补因子后需重跑  
6. `gms_signals_cn` → `urt_signals_cn` → `csb_signals_cn` → `sbbr_signals_cn` → `rpe_signals_cn` → **`sepa_signals_cn`** → **`cupb_signals_cn`**
   - SEPA 买点：日 K + 两融日明细 → `sepa_signal_scan` / `sepa_signal_trace`；选股页默认读这份预计算
   - 未指定 `trade_date` 时用库内最新行情日。开关 `ENABLE_SEPA_PRECOMPUTE`，分散 cron 默认工作日 20:05
   - CUPB 杯底：全市场 A 股（不含港股）、不复权、`is_default` 配置、forming+confirmed → `cupb_signal_trace`；开关 `ENABLE_CUPB_PRECOMPUTE`（默认 true）；**不挂** legacy 分散 cron
7. **`stock_recommend_brief`**：个股推荐简报（日/周/月）

已有库若流程缺少上述节点，执行：

```bash
python migrations/add_cn_close_workflow_extra_nodes.py
python scripts/db_migrate.py upgrade --yes   # 含 stock_fund_flow_em_daily（0002）、sepa_signal_trace（0004）、cupb（0005）
python migrations/add_em_fund_flow_workflow_node.py
python migrations/add_sepa_signal_workflow_node.py
python migrations/add_cupb_signal_workflow_node.py
```

新增 RS 节点迁移（更早环境）：

```bash
python migrations/add_rs_ratings_table.py
python migrations/add_rs_rating_workflow_node.py
```

说明见 [`docs/indicators/股价相对强度_RS_Rating.md`](../indicators/股价相对强度_RS_Rating.md)。

## 预置「港股收盘后标准流程」要点（RS）

推荐顺序（节选）：

1. … `hk_historical` → 周期 K → `hk_index_historical`
2. **`rs_rating_hk`**：港股相对强度 RS 全市场预计算  
   - 输入：`historical_quotes_hk` + 港股复权因子源 → 前复权 ROC  
   - 输出：写入独立表 **`rs_ratings_hk`**（与 A 股分表、分截面）  
3. `urt_signals_hk` → `gms_signals_hk`

```bash
python migrations/add_rs_ratings_hk_table.py
python migrations/add_rs_rating_hk_workflow_node.py
```

已有「港股收盘后标准流程」若尚无该节点，跑第二条迁移即可插到 `hk_index_historical` 之后。