# 后端定时任务与节点管理模块设计文档

- **日期**：2026-12-28
- **状态**：待审阅
- **关联模块**：`backend_core`、`backend_api`、`admin`

---

## 1. 背景与目标

### 1.1 现状问题
当前项目中的后端定时与周期性后台任务分散在 4 个独立进程/入口中，缺乏统一的可观测与控制面：

1. **`stock-quote-core`**（`backend_core/data_collectors/main.py`，APScheduler `BlockingScheduler`）
   - 承载管理端已纳管的「采集流程（`collection_workflows`）」动态 cron 任务；
   - 同时保留了受 `ENABLE_LEGACY_COLLECTION_CRON` 控制的约 37 个独立 cron 任务（行情/基础数据采集 15 项、A 股/港股多周期 K 线聚合 10 项、策略信号预计算与观察扫描 12 项），全靠 `.env` 变量和硬编码管理。
2. **`stock-quote-notify`**（`start_scheduler.py` → `backend_core/scheduler/push_scheduler.py`，APScheduler `BackgroundScheduler`）
   - 负责按 `user_push_configs` 动态注册 `push_job_HHMM` 定时邮件/微信推送及每 5 分钟配置刷新。
3. **`stock-quote-api`**（`backend_api/main.py` `startup_event`）
   - 进程内常驻后台线程：`system_monitor`（默认每 1800s 采样系统指标）与 PVFRS 后台监控线程。
4. **独立/遗留脚本**（未纳入默认 NSSM 服务，使用 `schedule` 库）
   - `backend_core/schedulers/news_scheduler.py`（市场新闻采集 30min、热门资讯更新 1h、旧新闻清理 02:00）；
   - `backend_core/scheduler/daily_report_scheduler.py`（早期 CSV 微信报告，保留兼容不主推）。

### 1.2 设计目标
在管理端新增一个独立于「采集流程（`collection_workflows`）」的 **定时任务与节点管理模块（`job_manager` / 管理端「定时任务」）**，实现：
- **边界清晰**：采集流程专注多节点串行编排流水线；本模块专注后端各进程独立运行的定时任务、推送调度与常驻监控节点的统一纳管。
- **零新增运维服务**：复用现有 `stock-quote-core`、`stock-quote-notify`、`stock-quote-api` 三个 NSSM 服务进程，通过 PostgreSQL 控制面 + 进程内热同步实现统一管控，不引入 Redis/Celery 等额外中间件。
- **完整治理能力**：支持节点心跳监控、在线启停与修改触发规则并热同步、手动立即触发、基于子进程隔离的**真正强制终止**、超时自动终止、与采集流程的交叉引用提示与运行期互斥防重、企微/邮件失败告警，以及基于“内置处理器目录 + 白名单 Python 脚本/模块”的动态新建与删除任务。

---

## 2. 总体架构与进程职责

### 2.1 模块目录结构
- **ORM 模型**：`backend_core/models/scheduled_job.py`（继承 `backend_core.database.db.Base`）
- **核心引擎包**：`backend_core/job_manager/`
  - `registry.py`：内置任务处理器目录（`BUILTIN_HANDLERS`）与白名单脚本/模块校验器
  - `seed.py`：首次启动按现网 `.env` 幂等初始化内置任务入库
  - `executor.py`：任务执行调度（互斥检查、休市判定、子进程拉起与监控、线程模式、强杀、超时控制）
  - `runner.py`：独立子进程入口（`python -m backend_core.job_manager.runner --run-id <run_id>`）
  - `sync.py`：APScheduler 差异热同步 + DB 手动触发/强制终止指令轮询 + 启动残留收口
  - `heartbeat.py`：进程级节点心跳上报
  - `alert.py`：失败/超时企微与邮件告警（复用 `WeChatService` 与 `EmailService`）
- **管理端 API**：`backend_api/admin/scheduled_jobs_routes.py`（前缀 `/api/admin/scheduled-jobs`，鉴权 `Depends(get_current_admin)`）
- **管理端页面**：`admin/src/views/ScheduledJobsView.vue`，挂载在「审计」分组下，路由 `/scheduled-jobs`

### 2.2 三个现有进程的职责分工

