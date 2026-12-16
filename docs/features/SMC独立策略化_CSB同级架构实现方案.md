# SMC 独立策略化（CSB / URT / SBBR 同级架构）实现方案

> **目标**：将 SMC 事件交易逻辑从当前的“辅助观测与策略对齐器”升级为与 **CSB / URT / SBBR** 完全平级的一等公民交易策略（策略代号：**`SMC`**，中文名：**SMC 聪明钱结构策略**），具备独立的参数版本管理、选股与信号追踪、防守出场体系、多模式历史回测、定时预计算、管理端运维工作台以及**前台网站选股页面（`frontend/screening.html`）完整选股与历史追溯入口**。  
> **实盘依据**：结合近 180 天全市场 A 股实盘对照统计（`exported_docs/smc_trade_grade/aliyun_180d_20261214_post_backfill/report.md`），规避“CHOCH 当日直接追高”的短线负期望，聚焦**回踩 OB 确认（20D 胜率 88.89%）**与**扫单后二次诱盘反转（10D 胜率 62.96%~67.65%）**两大核心高胜率买点。

---

## 一、定位与分层解耦原则

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                    上层独立交易策略层（本次新增）                           │
│  backend_core/strategies/smc/  <-- 与 csb / urt / sbbr 完全平级          │
│  · 参数版本 · 选股评分(0-100) · Setup/Buy/Exit · Trace落库 · 多模式回测   │
└───────────────────────────────────┬─────────────────────────────────────┘
                                    │ 复用底层原子能力（只读调用）
