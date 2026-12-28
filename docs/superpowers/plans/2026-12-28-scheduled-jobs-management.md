# 定时任务与节点管理 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在管理端「审计」分组新增「定时任务」模块，统一纳管 core / notify / api 三进程的独立定时任务与常驻线程，支持启停、改规则热同步、手动触发、子进程强杀、失败告警、白名单脚本动态新建。

**Architecture:** PostgreSQL 三张新表作控制面；`stock-quote-core` 内嵌 `job_manager`（APScheduler 差异热同步 + DB 指令轮询 + 子进程 runner）；notify/api 仅做心跳与状态上报；`stock-quote-api` 提供 `/api/admin/scheduled-jobs/*` 与 Vue 页面。不新增 Windows 服务、不引入中间件。

**Tech Stack:** Python 3.12, SQLAlchemy(JSONB), APScheduler, FastAPI, pytest；Vue3 + TypeScript + Element Plus（admin）。

**Spec:** `docs/superpowers/specs/2026-12-28-scheduled-jobs-management-design.md`

## Global Constraints

- 新表仅 `scheduler_nodes`、`scheduled_jobs`、`scheduled_job_runs`，不改动现有表。
- ORM 继承 `backend_core.database.db.Base`；会话用 `backend_core.database.db.SessionLocal`。
- API 前缀 `/api/admin/scheduled-jobs`，全部 `Depends(get_current_admin)`；管理端 `apiService` baseURL 已是 `/api/admin`。
- 节点码固定：`core-scheduler` / `notify-scheduler` / `api-daemon`；心跳周期 30s，超过 90s 判离线。
- 热同步 15s；手动触发/强杀轮询 3s；强杀先 `terminate`，5s 后进程树强杀（Windows `taskkill /F /T /PID`）。
- `log_tail` 最多 32KB；`interval_seconds` 最小 30；`timeout_seconds` 默认 3600（0 不限）。
- 白名单默认目录 `scripts/`、`manual_scripts/`（`.env` `JOB_SCRIPT_WHITELIST_DIRS` 扩展）；白名单模块前缀默认 `scripts.`、`manual_scripts.`、`backend_core.schedulers.`；`subprocess.Popen(shell=False)`。
- `JOB_MANAGER_ENABLED`（默认 true）=false 时 `data_collectors/main.py` 回退原硬编码注册。
- `seed` 幂等：已存在 `job_key` 绝不覆盖。
- 内置任务不可删除；`daemon` 任务仅可改描述与告警。
- 互斥/休市/超并发导致的跳过记为 `skipped`，不告警；仅 `failed`/`timeout` 且 `alert_enabled` 且未发送时告警。
- 所有对话与注释使用中文；测试放 `test/`，遵循 `pytest.ini`。

## Review Focus

- 手动触发时归属节点离线 → API 返回 409，不写入 pending（`test_run_offline_node_409`）。
- 并发两节点/两轮询同时抢占同一 pending → 只有一个拿到（`test_claim_pending_atomic`）。
- 白名单路径：`..`、绝对路径、符号链接逃逸、非 `.py`、不存在文件均拒绝（`test_whitelist_rejects`）。
- 节点重启时残留 `running` 记录收口为 failed 且不告警风暴（`test_recover_stale_running`）。
- 删除正在运行/有 pending 的自定义任务 → 拒绝（`test_delete_blocked_when_active`）。
- cron 表达式非法/interval<30 保存被拒，而非热同步时才崩（`test_invalid_schedule_rejected`）。

---

## File Structure

| 文件 | 职责 |
|---|---|
| `backend_core/models/scheduled_job.py` | 3 个 ORM 模型 |
| `migrations/create_scheduled_jobs_tables.py` | 建表脚本（幂等） |
| `backend_core/job_manager/schedule_util.py` | cron/interval 校验、可读化、休市判定 |
| `backend_core/job_manager/whitelist.py` | 白名单脚本/模块校验、构造命令行 |
| `backend_core/job_manager/registry.py` | 内置处理器目录 `BUILTIN_HANDLERS` |
| `backend_core/job_manager/seed.py` | 按 `.env` 幂等初始化 |
| `backend_core/job_manager/executor.py` | 互斥/休市判定、子进程/线程执行、强杀、超时、收口 |
| `backend_core/job_manager/runner.py` | 子进程入口 |
| `backend_core/job_manager/alert.py` | 失败告警 |
| `backend_core/job_manager/sync.py` | 热同步 + 指令轮询 + 残留收口 |
| `backend_core/job_manager/heartbeat.py` | 节点心跳与 daemon 状态上报 |
| `backend_api/admin/scheduled_jobs_routes.py` | 管理端 API |
| `admin/src/services/scheduledJobs.service.ts`、`admin/src/views/ScheduledJobsView.vue` | 前端 |