| 进程 / NSSM 服务 | 节点标识 (`node_code`) | 接入职责 |
|---|---|---|
| `stock-quote-core` | `core-scheduler` | 每 30s 上报节点心跳；接管所有 `owner_node='core-scheduler'` 的独立业务定时任务（原 ~37 个独立任务 + 资讯采集 3 项 + 管理员新建的内置处理器/白名单脚本任务）；每 15s 热同步 DB 配置变更；每 3~5s 轮询手动触发指令与运行中子进程的强杀/超时状态。 |
| `stock-quote-notify` | `notify-scheduler` | 每 30s 上报节点心跳；在 `PushScheduler` 每次刷新 `user_push_configs` 时同步动态推送时间点与下次运行时间到 `scheduled_jobs`（`job_mode='external_sync'`）；支持管理端展示状态、总开关暂停/恢复推送调度，以及手动触发一次推送。 |
| `stock-quote-api` | `api-daemon` | 每 30s 上报节点心跳；将 `system_monitor`、PVFRS 后台监控线程登记为 `job_mode='daemon'` 状态节点，在采样循环中轻量更新 `last_run_at` / `last_status` / `summary`；同时承载管理端 `/api/admin/scheduled-jobs/*` 控制面 API。 |

---

## 3. 数据模型设计

数据库使用现有 PostgreSQL（SQLAlchemy ORM + `JSONB`），新增 3 张独立表，不改动现有表结构。

### 3.1 `scheduler_nodes`（调度节点心跳表）
| 字段 | 类型 | 说明 |
|---|---|---|
| `node_code` | `String(64)` PK | 节点标识：`core-scheduler` / `notify-scheduler` / `api-daemon` |
| `display_name` | `String(120)` | 节点展示名称 |
| `host` | `String(120)` | 主机名 |
| `pid` | `Integer` | 当前进程 PID |
| `status` | `String(20)` | 节点上报状态：`online` / `degraded` / `offline` |
| `started_at` | `DateTime` | 进程启动时间 |
| `last_heartbeat_at` | `DateTime` | 最近心跳时间（接口读取时若距今 > 90s 则动态判为 `offline`） |
| `meta` | `JSONB` | 扩展信息（活跃任务数、已注册定时数、版本信息等） |

### 3.2 `scheduled_jobs`（定时任务定义表）
| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `Integer` PK | 自增主键 |
| `job_key` | `String(80)` Unique | 唯一业务键（如 `akshare_realtime`、`news_market_collect`、自定义任务键） |
| `name` | `String(120)` | 任务名称 |
| `category` | `String(32)` | 分类：`market` / `kline` / `strategy` / `news` / `notify` / `maintain` / `script` / `daemon` |
| `description` | `Text` | 任务说明 |
| `owner_node` | `String(64)` | 归属节点（`core-scheduler` / `notify-scheduler` / `api-daemon`） |
| `job_mode` | `String(20)` | `scheduled`（标准定时）/ `external_sync`（外部配置驱动如推送）/ `daemon`（常驻监控线程） |
| `handler_type` | `String(20)` | `builtin`（内置处理器）/ `script`（白名单脚本或模块）/ `readonly` |
| `handler_target` | `String(255)` | 内置处理器 key，或白名单内相对 `.py` 路径 / 模块名 |
| `params` | `JSONB` | 执行参数（内置处理器参数字典，或脚本 `{"args": ["--flag", "val"]}`） |
| `execution_mode` | `String(20)` | `subprocess`（默认，可强杀隔离）/ `thread`（轻量任务进程内执行） |
| `enabled` | `Boolean` | 是否启用 |
| `is_builtin` | `Boolean` | 是否内置任务（内置任务不可删除，可禁用） |
| `trigger_type` | `String(20)` | `cron` / `interval` / `manual` |
| `cron_expr` | `JSONB` | APScheduler cron 字段字典（如 `{"day_of_week": "mon-fri", "hour": "16", "minute": 30}` 或 `day`/`month`） |
| `interval_seconds` | `Integer` | 间隔秒数（`trigger_type='interval'` 时生效，最小值 30） |
| `skip_on_holiday` | `String(10)` | 休市跳过策略：`NONE` / `CN` / `HK` / `BOTH` |
| `timeout_seconds` | `Integer` | 单次执行超时秒数（默认 3600，0 表示不限，超时自动强杀） |
| `max_instances` | `Integer` | 最大并发实例数（默认 1，防重入） |
| `mutex_key` | `String(64)` | 可选互斥键（如 `collection_global` 或自定义键，与采集流程/同类任务互斥） |
| `alert_enabled` | `Boolean` | 失败/超时是否触发告警（默认 `False`） |
| `alert_channels` | `JSONB` | 告警通道数组，如 `["wechat", "email"]` |
| `alert_config` | `JSONB` | 告警接收人覆盖配置（如 `{"wechat_users": [...], "emails": [...]}`，留空走全局默认） |
| `workflow_node_key` | `String(64)` | 可选，映射到 `collection_workflow_nodes.node_key` 用于反查采集流程引用 |
| `next_run_at` | `DateTime` | 下次计划触发时间（由调度节点热同步时回写） |
| `last_run_at` | `DateTime` | 最近一次开始执行时间 |
| `last_status` | `String(20)` | 最近一次运行结果 |
| `last_duration_ms` | `Integer` | 最近一次耗时（毫秒） |
| `created_at` / `updated_at` | `DateTime` | 创建/更新时间 |

