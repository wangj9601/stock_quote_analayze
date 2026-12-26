# 环境数据同步（云端生产 → 本地）极致性能优化与数据完整性补齐方案

> **适用场景**：系统管理端【环境数据同步】功能，当前核心诉求为 **从百度云 / 阿里云生产环境拉取（Pull）数据到本地环境**（兼顾 Push 路径的同源优化）。  
> **约束前提**：不增加任何硬件/云带宽/中间件资源；不牺牲任何业务功能、数据正确性、系统稳定性与长期可维护性。  
> **文档状态**：**审查修订定稿（待实施，尚未修改业务代码）**，已完整合入 `docs/ENV_SYNC_PERFORMANCE_OPTIMIZATION_PLAN_审查意见.md` 的全部采纳项与生产侧实测约束。

---

## 一、 现状诊断：真实运行数据与生产硬约束

### 1.1 历史同步任务实测耗时（来源：本地库 `env_sync_jobs`）

| 任务 ID | 同步模块 | 日期区间 | 分片数 | 落盘 gzip 总大小 | 总行数 | 实测总耗时 |
|---|---|---|---:|---:|---:|---:|
| `deb11c4a` | `computed_results`（14 张预计算表） | 11-05 ~ 11-19（15 天） | 40 片 | 46.55 MB | 124,320 | **685.7 s（11.4 分钟）** |
| `43762e46` | `quotes` + `fund_flow` | 11-05 ~ 11-19（15 天） | 74 片 | 17.84 MB | 290,180 | **453.6 s（7.6 分钟）** |
| `53dd58e2` | `adj_factors` + `fina_indicator` | 11-05 ~ 11-19（15 天） | **223 片** | 18.29 MB | **442,544** | **263.5 s（4.4 分钟）** |
| `d699de58` | `adj_factors` + `fina_indicator` | **11-20（仅 1 天）** | **223 片** | 18.29 MB | **442,544** | **257.3 s（4.3 分钟）** |
| `da49b4e4` | `fund_flow` + `computed_results` | 11-20（仅 1 天） | 6 片 | 2.76 MB | 24,946 | **59.4 s** |
| `b2428bef` | `quotes`（A 股 + 港股行情） | 11-20（仅 1 天） | 3 片 | 0.60 MB | 7,788 | **31.1 s** |

- **典型场景基准**：同步 **15 天**核心数据合计 **1,402.8 秒（23.4 分钟）**；同步 **1 天**合计 **347.8 秒（5.8 分钟）**（其中仅复权+财务误导全库就占 4.3 分钟）。
- **重字段实测**：`urt_signal_trace.score_detail`（`json`）全表均值约 **14.9–15.4 KB/行**（表总大小 1,176 MB）；`rpe_signal_trace.detail`（`jsonb`）约 **2.2 KB/行**；`sbbr_signal_trace.detail`（`jsonb`）约 **610–820 B/行**。

### 1.2 生产端硬约束（2026-12-26 阿里云只读探针实测）

| 维度 | 阿里云生产实测值 | 对架构设计的硬约束 |
|---|---|---|
| 实例规格 | `ecs.e-c1m2.large`（`nproc=2`） | CPU 资源有限，**禁止高并发下载与高压缩级别** |
| 内存与 Swap | 3.5 GiB（available 约 **1.2 GiB**），**Swap = 0** | **防 OOM 为第一红线**；严禁 ORM `.all()` 整表加载大 JSON，必须改流式 `COPY` 导出 |
| 同机负载 | DeepTutor `active`；业务库 9,545 MB；PG 18.7 | 导出严格**单 Job 槽**；日常同步避开收盘采集高峰（约 16:50–18:51） |
| 网络上限 | 实例元数据 `max-netbw-egress=204800`（~200 Mbps 上限，实际公网峰值以控制台购买带宽为准） | P1 默认按常规宽带参数（`gzip=3`、并发 `2`）设计，保留环境变量适配小带宽 |
| 百度云生产 | 存在 `deploy_baidu.ps1`，本次未实测带宽 | 保留可调压缩级别与并发参数，后续 P3 支持多云源 Profile 一键切换 |

### 1.3 本地 PostgreSQL 17.5 微基准参考（`historical_quotes` 单日 5,576 行，临时表实测）

