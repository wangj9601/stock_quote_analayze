# 环境数据同步性能优化方案审查意见

- **审查日期**：2026-12-26
- **审查对象**：`docs/ENV_SYNC_PERFORMANCE_OPTIMIZATION_PLAN.md`
- **审查范围**：方案全文；`backend_api/env_sync` 导出/分片/传输/导入实现；管理端 `admin/src/views/EnvSyncView.vue`；本地库 `env_sync_jobs` 与 `shared/env_sync` 产物；本地 PostgreSQL 17.5 表新鲜度；阿里云生产 `47.99.185.87` 当日只读探针
- **文档状态**：审查意见。方案仍为评审稿，本文不改业务代码
- **审查结论**：**有条件通过**。方向正确，瓶颈判断与多数数量级证据成立；进入编码前须先修正财务增量语义、生产机资源上限、COPY/UPSERT 约束细节，以及缺口表的日期字段口径

---

## 1. 总评

方案抓住了当前 Pull 慢的主因：异步分片把可选日期模块当成全库导出、大表逐行 ORM/SAVEPOINT 写入、JSON+gzip(level=9) 协议过重、下载与导入严格串行。本地任务耗时、分片数、gzip 体积和行数均可复核，**23.4 分钟 / 5.8 分钟** 这两个基准成立。

物理极限公式 \(T_{\text{limit}}=\max(T_{\text{export}}, T_{\text{network}}, T_{\text{import}})\) 适用于“三段可重叠”之后。当前实现是三段相加，且云端导出本身被 ORM 和按日循环拖慢，因此“95% 时间不在网络上”这一判断可以接受。

需要收紧的地方：

1. **P0 只透传日历日，不够修财务表。** `stock_fina_indicator` 现行过滤键是报告期 `end_date`（YYYYMMDD）。日常增量要按 `ann_date` / `update_time`，否则“同步 1 天”仍会接近空结果或继续误用全库。
2. **阿里云生产是小规格同机部署。** 当日实测 `ecs.e-c1m2.large`、`nproc=2`、内存 3.5 GiB、DeepTutor 仍 active、库约 9545 MB。2026-12-25 核查时 Swap 为 0。P1/P2 的并发下载、流式导出、流水线必须按这台机器设上限。
3. **COPY + UPSERT 能做，但不能按方案草稿直接套所有表。** 部分表主键是自增 `id`，业务冲突键另有唯一约束；`historical_quotes.date` 在库中是 `text`；JSON 列同时存在 `json` 与 `jsonb`。
4. **缺口清单总体属实，但本地停留日期是 2026-11 快照。** 生产侧这些表多数已更新到 2026-12。补齐同步清单仍然必要。
5. **效益表可作为目标区间，不能当验收承诺。** 方案中的微基准本次未复跑；P0 后 75 秒、P2 后 12–16 秒，取决于导出是否真正改成 COPY、以及公网实际出带宽。

建议实施顺序：**P0（含财务过滤语义）→ 强缺失表补齐 → P1 → 再评估 P2/P3**。多云 Profile 可做，但放在主路径稳定之后。

---

## 2. 审查方法与当日实证

### 2.1 本地任务与产物（可复核）

本地 PostgreSQL **17.5**。`env_sync_jobs` 中方案列出的 6 条成功 Pull，耗时与方案一致：

| 任务 | 模块 | 区间 | 方案耗时 | 本次复核耗时 | 分片 | gzip | 行数 |
|---|---|---|---:|---:|---:|---:|---:|
| `deb11c4a` | computed_results | 11-05 ~ 11-19 | 685.7 s | 685.7 s | 40 | 46.55 MB | 124,320 |
| `43762e46` | quotes + fund_flow | 11-05 ~ 11-19 | 453.6 s | 453.6 s | 74 | 17.84 MB | 290,180 |
| `53dd58e2` | adj + fina | 11-05 ~ 11-19 | 263.5 s | 263.5 s | 223 | 18.29 MB | 442,544 |
| `d699de58` | adj + fina | 仅 11-20 | 257.3 s | 257.3 s | 223 | 18.29 MB | 442,544 |
| `da49b4e4` | fund_flow + computed | 仅 11-20 | 59.4 s | 59.4 s | 6 | 2.76 MB | 24,946 |
| `b2428bef` | quotes | 仅 11-20 | 31.1 s | 31.1 s | 3 | 0.60 MB | 7,788 |