### 3.3 `scheduled_job_runs`（执行记录与指令表）
| 字段 | 类型 | 说明 |
|---|---|---|
| `run_id` | `String(64)` PK | UUID 运行 ID |
| `job_id` | `Integer` FK | 关联 `scheduled_jobs.id`（`ON DELETE CASCADE`） |
| `job_key` / `job_name` | `String` | 冗余快照，便于历史查询 |
| `owner_node` | `String(64)` | 执行节点标识 |
| `trigger_source` | `String(20)` | `cron` / `interval` / `manual` |
| `status` | `String(20)` | `pending` / `running` / `completed` / `failed` / `cancelled` / `timeout` / `skipped` |
| `cancel_requested` | `Boolean` | 是否已请求强制终止（默认 `False`） |
| `worker_pid` | `Integer` | 实际执行子进程 PID（用于追踪与进程树强杀） |
| `params_snapshot` | `JSONB` | 本次执行参数快照 |
| `started_at` / `finished_at` | `DateTime` | 开始/结束时间 |
| `duration_ms` | `Integer` | 执行耗时（毫秒） |
| `summary` | `Text` | 成功/跳过摘要信息 |
| `error_message` | `Text` | 错误信息 |
| `log_tail` | `Text` | 标准输出/错误尾部日志（最多保留最后 32KB） |
| `alert_sent` | `Boolean` | 是否已发送失败告警（默认 `False`） |

---

## 4. 核心机制设计

### 4.1 内置处理器目录（`registry.py`）与 `.env` 初始化（`seed.py`）
- **内置目录**：统一注册原 `backend_core/data_collectors/main.py` 中的全部独立业务任务（~37 项）、资讯采集 3 项（`news_market_collect` / `news_hot_update` / `news_cleanup`），并桥接 `workflow/node_registry.py` 中可独立运行的采集/策略节点。每个处理器声明：`handler_key`、`name`、`category`、`param_schema`、`default_params`、`workflow_node_key`、`default_timeout_seconds`、`callable_ref`。
- **幂等初始化**：`seed.py` 在 `core-scheduler` / `api-daemon` 启动时执行：仅对 `scheduled_jobs` 中尚不存在的 `job_key` 插入初始记录，并根据当前 `.env`（`ENABLE_LEGACY_COLLECTION_CRON`、`ENABLE_*`、`SCHED_*`）设置初始 `enabled` 与 `cron_expr`。已存在记录绝不覆盖，保证管理员在线修改持久生效。
- **紧急回退开关**：`backend_core/data_collectors/main.py` 保留环境变量 `JOB_MANAGER_ENABLED`（默认 `true`）；若置为 `false`，回退到原有硬编码调度注册逻辑。

### 4.2 白名单 Python 脚本/模块校验（安全边界）
管理员新建或修改 `handler_type='script'` 任务时，保存与执行前均做双重校验：
1. **脚本路径模式**：`handler_target` 必须为相对路径、以 `.py` 结尾、无 `..` 路径穿越、解析真实路径后严格位于白名单根目录内（默认 `scripts/`、`manual_scripts/`，可通过 `.env` `JOB_SCRIPT_WHITELIST_DIRS` 逗号配置扩展）且文件真实存在。
2. **模块模式**：`handler_target` 形如 `module:scripts.xxx` 或 `module:backend_core.schedulers.xxx`，模块前缀必须在白名单包前缀列表内（默认 `scripts.`、`manual_scripts.`、`backend_core.schedulers.`），以 `python -m <module>` 启动。
3. **无 Shell 注入**：命令行参数仅接受字符串数组 `params.args`，强制使用 `subprocess.Popen(cmd_list, shell=False)` 启动。