---

### Task 1: ORM 模型与建表脚本

**Files:**
- Create: `backend_core/models/scheduled_job.py`, `migrations/create_scheduled_jobs_tables.py`
- Test: `test/test_scheduled_job_models.py`

**Interfaces:**
- Produces: `SchedulerNode`、`ScheduledJob`、`ScheduledJobRun`（字段严格按 spec §3）；`create_tables(engine) -> None`；`NODE_CORE/NODE_NOTIFY/NODE_API` 常量。

- [ ] **Step 1: 写失败测试** `test_models_create_and_defaults`：SQLite 内存库不支持 JSONB，故用 `sqlalchemy.JSON().with_variant(JSONB, "postgresql")` 定义 JSON 列；断言创建一条 `ScheduledJob(job_key="x", name="x", owner_node="core-scheduler")` 后 `enabled is True`、`max_instances == 1`、`timeout_seconds == 3600`、`alert_enabled is False`；`ScheduledJobRun` 默认 `status == "pending"`、`cancel_requested is False`、`alert_sent is False`；删除 job 级联删除 run。
- [ ] **Step 2: 运行** `pytest test/test_scheduled_job_models.py -v`，预期 FAIL（模块不存在）。
- [ ] **Step 3: 实现模型**与 `create_tables`（`Base.metadata.create_all(engine, tables=[...])`，脚本 `__main__` 调用）。`job_key` unique；`scheduled_job_runs` 索引 `(owner_node, status)`、`(job_id, started_at)`。
- [ ] **Step 4: 运行测试**，预期 PASS。
- [ ] **Step 5: Commit** `feat(job-manager): add scheduled job ORM models and migration`

### Task 2: 调度规则工具 `schedule_util.py`

**Files:** Create `backend_core/job_manager/__init__.py`, `schedule_util.py`; Test `test/test_job_schedule_util.py`

**Interfaces:**
- Produces: `validate_schedule(trigger_type: str, cron_expr: dict|None, interval_seconds: int|None) -> None`（非法抛 `ValueError`）；`build_trigger(job) -> apscheduler trigger|None`（manual 返回 None）；`describe_schedule(job) -> str`；`should_skip_holiday(policy: str, d: date) -> bool`（复用 `backend_api/utils/trading_calendar_utils.py`，`NONE` 恒 False）。

- [ ] **Step 1: 写失败测试**：`test_invalid_schedule_rejected`（`hour="99"`、`interval_seconds=10`、cron 缺失均抛 ValueError）；`test_valid_cron_builds_trigger`；`test_describe_schedule` 对 `{"day_of_week":"mon-fri","hour":"16","minute":30}` 返回含 "16:30" 与 "周一至周五"；`test_skip_holiday_none_false`。
- [ ] **Step 2: 运行**确认 FAIL。
- [ ] **Step 3: 实现**；校验通过 `CronTrigger(**cron_expr, timezone="Asia/Shanghai")` 构造验证；先读 `trading_calendar_utils` 现有交易日函数后适配。
- [ ] **Step 4: 运行**确认 PASS。
- [ ] **Step 5: Commit** `feat(job-manager): schedule validation utilities`

### Task 3: 白名单校验 `whitelist.py`

**Files:** Create `backend_core/job_manager/whitelist.py`; Test `test/test_job_whitelist.py`

**Interfaces:**
- Produces: `validate_handler_target(target: str, project_root: Path|None=None) -> None`（抛 `ValueError`）；`build_script_command(target: str, args: list[str], python_exe: str, project_root: Path) -> list[str]`；`list_whitelisted_scripts(project_root) -> list[str]`。`target` 形如 `scripts/x.py` 或 `module:backend_core.schedulers.news_scheduler`。

- [ ] **Step 1: 写失败测试** `test_whitelist_rejects`（`../a.py`、`C:/x.py`、`/etc/x.py`、`scripts/x.txt`、不存在文件、`module:os`、软链接指向白名单外）；`test_whitelist_accepts`（tmp 目录建 `scripts/ok.py`，通过）；`test_build_command`（返回 list，首项 python_exe，模块用 `-m`，args 原样追加，无字符串拼接）；`test_args_must_be_str_list`。
- [ ] **Step 2: 运行**确认 FAIL。
- [ ] **Step 3: 实现**：`Path.resolve()` 后用 `is_relative_to` 白名单根；读取 `JOB_SCRIPT_WHITELIST_DIRS` 与模块前缀。
- [ ] **Step 4: 运行**确认 PASS。
- [ ] **Step 5: Commit** `feat(job-manager): script whitelist validation`