补充核对：

- `53dd58e2` 与 `d699de58` 的 gzip 体积、分片数、行数完全相同，其中 `stock_adj_factor` 88,270 行、`stock_fina_indicator` 354,274 行。这直接证明异步路径忽略了请求日期。
- 15 天合计 \(685.7+453.6+263.5=1402.8\) 秒；1 天合计 \(257.3+59.4+31.1=347.8\) 秒。方案加总正确。
- 失败任务 `b8122175` 的错误正文是 `TimeoutError: _ssl.c:1015: The handshake operation timed out`，与方案引用一致。
- 重字段：本地全表平均长度 `urt_signal_trace.score_detail` 约 14.9 KB/行、表 1176 MB；`rpe_signal_trace.detail` 约 2.2 KB/行；`sbbr_signal_trace.detail` 约 820 B/行。方案写的 15.4 KB / 2.2 KB / 610 B 与当前均值接近，数量级成立。

### 2.2 微基准

方案 1.2 的 COPY / gzip / UPSERT 毫秒数，本次审查**没有复跑**临时表微基准。代码路径与结论方向一致：行情导入仍是逐行 `SELECT + SAVEPOINT`；复权/财务/资金流的“PG Bulk”确实是 `Session.connection().execute(sql, chunk)`，注释里也写明会落到 `executemany`。

验收时应用固定基准集重测，并把结果写回 `env_sync_jobs.summary`。在复测完成前，不宜把“单环节 20×~100×”写成已验收事实。

### 2.3 阿里云生产（2026-12-26）

| 项 | 实测 |
|---|---|
| 主机 | `iZbp192ag854t5cwr3uz81Z` / `47.99.185.87` |
| 规格 | `ecs.e-c1m2.large` |
| CPU | `nproc=2` |
| 内存 | 3.5 GiB；available 约 1.2 GiB。Swap 在 2026-12-25 核查为 0 |
| DeepTutor | `active` |
| PostgreSQL | 18.7 |
| 业务库 | 9545 MB |
| 实例网络元数据 | `max-netbw-egress=204800`（阿里云口径为 Kbit/s，约 200 Mbps 上限） |
| 行情新鲜度 | `historical_quotes` 至 2026-12-25 |
| GMS | 生产仅有 `CN` 2,340,900 行，最新 2026-12-25 |

说明：

- 元数据带宽是实例上限，本次**没有做公网打流**。控制台购买的公网出带宽仍建议在实施 P1 前看一眼。
- 百度云生产带宽本次未登录核查。
- 本地库是开发快照：行情停在 2026-11-20。方案第六章用“停在 11-04”证明漏同步，对**当时那次 Pull**成立；对今天要从生产补数，应以生产最大日期为准。

---

## 3. 对“7 大性能杀手”的核对

### 3.1 杀手 1：大表逐行 ORM + SAVEPOINT — 成立

`import_quotes`、`import_stock_basic` 对每行 `begin_nested()` 后 `SELECT` 再插入/更新。`computed_data._upsert_orm` 覆盖 13 张预计算表，同样逐行 SAVEPOINT。`computed_results` 15 天 12.4 万行耗时 11.4 分钟，与这条路径匹配。

P0 用统一 UPSERT 引擎替换这些表，是收益最大的一项。

### 3.2 杀手 2：所谓 PG Bulk 实为 executemany — 成立

`market_data.py` 复权/财务/资金流，以及 `computed_data._import_raw_upsert`，都把 chunk 列表交给 `connection().execute(text(...), chunk)`。这比逐行 ORM 好，但仍不是 `COPY`。方案给出的 1485.7 ms vs 195.5 ms 本次未复测，方向可信。

### 3.3 杀手 3：异步分片丢弃可选日期 — 成立，且与页面文案冲突

`needs_date_range()` 只认 `DATE_RANGE_REQUIRED`。`stock_adj_factor`、`stock_fina_indicator` 属于 `DATE_RANGE_OPTIONAL`，因此进入 `undated`，`part_io.py` 固定：