| 环节 | 现状实现 | 第一性原理原生方案 | 参考提速 |
|---|---|---|---:|
| **DB 导出** | ORM `.all()` + `_row_dict()` + `json_safe()`：**702.1 ms**（含 2,212 港股，单 A 股约 500 ms） | `COPY (SELECT ...) TO STDOUT (FORMAT CSV)`：**19.8 ms** | **~25×** |
| **序列化 + 压缩** | `json.dumps`（4.23 MB）+ `gzip(level=9)`：**816.9 ms** → **616.8 KB** | `CSV`（1.02 MB）+ `gzip(level=1)`：**22.5 ms** → **393.3 KB** | **36×（体积降 36%）** |
| **DB 写入** | 逐行 `SAVEPOINT + SELECT + INSERT`：**3,852.8 ms**（纯 psycopg2；带 ORM 更慢） | `COPY CSV -> TEMP STAGING -> INSERT ON CONFLICT`：**195.5 ms**（100% 冲突 **272.0 ms**） | **20× ~ 100×** |
| **现状 PG Bulk** | `connection().execute(text(...), chunk)`（退化为 `psycopg2.executemany`）：**1,485.7 ms** | `execute_values(1000)`：**551.0 ms**；`COPY + UPSERT`：**195.5 ms** | **7.6×** |

> 注：`EXPLAIN ANALYZE` 实测确认 `historical_quotes` 的 `CAST(date AS VARCHAR)` 在 PG 17.5 上会被规划器消除并正常走 `idx_historical_quotes_date`（1.25 ms），并非瓶颈。**P0 开工前须用同一临时表脚本复跑一次上述微基准，作为改造前冻结基线。**

---

## 二、 第一性原理分析：7 大性能杀手

在三段流水线完全重叠后，同步总耗时的物理下限为 $T_{\text{limit}} = \max(T_{\text{export}}, T_{\text{network}}, T_{\text{import}})$。现状为三段严格串行相加，且 95% 以上时间消耗在以下 7 大软件损耗：

1. **杀手 1（占比 ~60%）：大表逐行 ORM + 逐行 SAVEPOINT**
   - `market_data.py`（`import_quotes`、`import_stock_basic`）与 `computed_data.py`（`_upsert_orm` 覆盖 13 张预计算大表）逐行执行 `begin_nested()`（`SAVEPOINT`）→ `SELECT` → `INSERT/UPDATE` → `RELEASE SAVEPOINT`。15 天 12.4 万行产生约 **50 万次 SQL 往返**。
2. **杀手 2（隐蔽伪批量）：`text()` + `psycopg2.executemany` 实际逐条发 SQL**
   - 复权、财务、资金流、板块及 `_import_raw_upsert` 使用 `db.connection().execute(text(...), chunk)`，在 SQLAlchemy 2.0 + psycopg2 中退化为 `cursor.executemany()` 逐条执行，比 `COPY + UPSERT` 慢 **7.6 倍**。
3. **杀手 3（100 倍数据放大 Bug）：异步分片丢弃可选日期条件，且与页面提示冲突**
   - `part_io.py:141-177` 将 `stock_adj_factor`、`stock_fina_indicator`（`DATE_RANGE_OPTIONAL`）归入 `undated`，并写死 `export_modules(db, undated, start_date=None, end_date=None)`。导致同步 1 天也强行导出 442,544 行 / 223 片 / 18.29 MB，与管理端提示及 `docs/prod/环境说明.md` 不一致。
4. **杀手 4（协议冗余 + 内存风险 + CPU 杀手）**
   - JSON 键名逐行重复（体积为 CSV 的 ~4 倍），且 JSON/JSONB 大字段在 JSON 外层内还要二次转义；`gzip.open()` 默认 `compresslevel=9` CPU 开销巨大；云端 ORM `.all()` 加载 `urt_signal_trace.score_detail` 在 3.5 GiB / 0 Swap 生产机上存在直接 OOM 风险。
   - （异步 Push 路径还将 `.json.gz` 解压成明文 JSON 上传，带宽放大 8 倍。）
5. **杀手 5（无连接复用 + 严格三段串行）**
   - `remote_http.py` 每次请求新建并关闭 `HTTPSConnection`，223 片 = 223 次 TCP + TLS 握手，公网易触发 `SSL handshake timed out`（历史日志 `b8122175` 已实证）。
   - `job_runner.py` 严格串行：等云端全量导出完（2s 轮询）→ 逐片下载 → 逐片本地导入。