### Task 4: 内置处理器目录与 seed

**Files:** Create `backend_core/job_manager/registry.py`, `seed.py`; Test `test/test_job_seed.py`

**Interfaces:**
- Produces: `@dataclass BuiltinHandler(key, name, category, callable_ref: str, param_schema: dict, default_params: dict, workflow_node_key: str|None, default_timeout_seconds: int, default_cron: dict|None, env_enable_flag: str|None, env_cron_prefix: str|None)`；`BUILTIN_HANDLERS: dict[str, BuiltinHandler]`；`resolve_callable(key) -> Callable`（懒加载 `module:attr`）；`seed_builtin_jobs(db, env: Mapping[str,str]) -> int`（返回新插入条数）；`seed_daemon_and_notify_jobs(db) -> int`。

- [ ] **Step 1: 写失败测试**：`test_seed_idempotent`（二次调用返回 0，且管理员改过的 `cron_expr` 不被覆盖）；`test_seed_respects_env`（`ENABLE_LEGACY_COLLECTION_CRON=false` 时 legacy 任务 `enabled=False`；`SCHED_AKSHARE_REALTIME_HOUR=14` 反映在 `cron_expr`）；`test_registry_covers_main_jobs`（覆盖 `main.py` 全部 `id=` 任务键，如 `akshare_realtime`、`generate_weekly`、`gms_signals_cn`、`urt_signals_hk`、`stock_shares_update`，以及 `news_market_collect/news_hot_update/news_cleanup`）；`test_daemon_jobs_seeded`（`system_monitor`、`pvfrs_monitor` 为 `job_mode='daemon'`、`owner_node='api-daemon'`）。
- [ ] **Step 2: 运行**确认 FAIL。
- [ ] **Step 3: 实现**：逐一对照 `data_collectors/main.py` 的 `scheduler.add_job` 抽取默认 cron 与 env 变量名（`SCHED_*`/`ENABLE_*`）；callable_ref 指向 main.py 中已有函数；资讯 3 项指向 `news_scheduler` 的 `*_job`（`interval`: 1800/3600，cleanup 为 cron 02:00）。
- [ ] **Step 4: 运行**确认 PASS。
- [ ] **Step 5: Commit** `feat(job-manager): builtin handler registry and idempotent seed`

### Task 5: 执行器与 runner

**Files:** Create `backend_core/job_manager/executor.py`, `runner.py`; Test `test/test_job_executor.py`

**Interfaces:**
- Consumes: Task 1 模型、Task 2 `should_skip_holiday`、Task 3 `build_script_command`、Task 4 `resolve_callable`。
- Produces: `create_run(db, job, trigger_source: str, override_params: dict|None=None, status: str="pending") -> ScheduledJobRun`；`claim_run(db, run_id: str) -> bool`（`UPDATE ... WHERE status='pending'` 原子）；`execute_run(run_id: str, session_factory=SessionLocal) -> str`（返回终态；处理休市/互斥/max_instances→skipped、subprocess/thread、日志尾部、超时、cancel）；`kill_process_tree(pid: int, grace: float=5.0) -> None`；`recover_stale_running(db, node_code: str) -> int`。`runner.main(argv) -> int`：`--run-id`，按 `handler_type` 执行并写回 `summary/error_message`，退出码 0/1。

- [ ] **Step 1: 写失败测试**：`test_claim_pending_atomic`（两次 claim 仅一次 True）；`test_execute_subprocess_success`（`scripts/` 下 tmp 脚本打印 "hi"，终态 completed，`log_tail` 含 "hi"，`worker_pid` 非空）；`test_execute_failed_captures_error`（脚本 `sys.exit(3)` → failed，`error_message` 含 "3"）；`test_timeout_kills`（`timeout_seconds=1`，脚本 sleep 30 → timeout 且进程已不存在）；`test_cancel_requested_kills`（线程中把 `cancel_requested=True` → cancelled）；`test_skip_on_mutex`（同 `mutex_key` 已有 running → skipped）；`test_skip_on_max_instances`；`test_log_tail_truncated_32kb`；`test_recover_stale_running`；`test_delete_blocked_when_active` 留给 Task 8。
- [ ] **Step 2: 运行**确认 FAIL。
- [ ] **Step 3: 实现**：subprocess 模式 `Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=False, creationflags=CREATE_NEW_PROCESS_GROUP on win)`；读取线程维护 deque 环形缓冲；主循环每 1s 检查超时与 DB `cancel_requested`（读取间隔≤3s），每 5s 回写 `log_tail`；内置任务 subprocess 模式命令为 `python -m backend_core.job_manager.runner --run-id`，thread 模式直接 `resolve_callable(key)(**params)`；终态后回写 job 的 `last_*` 并调用 alert（Task 6 接口，用 try/except 隔离）。`collection_global` 互斥额外查询 `CollectionWorkflowRun` 的 pending/running。
- [ ] **Step 4: 运行**确认 PASS。
- [ ] **Step 5: Commit** `feat(job-manager): subprocess executor with kill, timeout and mutex`