```python
exported = export_modules(db, undated, start_date=None, end_date=None)
```

同步 export 路径会把日期传给 `export_adj_factors` / `export_fina_indicator`；**异步 Job 不会**。管理端提示写的是“同批时复权因子也按该区间”，`docs/prod/环境说明.md` 也写了同样口径。当前异步实现与这两处说明不一致。

1 天与 15 天都导出 442,544 行，是本案最硬的数量级浪费。

### 3.4 杀手 4：JSON 协议 + gzip(level=9) — 成立

分片文件是 `.json.gz`，`gzip.open(path, "wb")` 未传 `compresslevel`，Python 默认 9。异步 Push 先 `read_part_json` 解压，再把明文 `bundles` POST 出去，流量回放大。JSONB/JSON 大字段再套一层 JSON 字符串，CPU 和体积都吃亏。

P1 改为 CSV.gz 直通是正确方向。CSV 必须覆盖逗号、引号、换行、NULL 与 JSON 文本，方案 5.1 已把这些列入比对样本，应保留为硬验收。

### 3.5 杀手 5：无连接复用 + 三段串行 — 成立

`remote_http._request` 每次新建 `HTTPSConnection`，`finally` 里 `close()`。Pull 流程是：等生产导出完成（2 秒轮询）→ 逐片下载 → 逐片 `read_part_json` + `import_modules`。下载阶段已经做了 SHA256 校验，方案 P1 写“增加 SHA256”应改成“保留现有 SHA256，并补 Content-Length / 重试”。

`remote_http.py` 选用 `http.client`，是因为本机 `httpx`/`requests` 连生产 HTTPS 曾出现 `WinError 10054`。P1 若改 `urllib3.PoolManager`，必须在同一 Windows 环境回归；更稳妥的是继续用 `http.client` 做连接复用。

Keep-Alive 把 223 次握手降下来，对稳定性的价值高于对 5.8 分钟总时长的价值。真正耗时仍在导出和导入。

### 3.6 杀手 6：按自然日导出 + 重复元数据探测 — 成立

dated 模块按 `_iter_days` 含周末循环；`table_exists()` 每次 `inspect(bind).has_table()`。`export_computed_results` 每次调用都会查 6 张策略配置名映射。15 天任务因此放大查询次数。改为“一次查出区间内有数据的交易日”或“整段日期一次导出再按体积分片”，合理。

### 3.7 杀手 7：无差异检测 — 成立，但 P3 摘要键不够

重复 Pull 会全量重传。`(row_count, max_updated_at)` 只能做粗筛：

- `historical_quotes` 有 `collected_date`，没有统一的 `updated_at`
- `stock_fina_indicator` 只有 `update_time`
- 行数不变但字段被订正时，单靠 count 发现不了

P3 若做，摘要至少要能表达“内容变了”。更稳妥的是按 `(table, date)` 做行数 + 校验和，或哈希聚合。

---

## 4. 分阶段方案审查

### 4.1 P0：必须做，且要把财务过滤一次修对

同意作为第一阶段。工作量“1–2 天”偏紧，因为要覆盖行情、资金流、复权、财务和 17 张 computed 表，并保住 SQLite 单测回退。

必须写进 P0 的约束：

