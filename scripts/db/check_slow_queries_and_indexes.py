#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Batch 2 数据库慢查询与索引现状审计工具（只读优先 + 可选独立 autocommit 并发建索引）。

设计约束（对齐 v2.0 整体优化方案与阿里云 3.5GiB 无 Swap 生产实况）：
1. 默认仅执行只读审计（--audit）：检查核心大表真实列类型（例如 historical_quotes.date 是否为 text）、
   已有索引清单、当前活跃连接数 vs max_connections，以及对典型按日横截面 SQL 输出 EXPLAIN 执行计划。
2. 禁止将 CREATE INDEX CONCURRENTLY 写入单事务 Alembic upgrade；若经生产 EXPLAIN 证实确需新索引，
   仅允许在非交易且避开收盘/SMC 回填的维护窗口，显式传 --apply-index-sql "<DDL>" 以 autocommit 单独执行。

用法示例：
    python scripts/db/check_slow_queries_and_indexes.py --audit
    python scripts/db/check_slow_queries_and_indexes.py --audit --trade-date 2026-12-31
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List

from sqlalchemy import text

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend_api.database import engine

TARGET_TABLES: List[str] = [
    "historical_quotes",
    "historical_quotes_hk",
    "ma_indicators",
    "macd_indicators",
    "mavol_indicators",
    "kdj_indicators",
    "rsi_indicators",
    "boll_indicators",
    "mean_frequency_resonance_indicators",
]


def run_audit(trade_date: str | None = None) -> None:
    """只读审计：连接上限、核心表日期列真实类型、已有索引与典型按日查询执行计划。"""
    with engine.connect() as conn:
        max_conn = conn.execute(text("SHOW max_connections")).scalar()
        cur_conn = conn.execute(
            text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")
        ).scalar()
        print(f"=== PostgreSQL 连接核算 ===")
        print(f"max_connections = {max_conn}, 当前本库活跃/空闲连接数 = {cur_conn}")
        print()

        print("=== 核心表日期列类型、估算行数与已有索引 ===")
        for tbl in TARGET_TABLES:
            exists = conn.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = :t)"
                ),
                {"t": tbl},
            ).scalar()
            if not exists:
                print(f"- {tbl}: [表不存在]")
                continue

            date_cols = conn.execute(
                text(
                    "SELECT column_name, data_type FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = :t "
                    "AND column_name IN ('date', 'trade_date')"
                ),
                {"t": tbl},
            ).fetchall()
            est_rows = conn.execute(
                text(
                    "SELECT COALESCE(reltuples::bigint, 0) FROM pg_class "
                    "WHERE relname = :t AND relkind = 'r'"
                ),
                {"t": tbl},
            ).scalar()
            idxs = conn.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE schemaname = 'public' AND tablename = :t ORDER BY indexname"
                ),
                {"t": tbl},
            ).fetchall()
            col_desc = ", ".join(f"{c}:{dt}" for c, dt in date_cols) or "无date列"
            print(f"- {tbl} (估算行数≈{est_rows}, 日期列={col_desc}):")
            for idx_name, idx_def in idxs:
                print(f"    * {idx_name}: {idx_def}")
        print()

        sample_date = trade_date
        if not sample_date:
            sample_date = conn.execute(
                text("SELECT max(date)::text FROM historical_quotes")
            ).scalar()
        if sample_date:
            print(f"=== EXPLAIN 抽样验证 (historical_quotes.date = '{sample_date}') ===")
            plan_rows = conn.execute(
                text("EXPLAIN SELECT code, close FROM historical_quotes WHERE date = :d"),
                {"d": str(sample_date)},
            ).fetchall()
            for (line,) in plan_rows:
                print("  ", line)


def run_concurrent_index_ddl(ddl: str) -> None:
    """以 AUTOCOMMIT 独立执行单条 CREATE INDEX CONCURRENTLY 语句（严禁包在事务块内）。"""
    normalized = " ".join(ddl.strip().split())
    upper = normalized.upper()
    if not upper.startswith("CREATE INDEX CONCURRENTLY") and not upper.startswith(
        "CREATE UNIQUE INDEX CONCURRENTLY"
    ):
        raise ValueError("安全守卫：仅允许执行 CREATE [UNIQUE] INDEX CONCURRENTLY 语句")
    if ";" in normalized.rstrip(";"):
        raise ValueError("安全守卫：每次仅允许执行单条 DDL 语句")

    print(f"[AUTOCOMMIT] 准备执行: {normalized}")
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text(normalized))
    print("[AUTOCOMMIT] 索引创建完成")


def main() -> None:
    parser = argparse.ArgumentParser(description="PostgreSQL 慢查询、连接核算与独立并发建索引工具")
    parser.add_argument("--audit", action="store_true", help="执行只读审计（默认）")
    parser.add_argument("--trade-date", type=str, default=None, help="EXPLAIN 抽样日期 YYYY-MM-DD")
    parser.add_argument(
        "--apply-index-sql",
        type=str,
        default=None,
        help="显式以 AUTOCOMMIT 执行单条 CREATE INDEX CONCURRENTLY DDL（仅限维护窗口）",
    )
    args = parser.parse_args()

    if args.apply_index_sql:
        run_concurrent_index_ddl(args.apply_index_sql)
    else:
        run_audit(trade_date=args.trade_date)


if __name__ == "__main__":
    main()