6. **杀手 6（按自然日空查 + 重复元数据探测）**
   - `part_io.py` 按自然日（含周末/节假日）循环调用 `export_modules`，每表每次 `inspect(bind).has_table()`，且 `export_computed_results` 每日重复查 6 张策略配置表，15 天多出 600+ 次无谓查询。
7. **杀手 7（无差异检测）**
   - 重复 Pull 或跨多日补齐时无法跳过本地已一致的日期，全量重传覆盖。

---

## 三、 目标架构与分阶段实施方案

### 3.1 推荐实施节奏（风险可控、收益优先）

> **实施顺序**：**阶段 P0（含财务增量语义 + PG COPY 引擎） → 强缺失表补齐 → 阶段 P1（CSV.gz 直通 + `http.client` Keep-Alive） → 实测复盘后再决定 P2（三段流水线）与 P3（增量摘要 + 多云 Profile）**。

```mermaid
flowchart LR
    subgraph Cloud["百度云 / 阿里云 生产端 (单 Job 槽, 低内存)"]
        PG1[(PostgreSQL)] -->|"COPY TO STDOUT (CSV)"| GZ["流式 Gzip 分片<br/>(level=3, 2~4MB/片)"]
        GZ --> FS1[("parts/*.csv.gz")]
    end

    subgraph Net["公网传输 (http.client Keep-Alive, 并发=2)"]
        FS1 -->|"单片幂等重试<br/>Content-Length + SHA256"| DL["本地下载器"]
    end

    subgraph Local["本地开发机"]
        DL --> IMP["本地导入"]
        IMP -->|"COPY FROM STDIN"| STG["TEMP TABLE (ON COMMIT DROP)"]
        STG -->|"同事务 INSERT ... ON CONFLICT DO UPDATE"| PG2[(本地 PostgreSQL)]
    end
```

---

### 3.2 阶段 P0：修复日期语义 + 全面切换 PostgreSQL `COPY -> Staging -> UPSERT` 引擎

1. **统一同步与异步路径的日期语义（修复 Bug + 对齐文档）**
   - **复权因子（`stock_adj_factor`）**：请求携带 `start_date`/`end_date` 时，异步与同步路径统一按 `trade_date` 区间过滤；日期留空时走全库模式。
   - **财务指标（`stock_fina_indicator`）**：禁止把交易日历日直接套到报告期 `end_date`！
     - 请求携带日期区间时，默认按 **`ann_date`（公告日 YYYYMMDD）或 `update_time`（更新时间）落在区间内** 做增量过滤；
     - 保留显式**全库模式**（日期留空）；
     - 同步更新管理端提示文案与 `docs/prod/环境说明.md`，保证代码与文档口径一致。
2. **抽出统一 PostgreSQL 极速 UPSERT 引擎（`backend_api/env_sync/pg_bulk.py`）**
   必须严格遵守以下 **10 条工程约束**：
   1. **冲突键精准对齐**：`ON CONFLICT (...)` 严格对准目标表真实唯一约束（如 `historical_quotes (code, date)`、`gms_signal_trace (code, date, market_type, config_id)`、`csb_signal_trace (code, trade_date, config_id, signal_type)` 等）。
   2. **排除源端自增 `id`**：`csb_signal_trace`、`rpe_signal_trace`、`sbbr_signal_trace`、`stock_recommend_brief`、`stock_structure_idea` 等带本地序列 `id` 的表，导入时排除源端 `id`，仅按业务唯一键 UPSERT，防止跨环境主键冲突。
   3. **单事务原子生命周期**：`CREATE TEMP TABLE _stg_<table> (LIKE <table> INCLUDING DEFAULTS) ON COMMIT DROP` → `COPY FROM STDIN` → `INSERT INTO target SELECT ... FROM _stg_<table> ON CONFLICT ... DO UPDATE` 必须在**同一个事务**内执行，严禁在中间按 chunk 提前 `commit()` 导致临时表消失。
   4. **同批冲突键去重**：写入 staging 前保证同一批次内无重复冲突键（防止 PG `ON CONFLICT DO UPDATE command cannot affect row a second time` 报错）。
   5. **列类型精确适配**：兼容 `historical_quotes.date` 为 `text`、以及 `json`（如 `urt_signal_trace.score_detail`）与 `jsonb`（如 `rpe/sbbr_signal_trace.detail`、`market_daily_review.*_json`）并存的情况，SQL 按列真实类型生成。
   6. **策略信号 `config_name` 映射**：信号表继续在内存中将 `config_name` 解析为目标库 `config_id` 后再灌入 staging。
   7. **`created / updated` 统计**：借助 `RETURNING (xmax = 0)` 统计新增/更新行数，并在验收中以“二次导入行数不变 + 抽查字段”兜底。
   8. **单批失败隔离**：单批异常时先 `rollback` 该批，避免 `InFailedSqlTransaction` 污染后续表或吞掉 `update_job` 失败状态，再记录错误并降级小批定位。
   9. **SQLite 自动回退**：当方言非 PostgreSQL 时自动回退到原 ORM 路径，确保 `test/test_env_sync.py` 与 `test/test_env_sync_async_jobs.py` 内存 SQLite 单测全绿。
   10. **全表覆盖**：替换 `historical_quotes`、`historical_quotes_hk`、`stock_basic_info(_hk)`、`board_*`、`stock_fund_flow_*`、`stock_margin_daily`、`stock_adj_factor`、`stock_fina_indicator` 以及 `computed_data.py` 全部 17 张表。