### 4.3 子进程可控执行器（`executor.py` + `runner.py`）与强制终止
- **默认隔离执行（`subprocess`）**：调度节点创建子进程运行 `python -m backend_core.job_manager.runner --run-id <run_id>`，子进程从 DB 读取任务定义与 `params_snapshot` 后执行对应内置处理器或白名单脚本，并将执行结果写回 DB；主进程流式读取子进程 stdout/stderr，维护尾部 32KB 环形缓冲并在结束时（及运行期间每 5 秒）刷新到 `log_tail`。
- **强制终止流程**：
  1. 管理端调用 `POST /runs/{run_id}/cancel` → 若记录仍为 `pending`，直接原子置为 `cancelled`；若为 `running`，置 `cancel_requested=True`。
  2. 调度节点每 3 秒检查活跃子进程的 `cancel_requested` 状态与 `timeout_seconds` 超时条件。
  3. 命中终止条件时，先发送温和终止信号（`proc.terminate()`），等待最多 5 秒；未退出则执行进程树强杀（Windows 执行 `taskkill /F /T /PID <pid>`，Linux 执行 `os.killpg(os.getpgid(pid), signal.SIGKILL)`），随后将记录更新为 `cancelled` 或 `timeout`。
- **启动残留收口**：节点启动时，将 DB 中 `owner_node == 本节点` 且 `status == 'running'` 的历史残留记录收口为 `failed`（`error_message='调度节点重启，任务中断'`）。

### 4.4 与「采集流程」的防重提示与运行期互斥
- **交叉引用反查**：`GET /jobs` 关联查询 `collection_workflow_nodes` 与 `collection_workflows`，通过 `scheduled_jobs.workflow_node_key == collection_workflow_nodes.node_key` 聚合出 `referenced_by_workflows: [{id, name, enabled, trigger_type}]`。当任务自身 `enabled=True` 且存在 `enabled=True, trigger_type='cron'` 的引用流程时，返回 `has_workflow_conflict=True`。
- **运行期互斥**：
  - 若任务配置了 `mutex_key == 'collection_global'`，执行前检查 `collection_workflow_runs` 与 `scheduled_job_runs` 是否存在同互斥域的 `running` 记录；
  - 若配置了其他自定义 `mutex_key`，检查 `scheduled_job_runs` 中同 `mutex_key` 是否存在 `running` 记录；
  - 若存在冲突或命中 `skip_on_holiday`（复用 `backend_api/utils/trading_calendar_utils.py` 交易日历判定）或超过 `max_instances`，则将本次执行标记为 `skipped` 并写明跳过原因，不触发失败告警。

### 4.5 失败与超时告警（`alert.py`）
- 仅在 `status in ('failed', 'timeout')` 且 `alert_enabled=True` 且 `alert_sent=False` 时触发。
- 复用现有 `backend_core/wechat/wechat_service.py`（`WeChatService`）与 `backend_api/services/email_service.py`（`EmailService` + `EmailSenderConfig` 发件设置）。
- 接收人优先级：任务级 `alert_config` → 全局环境变量（`JOB_ALERT_WECHAT_USERS` / `JOB_ALERT_EMAILS`）。
- 告警消息包含：任务名、所属节点、触发方式、状态、耗时、错误摘要与尾部日志前 500 字符；发送完成后置 `alert_sent=True`。

---

## 5. 管理端 API 契约与热同步流

所有接口统一前缀 `/api/admin/scheduled-jobs`，均使用 `Depends(get_current_admin)` 鉴权。

### 5.1 接口清单
- `GET /summary`：返回节点在线/离线数、任务总数/启用数、运行中数、今日成功/失败/超时数、存在采集流程冲突的任务数。
- `GET /nodes`：返回 `scheduler_nodes` 列表（附动态在线判定及当前运行中任务数）。
- `GET /handlers`：返回内置处理器目录（含 `param_schema`、`default_params`、`workflow_node_key`）及白名单目录下可选的 `.py` 文件列表。
- `GET /jobs`：支持 `owner_node`、`category`、`enabled`、`conflict_only`、`keyword` 筛选；每项附带 `referenced_by_workflows`、`has_workflow_conflict`、`active_run`。
- `POST /jobs`：新建任务（强校验 `job_key` 唯一性、`handler_target` 合法性、cron/interval 合法性）。
- `PUT /jobs/{job_id}`：更新任务配置（`daemon` 类型仅允许改描述与告警，禁止修改调度器属性）。
- `PATCH /jobs/{job_id}/toggle`：切换 `enabled` 状态。
- `DELETE /jobs/{job_id}`：删除任务（仅允许 `is_builtin=False` 且无 `pending`/`running` 记录）。
- `POST /jobs/{job_id}/run`：手动立即触发（支持可选 `override_params`；若目标 `owner_node` 离线则返回 `409 Conflict` 明确提示；否则写入 `pending` 指令记录并返回 `run_id`）。
- `POST /runs/{run_id}/cancel`：请求强制终止。
- `GET /runs`：分页查询执行历史（支持按 `job_id`、`status`、`trigger_source`、`owner_node` 筛选）。
- `GET /runs/{run_id}`：查询单次执行详情与完整 `log_tail`。
- `POST /jobs/{job_id}/test-alert`：发送测试告警验证通道配置。

