# 困境反转（Turnaround）独立策略选股模块

完全独立于 `smc`、`csb`、`urt`、`double_bottom` 等现有策略模块，不共享配置表、信号表或运行时状态。只读本地数据库，不会触发任何写入或外网请求。

## 模块结构

- `config.py`：默认阈值、信号阶段常量与配置合并
- `fundamental_filter.py`：第一层硬排雷 + 第二层造血能力/财报拐点评估（纯函数）
- `wyckoff_smc_detector.py`：第三层威科夫量价 + SMC 结构（Spring / 看涨 CHoCH + 位移 / OB 回踩）+ 近似筹码下移与收敛（纯函数）
- `data_loader.py`：只读本地 PostgreSQL 加载与轻量前复权
- `screener.py`：四层漏斗编排、打分排序与 CLI 入口

## 信号阶段

1. `TURNAROUND_WATCH`：底部吸筹观察（基本面过关 + 低位窄箱体 + 放量承接/放量滞跌）
2. `TURNAROUND_SPRING`：震仓收回观察（出现 Spring 流动性扫荡后放量收回）
3. `TURNAROUND_CHOCH_CONFIRM`：右侧 CHoCH 确认（有效看涨结构转换 + 位移）
4. `TURNAROUND_OB_RETEST`：回踩 OB 确认买点（CHoCH 后缩量回踩支撑/OB 企稳确认）

## 命令行调用

```bash
python -m backend_core.strategies.turnaround.screener --boards MAIN --top 20
python -m backend_core.strategies.turnaround.screener --boards MAIN --min-stage TURNAROUND_SPRING --json
```

## 关于扩展财务字段

本地 `stock_fina_indicator` 当前包含营收/利润增速与 ROE，`fundamental_filter.py` 已内置以下字段钩子（传入 `extra_metrics` 即可严格过滤；缺失时会显式写入每条结果的 `missing_fields`）：

- `deducted_revenue_yuan` / `annual_revenue_yuan`（扣除后营收，防 3 亿退市红线）
- `gross_margins`（多季毛利率倒序列表，判断环比拐点）
- `operating_cash_flow` / `negative_ocf_years`（经营性现金流净额）
- `debt_ratio_pct`（资产负债率）
- `cash_to_assets` / `interest_debt_to_assets`（存贷双高检测）
- `goodwill_to_equity_pct`（商誉占比）
- `pledge_ratio_pct`（大股东质押率）
- `has_institutional_holder`（机构/产业资本底仓）