3. **导出端消除冗余查询**
   - 单次 Job 缓存 `table_exists` 与 6 张策略配置名映射；有日期区间的表先查区间内实际有数据的交易日或整段导出，跳过周末/节假日空查。

---

### 3.3 阶段 P1：V2 `CSV + Gzip` 直通协议 + `http.client` Keep-Alive 复用（按生产小规格收敛）

1. **V2 流式 `CSV.gz` 直通协议（提速 + 生产防 OOM）**
   - 云端导出直接 `COPY (SELECT ...) TO STDOUT (FORMAT CSV)` 流式接入 `gzip` 写分片，**全程不构建 Python dict/list**，从根本上消除 3.5 GiB / 0 Swap 生产机导出 `urt_signal_trace` 等大 JSON 表的 OOM 风险（上线后用真实 `urt_signal_trace` 实测峰值 RSS）。
   - 本地导入直接 `gzip.open` 解压流 → `COPY _stg FROM STDIN (FORMAT CSV)` 灌入临时表再合并。
   - **参数按小规格收敛**：默认 `ENV_SYNC_GZIP_LEVEL=3`（保留环境变量可调至 6 应对极窄带宽）；按**压缩后目标体积 2–4 MB/片**切分（远低于 Nginx `client_max_body_size 200m` 和 600s 超时）。
   - **向后兼容**：通过 `protocol=v2` 协商，保留 v1 JSON 至少一个发布周期，支持云端与本地错峰升级；Push 路径同步改为直接上传 `.gz` 压缩流。
2. **传输层稳定加固（继续基于标准库 `http.client`）**
   - 鉴于 Windows 下 `httpx`/`requests`（底层 `urllib3`）连生产 HTTPS 曾触发 `WinError 10054`，**继续留在标准库 `http.client.HTTPSConnection`** 上实现连接复用（Keep-Alive）与断连自动重建，223 次 TLS 握手缩减至 **1 次**。
   - **保留现有 SHA256 校验**，补充 `Content-Length` 核对与**单片有限次指数退避幂等重试（最多 3 次）**。
   - **下载并发默认设为 2**（适配生产 2 核 + DeepTutor 同机），并保留环境变量可配置。

---

### 3.4 阶段 P2 & P3（待 P0 + P1 实测复盘后再启动）

- **P2（三段重叠流水线）**：云端每落盘 1 片即原子更新 `ready_parts`，本地 0.5s 轻量轮询发现即并发（2 路）下载，经长度 2 的有界队列送本地导入线程消费；生产保持单导出槽，避开收盘窗口（16:50–18:51）；取消任务在当前分片/批次边界检查 `cancel_requested`，批次结束后安全退出且无残留事务。
- **P3（增量差异检测 + 多云源 Profile）**：
  - **摘要协商（`POST /api/env-sync/v1/digest`）**：按 `(table, date)` 计算 **行数 + 内容哈希聚合**（如 PG 原生 `bit_xor(hashtextextended(...))`），避免仅靠 `count` / `updated_at` 漏检无 `updated_at` 表（如 `historical_quotes`）的盘后订正；带 Sync Key 鉴权并沿用出站 URL SSRF 校验。
  - **多云源 Profile**：扩展 `env_sync_client_config` 支持保存阿里云、百度云等多套 `prod_base_url + sync_key` 一键切换，每套独立测连通；所有表/列变更严格提供 `migrations/` 与 `alembic/versions/` revision。

