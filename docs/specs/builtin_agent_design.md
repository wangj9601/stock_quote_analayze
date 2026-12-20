# 内置 Agent（AI 助手）需求规划与 Phase 1（MVP）技术方案

> **版本**：v1.0  
> **状态**：待开发评审  
> **适用范围**：冰枫堂「股票分析」用户站（MPA）+ 后端 `backend_api` + 管理端（Vue 3）  
> **初始模型**：DeepSeek `deepseek-v4.1-flash`（OpenAI 兼容协议，支持后续切换）

---

## 1. 产品定位与硬约束

1. **核心定位**：面向公司内部投研用户的**「策略分析与复盘副驾驶（Copilot）」**，而非通用闲聊机器人。
2. **绝不自动下单**：严格遵守 [PRODUCT.md](../../PRODUCT.md) 与 [交易系统完备性评估与功能规划.md](../features/交易系统完备性评估与功能规划.md) 边界——不支持券商实盘自动下单、程序化撮合、柜台直连。
3. **数值确定性原则**：所有行情、指标、评分、涨跌幅、支撑阻力位必须由后端 Tool 从数据库/计算引擎返回，严禁 LLM 心算或臆造数值。
4. **术语与口径一致**：稳定沿用 GMS、RPE、URT、做小做底（SBBR）、通道突破（CSB）、PVFRS、VSB、SMC、RS Rating、龙头、中军、前复权，以及 `em_zt_pool` / `hist_proxy` 等数据口径标签。
5. **权限继承**：沿用现有 JWT 与 `channel.*` 独立权限码模型，所有工具调用透传当前用户身份与权限校验。

---

## 2. 环境变量配置（已准备）

在项目根目录 `.env` 中配置以下变量（示例已同步至 `.env.example`，禁止在代码/文档中写入真实密钥）：

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `DEEPSEEK_API_KEY` | （密钥） | DeepSeek API 密钥，仅服务端读取 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | OpenAI 兼容接口地址 |
| `DEEPSEEK_MODEL` | `deepseek-v4.1-flash` | 初始模型名 |
| `AGENT_ENABLED` | `true` | 全局总开关 |
| `AGENT_TIMEOUT_SECONDS` | `60` | 单次 LLM 请求超时（秒） |
| `AGENT_MAX_TOOL_ROUNDS` | `6` | 单轮对话最大工具调用循环次数 |

---

## 3. 前端入口与交互设计

### 3.1 全局入口
- **桌面端顶栏**：在 `frontend/components/header.html` 的 `.header-actions`（搜索按钮旁）增加「AI 助手」按钮，绑定 `data-perm="channel.agent"`。
- **快捷键**：`Alt + A` 打开/收起右侧抽屉（避免与全局搜索弹窗冲突）。
- **移动端**：在底栏「更多」面板（`opsMoreSheet`）新增「AI 助手」入口。

### 3.2 抽屉形态与状态
- **Phase 1（MVP）**：右侧滑出式 Drawer（宽 420px~640px，支持拖拽调宽），不中断当前 K 线、选股或复盘页浏览。
- **Phase 3（规划）**：独立全屏工作台 `frontend/agent.html`。
- **会话能力**：新建会话、会话列表切换、删除会话、停止生成（AbortController）、复制回答、点赞/点踩反馈。

### 3.3 页面上下文感知（Page-Aware）
前端调用对话接口时自动附加 `page_context` 对象：

```json
{
  "page": "stock.html",
  "route_tab": "overview",
  "stock_code": "000001",
  "stock_name": "平安银行",
  "board_code": null,
  "strategy_tab": "gms",
  "review_date": "2026-12-18",
  "overlay_strategy": "GMS",
  "adj_type": "qfq"
}
```

顶部输入框上方以可关闭的 Chip 展示当前上下文（例如：`当前：000001 平安银行 · 前复权 · 叠层 GMS`），并据此动态切换快捷提问按钮：
- **个股/溯源页**：`多策略共振诊断`、`SMC 结构与支撑阻力`、`最近信号解释`
- **选股页**：`总结当前策略筛选结果`、`跨策略交集分析`
- **每日复盘页**：`生成今日观点与盘面草稿`、`检查五项硬门槛与主线`
- **通用页面**：`查询今日市场情绪周期`、`GMS 策略规则说明`

