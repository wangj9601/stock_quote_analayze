# SMC 指数/板块事件落库 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 将 A 股宽基指数与行业/概念板块 SMC 结构事件按确认规格写入 `smc_structure_events`，并扩展工作流、管理端与回填。

**Architecture:** 扩展现有 `smc_events` 批算：按 `market_type` 切换行情表与主键；`CN_IDX`/`CN_IND`/`CN_CON` 强制不复权；新增两个工作流节点；管理端按类型过滤/重算；可选个股旁路标签。

**Tech Stack:** PostgreSQL, SQLAlchemy, Alembic, FastAPI, Vue admin

**Spec:** `docs/features/SMC结构事件_指数与板块扩展_业务规则与设计.md`

## Global Constraints

- 同表；`market_type` ∈ CN/HK/CN_IDX/CN_IND/CN_CON
- 指数/板块 `price_adjust='none'`，不读 `stock_adj_factor`
- 指数 `code`=`ts_code`；板块 `code`=`board_code`
- 本期仅 A 股非个股类型；HTTP 重算默认单进程

## Tasks

1. 批算行情适配 + 单测（错表防护、none 复权）
2. 工作流节点 + Alembic 0013
3. 管理端 API/页 market_type 与多类型重算
4. 回填脚本 `--market-type`
5. 个股列表旁路 context（宽基+行业默认开）
