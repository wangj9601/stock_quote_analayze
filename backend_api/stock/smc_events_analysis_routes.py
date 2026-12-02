# -*- coding: utf-8 -*-
"""分析页 SMC 结构事件：按标的读库历史 + 单标的补算。"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend_api.database import get_db
from backend_api.permissions import require_any_permission
from backend_core.analysis.smc_events.batch_engine import (
    compute_smc_events_for_date,
    compute_smc_events_for_range,
)
from backend_core.analysis.smc_events.storage import list_smc_events_for_symbol

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/analysis/smc-events", tags=["分析-SMC事件"])

_ALLOWED_MARKET_TYPES = ("CN", "HK", "CN_IDX", "CN_IND", "CN_CON")
_ANALYZE_PERMS = (
    "channel.analyze.tab.technical",
    "channel.analyze.tab.index",
    "channel.analyze.tab.industry_index",
    "channel.analyze.tab.concept_index",
)

_require_analyze_perm = require_any_permission(*_ANALYZE_PERMS)


class SmcAnalysisRecomputeRequest(BaseModel):
    code: str = Field(..., description="个股 code / 指数 ts_code / 板块 board_code")
    market_type: str = Field("CN", description="CN | HK | CN_IDX | CN_IND | CN_CON")
    mode: str = Field("days", description="days | today")
    days: int = Field(60, ge=1, le=400, description="mode=days 时回看交易日近似日历跨度")
    trade_date: Optional[str] = Field(None, description="mode=today 时的交易日；空则取最新")
    period: str = Field("daily", description="daily | weekly")


def _api_workers() -> int:
    raw = (os.getenv("SMC_EVENTS_API_WORKERS") or "1").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


def _norm_market(raw: str) -> str:
    mkt = str(raw or "CN").strip().upper() or "CN"
    if mkt not in _ALLOWED_MARKET_TYPES:
        raise HTTPException(400, f"不支持的 market_type: {mkt}")
    return mkt


@router.get("")
async def get_symbol_smc_events(
    code: str = Query(..., description="精确代码"),
    market_type: str = Query("CN"),
    asof: Optional[str] = Query(None, description="基准日 YYYY-MM-DD"),
    days: int = Query(60, ge=1, le=400, description="历史回看日历天近似"),
    period: str = Query("daily"),
    db: Session = Depends(get_db),
    _perm: None = Depends(_require_analyze_perm),
) -> Dict[str, Any]:
    code_s = str(code or "").strip()
    if not code_s:
        raise HTTPException(400, "code 不能为空")
    mkt = _norm_market(market_type)
    prd = str(period or "daily").strip().lower()
    if prd not in ("daily", "weekly"):
        raise HTTPException(400, "仅支持 period=daily|weekly")

    asof_s = (asof or "").strip()[:10] or None
    end_d = date.fromisoformat(asof_s) if asof_s else date.today()
    # 日线约 days 个交易日用 2x 日历；周线约 days 周用 8x 日历天
    cal_mult = 8 if prd == "weekly" else 2
    start_d = end_d - timedelta(days=max(1, int(days)) * cal_mult)
    data = list_smc_events_for_symbol(
        db,
        code=code_s,
        market_type=mkt,
        period=prd,
        asof=asof_s,
        start_date=start_d.isoformat(),
        end_date=end_d.isoformat(),
        limit=max(30, int(days) * 2),
    )
    # 截断到约 days 条（事件日稀疏，用条数上限更稳）
    hist = list(data.get("history") or [])
    if len(hist) > int(days):
        data["history"] = hist[: int(days)]
        data["history_count"] = len(data["history"])
    return {"success": True, "data": data}


@router.post("/recompute")
def recompute_symbol_smc_events(
    body: SmcAnalysisRecomputeRequest,
    db: Session = Depends(get_db),
    _perm: None = Depends(_require_analyze_perm),
) -> Dict[str, Any]:
    code_s = str(body.code or "").strip()
    if not code_s:
        raise HTTPException(400, "code 不能为空")
    mkt = _norm_market(body.market_type)
    prd = str(body.period or "daily").strip().lower()
    if prd not in ("daily", "weekly"):
        raise HTTPException(400, "仅支持 period=daily|weekly")

    mode = str(body.mode or "days").strip().lower()
    workers = _api_workers()
    codes: List[str] = [code_s]

    if mode == "today":
        td = (body.trade_date or "").strip()[:10] or None
        result = compute_smc_events_for_date(
            db,
            trade_date=td,
            market_type=mkt,
            period=prd,
            stock_codes=codes,
            workers=workers,
            persist=True,
        )
    elif mode == "days":
        end_d = date.today()
        if body.trade_date:
            try:
                end_d = date.fromisoformat(str(body.trade_date).strip()[:10])
            except ValueError as e:
                raise HTTPException(400, f"trade_date 无效: {body.trade_date}") from e
        # 日线约 days 根用 2x 日历；周线约 days 周用 8x 日历
        cal_mult = 8 if prd == "weekly" else 2
        start_d = end_d - timedelta(days=max(1, int(body.days)) * cal_mult)
        result = compute_smc_events_for_range(
            db,
            start_date=start_d.isoformat(),
            end_date=end_d.isoformat(),
            market_type=mkt,
            period=prd,
            stock_codes=codes,
            workers=workers,
            persist=True,
        )
    else:
        raise HTTPException(400, f"不支持的 mode: {body.mode}（仅 days|today）")

    if not result.get("ok", True) and result.get("error"):
        raise HTTPException(400, str(result.get("error")))

    return {
        "success": True,
        "data": {
            "code": code_s,
            "market_type": mkt,
            "mode": mode,
            "days": int(body.days) if mode == "days" else None,
            "trade_date": result.get("trade_date") or (body.trade_date or None),
            "dates": result.get("dates"),
            "screened": result.get("screened"),
            "hit_count": result.get("hit_count"),
            "saved": result.get("saved"),
            "deleted_stale": result.get("deleted_stale"),
            "elapsed_sec": result.get("elapsed_sec"),
        },
    }