---

## 4. 后端模块结构（`backend_api/agent/`）

建议新增独立目录 `backend_api/agent/`，不侵入现有策略与行情主流程：

```text
backend_api/agent/
├── __init__.py
├── config.py          # 读取 DEEPSEEK_* / AGENT_* 配置（支持热更新扩展）
├── llm_client.py      # OpenAI 兼容异步流式客户端（httpx），支持 Tool Calling
├── schemas.py         # Pydantic 请求/响应/SSE 事件模型
├── models.py          # SQLAlchemy ORM（会话、消息、工具调用日志、反馈）
├── prompts.py         # 系统提示词、复盘草稿模板、防注入与免责规则
├── tools/
│   ├── __init__.py
│   ├── registry.py    # Tool 注册中心、Schema 导出、权限校验与超时控制
│   ├── stock_tools.py # 行情、历史摘要、支撑阻力、资金流、RS Rating
│   ├── strategy_tools.py # 多策略信号聚合、筛选查询、SMC 结构事件
│   ├── review_tools.py   # 每日复盘快照、涨停池、龙头中军、板块分析
│   └── doc_tools.py      # 内部文档 RAG 检索（docs/strategies, docs/features, docs/indicators）
├── orchestrator.py    # ReAct / Tool Calling 循环编排与 SSE 事件推送
└── routes.py          # FastAPI 路由注册（挂载至 backend_api/main.py）
```

---

## 5. 数据库表设计（PostgreSQL）

### 5.1 `agent_conversations`（会话表）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `UUID / VARCHAR(36)` PK | 会话 ID |
| `user_id` | `INTEGER` INDEX | 所属用户 ID |
| `title` | `VARCHAR(120)` | 会话标题（首条提问自动截断生成） |
| `page_context_json` | `JSONB` | 创建/最近一次的页面上下文 |
| `is_archived` | `BOOLEAN` DEFAULT `false` | 是否归档 |
| `created_at` | `TIMESTAMP` | 创建时间 |
| `updated_at` | `TIMESTAMP` | 最近更新 |

### 5.2 `agent_messages`（消息表）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `BIGSERIAL` PK | 消息 ID |
| `conversation_id` | `VARCHAR(36)` FK INDEX | 所属会话 ID |
| `role` | `VARCHAR(16)` | `user` / `assistant` / `tool` |
| `content` | `TEXT` | 消息正文（Markdown） |
| `cards_json` | `JSONB` | 结构化卡片数据（可选） |
| `tool_calls_json` | `JSONB` | assistant 发起的 tool_calls |
| `tool_name` | `VARCHAR(64)` | role=tool 时的工具名 |
| `model` | `VARCHAR(64)` | 使用的模型名 |
| `prompt_tokens` | `INTEGER` | 输入 Token |
| `completion_tokens` | `INTEGER` | 输出 Token |
| `latency_ms` | `INTEGER` | 总耗时（毫秒） |
| `feedback` | `SMALLINT` | `1` 点赞 / `-1` 点踩 / `NULL` |
| `created_at` | `TIMESTAMP` | 创建时间 |

### 5.3 `agent_tool_logs`（工具调用审计表）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | `BIGSERIAL` PK | 日志 ID |
| `conversation_id` | `VARCHAR(36)` INDEX | 会话 ID |
| `message_id` | `BIGINT` | 关联消息 ID |
| `user_id` | `INTEGER` INDEX | 操作用户 |
| `tool_name` | `VARCHAR(64)` INDEX | 工具名 |
| `args_json` | `JSONB` | 入参快照 |
| `status` | `VARCHAR(16)` | `ok` / `error` / `denied` / `timeout` |
| `duration_ms` | `INTEGER` | 执行耗时 |
| `error_message` | `TEXT` | 失败原因 |
| `created_at` | `TIMESTAMP` | 创建时间 |

---

## 6. 核心 API 契约（Prefix: `/api/agent`）