1. **复权因子**：请求带日期则按 `trade_date` 过滤；日期留空才全库。与现有同步路径对齐。
2. **财务指标**：日常增量按 `ann_date` 或 `update_time` 过滤近 N 天新披露/新更新；全库模式单独保留。禁止把交易日历日直接套到报告期 `end_date`。
3. **冲突键**：`ON CONFLICT` 必须对准真实唯一约束。例如 `historical_quotes (code, date)`、`gms_signal_trace (code, date, market_type, config_id)`、`csb_signal_trace (code, trade_date, config_id, signal_type)`。
4. **自增 id**：`csb_signal_trace`、`rpe_signal_trace`、`sbbr_signal_trace`、`stock_recommend_brief`、`stock_structure_idea` 等表带本地序列 `id`。导入应排除源端 `id`，按业务键 UPSERT，避免跨环境主键碰撞。
5. **config_name 映射**：信号表继续先在内存把 `config_name` 换成目标库 `config_id`，再 COPY。CSB 配置目前不在 `RESOURCE_STRATEGY`，P0 补表清单时应一并补上。
6. **日期类型**：`historical_quotes.date` 本地已是 `text`。COPY 的 `SELECT` 必须按真实列类型写，不能假设全是 `date`。
7. **临时表事务**：`CREATE TEMP TABLE ... ON COMMIT DROP` 必须与 `COPY`、UPSERT 处于同一事务。现有代码不少路径按 chunk `commit()`，直接搬会把临时表提交掉。
8. **统计口径**：`RETURNING (xmax = 0)` 可区分插入/更新，但是启发式。验收时用“二次导入行数不变 + 抽查字段”兜底。
9. **失败隔离**：单批失败后回滚该批并降级定位，同时继续保持现有“先 rollback 再写 job 失败状态”的做法，避免 `InFailedSqlTransaction`。
10. **SQLite**：`test/test_env_sync.py` 与 `test/test_env_sync_async_jobs.py` 使用内存 SQLite。PG COPY 路径必须自动回退，否则单测全红。

`LIKE INCLUDING DEFAULTS` 不会带上唯一约束。staging 表可以不建索引，但 UPSERT 目标表必须已有对应唯一约束。

### 4.2 P1：建议做，参数按生产小规格收敛

CSV.gz 直通能同时降低云端内存和公网字节数，对 3.5 GiB 生产机尤其重要。当前 ORM `.all()` 导出 `urt_signal_trace.score_detail` 这类大 JSON，本身就是稳定性风险。

建议：

- 默认 `compresslevel=3` 可以接受；`ENV_SYNC_GZIP_LEVEL` 保留。
- 下载并发先取 **2**。生产只有 2 个线程、还要服务 API 与 DeepTutor。
- 分片改为压缩后 2–4 MB，能明显减少请求次数。单片仍须低于现有 Nginx `client_max_body_size 200m` 和 600s 读超时。
- 协议用 `protocol=v2` 协商，v1 保留一个发布周期。
- Push 直接传 `.gz`，与 Pull 共用校验。
- 连接复用优先留在 `http.client`，并加有限次幂等重试。

方案写“云端内存峰值 < 30 MB”需要在生产用真实 `urt_signal_trace` 分片验证后再写进运维手册。

### 4.3 P2：可以做，但不是当前最大收益项

边导边下边写能把总耗时推向 `max(...)`。在 P0/P1 把软件损耗降下来之前，P2 的绝对收益有限。

上线约束：

- 云端 `ready_parts` 增量可见，本地有界队列长度 2。
- 生产导出保持单 Job 槽，避免与收盘工作流抢 CPU/内存。昨日收盘流程大约 16:50–18:51，这段时间不适合再叠加导出高峰。
- 轮询从 2s 降到 0.5s 可以，但状态接口要轻。
- 取消仍走 `cancel_requested`；COPY 批次边界检查取消。方案“2 秒内退出”对大分片导入偏乐观，验收改成“当前批次结束后退出、无残留事务”。

### 4.4 P3：后置

增量摘要对“每天拉最近 7 天防漏”很有用。多云 Profile 也符合现状：仓库同时存在 `deploy_aliyun.ps1` 与 `deploy_baidu.ps1`，但 `env_sync_client_config` 仍是单行 `id=1`。

P3 若改表，必须同时提供 `migrations/` 与 `alembic/versions/` revision。摘要接口要带 Sync Key 鉴权，并继续走现有出站 URL 校验，避免把 digest 做成新的 SSRF 面。

---

## 5. 效益测算审查

方案把 15 天有效载荷估成修复日期 Bug 后的 32–42 MB gzip。当前 15 天三笔任务合计约 82.7 MB，其中 adj+fina 占 18.29 MB 且几乎是全库。只修日期 Bug，1 天场景就会少掉大约 4.3 分钟，这部分测算可信。

需要保留的限定：