---

## 四、 效益情景测算（目标区间，非硬验收承诺）

以 **15 天全套核心数据**（现状实测 **1,402.8 s**）与 **1 天日常增量**（现状实测 **347.8 s**）为基准，以下为不同公网带宽下的**目标情景区间**（最终以 P0/P1 落地后固定基准集实测为准）：

| 云端实际公网出带宽 | 场景 | 现状实测 | P0 落地后目标 | P0 + P1 落地后目标 | P0 + P1 + P2 目标 | 预计缩短比例 |
|---|---|---:|---:|---:|---:|---:|
| **50 Mbps**（按流量计费） | 15 天全套 | 1,402.8 s | ~75–110 s | ~20–30 s | ~12–20 s | **~98%** |
| **50 Mbps**（按流量计费） | 1 天日常 | 347.8 s | ~18–25 s | ~4–6 s | ~2–4 s | **~99%** |
| **10 Mbps**（中等固定带宽） | 15 天全套 | 1,402.8 s | ~105–140 s | ~38–50 s | ~30–40 s | **~97%** |
| **10 Mbps**（中等固定带宽） | 1 天日常 | 347.8 s | ~22–30 s | ~7–10 s | ~4–7 s | **~98%** |
| **5 Mbps**（小水管固定带宽） | 15 天全套 | 1,402.8 s | ~140–180 s | ~70–85 s | ~58–72 s | **~95%** |
| **5 Mbps**（小水管固定带宽） | 1 天日常 | 347.8 s | ~26–35 s | ~12–16 s | ~8–12 s | **~97%** |

> 说明：含大 JSON 字段表（如 `urt_signal_trace`）由 JSON 转 CSV 的体积降幅受 JSON 正文本身占比影响；P3 摘要跳过仅针对本地已基本一致的二次/多日补齐同步（可将耗时压至 1–5 s）。

---

## 五、 验收标准与回归测试方案

### 5.1 数据正确性与幂等性验收
1. **核心基准：v2 导入结果严格对齐源库原值**（不以 v1 为唯一真理，因 v1 的 `json_safe()` 会截断微秒并将 `Decimal` 转 `float`；v1 与 v2 互比时先按同一套规范化规则处理时间戳与浮点）。
2. **必测复杂样本**：必须覆盖 `historical_quotes.date`（`text`）、港股 5 位代码、字段内含英文逗号/双引号/换行符、`NULL`、空 JSON `{}`、`urt_signal_trace.score_detail`（15 KB/行 `json`）、`rpe_signal_trace.detail`（`jsonb`）、`market_daily_review.*_json`、`smc_structure_events.detail`。
3. **幂等与序列安全**：同一分片连续导入 2 次，目标表行数不变、抽查字段无漂移；`csb_signal_trace` 等含自增 `id` 的表不因源端 `id` 碰撞失败。

### 5.2 故障与稳定性验收
- **缺表/缺列隔离**：模拟目标库缺表或少列，单表失败清晰可见，且后续表不被 `InFailedSqlTransaction` 污染。
- **公网稳定性**：Windows 客户端在 `http.client` Keep-Alive + 并发 2 + 重试下，连续拉取不再复现 `SSL handshake timed out` / `WinError 10054` 导致整单失败。
- **取消安全**：任务运行中触发 `cancel_requested`，在当前批次边界结束后退出，无残留临时表或长事务锁。
- **生产内存红线**：P1 上线后在阿里云 3.5 GiB 生产机实测导出 `urt_signal_trace` 峰值 RSS，确认不威胁同机 DeepTutor 与 API 进程。

### 5.3 性能基准冻结与埋点
- **开工前冻结基线**：P0 动工前复跑临时表微基准脚本冻结基线数据。
- **任务埋点**：在 `env_sync_jobs.summary` 持久化记录 `protocol_version`、`export_ms`、`download_ms`、`import_ms`、`bytes_gz`、`rows_total`、`part_count`、`gzip_level`。
- **固定回归集**：使用 `2026-11-20`（1 天）与 `2026-11-05 ~ 2026-11-19`（15 天）两套区间直接对照历史实测值。

---

## 六、 每日 A 股 / 港股采集数据同步缺口清单（已校准生产字段口径）