### Task 6: 告警

**Files:** Create `backend_core/job_manager/alert.py`; Test `test/test_job_alert.py`

**Interfaces:**
- Produces: `send_failure_alert(db, run: ScheduledJobRun, job: ScheduledJob, *, wechat=None, email=None) -> bool`（可注入发送器便于测试）；`send_test_alert(job, ...) -> dict`；`resolve_recipients(job) -> dict`（任务级 `alert_config` 优先，其次 `JOB_ALERT_WECHAT_USERS`/`JOB_ALERT_EMAILS`）。

- [ ] **Step 1: 写失败测试**：`test_alert_only_failed_or_timeout`（completed/skipped/cancelled 不发）；`test_alert_dedup`（`alert_sent=True` 后不重发）；`test_alert_disabled`；`test_recipient_priority`；`test_alert_channel_failure_does_not_raise`。
- [ ] **Step 2–4:** 运行 FAIL → 实现（复用 `WeChatService`、`EmailService`/`EmailSenderConfig`，正文含任务名、节点、触发方式、耗时、错误摘要与 `log_tail` 前 500 字符）→ PASS。
- [ ] **Step 5: Commit** `feat(job-manager): failure alert via wechat and email`

### Task 7: 热同步、指令轮询与心跳

**Files:** Create `backend_core/job_manager/sync.py`, `heartbeat.py`; Modify `backend_core/data_collectors/main.py`（`if __name__ == "__main__":` 前后接入，`JOB_MANAGER_ENABLED` 开关）, `backend_core/scheduler/push_scheduler.py`（刷新后同步 `push_job_*`）, `backend_api/main.py` `startup_event`（api-daemon 心跳与 daemon 状态上报）, `backend_core/monitoring/system_monitor.py`、`backend_core/strategies/pvfrs/monitor_service.py`（循环末尾调用 `report_daemon_status`）; Test `test/test_job_sync.py`

**Interfaces:**
- Produces: `class JobSyncer(scheduler, node_code, session_factory)`，方法 `sync_jobs() -> tuple[int,int,int]`（added, updated, removed；仅签名变化才动，回写 `next_run_at`）、`poll_commands() -> int`（claim 本节点 pending 并投入线程池执行）、`install(scheduler) -> None`（注册 15s/3s/30s 三个内部 interval job，id 前缀 `job_manager_`）；`heartbeat.beat(node_code, session_factory, meta=None) -> None`；`heartbeat.report_daemon_status(job_key, status, summary) -> None`；`sync_external_push_jobs(db, scheduler_jobs) -> None`。

- [ ] **Step 1: 写失败测试**（用 `BackgroundScheduler` 内存模式）：`test_sync_add_update_remove`（改 cron 后下一次 sync 仅更新该 job；禁用后被移除；删除后移除）；`test_sync_ignores_other_node_jobs`；`test_sync_unchanged_noop`；`test_poll_commands_runs_pending_manual`（pending manual 记录被执行一次）；`test_beat_upserts_node`；`test_report_daemon_status_updates_job`。
- [ ] **Step 2: 运行**确认 FAIL。
- [ ] **Step 3: 实现**。main.py 接入：`JOB_MANAGER_ENABLED` 为真时跳过旧 `scheduler.add_job` 的 legacy 与 gms/urt 等注册段（保留采集流程 `_register_workflow_cron_jobs`），改为 `seed` → `recover_stale_running` → `JobSyncer.install`；为假时行为与现状一致。推送：notify 进程每次 `_refresh_push_jobs_from_config` 后更新 `push_job_HHMM` 对应 `external_sync` 行的 `next_run_at/enabled`，并支持 `poll_commands` 手动触发推送（在 notify 进程内同样安装一个仅处理 `owner_node='notify-scheduler'` 的轮询）。
- [ ] **Step 4: 运行** `pytest test/test_job_sync.py -v` 确认 PASS；手工启动 `python -m backend_core.data_collectors.main` 观察日志出现 `job_manager` 注册信息。
- [ ] **Step 5: Commit** `feat(job-manager): hot sync, command polling, heartbeat and process integration`