┌───────────────────────────────────▼─────────────────────────────────────┐
│                 底层价格行为与结构分析层（保持稳定，不破坏）                 │
│  backend_core/analysis/smc_engine.py       (BOS/CHOCH/OB/FVG)           │
│  backend_core/analysis/smc_price_action.py (Sweep/事件链/trade_plan/IDM) │
│  smc_structure_events / smc_liquidity_sweeps (事件扫描、扫荡池、策略对齐)  │
└─────────────────────────────────────────────────────────────────────────┘
```

- **绝不破坏现有生态**：现有的 `smc_structure_events`、`smc_liquidity_sweeps`、`SmcEventsView.vue`、`SmcLiquidityView.vue` 以及 `smc_strategy_align.py`（对 URT/CSB/SBBR/GMS 的对齐）保持不变。
- **路由命名隔离**：策略端管理路由使用 `/api/admin/smc-strategy/*`，前台路由使用 `/api/stock/smc-strategy/*`，与现有 `/api/admin/smc-events`、`/api/admin/smc-liquidity` 零冲突。

---

## 二、核心策略逻辑设计（Setup → Entry → Score → Exit）

### 2.1 信号类型体系（对标 CSB 的 SETUP / PROBE / BREAKOUT / LPS）

| 层级 | 信号常量 | 触发条件（以 A 股做多为主） | 业务含义 |
| :--- | :--- | :--- | :--- |
| **观察层** | `SMC_SETUP` | 近期出现看涨 `CHOCH`（或开启延续开关时的 `BOS`）+ 同向活跃 `OB / FVG` + `retest in ("waiting", "waiting_left")` + `trade_plan.valid == True` | **结构已转多，等待回踩 OB/FVG**，进入观察池，**不追高发买点** |
| **买入层（主）** | `SMC_RETEST_CONFIRM` | 满足看涨 `CHOCH` + 活跃 `OB / OB∩FVG / FVG` + 离开后回踩守住（`retest == "held"`）+ **日线确认形态成立**（Pin Bar / 看涨吞没 / 缩量止跌阳线）+ `rr_tp2 >= min_rr` | **最高胜率主买点**（标准 SMC 反转回踩确认） |
| **买入层（次）** | `SMC_IDM_REVERSAL` | 近期看涨 `Sweep` + **`post_sweep_idm`（扫单后小反弹二次诱盘）** + 实体 `CHOCH` 突破 + 活跃 `OB` 距收盘 `<= max_chase_pct`（默认 8%）+ `rr_tp2 >= min_rr` | **二次诱盘强反转买点**（实盘 10D 胜率 62.96%~67.65%） |
| **买入层（延）** | `SMC_BOS_PULLBACK` | 上升趋势看涨 `BOS` + 回踩活跃 `OB` 守住（`retest == "held"`）+ 确认形态（默认可配置开关，类似 `CSB_LPS`） | **趋势延续回踩买点**（主升浪二波承接） |
| **出场/防守层** | `SMC_STOP` | 持仓日收盘 `<= trade_plan.stop_loss`（OB 防守沿/扫单针尖缓冲位） | 结构止损出场 |
| **出场/防守层** | `SMC_CHOCH_EXIT` | 持仓期间触发看跌 `CHOCH`（`choch_bearish`） | 结构转空离场 |
| **出场/防守层** | `SMC_TP_LIQ` / `SMC_TRAIL` | 触及 `TP1` 后止损上移至保本位；触及 `TP2`（上方未扫 `buy_side` 流动性）或跌破跟踪 MA（MA10/MA20） | 流动性止盈 / 移动止盈 |

> **关键设计说明**：
> - 为解决实盘统计中“CHOCH 当日直接买入 5D 胜率偏低”的问题，普通 `CHOCH + OB` 在未回踩前仅标为 `SMC_SETUP`（观察），只有走完**回踩确认（`SMC_RETEST_CONFIRM`）**或**二次诱盘反转（`SMC_IDM_REVERSAL`）**才发出正式买点信号（`entry_signal = True`）。
> - 周线背景过滤器（可配）：周线处于 `choch_bearish` / `bos_bearish` 时，默认扣分或限制仅允许精选高分信号，降低逆大周期接飞刀风险。

### 2.2 0~100 分多维度评分模型（对齐 CSB/URT 地板分 50 / 精选分 80）

| 评分维度 | 满分 | 细分加减分规则 |
| :--- | :---: | :--- |
| **1. 结构与流动性共振** | **30** | 前置同向 Sweep（S 级共振）`+12`；命中 `post_sweep_idm` `+10`；周线非看跌背景 `+8`（周线看涨结构满分，看跌扣 8 分） |
| **2. 位移与价区质量** | **25** | 回踩区为 `ob_fvg_overlap` `+15` / 活跃 `OB` `+12` / 未补 `FVG` `+8`；伴随达标 FVG 或强位移大阳线 `+10` |
| **3. 回踩与日线确认** | **25** | `retest == "held"` `+10`；命中 Pin Bar / 看涨吞没 / 缩量止跌阳线 `+10`；回踩过程缩量（`vol <= 0.85×ma5`）`+5` |
| **4. 盈亏比与止损空间** | **20** | `rr_tp2 >= 2.5` `+12` / `>= 1.5` `+8` / `< 1.5` `+0`；止损风险 `risk_pct <= 6%` `+8` / `<= 10%` `+5` / `> 12%` `+0` |

- **入库与选股分层**（完全对标 `csb/scheduled_precompute.py`）：
  - 买入层入库地板分：`precompute_min_score = 50.0`；
  - 默认版本精选选股门槛：`min_score = 70.0`（精选模式 `premium = 80.0`）；
  - 观察层 `SMC_SETUP` 每日全市场按分取 Top 30 入库（与当日买点代码去重），供次日重点盯盘回踩。

### 2.3 回测三模式出场引擎（对齐 CSB / URT `defense_exit.py` + `backtest_runner.py`）

1. **`hit_rate`（命中率模式）**：不设止损，评估信号后 `horizon_days`（默认 10 / 20 日）内最高价触及 `target_pct`（如 5%~10%）的命中率。
2. **`risk_exit`（纪律出场模式）**：跌破 `trade_plan.stop_loss` 止损、连跌/最大回撤止损、到期平仓。
3. **`structure_exit`（SMC 结构出场模式，策略特色）**：
   - 止损：收盘跌破 `trade_plan.stop_loss`（`SMC_STOP`）或出现看跌 `CHOCH`（`SMC_CHOCH_EXIT`）；
   - 分批/移动止盈：盘中或收盘触及 `TP1` 后将防守位抬至成本价（保本止损），触及 `TP2`（上方未扫 `buy_side` 流动性）或跌破 MA10 跟踪线止盈；
   - 支持 `compare_hit_rate = True` 自动伴生一条同配置命中率对照回测任务。

---

## 三、数据库表设计（Alembic 迁移，100% 对标 CSB）

新增 Alembic 迁移文件（如 `alembic/versions/0019_smc_strategy_tables.py`），并在 `backend_api/models.py` 注册 ORM 模型：

1. **`smc_strategy_configs`**（参数版本表，对标 `csb_strategy_configs`）
   - 核心字段：`id`, `name`, `version_label`, `description`, `config_params (JSONB)`, `is_active`, `is_default`, `precompute_enabled`, `created_by`, `created_at`, `updated_at`。
2. **`smc_signal_trace`**（信号追踪表，对标 `csb_signal_trace`）
   - 唯一索引：`(code, trade_date, config_id, signal_type)`；
   - 核心字段：`id`, `code`, `name`, `market_type`, `trade_date`, `config_id`, `signal_type`, `setup_ok`, `entry_signal`, `score`, `close_price`, `trade_grade`, `sweep_resonance`, `idm_detected`, `retest_pattern`, `zone_kind`, `zone_low`, `zone_high`, `stop_loss`, `tp1`, `tp2`, `rr_tp2`, `risk_pct`, `detail (JSONB)`, `created_at`, `updated_at`。
3. **`smc_backtest_tasks`** & **`smc_backtest_trades`**（回测任务与逐笔交易明细表，对标 `csb_backtest_tasks` / `csb_backtest_trades`）
   - 支持异步 Worker 执行、进度汇报、暂停/恢复/取消、断点续跑、因子归因报告（按 `signal_type` / `trade_grade` / `idm_detected` / `retest_pattern` / `rr_grade` 拆解胜率与盈亏比）及 PDF / Excel 导出。

---

## 四、代码目录与模块清单（完全对标 `backend_core/strategies/csb/`）

### 4.1 后端策略核心目录：`backend_core/strategies/smc/`

| 文件 | 职责说明 |
| :--- | :--- |
| `config.py` | 信号常量（`SMC_SETUP` / `SMC_RETEST_CONFIRM` / `SMC_IDM_REVERSAL` / `SMC_BOS_PULLBACK` / 出场常量）、默认参数 Schema、`SMCConfigManager`（CRUD + 默认版本兜底） |
| `data_loader.py` | 复用 `batch_engine` 的批量行情预加载与本地点时前复权（`apply_local_qfq_point_in_time`），附带板块/ST/流动性过滤 |
| `setup_detector.py` | 调用 `analyze_market_structure` + `smc_engine` + `smc_price_action`，判定 `SMC_SETUP` 观察条件与周线背景 |
| `entry_detector.py` | 判定 3 类买点（`SMC_RETEST_CONFIRM` / `SMC_IDM_REVERSAL` / `SMC_BOS_PULLBACK`）与 0~100 分评分细项拆解 |
| `defense_exit.py` | 实现 `SMC_STOP`、`SMC_CHOCH_EXIT`、`TP1` 保本移动止损、`TP2` 流动性止盈、`MA` 跟踪止盈 |
| `strategy_engine.py` | `evaluate_one()`、`evaluate_range()`（单股按分红分段缓存点时前复权，复用我们验证过的高速架构）、全市场多线程/多进程 `screen_market()` |
| `signal_storage.py` & `trace_store.py` | `smc_signal_trace` 幂等读写、扫描占位标记、按日期/版本/信号类型查询 |
| `scheduled_precompute.py` | 日终定时预计算 + 历史区间补算（低内存分批 150~200 只/批，适配阿里云 3.5GB 内存约束） |
| `backtest_runner.py` & `backtest_storage.py` & `backtest_worker.py` | 三模式回测引擎、任务状态持久化、后台 Worker 与断点续跑 |
| `backtest_factor_report.py` & `backtest_pdf.py` | 按 SMC 特色因子（S/A/B、`post_sweep_idm`、Pin Bar/吞没/缩量、`rr_grade`）输出因子归因分析与 PDF 报告 |
| `frontend_interface.py` | 对接前台选股与单股历史信号查询（优先读 `smc_signal_trace`，缺口实时补算） |

### 4.2 API 路由、工作流与交易台集成

| 模块 | 文件路径 | 说明 |
| :--- | :--- | :--- |
| **管理端 API** | `backend_api/admin/smc_strategy_admin_routes.py` | 前缀 `/api/admin/smc-strategy`：参数版本 CRUD、信号列表/详情、手动预计算与区间补算、回测任务创建/列表/详情/导出/取消、审计日志 |
| **前台 API** | `backend_api/stock/smc_strategy_frontend_routes.py` | 前缀 `/api/stock/smc-strategy`：单股 SMC 策略历史信号、实时重算、前台选股列表 |
| **路由注册** | `backend_api/main.py` | 挂载上述两个 Router |
| **定时任务工作流** | `backend_core/workflow/`（注册 `exec_smc_strategy_precompute` 节点） | 日终行情入库后自动执行启用了 `precompute_enabled` 的 SMC 参数版本预计算 |
| **交易台联动** | `backend_api/trade_desk_service.py` | 将 `smc_signal_trace` 的正式买点（`entry_signal=True`）接入交易台候选池，与 URT/CSB/SBBR 共同参与多策略共振标记 |

### 4.3 管理端前端工作台（复用通用策略壳组件）

| 文件 | 说明 |
| :--- | :--- |
| `admin/src/services/smcStrategyApi.ts` | 对标 `csbApi.ts`，封装 `/smc-strategy/*` 接口 |
| `admin/src/views/SmcStrategyManagementView.vue` | 直接套用 `StrategyOpsShell` + `StrategySignalResultsPanel`，包含 5 个标准 Tab：**策略参数 / 信号结果 / 回测管理 / 报告与分析 / 操作记录** |
| `admin/src/components/smc_strategy/` | `StrategyConfiguration.vue`、`BacktestManagement.vue`、`ReportAnalysis.vue`、`TaskDetail.vue`、`SmcAuditLogs.vue` |
| 路由与菜单 | 在 `admin/src/router/` 与侧边栏「策略管理」分组下（与 URT / CSB / SBBR 并列）新增「SMC 聪明钱策略」入口 |

### 4.4 前台网站选股页面接入（`frontend/`，完全对标 CSB / SBBR）

| 文件 / 模块 | 改造内容说明 |
| :--- | :--- |
| `frontend/screening.html` | 在策略 Tab 栏（与 `urt` / `sbbr` / `csb` 并列）新增 `<button class="strategy-tab" data-strategy="smc" id="smcTab" data-perm="channel.screening.tab.smc">聪明钱结构</button>`，支持 URL 深链 `screening.html#smc` |
| `frontend/partials/screening/smc.html` | 新增 SMC 选股面板局部模板，提供：<br>1. **范围筛选**：全市场 / 自选股 / 行业板块 / 概念板块 / 个股 + A 股板型多选（`MAIN / CYB / SZ_SME / KCB / BJ`）<br>2. **策略筛选项**：基准日（回溯）、信号类型（`全部 / SMC_SETUP / SMC_RETEST_CONFIRM / SMC_IDM_REVERSAL / SMC_BOS_PULLBACK`）、参数版本 ID<br>3. **快捷开关**：`仅入场信号`（默认开）、`严选过滤`（得分 ≥ 70 且 `rr_tp2 ≥ 1.5`，默认开）、`优先读预计算`（全市场默认仅读 `smc_signal_trace`，避免超时）<br>4. **结果表格**：展示代码、名称、信号类型、等级（`S·共振 / A / B`）、总分、收盘价、回踩区（`OB / OB∩FVG / FVG`）、确认形态 / `post_sweep_idm` 标签、止损 SL（风险%）、目标 TP1 / TP2（R:R）、操作列（`历史` / `观察`写入统一交易观察 / `明细`） |
| `frontend/js/smc_screening.js` | 对标 `csb_screening.js`：调用 `/api/stock/smc-strategy/screen` 渲染结果表、支持单股历史追溯、接入「加入统一交易观察」（来源标注：`聪明钱结构`）与板块角色面板 |
| `frontend/js/smc_score_detail.js` | 对标 `csb_score_detail.js`：点击「明细」展开 0~100 分四维度得分拆解、前置扫单信息、`post_sweep_idm`、回踩确认形态及 `trade_plan`（SL / TP1 / TP2 / R:R） |
| `frontend/js/screening.js` | 在策略白名单、深链解析、板块选择弹窗归属（`gms \| urt \| rpe \| sbbr \| csb \| smc`）及懒加载脚本表中注册 `smc: ['js/smc_score_detail.js', 'js/smc_screening.js', 'js/board_roles_panel.js']` |
| `frontend/js/stock_multi_strategy.js` | *(联动增强)* 个股多策略综合诊断页同步展示 SMC 策略最新信号状态 |
| 权限目录同步 | 在后端权限种子/初始化配置中补齐 `channel.screening.tab.smc` 与 `channel.screening.tab.smc.btn.refresh`，确保角色权限体系一致 |

---

## 五、分阶段实施里程碑与验收标准

为控制风险、每步可验证，建议按 6 个里程碑推进：

| 里程碑 | 交付内容 | 验收标准 |
| :--- | :--- | :--- |
| **M1：数据库与核心引擎** | Alembic 建表（`smc_strategy_configs`、`smc_signal_trace`、`smc_backtest_*`）；实现 `config.py`、`data_loader.py`、`setup_detector.py`、`entry_detector.py`、`strategy_engine.py`、`defense_exit.py` | 单元测试覆盖 3 类买点、0-100 评分、4 类出场逻辑；单股 `evaluate_range` 与逐日 `evaluate_one` 结果 100% 一致 |
| **M2：预计算与信号追踪** | 实现 `signal_storage.py`、`trace_store.py`、`scheduled_precompute.py`、工作流节点注册 | 在阿里云 3.5GB 内存约束下，全市场 5,600 只单日预计算 `< 60s`、峰值内存 `< 200MB`；重跑严格幂等 |
| **M3：多模式回测引擎** | 实现 `backtest_runner.py`、`backtest_storage.py`、`backtest_worker.py`、`backtest_factor_report.py` | 跑通近 1 年全市场 `hit_rate` / `risk_exit` / `structure_exit` 三模式回测，产出按买点类型与 SMC 因子的胜率/盈亏比对比表 |
| **M4：管理端与前台 API** | 实现 `smc_strategy_admin_routes.py`、`smc_strategy_frontend_routes.py`（含 `/api/stock/smc-strategy/screen` 与单股历史接口），接入 `main.py` 与 `trade_desk_service.py` | 端到端 API 单元测试全绿；支持参数版本切换、预计算触发、前台选股与回测全生命周期管理 |
| **M5：管理端前端工作台** | 实现 `SmcStrategyManagementView.vue` 及 5 个 Tab 组件，注册侧边栏菜单（与 CSB/URT/SBBR 并列） | `npx vue-tsc --noEmit` 0 错误通过；页面完成参数配置 → 预计算 → 信号浏览 → 回测 → 报告分析闭环 |
| **M6：前台网站选股页面接入** | 新增 `frontend/partials/screening/smc.html`、`smc_screening.js`、`smc_score_detail.js`，注册 `screening.html` Tab / `screening.js` 懒加载 / 权限点，联动统一交易观察与 `stock_multi_strategy.js` | 前台选股页切换「聪明钱结构」Tab 正常加载，全市场预计算筛选、板块/自选/个股筛选、得分明细展开、历史追溯与加入交易观察全部跑通 |

---

## 六、关键风险与工程护栏

1. **阿里云内存与连接稳定性**：预计算与区间回测必须沿用我们在 `backfill_smc_sweeps_only.py` 验证过的**三项护栏**：每批 ≤ 200 只分块 + 读/写独立短连接 + 按分红锚点分段缓存点时前复权 + 每批 `gc.collect()`。
2. **避免前视偏差（Look-ahead Bias）**：
   - `evaluate_one` / `evaluate_range` 严格只取 `bar.date <= trade_date` 的切片与点时前复权因子；
   - ZigZag 摆动点严格保留 `confirm_right = 2` 确认滞后，严禁使用未来 K 线确认当日高低点。
3. **信号稀疏度与参数可调性**：
   - `SMC_RETEST_CONFIRM` 和 `SMC_IDM_REVERSAL` 属于“少而准”的高质量信号，通过 `SMC_SETUP` 观察层承接日常盯盘需求，同时把 `min_rr`、`max_chase_pct`、`require_weekly_align`、`enable_bos_pullback` 全部做成 `config_params` 可配参数，便于后续通过回测寻优找到 A 股最优参数组合。