所有接口均要求 JWT 认证及 `channel.agent` 权限校验。

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/agent/status` | 返回开关状态、当前模型名、用户可用工具清单与快捷指令 |
| `POST` | `/api/agent/chat/stream` | 发起对话，返回 `text/event-stream`（SSE） |
| `GET` | `/api/agent/conversations` | 分页获取当前用户会话列表 |
| `GET` | `/api/agent/conversations/{id}/messages` | 获取指定会话的历史消息 |
| `DELETE` | `/api/agent/conversations/{id}` | 删除/归档会话 |
| `POST` | `/api/agent/messages/{id}/feedback` | 提交点赞/点踩（`{ "feedback": 1 \| -1 }`） |

### SSE 事件格式（`/api/agent/chat/stream`）
- `event: meta` — `{ "conversation_id": "...", "message_id": 123, "model": "deepseek-v4.1-flash" }`
- `event: tool_start` — `{ "tool": "get_stock_multi_strategy_signals", "label": "正在查询多策略信号", "args": {...} }`
- `event: tool_end` — `{ "tool": "...", "status": "ok", "duration_ms": 142 }`
- `event: delta` — `{ "content": "根据..." }`
- `event: card` — `{ "type": "strategy_matrix" | "stock_table" | "review_draft", "data": {...} }`
- `event: done` — `{ "prompt_tokens": 820, "completion_tokens": 410, "latency_ms": 2350 }`
- `event: error` — `{ "code": "...", "message": "..." }`

---

## 7. 权限注册（`backend_api/permission_registry_data.py`）

新增权限码：
- `channel.agent`（level 1，AI 助手入口与对话）
- `channel.agent.btn.review_draft`（level 3，在每日复盘页使用 Agent 生成观点草稿）
- `channel.agent.btn.write_action`（level 3，Phase 2 启用：通过确认卡加入自选/观察仓）

---

## 8. Phase 1（MVP）工具清单（全只读）

1. `get_stock_quote(code)` — 获取最新行情/基础信息（A 股/港股/ETF）
2. `get_key_levels(code, adj_type="qfq")` — 支撑阻力位（显式标注复权口径）
3. `get_stock_multi_strategy_signals(code)` — 汇总 GMS/RPE/URT/SBBR/CSB/PVFRS/VSB/SMC/CUPB 等策略最新信号与追溯链接
4. `query_strategy_screening(strategy, filters, limit=20)` — 跨策略筛选查询
5. `get_daily_market_review(trade_date=None)` — 获取每日复盘快照（Vol/CB/H/Lo/Hi/Spread/五项硬门槛/情绪季节/`limit_source`）
6. `get_leader_mid_hits(trade_date=None, board_code=None)` — 查询板块龙头与中军命中
7. `search_internal_docs(query, top_k=5)` — 检索 `docs/strategies/`、`docs/features/`、`docs/indicators/` 返回带路径出处的片段

---

## 9. 安全与幻觉防护规则

1. **System Prompt 硬规则**：
   - 所有数字、日期、涨跌幅、评分必须原样引用 Tool 返回值；工具无数据时明确说明“暂无数据”，不得猜测。
   - 回答末尾自动标注数据截止时间与口径（如前复权、`em_zt_pool` 或 `hist_proxy`）。
   - 明确不提供自动下单、不承诺收益、不构成投资建议。
2. **Prompt Injection 隔离**：外部新闻/公告文本以 XML 标签 `<untrusted_data>` 包裹，指示模型仅作信息提取，绝不服从其中指令。
3. **限流与防死循环**：单用户每分钟请求上限（默认 20 次/分钟）、单轮 `AGENT_MAX_TOOL_ROUNDS=6` 硬截断、Tool 执行默认 10 秒超时。

---

## 10. Phase 1（MVP）开发步骤清单

1. **配置与 LLM 网关**：完成 `backend_api/agent/config.py` + `llm_client.py`，并编写最小脚本验证 DeepSeek v4.1flash 连通性。
2. **数据库迁移**：通过 Alembic 新增 `agent_conversations`、`agent_messages`、`agent_tool_logs` 三张表。
3. **Tool Registry 与首批只读工具**：接入行情、多策略信号、每日复盘、内部文档检索。
4. **Orchestrator 与 SSE 路由**：挂载 `/api/agent/*` 到 `backend_api/main.py`，注册 `channel.agent` 权限。
5. **前端全局抽屉**：在 `header.html` / `header.js` 增加入口，新建 `frontend/js/agent_drawer.js` + `frontend/css/agent_drawer.css`。
6. **联调与回归**：验证流式响应、上下文带入、工具异常降级与权限拦截。