### Task 8: 管理端 API

**Files:** Create `backend_api/admin/scheduled_jobs_routes.py`; Modify `backend_api/main.py`（import 段仿 line 445、`_include_router` 仿 line 876）, `backend_api/permission_registry_data.py`（如管理端菜单需权限码则按既有「采集流程」同类条目新增，先检索确认）; Test `test/test_scheduled_jobs_api.py`

**Interfaces:**
- Consumes: Task 1–7 模块。
- Produces: spec §5.1 全部 13 个接口；`GET /jobs` 返回项含 `referenced_by_workflows`、`has_workflow_conflict`、`active_run`、`schedule_text`；`POST /jobs/{id}/run` 返回 `{"run_id": str}`。

- [ ] **Step 1: 写失败测试**（FastAPI `TestClient` + 依赖覆盖 `get_current_admin`/`get_db`）：`test_requires_admin`；`test_create_script_job_validates_whitelist`；`test_invalid_schedule_rejected`（400）；`test_run_offline_node_409`；`test_cancel_pending_sets_cancelled` 与 `test_cancel_running_sets_flag`；`test_delete_builtin_forbidden`；`test_delete_blocked_when_active`；`test_daemon_job_only_description_alert_editable`；`test_conflict_detection`（启用的 cron 流程节点 `node_key` 命中 `workflow_node_key` → `has_workflow_conflict=True`）；`test_toggle`；`test_runs_filter_and_detail_log_tail`；`test_summary_counts`。
- [ ] **Step 2: 运行**确认 FAIL。
- [ ] **Step 3: 实现路由**；节点在线判定函数 `is_node_online(node, now)`（90s）。
- [ ] **Step 4: 运行**确认 PASS。
- [ ] **Step 5: Commit** `feat(job-manager): admin REST API`

### Task 9: 管理端前端页面

**Files:** Create `admin/src/services/scheduledJobs.service.ts`, `admin/src/views/ScheduledJobsView.vue`; Modify `admin/src/router/index.ts`（仿 `collection-workflows` 路由，路径 `scheduled-jobs`，name `ScheduledJobs`）, `admin/src/views/AdminLayout.vue`（「审计」分组追加 `leaf('/scheduled-jobs', '定时任务')`，置于「系统监控」之后）

**Interfaces:**
- Consumes: Task 8 API；`apiService`（`admin/src/services/api.ts`）。
- Produces: service 方法 `getSummary/getNodes/getHandlers/listJobs/createJob/updateJob/toggleJob/deleteJob/runJob/cancelRun/listRuns/getRun/testAlert`，类型 `ScheduledJob`、`ScheduledJobRun`、`SchedulerNode`。

- [ ] **Step 1:** 先读 `CollectionWorkflowView.vue` 的布局/弹窗/轮询写法并沿用。
- [ ] **Step 2: 实现**节点健康条+KPI、3 个 Tab（任务列表/执行历史/处理器与脚本目录）、新建编辑弹窗（四组表单、内置处理器按 `param_schema` 动态渲染、脚本白名单下拉）、日志抽屉（运行中可强杀）、冲突徽标与「仅看冲突」筛选；存在 pending/running 时 5s 轮询，空闲 30s。副标题区分「采集流程」。
- [ ] **Step 3: 验证** `cd admin; npx vue-tsc --noEmit; npm run build`，预期无报错。
- [ ] **Step 4: 手工走通**：节点状态 → 启停/改定时 → 手动触发看日志 → 强杀 → 新建白名单脚本任务 → 删除。
- [ ] **Step 5: Commit** `feat(admin): scheduled jobs management page`

### Task 10: 部署与文档收尾

**Files:** Modify `README.md` 或 `日常运维.md`（新增小节：建表命令 `python migrations/create_scheduled_jobs_tables.py`、`JOB_MANAGER_ENABLED`/`JOB_SCRIPT_WHITELIST_DIRS`/`JOB_ALERT_*` 说明、回退方式）, `.env.example`（追加上述变量）

- [ ] **Step 1:** 补充文档与 `.env.example`。
- [ ] **Step 2: 全量回归** `pytest test/test_scheduled_job_models.py test/test_job_schedule_util.py test/test_job_whitelist.py test/test_job_seed.py test/test_job_executor.py test/test_job_alert.py test/test_job_sync.py test/test_scheduled_jobs_api.py -v` 全 PASS；再跑既有 `pytest test -k "workflow" -q` 确认采集流程不受影响。
- [ ] **Step 3: Commit** `docs: scheduled jobs ops guide and env example`