对照已启用的每日采集工作流（`WF [1]` 41 节点、`WF [2]` 14 节点、`WF [11]` 1 节点）及生产表实测，分级清单如下：

### 6.1 强缺失（随 P0 之后优先补齐）

| 归属分组 | 缺失表 / 范围 | 每日采集节点 | 日期过滤列 / 同步方式 | 备注与生产对照 |
|---|---|---|---|---|
| **预计算（解除市场限制）** | `gms_signal_trace`、`sbbr_signal_trace`、`rpe_signal_trace` 解除 `market_type == "CN"` 硬编码 | `gms_signals_hk`（WF [2]）等 | 沿用原日期列（可按市场筛选） | 生产 GMS 当前仅有 CN，但本地有 HK/ETF；解除硬编码防止后续港股信号继续漏同步 |
| **策略配置（依赖修复）** | `csb_strategy_configs` | CSB 策略配置 | 全表（无日期） | `csb_signal_trace` 强依赖同名配置，必须进 `RESOURCE_STRATEGY` |
| **预计算（港股补齐）** | `rs_ratings_hk` | `rs_rating_hk`（WF [2]） | `date`（须日期） | 生产已更新至 2026-12-24，本地停在 11-04 |
| **基础信息 + 预计算（港股指数）** | `hk_index_basic_info`、`hk_index_historical_quotes` | `hk_index_historical`（WF [2]） | `basic` 全表（无日期）；日线按 `date`（须日期） | 生产日线至 2026-12-18，本地停在 10-29 |
| **板块日线与指标（A 股补齐）** | `industry_board_historical_quotes`、`concept_board_historical_quotes`、`industry_board_daily_metrics`、`concept_board_daily_metrics` | `cn_board_historical`、`cn_industry_board`（WF [1]） | 日线按 `date`；**两张 `*_daily_metrics` 按 `slope_asof_date`**（须日期） | 生产板块日线至 2026-12-25，本地停在 11-04 / 11-12 |
| **板块闸门与观察池（A 股补齐）** | `board_gate_daily`、`board_fund_flow_features`、`board_rs_ratings`、`board_valuation_daily`、`board_observe_candidate_daily` | `board_gates_daily`、`board_observe_candidates_daily`（WF [1]） | `trade_date`（须日期） | 生产 gate 至 2026-12-25；`board_valuation_daily` 虽空也一并纳入防遗漏 |
| **集合竞价（A 股补齐）** | `stock_auction_daily`、`stock_auction_benchmark` | `cn_auction_final`（WF [11]） | `trade_date`（须日期） | 生产 auction 至 2026-12-25 |
| **周线 / SMC 每日产出** | `gms_signal_trace_weekly`、`mean_frequency_resonance_indicators_weekly`、`smc_liquidity_pool_snapshots`、`smc_liquidity_sweeps`、`smc_strategy_configs`、`smc_signal_trace` | `gms_signals_weekly_cn`、`weekly_mf_cn`、`smc_liquidity_pools_cn`（WF [1]） | 配置全表；结果表按日期列（须日期） | SMC 继续保持默认不同步重字段 `detail` |

### 6.2 按需可选（不进默认勾选）
- **A 股 / 港股多周期 K 线**：`weekly/monthly/quarterly/semiannual/annual_quotes` 与 `hk_*` 对应 5 表（合计 ~100 MB），独立可选分组（须日期）。
- **技术指标大表（> 6 GB）**：`macd/ma/mavol/mean_frequency_resonance/kdj/rsi/boll_indicators`。**默认策略：本地拉完日线后按日期增量重算（0 公网流量）**；公网仅提供按近 N 日可选同步，默认不勾选。
- **其余小体量策略/复盘表**：`dblb/zhab/lds/bvf/kgt` 策略配置与信号、`market_period_review`（均 < 2 MB），确认前端仍在用后按需纳入。

### 6.3 明确排除（不同步）
- 盘中瞬时/实时快照表：`stock_realtime_quote(_hk)`、`index_realtime_quotes`、`hk_index_realtime_quotes`、`industry_board_realtime_quotes`。
- 环境隔离的运行态/日志/任务表：`*_logs`、`collection_workflow_*_runs`、`*_recompute_tasks`、`*_backtest_tasks`、`env_sync_*`、`system_monitor_metrics`、`admins`、`alembic_version`。