| 方案数字 | 审查意见 |
|---|---|
| P0 后 15 天约 75 s（50 Mbps） | 可作为努力目标。若导出仍走 ORM `.all()`，75 s 很难稳定达到 |
| P1 后再降 35%–50% 字节 | JSON→CSV 的方向成立；含大 JSON 字段的表，降幅取决于 JSON 文本本身，不一定到 50% |
| P2 后 12–16 s | 仅在导出、下载、导入都接近方案微基准，且公网接近 50 Mbps 时才有机会 |
| 5 Mbps 档 58–68 s | 公式自洽。阿里云实例网络上限高于 5 Mbps，这一档更像下限情景 |
| P3 后 1–5 s | 仅适用于“本地已基本一致”的二次同步 |

本次未测得阿里云控制台购买带宽。P1 默认按“至少数十 Mbps、并发 2、gzip=3”即可；若实测公网只有小水管，再把压缩级别调到 6。

---

## 6. 验收方案审查

5.1 的零妥协方向正确，建议改两处口径：

1. **不要把“v1 与 v2 导入结果 100% 相同”当成唯一真理。** 当前 v1 的 `json_safe()` 会把 `datetime` 截到秒、把 `Decimal` 转成 `float`、把 NaN/Inf 变成 `None`。v2 若忠实 COPY，可能比 v1 更接近数据库原值。正确基准是：**v2 导入结果对齐源库**；v1/v2 互相比对时，先按同一套规范化规则处理时间戳和浮点。
2. **样本必须包含** `historical_quotes.date` 文本、港股代码、JSON 内逗号/换行、空 JSON、以及 `urt_signal_trace.score_detail`。

5.2 的分阶段埋点应当做。建议最少记录：`protocol_version`、`export_ms`、`download_ms`、`import_ms`、`bytes_gz`、`rows_total`、`part_count`、`gzip_level`。回归集继续用 `2026-11-20` 与 `2026-11-05 ~ 2026-11-19`，便于和本次复核的历史任务对比。

另补三条故障验收：

- 目标库缺列/缺表时，单表失败可见，后续表不被失败事务污染
- Windows 客户端 Keep-Alive 下不再稳定复现 handshake timeout
- 二次导入幂等，且 `csb_signal_trace` 不因源端 `id` 插入冲突

---

## 7. 缺口清单审查

本地 WF 节点数与方案一致：WF1 启用 41 节点，WF2 启用 14 节点，WF11 启用 1 节点。

### 7.1 同意列为 P0 强缺失

| 项 | 本地复核（2026-12-26） | 生产对照 | 意见 |
|---|---|---|---|
| `gms_signal_trace` 仅导出 CN | 本地 CN 1,631,142 / HK 329,400 / ETF 3,431；HK 停在 11-04 | 生产当前只有 CN | 去掉 `market_type == "CN"` 硬编码是正确修复。当前从阿里云 Pull 暂时补不到港股 GMS，因为生产这张表还没有 HK/ETF 行 |
| `csb_strategy_configs` 未进策略组 | 表存在，1 条配置；`csb_signal_trace` 已在同步 | — | 必须补进 `RESOURCE_STRATEGY`。`docs/prod/环境说明.md` 已提示 CSB 需目标端先有同名配置 |
| `rs_ratings_hk` | 198,774 行，停在 2026-11-04 | 生产至 2026-12-24 | 应加入须日期分组 |
| 港股指数基本信息/日线 | basic 38 行；日线 4,522 行，停在 2026-10-29 | 生产日线至 2026-12-18 | basic 进基础信息；日线进须日期分组 |
| 板块日线与指标 | 行业日线停在 11-12，概念日线停在 11-04；两张 metrics 的 `slope_asof_date` 最大 11-04 | 生产板块日线至 2026-12-25 | 应补。metrics 的日期列是 `slope_asof_date`，过滤条件按该列写 |
| 板块闸门与观察池 | `board_gate_daily` 等停在 11-04；`board_valuation_daily` 本地 0 行 | 生产 gate 至 2026-12-25 | 应补。空表也要进清单，避免以后继续漏 |
| 集合竞价 | `stock_auction_daily` 停在 11-15；benchmark 停在 10-12 | 生产 auction 至 2026-12-25 | 应补 |
| 周线 / SMC | 本地 `gms_signal_trace_weekly`、周频 MF、SMC 流动性池/扫荡均为 0 行；`smc_signal_trace` 仅 14 行 | 本次未逐表核生产行数 | 配置进策略组、结果进预计算组。SMC 继续默认不同步重字段 `detail` |

