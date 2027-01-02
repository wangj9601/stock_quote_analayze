# -*- coding: utf-8 -*-
"""board_mainline_daily 落库与查询层。"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from sqlalchemy import text


def ensure_mainline_tables(conn) -> None:
    """幂等建表（正常由 Alembic 0031 创建，此处作脚本兜底）。"""
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS board_mainline_daily (
            trade_date DATE NOT NULL,
            board_kind VARCHAR(16) NOT NULL,
            board_code_source VARCHAR(32) NOT NULL DEFAULT 'tonghuashun',
            board_code VARCHAR(32) NOT NULL,
            board_name VARCHAR(120) NOT NULL DEFAULT '',
            member_count INTEGER NOT NULL DEFAULT 0,
            tradable_count INTEGER NOT NULL DEFAULT 0,
            total_score DOUBLE PRECISION NOT NULL DEFAULT 0,
            rank INTEGER NOT NULL DEFAULT 0,
            top_days INTEGER NOT NULL DEFAULT 0,
            stage VARCHAR(24) NOT NULL DEFAULT 'NEUTRAL',
            prev_stage VARCHAR(24),
            stage_days INTEGER NOT NULL DEFAULT 1,
            entry_flag VARCHAR(32) NOT NULL DEFAULT 'NONE',
            crowd_pct_120 DOUBLE PRECISION,
            breadth_ma20_pct DOUBLE PRECISION,
            excess_breadth_pct DOUBLE PRECISION,
            zt_cnt_5d INTEGER NOT NULL DEFAULT 0,
            max_board_5d INTEGER NOT NULL DEFAULT 0,
            leader_code VARCHAR(20),
            leader_name VARCHAR(100),
            mid_army_code VARCHAR(20),
            mid_army_name VARCHAR(100),
            dim_scores_json JSONB,
            reason_json JSONB,
            degraded_json JSONB,
            model_version VARCHAR(32) NOT NULL DEFAULT 'v2.0',
            is_final BOOLEAN NOT NULL DEFAULT TRUE,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (trade_date, board_kind, board_code_source, board_code)
        )
    """))
    conn.commit()


def upsert_mainline_rows(conn, rows: List[Dict[str, Any]]) -> int:
    if not rows:
        return 0
    sql = text("""
        INSERT INTO board_mainline_daily (
            trade_date, board_kind, board_code_source, board_code, board_name,
            member_count, tradable_count, total_score, rank, top_days,
            stage, prev_stage, stage_days, entry_flag,
            crowd_pct_120, breadth_ma20_pct, excess_breadth_pct,
            zt_cnt_5d, max_board_5d,
            leader_code, leader_name, mid_army_code, mid_army_name,
            dim_scores_json, reason_json, degraded_json,
            model_version, is_final, updated_at
        ) VALUES (
            CAST(:trade_date AS DATE), :board_kind, :board_code_source, :board_code, :board_name,
            :member_count, :tradable_count, :total_score, :rank, :top_days,
            :stage, :prev_stage, :stage_days, :entry_flag,
            :crowd_pct_120, :breadth_ma20_pct, :excess_breadth_pct,
            :zt_cnt_5d, :max_board_5d,
            :leader_code, :leader_name, :mid_army_code, :mid_army_name,
            CAST(:dim_scores_json AS JSONB), CAST(:reason_json AS JSONB), CAST(:degraded_json AS JSONB),
            :model_version, :is_final, CURRENT_TIMESTAMP
        )
        ON CONFLICT (trade_date, board_kind, board_code_source, board_code) DO UPDATE SET
            board_name = EXCLUDED.board_name,
            member_count = EXCLUDED.member_count,
            tradable_count = EXCLUDED.tradable_count,
            total_score = EXCLUDED.total_score,
            rank = EXCLUDED.rank,
            top_days = EXCLUDED.top_days,
            stage = EXCLUDED.stage,
            prev_stage = EXCLUDED.prev_stage,
            stage_days = EXCLUDED.stage_days,
            entry_flag = EXCLUDED.entry_flag,
            crowd_pct_120 = EXCLUDED.crowd_pct_120,
            breadth_ma20_pct = EXCLUDED.breadth_ma20_pct,
            excess_breadth_pct = EXCLUDED.excess_breadth_pct,
            zt_cnt_5d = EXCLUDED.zt_cnt_5d,
            max_board_5d = EXCLUDED.max_board_5d,
            leader_code = EXCLUDED.leader_code,
            leader_name = EXCLUDED.leader_name,
            mid_army_code = EXCLUDED.mid_army_code,
            mid_army_name = EXCLUDED.mid_army_name,
            dim_scores_json = EXCLUDED.dim_scores_json,
            reason_json = EXCLUDED.reason_json,
            degraded_json = EXCLUDED.degraded_json,
            model_version = EXCLUDED.model_version,
            is_final = EXCLUDED.is_final,
            updated_at = CURRENT_TIMESTAMP
    """)
    for r in rows:
        params = {
            **r,
            "dim_scores_json": json.dumps(r.get("dim_scores_json") or {}, ensure_ascii=False),
            "reason_json": json.dumps(r.get("reason_json") or [], ensure_ascii=False),
            "degraded_json": json.dumps(r.get("degraded_json") or {}, ensure_ascii=False),
        }
        conn.execute(sql, params)
    conn.commit()
    return len(rows)


