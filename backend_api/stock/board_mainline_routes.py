# -*- coding: utf-8 -*-
"""近期主线板块雷达（v2.0）只读 API：/api/board-mainline/daily"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_api.database import get_db
from backend_core.board_mainline.state_machine import STAGE_LABELS
from backend_core.board_mainline.storage import load_top_mainlines

router = APIRouter(prefix="/api/board-mainline", tags=["board-mainline"])


@router.get("/daily")
def get_board_mainline_daily(
    trade_date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD，默认取最新已落库日期"),
    board_kind: str = Query("all", description="all | industry | concept"),
    limit: int = Query(10, ge=1, le=30),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """查询近期主线板块雷达（影子观察，只读 board_mainline_daily 表）。"""
    dt = (trade_date or "").strip()[:10] or None
    try:
        if not dt:
            row = db.execute(text("SELECT MAX(trade_date)::text FROM board_mainline_daily")).fetchone()
            dt = row[0] if row and row[0] else None
        if not dt:
            return {
                "success": True,
                "trade_date": None,
                "available_dates": [],
                "industry": [],
                "concept": [],
                "is_final": True,
                "message": "暂无主线雷达落库数据",
            }

        dates_rows = db.execute(text("""
            SELECT DISTINCT trade_date::text AS dt
            FROM board_mainline_daily
            ORDER BY dt DESC
            LIMIT 20
        """)).fetchall()
        available_dates = [r[0] for r in dates_rows]

        bk = (board_kind or "all").strip().lower()
        ind_list: List[Dict[str, Any]] = []
        con_list: List[Dict[str, Any]] = []
        if bk in ("all", "industry"):
            ind_list = load_top_mainlines(db, dt, "industry", limit)
        if bk in ("all", "concept"):
            con_list = load_top_mainlines(db, dt, "concept", limit)

        for item in ind_list + con_list:
            item["stage_label"] = STAGE_LABELS.get(item.get("stage", ""), item.get("stage", ""))

        is_final = all(bool(x.get("is_final", True)) for x in (ind_list + con_list)) if (ind_list or con_list) else True
        return {
            "success": True,
            "trade_date": dt,
            "available_dates": available_dates,
            "industry": ind_list,
            "concept": con_list,
            "is_final": is_final,
        }
    except Exception as exc:
        db.rollback()
        return {
            "success": False,
            "trade_date": dt,
            "available_dates": [],
            "industry": [],
            "concept": [],
            "is_final": True,
            "message": f"主线雷达查询失败: {exc}",
        }