`sbbr_signal_trace`、`rpe_signal_trace` 导出同样写了 `market_type == "CN"`。本地这两张表目前也只有 CN，但仍建议与 GMS 一起改成可按市场过滤，避免以后再漏。

### 7.2 同意列为 P1 可选

- 多周期 K 线：本地 `weekly_quotes` 停在 2026-11-06，适合独立可选分组。
- 技术指标：本地 `macd/ma/mavol/mf/kdj/rsi/boll` 合计超过 6 GB，最新日期 2026-11-04。默认不走公网全量同步。
- `dblb` / `zhab` / `lds` / `bvf` / `kgt` / `market_period_review`：若页面仍在用，再补进对应分组。

### 7.3 同意排除

实时快照、日志、工作流运行记录、回测/重算任务、`env_sync_*`、`admins`、`alembic_version` 继续排除。本地若盘后页面临时依赖实时表，再单独立项。

---

## 8. 对方案四个决策点的建议

### 8.1 云端公网出带宽

- **阿里云**：实例类型 `ecs.e-c1m2.large`，元数据出网上限约 200 Mbps。公网实际峰值以控制台为准，本次未打流。
- **百度云**：本次未测。
- **实施建议**：P1 默认按“非小水管”处理，`gzip=3`、下载并发 `2`；保留 `ENV_SYNC_GZIP_LEVEL` 和并发开关。5/10/50 Mbps 三档表继续留作情景测算。

### 8.2 多云源 Profile

建议做，但排在 P0/P1 和强缺失表之后。页面现在只能保存一套 `prod_base_url + sync_key`，在阿里云与百度云之间切换确实要反复覆盖。实现时：

- 新表或新列必须走 Alembic
- Key 继续只存本地客户端配置，不回传到浏览器以外的新通道
- 每个 Profile 可单独测连通

### 8.3 技术指标大表

建议默认策略为：**先同步日线，再在本地按日期增量重算**。公网只提供“近 N 日可选同步”，默认不勾选。6 GB 级指标表不适合作为日常 Pull 的默认路径。

### 8.4 实施节奏

建议 **先上 P0 + P1 + 强缺失表补齐**，拿到日期 Bug 修复、导入提速和清单完整。P2/P3 等固定基准集复测后再开。理由：

- 当前 1 天 5.8 分钟里，仅 adj+fina 全库导出就占 4.3 分钟
- 生产内存紧，流水线和多连接要先看到 P1 的峰值 RSS
- 多云 Profile 与摘要协商不阻塞主路径提速

---

## 9. 编码前必须纳入方案正文的修订

1. P0 财务过滤改为 `ann_date` / `update_time`，并保留全库模式。
2. 明确异步路径与同步路径使用同一套日期语义，改完后页面提示与 `docs/prod/环境说明.md` 一并对齐。
3. UPSERT 引擎写清：冲突键、排除自增 `id`、JSON/JSONB、`text` 日期、同一事务内 TEMP + COPY + UPSERT。
4. P1 连接复用优先兼容现有 `http.client`；SHA256 写明“已有，补重试与长度校验”。
5. 生产并发默认下载 2、导出单槽；收盘窗口避免重同步。
6. 验收基准改为“对齐源库”，v1/v2 比对先规范化。
7. 缺口表补日期字段：metrics 用 `slope_asof_date`；港股指数 basic 不走日期。
8. 新增 digest / Profile 表时，同步提交 Alembic revision。
9. 微基准在 P0 开工前用同一临时表脚本复跑一遍，作为改造前冻结值。

---

## 10. 结论

方案可以进入修订后的实施准备。它准确指出了异步全库导出、逐行写入和协议浪费这三件主因，缺口清单也与本地停更表相符。

通过条件是：先改财务增量语义，再按阿里云 3.5 GiB 同机规格限制并发，并把 COPY/UPSERT 的键、类型、事务和 SQLite 回退写进实施方案。完成这些修订后，P0 + P1 + 强缺失表补齐值得优先落地。