def load_prev_states(conn, trade_date: str, board_kind: str, board_code_source: str = "tonghuashun") -> Dict[str, Dict[str, Any]]:
    """加载上一个交易日的状态 + 近 5 个交易日内是否曾进入主线候选。"""
    prev_dt_row = conn.execute(text("""
        SELECT MAX(trade_date)::text FROM board_mainline_daily
        WHERE trade_date < CAST(:d AS DATE) AND board_kind = :bk AND board_code_source = :src
    """), {"d": trade_date, "bk": board_kind, "src": board_code_source}).fetchone()
    prev_dt = prev_dt_row[0] if prev_dt_row and prev_dt_row[0] else None
    if not prev_dt:
        return {}

    prev_rows = conn.execute(text("""
        SELECT board_code, stage, stage_days, top_days, excess_breadth_pct
        FROM board_mainline_daily
        WHERE trade_date = CAST(:pd AS DATE) AND board_kind = :bk AND board_code_source = :src
    """), {"pd": prev_dt, "bk": board_kind, "src": board_code_source}).fetchall()

    recent_top_rows = conn.execute(text("""
        SELECT DISTINCT board_code
        FROM board_mainline_daily
        WHERE trade_date < CAST(:d AS DATE)
          AND trade_date >= (CAST(:d AS DATE) - INTERVAL '10 days')
          AND board_kind = :bk AND board_code_source = :src
          AND top_days >= 1
    """), {"d": trade_date, "bk": board_kind, "src": board_code_source}).fetchall()
    recent_top = {str(r[0]) for r in recent_top_rows}

    out: Dict[str, Dict[str, Any]] = {}
    for code, st, sd, td, eb in prev_rows:
        code_s = str(code)
        out[code_s] = {
            "prev_stage": st,
            "prev_stage_days": int(sd or 0),
            "prev_top_days": int(td or 0),
            "prev_excess_breadth": float(eb or 0.0),
            "was_mainline_recent_5d": code_s in recent_top,
        }
    return out


def load_top_mainlines(
    conn,
    trade_date: str,
    board_kind: str,
    limit: int = 3,
    board_code_source: str = "tonghuashun",
) -> List[Dict[str, Any]]:
    """查询指定日期排名前 limit 的主线板块（用于企微次日交易计划单影子展示）。"""
    rows = conn.execute(text("""
        SELECT board_code, board_name, member_count, tradable_count,
               total_score, rank, top_days, stage, entry_flag,
               crowd_pct_120, breadth_ma20_pct, excess_breadth_pct,
               zt_cnt_5d, max_board_5d,
               leader_code, leader_name, mid_army_code, mid_army_name,
               is_final, degraded_json
        FROM board_mainline_daily
        WHERE trade_date = CAST(:d AS DATE)
          AND board_kind = :bk
          AND board_code_source = :src
        ORDER BY rank ASC
        LIMIT :lim
    """), {"d": trade_date, "bk": board_kind, "src": board_code_source, "lim": limit}).fetchall()
    return [
        {
            "board_code": r[0], "board_name": r[1], "member_count": int(r[2] or 0),
            "tradable_count": int(r[3] or 0), "total_score": round(float(r[4] or 0.0), 1),
            "rank": int(r[5] or 0), "top_days": int(r[6] or 0),
            "stage": r[7], "entry_flag": r[8],
            "crowd_pct_120": round(float(r[9]), 1) if r[9] is not None else None,
            "breadth_ma20_pct": round(float(r[10]), 1) if r[10] is not None else None,
            "excess_breadth_pct": round(float(r[11]), 1) if r[11] is not None else None,
            "zt_cnt_5d": int(r[12] or 0), "max_board_5d": int(r[13] or 0),
            "leader_code": r[14], "leader_name": r[15],
            "mid_army_code": r[16], "mid_army_name": r[17],
            "is_final": bool(r[18]), "degraded": r[19] or {},
        }
        for r in rows
    ]