### 5.2 跨进程热同步与指令流
- **定时规则热同步（15s 周期）**：调度节点计算本节点 `scheduled_jobs` 的签名，仅增量更新发生变化的 APScheduler job，并回写 `next_run_at`，不影响执行中的子进程。
- **手动触发轮询（3~5s 周期）**：调度节点扫描本节点 `status='pending' AND trigger_source='manual'` 的记录，通过条件更新 `UPDATE scheduled_job_runs SET status='running' WHERE run_id=:rid AND status='pending'` 原子抢占，确保单次执行。
- **执行状态机**：
  - `pending` → `skipped`（休市 / 互斥冲突 / 防重入）
  - `pending` → `cancelled`（尚未拉起即被取消）
  - `pending` → `running` → `completed` / `failed` / `timeout` / `cancelled`

---

## 6. 管理端 UI 设计

- **菜单与路由**：挂载在「审计」分组下，路由 `/scheduled-jobs`，菜单名「定时任务」，视图文件 `admin/src/views/ScheduledJobsView.vue`。页面副标题显式区分本模块与「采集 → 采集流程」的职责。
- **顶部节点健康条 & KPI**：横向展示 3 个调度节点状态卡片（在线绿灯/离线红灯、PID、最近心跳、运行中数）与关键指标（含可点击筛选的“流程冲突”计数）。
- **3 个主 Tab**：
  1. **任务列表**：多条件筛选 + 任务表格（名称/分类、归属节点、执行方式、可读化定时规则与休市策略、采集流程引用冲突警示徽标、启用开关、下次运行时间、最近状态与耗时、立即执行/强制终止/编辑/历史/删除操作）+ 右上角「+ 新建任务」。
  2. **执行历史**：按任务/状态/来源筛选，点击展开右侧抽屉查看参数快照、错误摘要、完整尾部日志 `log_tail` 与告警状态；运行中记录可在抽屉内一键强制终止。
  3. **处理器与脚本目录**：浏览内置处理器与白名单 `.py` 脚本，点击「创建任务」直接带入新建弹窗。
- **新建/编辑弹窗**：分组表单（基础信息、执行体与动态参数/白名单脚本选择、调度规则与休市策略、运行治理与企微/邮件告警配置 + 测试告警按钮）。
- **智能轮询**：当页面存在 `pending`/`running` 记录时自动每 5 秒轮询状态与日志，全部空闲后降频为 30 秒。

---

## 7. 兼容性、风险与测试方案

### 7.1 兼容性与回滚
- 仅新增 3 张数据库表与新路由，不破坏现有「采集流程」或推送配置逻辑；
- 保留 `JOB_MANAGER_ENABLED=false` 应急回退开关；
- 原 `news_scheduler.py` 保留文件兼容，推荐通过 `core-scheduler` 统一调度资讯 3 项任务，避免重复启动独立新闻进程。

### 7.2 测试与验证范围
1. **后端单元测试**：
   - 白名单路径校验（合法相对路径、白名单模块、路径穿越 `..`、绝对路径、非 `.py` 文件、不存在文件拦截）；
   - `seed.py` 按 `.env` 幂等初始化（二次运行不覆盖在线修改）；
   - 休市跳过与 `mutex_key` 互斥冲突判定；
   - `sync.py` 差异热同步与原子抢占逻辑；
   - `executor.py` + `runner.py` 子进程执行、日志尾部截断、超时强杀与 `cancel_requested` 强杀；
   - `alert.py` 企微/邮件失败告警与去重（`alert_sent`）。
2. **API 集成测试**：
   - `/api/admin/scheduled-jobs/*` 全链路 CRUD、鉴权、自定义/内置删除边界、节点离线触发返回 `409`、与 `collection_workflows` 交叉引用冲突检测。
3. **前端验证**：
   - `admin` 执行 TypeScript 检查与 `npm run build` 无报错；
   - 验证页面核心交互流程（节点状态、任务筛选与冲突提示、启停/改定时、手动执行与日志抽屉、强制终止、新建白名单脚本任务）。
